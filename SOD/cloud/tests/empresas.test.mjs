import test from 'node:test';
import assert from 'node:assert/strict';
import {listCompanies,saveCompany,selectedCompany,bindCompany} from '../empresas.mjs';
import {parseRows,parseWorkbook} from '../spreadsheet.mjs';
import {CloudApi} from '../api.mjs';

test('conferência manual valida o CNPJ do próprio pedido e preserva a referência externa', async () => {
  let order = {id:'pedido',cnpj:'11222333000181',status:'review',execution_mode:'selenium',external_ref:'ERP-15'};
  const storage = {transaction: task => task({
    get: async () => ({data: () => order}),
    set: (_, updated) => { order = updated; }
  })};
  const admin = new CloudApi(null,'teste',storage);
  const operator = new CloudApi(null,'teste',storage,'operador');
  const path = 'orders/pedido/reconcile';
  await assert.rejects(operator.dispatch(path,'POST',{cnpj:order.cnpj}), /administrador/);
  await assert.rejects(admin.dispatch(path,'POST',{cnpj:'11444777000161'}), /CNPJ/);
  await assert.rejects(admin.dispatch(path,'POST',{external_ref:'11222333000181'}), /CNPJ/);
  assert.equal(order.status,'review');
  await assert.rejects(admin.dispatch(path,'POST',{cnpj:order.cnpj}), /número do pedido/);
  await assert.rejects(admin.dispatch(path,'POST',{cnpj:order.cnpj,external_ref:'ERP-16'}), /diferente/);
  await admin.dispatch(path,'POST',{cnpj:'11.222.333/0001-81',external_ref:'ERP-15'});
  assert.equal(order.status,'confirmed');
  assert.equal(order.external_ref,'ERP-15');
  assert.match(order.events[0].message,/ERP-15/);
  await assert.rejects(admin.dispatch(path,'POST',{cnpj:order.cnpj}), /em conferência/);
});

const payot=saveCompany({}, {nome:'Payot'}).company;
const belliz=saveCompany({}, {nome:'Belliz'}).company;

test('só o administrador exclui o pedido enviado confirmado no painel, inclusive os ocultados anteriormente', async () => {
  let order = {id:'pedido',seq:7,status:'queued',external_ref:'000234'};
  const storage = {transaction: task => task({
    get: async () => ({data: () => order}),
    delete: () => { order = undefined; }
  })};
  const admin = new CloudApi(null,'teste',storage);
  const operator = new CloudApi(null,'teste',storage,'operador');
  const path = 'orders/pedido/remover';
  const generation = {seq:7};
  await assert.rejects(admin.dispatch(path,'DELETE',generation), /Somente pedidos enviados/);
  order = {...order,status:'confirmed',removido_em:'2026-11-27T20:00:00.000Z'};
  admin.orders = [order];
  assert.equal(admin.canDisplayOrder(order),true);
  assert.equal(operator.canDisplayOrder(order),false);
  await assert.rejects(operator.dispatch(path,'DELETE',generation), /administrador/);
  await assert.rejects(admin.dispatch(path,'DELETE',{}), /Abra o pedido novamente/);
  await admin.dispatch(path,'DELETE',generation);
  assert.equal(order,undefined);
  assert.equal(admin.orders.length,0);
  await admin.dispatch(path,'DELETE',generation);
  order = {id:'pedido',seq:8,status:'confirmed',external_ref:'000235'};
  await assert.rejects(admin.dispatch(path,'DELETE',generation), /nova importação/);
  assert.equal(order.external_ref,'000235');
});

test('empresa nova inicia vazia e só lê os perfis registrados nela',()=>{
  assert.deepEqual(listCompanies(),[]);
  assert.deepEqual(listCompanies({supplier:'PAYOT'}),[]);
  assert.throws(()=>selectedCompany({},'payot'),/representação cadastrada/);
  assert.deepEqual(listCompanies({empresas_leitura:[payot]}),[payot]);
});
test('cada empresa mantém sua leitura sem seletor de modelo',()=>{
  assert.equal(payot.leitor,'payot');
  assert.equal(saveCompany({}, {nome:'Empresa nova'}).company.leitor,'colunas');
  assert.equal(saveCompany({empresas_leitura:[belliz]}, {id:'belliz',nome:'Belliz',leitor:'payot'}).company.leitor,'colunas');
  assert.equal(selectedCompany({empresas_leitura:[{id:'payot',nome:'Payot',fornecedor:'PAYOT',leitor:'colunas'}]},'payot').leitor,'payot');
});
test('cadastrar e configurar uma empresa não altera as outras',()=>{
  const {company,overrides}=saveCompany({empresas_leitura:[payot,belliz]}, {id:'belliz',nome:'Belliz',leitor:'colunas',colunas:{descricao:'Item',quantidade:'Unidades'}});
  const settings={empresas_leitura:overrides};
  assert.equal(selectedCompany(settings,'belliz').colunas.quantidade,'Unidades');
  assert.deepEqual(selectedCompany(settings,'payot').colunas,{});
  assert.equal(company.fornecedor,'BELLIZ');
  assert.throws(()=>saveCompany(settings,{nome:' BÉLLIZ ',leitor:'colunas'}),/já está cadastrada/);
});
test('perfis mantêm os campos após tradução da camada Supabase',()=>{
  const company=selectedCompany({empresas_leitura:[{id:'belliz',name:'Belliz',supplier:'BELLIZ',leitor:'colunas',colunas:{description:'Item',qty:'Unidades',source_code:'SKU'}}]},'belliz');
  assert.equal(company.nome,'Belliz');
  assert.deepEqual(company.colunas,{descricao:'Item',codigo_origem:'SKU',quantidade:'Unidades'});
});
test('aba, cabeçalho e títulos diferentes são aplicados pelo perfil selecionado',()=>{
  const profile={...belliz,aba:'Pedidos',linha_cabecalho:3,
    colunas:{descricao:'Item pedido',quantidade:'Unidades',codigo_erp:'Referência'}};
  const parsed=bindCompany(parseWorkbook([{sheet:'Instruções',data:[['Não importar']]},{sheet:'Pedidos',data:[
    ['PEDIDO BELLIZ'],['Cliente:','Loja teste'],['Referência','Item pedido','Unidades'],['ABC','Escova',7]]}],{},'pedido.xlsx',profile),profile);
  assert.deepEqual([parsed.source_sheet,parsed.items[0].row,parsed.items[0].target_code,parsed.items[0].sale_qty],['Pedidos',4,'ABC',7]);
  assert.equal(parsed.metadata.client_name,'Loja teste');
  assert.equal(parsed.metadata.supplier,'BELLIZ');
  assert.equal(parsed.leitura.empresa_leitura.id,'belliz');
  assert.throws(()=>parseWorkbook([{sheet:'Outra',data:[]}],{},'pedido.xlsx',profile),/não foi encontrada/);
});
test('empresa incompatível e coluna configurada ausente exigem correção',()=>{
  const parsed=parseRows([['PEDIDO PAYOT'],['Descrição','Código ERP','Quant'],['Produto','1234',1]]);
  assert.throws(()=>bindCompany(parsed,belliz),/representação selecionada/);
  const profile={...belliz,colunas:{quantidade:'Unidades'}};
  const rows=[['Descrição','Código ERP','Quant'],['Escova','1234',2]];
  assert.throws(()=>parseRows(rows,{},'pedido.csv',profile),/Unidades/);
  assert.equal(parseRows(rows,{sale_qty:2},'pedido.csv',profile).items[0].sale_qty,2);
});
test('perfil salvo na API persiste na configuração e respeita a ACL',async()=>{
  const records=new Map();
  const key=ref=>ref.group+'/'+ref.id;
  const storage={transaction:async task=>task({get:async ref=>({exists:()=>records.has(key(ref)),data:()=>records.get(key(ref))}),set:(ref,data)=>records.set(key(ref),data)})};
  const admin=new CloudApi(null,'teste',storage,'administrador');
  const company=await admin.dispatch('empresas','POST',{nome:'Nova empresa',leitor:'colunas',colunas:{quantidade:'Unidades'}});
  const saved=records.get('config/settings');
  assert.equal(selectedCompany(saved,company.id).colunas.quantidade,'Unidades');
  assert.equal(admin.snapshot().empresas.length,1);
  const content=Buffer.from('CLIENTE;Compradora\nDescrição;Código ERP;Unidades\nProduto;1234;7\n').toString('base64');
  const payload={filename:'pedido.csv',content,empresa_id:company.id};
  const preview=await admin.dispatch('preview','POST',payload);
  assert.equal(preview.metadata.client_name,'Compradora');
  assert.equal(preview.metadata.supplier,'NOVA EMPRESA');
  assert.equal(preview.items[0].sale_qty,7);
  const imported=await admin.dispatch('import','POST',{...payload,metadata:{reference:'TESTE-EMPRESA'}});
  const order=records.get('orders/'+imported.ids[0]);
  assert.equal(order.supplier,'NOVA EMPRESA');
  assert.equal(order.items[0].dados_origem.documento.empresa_leitura.id,company.id);
  for(const path of ['preview','import'])await assert.rejects(admin.dispatch(path,'POST',{}),/Selecione a representação/);
  await assert.rejects(admin.dispatch('preview','POST',{...payload,empresa_id:'payot'}),/representação cadastrada/);
  await assert.rejects(admin.dispatch('products','POST',{description:'Produto',source_code:'001',normal_code:'02',supplier:'PAYOT'}),/cadastrada nesta empresa/);
  for(const perfil of ['operador','consulta']){
    const other=new CloudApi(null,'teste',storage,perfil);
    await assert.rejects(other.dispatch('empresas','POST',{nome:'Proibida',leitor:'colunas'}));
  }
});

test('o mesmo CNPJ mantém cadastros independentes e só preenche pedidos da sua representação', async () => {
  const cnpj = '11222333000181';
  const legacy = {cnpj,name:'Cadastro anterior',code:'ANTIGO',destination:'Destino anterior',shop:'02'};
  const clients = new Map([[cnpj,legacy]]);
  const storage = {transaction: task => task({
    get: async ref => ({data: () => clients.get(ref.id)}),
    set: (ref, data) => clients.set(ref.id,data),
    delete: ref => clients.delete(ref.id)
  })};
  const api = new CloudApi(null,'teste',storage,'administrador');
  api.settings = {...api.settings,empresas_leitura:[payot,belliz]};
  api.clients = [{...legacy,id:cnpj}];
  api.import = async (parsed) => parsed.metadata;

  const importFor = empresa_id => api.dispatch('import','POST',{
    empresa_id, filename:'pedido.csv', metadata:{cnpj},
    content:Buffer.from('Descrição;Código ERP;Quantidade\nProduto;1234;7\n').toString('base64')
  });
  assert.equal((await importFor('belliz')).client_code,undefined);
  await assert.rejects(api.dispatch('clients','POST',{cnpj,name:'Cliente'}),/Selecione a representação/);
  await api.dispatch('clients','POST',{cliente_id:cnpj,cnpj,name:legacy.name,destination:legacy.destination,representacao_id:'payot'});
  assert.equal(clients.has(cnpj),false);
  assert.equal(clients.get(`payot:${cnpj}`).shop,'02');
  assert.equal(clients.get(`payot:${cnpj}`).code,'ANTIGO');
  assert.equal((await importFor('payot')).client_code,undefined);
  assert.equal((await importFor('belliz')).client_code,undefined);

  const saved = {cnpj,name:'Cliente Belliz',code:'B42',destination:'Destino Belliz',representacao_id:'belliz'};
  await api.dispatch('clients','POST',saved);
  await assert.rejects(api.dispatch('clients','POST',saved),/Já existe/);
  await assert.rejects(api.dispatch('clients','POST',{...saved,cliente_id:`belliz:${cnpj}`,representacao_id:'payot'}),/Já existe/);
  await api.dispatch('clients','POST',{...saved,cliente_id:`belliz:${cnpj}`,code:'B43'});
  assert.equal((await importFor('belliz')).client_code,'B43');
  assert.equal((await importFor('belliz')).destination,'Destino Belliz');
  assert.equal((await importFor('payot')).destination,'Destino anterior');
  assert.equal((await importFor('payot')).client_code,undefined);
  assert.equal(clients.size,2);
});

test('cadastro Br Brand aceita código sem CNPJ e fornece os dados ao importar por código', async () => {
  const records = new Map();
  const storage = {transaction: task => task({
    get: async ref => ({data: () => records.get(ref.id)}),
    set: (ref, data) => records.set(ref.id,data),
    delete: ref => records.delete(ref.id)
  })};
  const api = new CloudApi(null,'teste',storage,'administrador');
  const brand = saveCompany({}, {nome:'Br Brand'}).company;
  api.settings = {...api.settings,empresas_leitura:[brand,payot]};
  const client = {representacao_id:brand.id,name:'Loja Mobagile',code:'00042-A',destination:'Recife'};
  await assert.rejects(api.dispatch('clients','POST',{...client,code:''}),/código do cliente no Mobagile ou o CNPJ/);
  await assert.rejects(api.dispatch('clients','POST',{...client,cnpj:'123'}),/CNPJ válido/);
  await assert.rejects(api.dispatch('clients','POST',{...client,representacao_id:payot.id}),/CNPJ válido/);
  const [saved] = await api.dispatch('clients','POST',client);
  assert.equal(saved.cnpj,'');
  assert.equal(saved.code,'00042-A');
  await assert.rejects(api.dispatch('clients','POST',{...client,code:'00042-a'}),/Já existe/);

  api.import = async parsed => parsed.metadata;
  const content = Buffer.from('ITEM;DESCRIÇÃO;QTDE\n1234;Produto;5\n').toString('base64');
  const metadata = await api.dispatch('import','POST',{
    filename:'pedido.csv',content,empresa_id:brand.id,metadata:{client_code:'00042-A'},send:true
  });
  assert.equal(metadata.client_name,client.name);
  assert.equal(metadata.destination,'Recife');

  const cnpj = '11222333000181';
  const [updated] = await api.dispatch('clients','POST',{...client,cliente_id:saved.id,cnpj,code:''});
  assert.equal(updated.id,`${brand.id}:${cnpj}`);
  assert.equal(records.size,1);
  assert.equal(updated.destination,'Recife');
});
