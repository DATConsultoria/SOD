import test from 'node:test';
import assert from 'node:assert/strict';
import {identifyBarcodeTesters, csvReport, importMetadata, isTester, prepareOrders, settingsDefaults, today, validate} from '../business.mjs';
import {analyzeCompanyFile, parseFile, parseRows, parseWorkbook} from '../spreadsheet.mjs';
import {CloudApi} from '../api.mjs';

const metadata = {reference:'MISTO',client_name:'Loja teste',cnpj:'11222333000181',client_code:'001',
  client_shop:'01',destination:'Recife',delivery_date:today(),modalities:['normal']};

test('reconhece Qt. Pedida e mantém a sequência dos produtos', () => {
  const parsed = parseRows([['Produto','Qt. Pedida','Código Payot'],['Produto A',6,'5702'],['Produto B',12,'48613']]);
  assert.deepEqual(parsed.items.map(({target_code,sale_qty}) => [target_code,sale_qty]), [['5702',6],['48613',12]]);
});

test('Payot recupera códigos fora da coluna e lê a referência alternativa do mesmo pedido', () => {
  const headers = ['Pedido','Cliente / Empresa','Produto','QTD VD','Código Payot','Descrição na Tabela Payot',
    'Código de origem','EAN','Referência do pedido','QTD BNF'];
  const rows = [
    [912102,'Loja teste','Chocolate',0,49805,'',871895,'7896609551363','912102',9],
    [null,'Loja teste','Canela',0,null,'049802',871896,'7896609551370','912102',9],
    [912102,'Loja teste','Produto sem código',0,null,'',771204,'7896609549766','912102',6]
  ];
  const profile = {fornecedor:'PAYOT',colunas:{descricao:'Descrição',codigo_erp:'Código ERP',quantidade:'Quantidade'}};
  const parsed = parseRows([headers,...rows],{},'pedido.csv',profile);
  assert.deepEqual(parsed.items.map(i=>[i.target_code,i.sale_qty,i.bonus_qty]),[['49805',0,9],['049802',0,9],['',0,6]]);
  assert.equal(parsed.items[1].dados_origem.codigo_payot_recuperado_de,'F3');
  assert.equal(parsed.order_groups[0].reference,'912102');
  assert.deepEqual(parsed.order_groups[0].rows,[2,3,4]);
  const [order] = prepareOrders(parsed,{...metadata,supplier:'PAYOT',modalities:['bonus']},'pedido.csv');
  const checked = validate(order,{...settingsDefaults,bonus_enabled:true},[]);
  assert.deepEqual(checked.items.map(i=>[i.target_code,i.qty]),[['49805',9],['049802',9],['',6]]);
});

test('Payot mantém quantidade, código explícito e divergências com mais de um código deslocado', () => {
  const parsed = parseRows([
    ['Produto','QTD VD','','Código Payot','Descrição na Tabela Payot','Conferência Payot','Código de origem','EAN'],
    ['Código explícito',5,'49382','49805','49001','',871895,'7896609551363'],
    ['Código ambíguo',4,'49802',null,49001,'',871896,'7896609551370'],
    ['Pendência do catálogo',3,'49802',null,'','Pendente — EAN não encontrado',871896,'7896609549766'],
    ['Somente quantidade e origem',49802,'',null,'','',771204,'7896609551271']
  ],{},'pedido.csv',{fornecedor:'PAYOT'});
  assert.equal(parsed.items[0].target_code,'49805');
  assert.equal(parsed.items[1].target_code,'');
  assert.match(parsed.items[1].input_errors[0],/mais de um código Payot/);
  assert.equal(parsed.items[2].target_code,'');
  assert.equal(parsed.items[2].pendencia_catalogo_payot,'EAN não encontrado');
  assert.deepEqual([parsed.items[3].target_code,parsed.items[3].sale_qty],['',49802]);
});

test('Payot deriva provadores de uma planilha comum e separa as quantidades da venda', () => {
  const parsed = parseRows([
    ['Descrição','Código Payot','EAN','QTD VD'],
    ['Base Retinol','49102','',18],
    ['Bruma','4004','',10],
    ['Batom','0042','',6],
    ['Sabonete','5906','',6],
    ['Envio abaixo de seis','42112','',5],
    ['Primer','','7896609547335',12],
  ]);
  const products = [{supplier:'PAYOT',ean:'7896609547335',normal_code:'771701',tester_code:''}];
  const [sale,testers] = prepareOrders(parsed,{...metadata,gerar_provadores_payot:true},'pedido.csv')
    .map(order => validate(order,settingsDefaults,products));
  assert.equal(sale.status,'ready');
  assert.equal(sale.items.length,6);
  assert.equal(testers.status,'ready');
  assert.deepEqual(testers.items.map(({codigo_venda_provador,target_code,qty}) => [codigo_venda_provador,target_code,qty]),
    [['49102','59102',3],['4004','5004',1],['0042','1042',1],['5906','6906',1],['771701','871701',2]]);
  assert.equal(prepareOrders(parsed,{...metadata,supplier:'OUTRA',gerar_provadores_payot:true},'pedido.csv').length,1);
});

test('Payot preserva a quantidade de provadores já declarados no arquivo', () => {
  const parsed = parseRows([['Descrição','Código Payot','QTD VD'],['Base','49102',18],['PV Base','59102',2]]);
  const [,testers] = prepareOrders(parsed,{...metadata,gerar_provadores_payot:true},'pedido.csv')
    .map(order => validate(order,settingsDefaults,[]));
  assert.deepEqual(testers.items.map(({target_code,qty}) => [target_code,qty]),[['59102',2]]);
});

test('o perfil anterior da Payot mantém a venda na fila e deixa a remessa disponível para reenviar', async () => {
  const records = new Map();
  const key = ref => `${ref.group}/${ref.id}`;
  const storage = {transaction: task => task({
    get: async ref => ({data: () => records.get(key(ref))}),
    set: (ref, value) => records.set(key(ref), value)
  })};
  const api = new CloudApi(null, 'teste', storage);
  const company = await api.dispatch('empresas','POST',{nome:'Payot'});
  const agent = {ready:true,last_seen:new Date().toISOString(),versao_fila:5};
  records.set('config/agent',agent);
  const result = await api.dispatch('import','POST',{
    empresa_id:company.id, filename:'Pedido Payot.csv', send:true,
    content:Buffer.from('DESCRIÇÃO;CÓDIGO PAYOT;QTD VD\nBase;49102;12\n').toString('base64'),
    metadata:{...metadata,cnpj:'',gerar_provadores_payot:true}
  });
  const [sale, remittance] = result.ids.map(id => records.get(`orders/${id}`));
  assert.equal(sale.status,'queued');
  assert.equal(remittance.status,'ready');
  assert.equal(remittance.cnpj,'');
  assert.match(result.pilot_message,/ainda não informou suporte a remessas Payot/);
  await assert.rejects(api.enqueue([remittance.id],'selenium'),/ainda não informou suporte a remessas Payot/);
  records.set('config/agent',{...agent,ready:false,issues:['Tempo excedido ao localizar Pedidos de Venda.']});
  await assert.rejects(api.enqueue([remittance.id],'selenium'),/Tempo excedido ao localizar Pedidos de Venda/);
  records.delete('config/agent');
  await assert.rejects(api.enqueue([remittance.id],'selenium'),/Conecte o Piloto desta empresa/);
  assert.equal(records.get(`orders/${remittance.id}`).status,'ready');
  records.set('config/agent',{...agent,versao_fila:6});
  await api.enqueue([remittance.id],'selenium');
  assert.equal(records.get(`orders/${remittance.id}`).status,'queued');
});

test('salva o tipo da bonificação Payot e aguarda um Piloto que saiba selecioná-lo', async () => {
  const parsed = parseRows([['Descrição','Código Payot','QTD VD','QTD BNF'],['Base','49102',12,6]]);
  const bonusMetadata = {...metadata,modalities:['bonus']};
  assert.equal(prepareOrders(parsed,bonusMetadata,'pedido.csv')[0].bonus_type,'B2');
  assert.throws(() => prepareOrders(parsed,{...bonusMetadata,bonus_type:'B11'},'pedido.csv'),/tipo de bonificação válido/);

  const records = new Map();
  const key = ref => `${ref.group}/${ref.id}`;
  const storage = {transaction: task => task({
    get: async ref => ({data: () => records.get(key(ref))}),
    set: (ref, value) => records.set(key(ref), value)
  })};
  const api = new CloudApi(null, 'teste', storage);
  const company = await api.dispatch('empresas','POST',{nome:'Payot'});
  const agent = {ready:true,last_seen:new Date().toISOString(),versao_fila:6};
  records.set('config/agent',agent);
  records.set('config/settings',{...records.get('config/settings'),bonus_enabled:true});
  const request = {
    empresa_id:company.id, filename:'Pedido Payot.csv', send:true,
    content:Buffer.from('DESCRIÇÃO;CÓDIGO PAYOT;QTD VD;QTD BNF\nBase;49102;0;6\n').toString('base64'),
    metadata:{...bonusMetadata,bonus_type:'B10'}
  };
  const {ids:[id],pilot_message} = await api.dispatch('import','POST',request);
  const order = records.get(`orders/${id}`);
  assert.equal(order.bonus_type,'B10');
  assert.equal(order.status,'ready');
  assert.match(pilot_message,/tipo de bonificação/);
  await assert.rejects(api.dispatch('import','POST',{...request,metadata:bonusMetadata}),/dados diferentes/);
  records.set('config/agent',{...agent,versao_fila:7});
  await api.enqueue([id],'selenium');
  assert.equal(records.get(`orders/${id}`).status,'queued');
  assert.equal(records.get(`orders/${id}`).bonus_type,'B10');
});

test('bonificação sozinha usa a quantidade do pedido e não cria venda ou provadores', () => {
  const parsed = parseRows([['Produto','Código Payot','Qt. Pedida'],['Sabonete','5813',6]]);
  const [order,...others] = prepareOrders(parsed,{
    ...metadata,modalities:['bonus'],gerar_provadores_payot:true,bonus_type:'B7'
  },'pedido.csv');
  assert.equal(others.length,0);
  assert.equal(order.modality,'bonus');
  assert.equal(order.bonus_type,'B7');
  assert.deepEqual(order.items.map(item => [item.supplied_target,item.qty]),[['5813',6]]);
});

test('bonificação respeita zero informado na coluna QTD BNF', () => {
  const parsed = parseRows([['Produto','Código Payot','QTD VD','QTD BNF'],['Sabonete','5813',6,0]]);
  assert.deepEqual(prepareOrders(parsed,{...metadata,modalities:['bonus']},'pedido.csv'),[]);
});

test('uma importação mista sem quantidades bonificadas não gera uma venda sozinha', async () => {
  const api = new CloudApi(null,'teste',{
    transaction: () => assert.fail('A importação inválida não deve abrir uma transação.')
  });
  await assert.rejects(api.import(
    parseRows([['Produto','Código Payot','Qt. Pedida'],['Sabonete','5813',6]]),
    {...metadata,modalities:['normal','bonus']},'pedido.csv','payot'
  ),/Nenhum pedido de bonificação foi gerado/);
});

test('a planilha Payot por loja exige uma coluna de loja e ignora o total geral', () => {
  const header = ['Linha','Código Payot','Descrição','EAN13','L1 ZM','L3 GG MATRIZ','Total Geral'];
  const sheets = [{sheet:'Pedido por Loja',data:[['PEDIDO PAYOT'],header,
    ['Base','49102','Base Retinol','7896609547571',6,18,24]]}];
  const profile = {nome:'Payot',fornecedor:'PAYOT',leitura_automatica:true};
  assert.throws(() => parseWorkbook(sheets,undefined,'pedido.xlsx',profile),
    error => error.details.headers.includes('L3 GG MATRIZ'));
  assert.throws(() => parseWorkbook(sheets,{sale_qty:6},'pedido.xlsx',profile),/Escolha a coluna da loja/);
  const parsed = parseWorkbook(sheets,{sale_qty:5},'pedido.xlsx',profile);
  assert.deepEqual(parsed.items.map(item => [item.target_code,item.sale_qty]),[['49102',18]]);
});

test('cadastro simples reaproveita o cliente e preserva os códigos existentes', async () => {
  const records = new Map();
  const storage = {transaction: task => task({
    get: async ref => ({data: () => records.get(ref.id)}),
    set: (ref, value) => records.set(ref.id, value)
  })};
  const admin = new CloudApi(null,'teste',storage);
  admin.settings.empresas_leitura = [{id:'payot',nome:'Payot',fornecedor:'PAYOT'}];
  const cnpj = '11.222.333/0001-81';
  const id = 'payot:11222333000181';
  const cadastro = {cnpj,representacao_id:'payot',name:'Loja Centro',destination:'Recife'};
  await assert.rejects(admin.dispatch('clients','POST',{cnpj:'00',name:'Loja'}),/CNPJ válido/);
  await assert.rejects(admin.dispatch('clients','POST',{cnpj,name:'  '}),/nome do cliente/);

  const clients = await admin.dispatch('clients','POST',cadastro);
  assert.deepEqual(clients,[{...cadastro,id,cnpj:'11222333000181'}]);
  assert.deepEqual(importMetadata({metadata:{}},clients,'pedido.csv',cnpj).client_name,'Loja Centro');
  assert.equal(importMetadata({metadata:{}},clients,'pedido.csv',cnpj).destination,'Recife');

  records.set(id,{...records.get(id),code:'000123',shop:'01'});
  const edicao = {...cadastro,cliente_id:id,destination:'Olinda'};
  await admin.dispatch('clients','POST',edicao);
  assert.deepEqual(records.get(id),{
    ...cadastro,cnpj:'11222333000181',destination:'Olinda',code:'000123',shop:'01'
  });
  await assert.rejects(admin.dispatch('clients','POST',{cnpj,name:'Loja Centro',code:'=999'}),/código de cliente válido/);
  const [updated] = await admin.dispatch('clients','POST',{...edicao,code:'000456'});
  assert.equal(updated.code,'000456');
  assert.equal(updated.shop,'');
  assert.equal(importMetadata({metadata:{}},[updated],'pedido.csv',cnpj).client_code,'000456');
});

test('consulta por CNPJ reaproveita nome e destino sem herdar código e loja antigos', async () => {
  const records = new Map();
  const key = ref => `${ref.group}/${ref.id}`;
  const api = new CloudApi(null,'teste',{transaction: task => task({
    get: async ref => ({data: () => records.get(key(ref))}),
    set: (ref, value) => records.set(key(ref), value)
  })});
  const company = await api.dispatch('empresas','POST',{nome:'Payot'});
  const cnpj = '11222333000181';
  api.clients = [{cnpj,representacao_id:company.id,name:'Loja conferida',destination:'Recife',code:'000012',shop:'02'}];
  const importOrder = async (content, fields) => {
    const result = await api.dispatch('import','POST',{empresa_id:company.id, filename:'Pedido Payot.csv', send:false,
      content:Buffer.from(content).toString('base64'),metadata:{cnpj,delivery_date:today(),...fields}});
    return records.get('orders/'+result.ids[0]);
  };
  const basic = 'DESCRIÇÃO;CÓDIGO PAYOT;QTD VD\nBase;49102;12';
  const automatic = await importOrder(basic,{reference:'POR-CNPJ'});
  assert.deepEqual([automatic.client_code,automatic.client_shop,automatic.client_name,automatic.destination,automatic.status],
    ['','','Loja conferida','Recife','ready']);
  const explicit = await importOrder(basic,{reference:'CODIGO-INFORMADO',client_code:'001514'});
  assert.deepEqual([explicit.client_code,explicit.client_shop],['001514','']);
  const inSheet = await importOrder('DESCRIÇÃO;CÓDIGO PAYOT;QTD VD;CÓDIGO DO CLIENTE NO ERP;LOJA CADASTRAL\nBase;49102;12;001514;01',
    {reference:'CODIGO-DA-PLANILHA'});
  assert.deepEqual([inSheet.client_code,inSheet.client_shop],['','']);
});

test('histórico CSV protege prefixos de fórmula, controles e aspas sem alterar texto comum', () => {
  const report = csvReport([{reference:'\u200B＝1+1',client_name:'Loja "Centro"; Recife',destination:'\tRecife',external_ref:'NX-001'}]);
  assert(report.includes(`"'\u200B＝1+1"`));
  assert(report.includes(`"'\tRecife"`));
  assert(report.includes('"Loja ""Centro""; Recife"'));
  assert(report.includes('"NX-001"'));
});

test('referência cancelada pode ser reimportada sem reaparecer nem duplicar o pedido novo', async () => {
  const records = new Map();
  const key = ref => `${ref.group}/${ref.id}`;
  const storage = {
    async transaction(task) {
      for (let attempt=0; attempt<5; attempt++) {
        const reads=new Map(), writes=new Map();
        const result=await task({
          get: async ref => {
            const name=key(ref), value=records.get(name);
            reads.set(name,value);
            return {exists:()=>value!==undefined, data:()=>value};
          },
          set: (ref,value) => writes.set(key(ref),value),
          delete: ref => writes.set(key(ref),undefined)
        });
        if ([...reads].every(([name,value])=>records.get(name)===value)) {
          for (const [name,value] of writes) {
            if (value === undefined) records.delete(name);
            else records.set(name,value);
          }
          return result;
        }
      }
      throw Error('Transação de teste não pôde ser confirmada.');
    },
    start: accept => accept({orders:[...records.entries()].filter(([name])=>name.startsWith('orders/')).map(([,order])=>order),
      products:[], clients:[], settings:records.get('config/settings'), agent:{}}),
    close() {}
  };
  const admin = new CloudApi(null,'teste',storage);
  const company = await admin.dispatch('empresas','POST',{nome:'Payot'});
  const parsed = parseRows([['Descrição','Código ERP','QTD VD'],['Produto','1234',6]]);
  const first = await admin.import(parsed,metadata,'pedido.csv',company.id,true);
  assert.equal(first.queued,1);
  const [id] = first.ids;
  await admin.start();
  assert.deepEqual(admin.snapshot().queue.map(order=>order.id),[id]);
  await admin.dispatch(`orders/${id}/cancel`,'POST');
  const cancelled = records.get(`orders/${id}`);
  assert.equal(cancelled.status,'cancelled');
  assert.deepEqual(admin.snapshot().queue,[]);
  assert.deepEqual(admin.snapshot().orders,[]);
  await assert.rejects(admin.dispatch(`orders/${id}`,'GET'), /Pedido não encontrado/);
  assert(!csvReport([cancelled]).includes(cancelled.number));
  const updated = parseRows([['Descrição','Código ERP','QTD VD'],['Produto','1234',9]]);
  const responses = await Promise.all([
    admin.import(updated,metadata,'pedido-renomeado.csv',company.id,true),
    admin.import(updated,metadata,'pedido-renomeado.csv',company.id,true)
  ]);
  const [replacementId] = responses[0].ids;
  assert.notEqual(replacementId,id);
  assert.deepEqual(responses[1].ids,[replacementId]);
  assert.deepEqual(responses.map(result=>result.inserted).sort(),[0,1]);
  assert.deepEqual(responses.map(result=>result.reimported).sort(),[0,1]);
  const replacement = records.get(`orders/${replacementId}`);
  assert.equal(replacement.seq,cancelled.seq+1);
  assert.equal(replacement.status,'queued');
  assert.equal(replacement.units,9);
  assert.equal(records.get(`orders/${id}`),cancelled);
  const anotherSession = new CloudApi(null,'teste',storage);
  await anotherSession.start();
  assert.deepEqual(anotherSession.snapshot().orders.map(order=>order.id),[replacementId]);
  assert.deepEqual(anotherSession.snapshot().queue.map(order=>order.id),[replacementId]);
  await anotherSession.cancelOrder(replacementId);
  const third = await admin.import(parsed,metadata,'pedido.csv',company.id,false);
  assert.notEqual(third.ids[0],replacementId);
  assert.equal(third.reimported,1);
  assert.equal(records.get(`orders/${third.ids[0]}`).status,'ready');

  const sentId = third.ids[0];
  const sent = {...records.get(`orders/${sentId}`),status:'confirmed',external_ref:'001234',submission_started:true};
  records.set(`orders/${sentId}`, sent);
  const unchanged = await admin.import(parsed,metadata,'pedido.csv',company.id,false);
  assert.equal(unchanged.duplicate,true);
  await admin.dispatch(`orders/${sentId}/remover`, 'DELETE', {seq:sent.seq});
  assert.equal(records.has(`orders/${sentId}`),false);
  const repeats = await Promise.all([
    admin.import(parsed,metadata,'pedido.csv',company.id,false),
    admin.import(parsed,metadata,'pedido.csv',company.id,false)
  ]);
  assert.deepEqual(repeats.map(result=>result.inserted).sort(),[0,1]);
  const fresh = records.get(`orders/${repeats[0].ids[0]}`);
  assert.equal(fresh.seq,sent.seq+1);
  assert.notEqual(fresh.number,sent.number);
  assert.equal(fresh.status,'ready');
  assert.equal(fresh.external_ref,'');
  assert.equal(fresh.submission_started,false);
  assert.deepEqual(fresh.events.map(event=>event.message),['Planilha reimportada após cancelamento.']);
});

test('PROCV identifica a referência exata pelo código de barras, respeita a empresa e separa provadores', () => {
  const codes = [{supplier:'PAYOT',ean:'0012 3456 78905',source_code:'OUTRO',description:'Cadastro correto',normal_code:'48613',tester_code:'98613'},
    {supplier:'PAYOT',ean:'1111222233334',source_code:'MESMO',description:'Descrição repetida',normal_code:'5555',tester_code:'95555'},
    {supplier:'BELLIZ',ean:'0012345678905',description:'Outro fornecedor',normal_code:'101'}];
  const columns=['Descrição','EAN','Código de origem','QTD VD'];
  const parsed=parseRows([columns,['Descrição repetida','0012345678905','MESMO',6],['PV Semelhante','0012345678905','OUTRA',2]]);
  const [retail,tester]=prepareOrders(parsed,metadata,'procv.csv').map(order=>validate(order,settingsDefaults,codes));
  assert.deepEqual([retail.items[0].ean,retail.items[0].target_code,retail.items[0].codigo_encontrado_por_ean],['0012345678905','48613',true]);
  assert.equal(tester.items[0].target_code,'98613');
  const unknown=prepareOrders(parseRows([columns,['Descrição repetida','0012345678912','MESMO',6]]),metadata,'sem-cadastro.csv')[0];
  assert.equal(validate(unknown,settingsDefaults,codes).status,'pending');
  const ambiguous=validate(retail,settingsDefaults,[...codes,{...codes[0],normal_code:'22222'}]);
  assert.ok(ambiguous.issues.some(issue=>issue.includes('mais de uma correspondência')));
  assert.equal(ambiguous.items[0].target_code,'');
  const testerOnly=parseRows([columns,['Mostruário','0012345678905','',2]]);
  const registeredTester={...codes[0],description:'PV Mostruário',normal_code:'52345',tester_code:''};
  const classified=identifyBarcodeTesters(testerOnly,[registeredTester],'PAYOT');
  const [preparedTester]=prepareOrders(classified,metadata,'provador-ean.csv');
  assert.equal(preparedTester.modality,'tester');
  assert.equal(validate(preparedTester,settingsDefaults,[registeredTester]).items[0].target_code,'52345');
});

test('busca o código ERP pelo EAN nas linhas sem quantidade da planilha e sinaliza conflitos', () => {
  const columns=['Descrição','Código de barras','Código ERP','QTD VD'];
  const rows=[columns,['Base','0012345678905','00041',0],['Base','0012345678905','',12]];
  const result=parseRows(rows);
  assert.equal(result.items.length,1);
  assert.equal(result.items[0].target_code,'00041');
  assert.equal(result.items[0].ean,'0012345678905');
  const order=prepareOrders(result,metadata,'busca.csv')[0];
  assert.equal(validate(order,settingsDefaults,[]).status,'ready');
  assert.equal(validate(order,settingsDefaults,[]).items[0].codigo_encontrado_por_ean,true);
  const conflict=parseRows([...rows,['Outra base','0012345678905','00042',0]]);
  assert.match(conflict.items[0].input_errors[0],/mais de um código ERP/);
  const tester=parseRows([columns,['PV Base','0012345678905','90041',0],['Base','0012345678905','',2]]);
  assert.equal(tester.items[0].target_code,'90041');
  assert.equal(tester.items[0].is_tester,true);
});

test('usa o código ERP da própria linha e só consulta o EAN quando falta esse código', () => {
  const columns=['Descrição','EAN','Código ERP','Quantidade'];
  const parsed=parseRows([columns,
    ['Venda','0012345678905','00041',12],
    ['Venda em outra embalagem','0012345678905','00042',6],
    ['Produto sem código ERP','0012345678912','',3],
    ['PV Produto','0012345678905','90041',2]
  ]);
  const products=[
    {supplier:'PAYOT',ean:'0012345678905',description:'PV outro produto',normal_code:'99999'},
    {supplier:'PAYOT',ean:'0012345678905',description:'Outro produto',normal_code:'11111'},
    {supplier:'PAYOT',ean:'0012345678912',description:'Pino',normal_code:'00043',tester_code:'90043'}
  ];
  const preview=identifyBarcodeTesters(parsed,products,'PAYOT');
  assert.deepEqual(preview.items.map(item=>item.is_tester),[false,false,false,true]);
  assert.equal(preview.items[2].codigo_erp_no_catalogo,'00043');
  const orders=prepareOrders(preview,metadata,'misto.csv').map(order=>validate(order,settingsDefaults,products));
  assert.deepEqual(orders.map(order=>[order.modality,order.status]),[['normal','ready'],['tester','ready']]);
  assert.deepEqual(orders.flatMap(order=>order.items.map(item=>[item.target_code,item.codigo_encontrado_por_ean,item.qty])),
    [['00041',false,12],['00042',false,6],['00043',true,3],['90041',false,2]]);
  const [sale,tester]=prepareOrders(
    parseRows([columns,['Venda','0012345678912','00041',12]]),
    {...metadata,modalities:['normal','tester']},'gerar-provador.csv'
  ).map(order=>validate(order,{...settingsDefaults,tester_enabled:true},products));
  assert.equal(sale.items[0].target_code,'00041');
  assert.equal(tester.items[0].target_code,'');
  assert.equal(tester.status,'pending');
  const recognisedTester=validate(tester,{...settingsDefaults,tester_enabled:true},[
    ...products,{supplier:'PAYOT',ean:'0012345678950',normal_code:'00041',tester_code:'90041'}
  ]);
  assert.equal(recognisedTester.items[0].target_code,'90041');
  assert.equal(recognisedTester.items[0].codigo_encontrado_por_ean,false);
});

test('planilha apenas com o código ERP e a quantidade mantém zeros à esquerda', () => {
  const sheets=[{sheet:'Pedido',data:[['Código no ERP','Quantidade'],['00041',12]]}];
  const parsed=parseWorkbook(sheets,undefined,'pedido.xlsx',{id:'payot',nome:'Payot',fornecedor:'PAYOT',leitura_automatica:true});
  const [order]=prepareOrders(parsed,metadata,'pedido.xlsx');
  const checked=validate(order,settingsDefaults,[]);
  assert.equal(checked.status,'ready');
  assert.equal(checked.items[0].target_code,'00041');
});

test('aba Catálogo serve ao PROCV e não cria pedidos por conta própria', () => {
  const workbook = [
    {sheet:'Catálogo',data:[['Descrição','EAN','Código ERP','Quantidade'],['Base','0012345678905','00041',500]]},
    {sheet:'Pedido',data:[['Descrição','EAN','Quantidade'],['Base','0012345678905',12]]}
  ];
  for (const profile of [{},{id:'payot',nome:'Payot',fornecedor:'PAYOT',leitura_automatica:true}]) {
    const parsed = parseWorkbook(workbook,undefined,'pedido.xlsx',profile);
    assert.equal(parsed.source_sheet,'Pedido');
    assert.deepEqual(parsed.items.map(item=>[item.target_code,item.sale_qty]),[['00041',12]]);
  }
});

test('planilha com somente EAN e quantidade recupera a descrição e o código cadastrados', () => {
  const sheets=[{sheet:'Pedido',data:[['EAN','Quantidade'],['0012345678905',4]]}];
  const profile={id:'payot',nome:'Payot',fornecedor:'PAYOT',leitura_automatica:true};
  const parsed=parseWorkbook(sheets,undefined,'pedido.xlsx',profile);
  assert.equal(parsed.items[0].ean,'0012345678905');
  const products=[{supplier:'PAYOT',ean:'0012345678905',description:'Base do catálogo',normal_code:'04567'}];
  const [order]=prepareOrders(identifyBarcodeTesters(parsed,products,'PAYOT'),metadata,'pedido.xlsx');
  const result=validate(order,settingsDefaults,products);
  assert.equal(result.status,'ready');
  assert.deepEqual(result.items.map(item=>[item.description,item.target_code,item.qty]),[['Base do catálogo','04567',4]]);
  const [unknown]=prepareOrders(parsed,metadata,'pedido.xlsx');
  assert.match(validate(unknown,settingsDefaults,[]).items[0].issues[0],/Código de barras sem correspondência/);
});

test('provador é identificado pela descrição PV, independentemente do prefixo do código', () => {
  assert.equal(isTester({description:'PV Batom'}), true);
  assert.equal(isTester({description:'  pv-Batom'}), true);
  assert.equal(isTester({description:'Batom (PV)',target_code:'48603'}), false);
  assert.equal(isTester({description:'Creme',target_code:'91234',provador_por_codigo_de_barras:true}), false);
  assert.equal(isTester({description:'Creme',descricao_provador_por_ean:'PV Creme'}), true);
  assert.equal(isTester({description:'APV Batom',ean:'9789000000000',target_code:'48603'}), false);
});

test('planilha mista separa provadores e mantém as quantidades informadas', () => {
  const parsed = parseRows([['DESCRICAO','CODIGO ERP','QTD VD'],['Batom','48603',12],['PV Batom','58603',2],['Creme','91234',3]]);
  const orders = prepareOrders(parsed, metadata, 'misto.csv').map(order => validate(order, settingsDefaults, []));
  assert.deepEqual(orders.map(order => [order.modality,order.units,order.status]), [['normal',15,'ready'],['tester',2,'ready']]);
  assert.deepEqual(orders[0].items.map(item=>item.target_code),['48603','91234']);
  assert.equal(validate(orders[1], settingsDefaults, []).units, 2);
});

test('provadores da planilha entram no pedido sem seleção de modalidade', () => {
  const parsed = parseRows([
    ['Descrição','Código ERP','QTD VD','QTD BNF'],
    ['PV Batom','58603',0,2],
    ['PV Base','91234',3,4],
  ]);
  const orders = prepareOrders(parsed,{...metadata,modalities:[]},'provadores.csv')
    .map(order=>validate(order,settingsDefaults,[]));
  assert.deepEqual(orders.map(order=>[order.modality,order.status,order.units]),[['tester','ready',5]]);
  assert.deepEqual(orders[0].items.map(item=>[item.target_code,item.qty]),[['58603',2],['91234',3]]);
});

test('EAN identifica a descrição PV e mantém a venda com código iniciado em 9', () => {
  const parsed = parseRows([
    ['Descrição','EAN','Quantidade'], ['Creme','0012345678905',9], ['Base','0012345678912',2],
  ]);
  const products = [
    {supplier:'PAYOT',ean:'0012345678905',description:'Creme',normal_code:'91234'},
    {supplier:'PAYOT',ean:'0012345678912',description:'PV Base',normal_code:'59102'},
  ];
  const preview = identifyBarcodeTesters(parsed,products,'PAYOT');
  const [sale,tester] = prepareOrders(preview,metadata,'pedido.csv')
    .map(order=>validate(order,settingsDefaults,products));
  assert.deepEqual(preview.items.map(item=>item.is_tester),[false,true]);
  assert.deepEqual([sale,tester].map(order=>[order.modality,order.items[0].target_code,order.units]),
    [['normal','91234',9],['tester','59102',2]]);
});

test('código iniciado em 9 continua sendo venda e pode gerar um candidato a validar', () => {
  const parsed = parseRows([['Descrição','Código Payot','QTD VD'],['Creme','91234',11]]);
  const [sale,tester] = prepareOrders(parsed,{...metadata,gerar_provadores_payot:true},'pedido.csv')
    .map(order=>validate(order,settingsDefaults,[]));
  assert.deepEqual([sale,tester].map(order=>[order.modality,order.items[0].target_code,order.units]),
    [['normal','91234',11],['tester','101234',1]]);
});

test('código de provador não é inventado a partir do código de venda', () => {
  const parsed = parseRows([['DESCRICAO','CODIGO ERP','QTD VD'],['Batom','48603',12]]);
  const [prepared] = prepareOrders(parsed, {...metadata,modalities:['tester']}, 'venda.csv');
  const order = validate(prepared, {...settingsDefaults,tester_enabled:true}, []);
  assert.equal(order.items[0].target_code, '');
  assert.equal(order.status, 'pending');
});

test('coluna vazia entre EAN e quantidade reproduz o formato do vídeo', () => {
  const rows = [['DESCRICAO','EAN VENDA','','QTD VD'],['Batom','7896609547335','48603',6]];
  assert.equal(parseRows(rows).items[0].target_code, '48603');
  assert.equal(parseRows(rows, {target_code:''}).items[0].target_code, '');
});

test('planilha sem CNPJ usa o código do cliente e requer um Piloto compatível', async () => {
  const records = new Map();
  const key = ref => ref.group + '/' + ref.id;
  const storage = {transaction: task => task({
    get: async ref => ({data: () => records.get(key(ref))}),
    set: (ref,value) => records.set(key(ref),value)
  })};
  const admin = new CloudApi(null, 'teste', storage);
  const company = await admin.dispatch('empresas','POST',{nome:'Belliz'});
  const csv = 'DESCRICAO;CODIGO ERP;QTD VD;Cód. cliente;DESTINO\nBatom;48603;6;000123;Recife';
  const data = {filename:'Pedido por código.csv',content:Buffer.from(csv).toString('base64'),
    empresa_id:company.id,metadata:{cnpj:'',destination:'Recife',delivery_date:'2026-11-30'},send:true};
  const preview = await admin.dispatch('preview','POST',data);
  assert.equal(preview.metadata.client_code,'000123');
  assert.equal(preview.items[0].target_code,'48603');
  await assert.rejects(admin.dispatch('import','POST',{...data,metadata:{...data.metadata,client_code:''}}),/CNPJ ou o código/);
  await assert.rejects(admin.dispatch('import','POST',{...data,metadata:{...data.metadata,cnpj:'1234'}}),/CNPJ válido/);
  records.set('config/agent',{last_seen:new Date().toISOString(),ready:true,versao_fila:4});
  const waiting = await admin.dispatch('import','POST',data);
  assert.equal(waiting.queued,0);
  assert.match(waiting.pilot_message,/1\.7\.39/);
  const [id] = waiting.ids;
  assert.equal(records.get('orders/'+id).status,'ready');
  assert.equal(records.get('orders/'+id).cnpj,'');
  assert.equal(records.get('orders/'+id).client_code,'000123');
  await assert.rejects(admin.enqueue([id],'selenium'),/1\.7\.39/);
  records.set('config/agent',{versao_fila:5});
  await admin.enqueue([id],'selenium');
  assert.equal(records.get('orders/'+id).status,'queued');
  const other = await admin.dispatch('import','POST',{...data,metadata:{...data.metadata,client_code:'000124'}});
  assert.equal(other.queued,1);
  assert.notEqual(other.ids[0],id);
  records.set('orders/'+id,{...records.get('orders/'+id),status:'review',external_ref:'000321'});
  await assert.rejects(admin.dispatch('orders/'+id+'/reconcile','POST',{client_code:'123'}),/código do cliente/);
  await assert.rejects(admin.dispatch('orders/'+id+'/reconcile','POST',{client_code:'000123'}),/número do pedido/);
  await assert.rejects(admin.dispatch('orders/'+id+'/reconcile','POST',{client_code:'000123',external_ref:'321'}),/diferente/);
  records.set('orders/'+id,{...records.get('orders/'+id),external_ref:'',
    events:[{erp_draft:{attempt:0,reference:'000321',item_count:1,units:5,omitted:[{position:2,code:'777'}]}}]});
  await assert.rejects(admin.dispatch('orders/'+id+'/reconcile','POST',{client_code:'000123',external_ref:'000322'}),/diferente/);
  await admin.dispatch('orders/'+id+'/reconcile','POST',{client_code:'000123',external_ref:'000321'});
  assert.equal(records.get('orders/'+id).status,'confirmed');
  assert.equal(records.get('orders/'+id).external_ref,'000321');
  assert.match(records.get('orders/'+id).stage,/Envio parcial/);
});

test('CNPJ da planilha é ignorado e o CNPJ digitado seleciona o cadastro do cliente', () => {
  const parsed = parseRows([
    ['DESCRICAO','CODIGO ERP','QTD VD','CNPJ','NOME DO CLIENTE'],
    ['Batom','48603',6,'12345678000100','Loja teste'],
    ['Blush','48604',1,'98765432000100','Loja teste'],
  ]);
  const clients = [{name:'Loja teste',cnpj:'11222333000181',code:'000123',shop:'02',destination:'Recife'}];
  assert.equal(importMetadata(parsed, clients, 'Pedido-123.csv').client_code, undefined);
  assert.equal(parsed.metadata.cnpj, undefined);
  assert.ok(parsed.items.every(item=>item.dados_origem.campos.every(source=>source.campo!=='CNPJ')));
  assert.equal(prepareOrders({...parsed,metadata:{...parsed.metadata,reference:'123',cnpj:'12345678000100'}}, {}, 'Pedido-123.csv')[0].cnpj, '');
  parsed.metadata = importMetadata(parsed, clients, 'Pedido-123.csv', '11.222.333/0001-81');
  const [order] = prepareOrders(parsed, {client_name:'',cnpj:'11.222.333/0001-81'}, 'Pedido-123.csv');
  assert.deepEqual([order.reference,order.client_name,order.client_code,order.client_shop,order.destination], ['Pedido-123','Loja teste','000123','02','Recife']);
  assert.equal(validate(order, settingsDefaults, []).status, 'ready');
  assert.equal(order.cnpj, '11222333000181');
});

test('código informado sem loja no ERP mantém o pedido com pendência', () => {
  const parsed = parseRows([['DESCRIÇÃO','CÓDIGO ERP','QTD VD'],['Produto','1234',6]]);
  const [prepared] = prepareOrders(parsed, {...metadata,client_shop:''}, 'sem-loja.csv');
  const order = validate(prepared, settingsDefaults, []);
  assert.equal(order.client_shop, '');
  assert.equal(order.status, 'pending');
  assert.deepEqual(order.issues, ['Informe código ERP e loja cadastral do cliente.']);
});

test('o perfil de consulta por CNPJ libera pedido sem código e loja para a fila', async () => {
  const records = new Map();
  const path = ref => ref.group + '/' + ref.id;
  const storage = {
    async transaction(task) {
      return task({
        get: async ref => ({data:()=>records.get(path(ref))}),
        set: (ref, value) => records.set(path(ref), value),
      });
    },
  };
  const api = new CloudApi(null, 'teste', storage);
  const company = await api.dispatch('empresas', 'POST', {nome:'Payot'});
  const parsed = parseRows([['Descrição', 'Código ERP', 'Quantidade'], ['Produto fictício', '1234', 6]]);
  const data = {...metadata,client_code:'',client_shop:''};
  const expired = await api.import(parsed, {...data,reference:'DATA-ANTERIOR',delivery_date:'2000-11-30'}, 'pedido.csv', company.id, true);
  assert.equal(expired.queued, 0);
  assert.equal(expired.pending, 1);
  const expiredOrder = records.get('orders/'+expired.ids[0]);
  assert.equal(expiredOrder.delivery_date, '2000-11-30');
  assert.match(expiredOrder.issues[0], /data de entrega da Payot precisa ser de hoje ou posterior/);
  const disconnected = await api.import(parsed, {...data,reference:'SEM-PILOTO'}, 'pedido.csv', company.id, true);
  assert.equal(disconnected.queued, 0);
  assert.match(disconnected.pilot_message, /Conecte o Piloto desta empresa/);
  records.set('config/agent',{last_seen:new Date().toISOString(),ready:false,versao_fila:2,issues:['Perfil Selenium desabilitado.']});
  await assert.rejects(api.enqueue(disconnected.ids, 'selenium'), /Perfil Selenium desabilitado.*perfil de busca por CNPJ/);
  assert.equal(records.get('orders/'+disconnected.ids[0]).status, 'ready');
  records.set('config/agent',{last_seen:new Date().toISOString(),ready:true,versao_fila:2});
  const legacy = await api.import(parsed, {...data,reference:'ANTIGO'}, 'pedido.csv', company.id, true);
  assert.equal(legacy.queued, 0);
  assert.match(legacy.pilot_message, /perfil de busca por CNPJ/);
  assert.equal(records.get('orders/'+legacy.ids[0]).status, 'ready');
  assert.deepEqual(records.get('orders/'+legacy.ids[0]).issues, []);
  records.set('config/agent',{versao_fila:3});
  const lookup = await api.import(parsed, data, 'pedido.csv', company.id, true);
  assert.equal(lookup.queued, 1);
  const queued = records.get('orders/'+lookup.ids[0]);
  assert.deepEqual([queued.status, queued.cnpj, queued.client_code, queued.client_shop], ['queued', data.cnpj, '', '']);
  const noName = {...data,client_name:'',reference:'SOMENTE-CNPJ'};
  const oldLookup = await api.import(parsed, {...noName,reference:'CONSULTA-ANTIGA'}, 'pedido.csv', company.id, true);
  assert.equal(oldLookup.queued, 0);
  assert.equal(records.get('orders/'+oldLookup.ids[0]).status, 'ready');
  records.set('config/agent',{versao_fila:4});
  const foundByCnpj = await api.import(parsed, noName, 'pedido.csv', company.id, true);
  assert.equal(foundByCnpj.queued, 1);
  assert.equal(records.get('orders/'+foundByCnpj.ids[0]).client_name, '');
  assert.equal(records.get('orders/'+foundByCnpj.ids[0]).cnpj, data.cnpj);
  api.agent = {versao_fila:4};
  const editable = await api.import(parsed, {...metadata,reference:'CORRIGIR-CNPJ'}, 'pedido.csv', company.id, false);
  const editableId = editable.ids[0];
  const sameCnpj = await api.dispatch('orders/'+editableId, 'PATCH', {cnpj:'11.222.333/0001-81',note:'Nota revisada'});
  assert.deepEqual([sameCnpj.client_name,sameCnpj.client_code,sameCnpj.client_shop],
    [metadata.client_name,metadata.client_code,metadata.client_shop]);
  const failed = {...records.get('orders/'+editableId),status:'failed',stage:'O cadastro informado diverge do Protheus.'};
  records.set('orders/'+editableId,failed);
  const corrected = await api.dispatch('orders/'+editableId,'PATCH',{client_code:'',client_shop:''});
  assert.deepEqual([corrected.cnpj,corrected.client_code,corrected.client_shop,corrected.status,corrected.stage],
    [metadata.cnpj,'','','ready','']);
  assert.match(corrected.events[0].message,/somente pelo CNPJ/);
  assert.deepEqual(corrected.items,failed.items);
  const newCnpj = await api.dispatch('orders/'+editableId, 'PATCH', {cnpj:'04.252.011/0001-10'});
  assert.deepEqual([newCnpj.cnpj,newCnpj.client_name,newCnpj.client_code,newCnpj.client_shop,newCnpj.status],
    ['04252011000110','','','','ready']);
  assert.equal(newCnpj.note, 'Nota revisada');
  assert.equal(newCnpj.destination, metadata.destination);
  const draft = await api.import(parsed, {...data,reference:'REVISAR'}, 'pedido.csv', company.id, false);
  const draftPath = 'orders/'+draft.ids[0];
  const obsoleteIssue = 'Informe código ERP e loja cadastral do cliente.';
  const storedDraft = {...records.get(draftPath),status:'pending',issues:[obsoleteIssue]};
  records.set(draftPath, storedDraft);
  api.orders = [storedDraft];
  assert.equal(api.snapshot().orders[0].status, 'ready');
  assert.equal((await api.dispatch(draftPath, 'GET')).status, 'ready');
  assert.equal(records.get(draftPath).status, 'pending');
  assert.ok(api.displayOrder({...storedDraft,cnpj:''}).issues.some(issue=>issue.includes('CNPJ')));
  records.set('config/agent',{last_seen:new Date().toISOString(),ready:true,versao_fila:2});
  await assert.rejects(api.enqueue(draft.ids, 'selenium'), /perfil de busca por CNPJ/);
  assert.equal(records.get(draftPath).status, 'ready');
  records.set('config/agent',{versao_fila:3});
  assert.deepEqual(await api.enqueue(draft.ids, 'selenium'), {ids:draft.ids});
  assert.equal(records.get(draftPath).status, 'queued');
});

test('descrição exata do catálogo recupera correspondência respeitando o PV', () => {
  const parsed = parseRows([['DESCRICAO','CODIGO ORIGEM','QTD VD'],['PV BATOM ROSE','SEM-CODIGO',2]]);
  const [prepared] = prepareOrders(parsed, metadata, 'descricao.csv');
  const order = validate(prepared, settingsDefaults, [{supplier:'PAYOT',description:'Batom rosé',source_code:'ABC',normal_code:'48613',tester_code:'98613'}]);
  assert.deepEqual([order.modality,order.items[0].target_code,order.units,order.status], ['tester','98613',2,'ready']);
});

test('formulário PAYOT distingue catálogo e pedido, ignora total e lê o cabeçalho superior', () => {
  const parsed = parseRows([
    ['FORMULÁRIO DE PEDIDO PAYOT'], ['CLIENTE','Loja teste'], ['DATA','18/11/2026'], ['PRAZO','30 dias'], ['FRETE','CIF'],
    ['Linhas','Código','Grupo','Descrição','NCM','EAN13','ICMS','Preço Liq.','R$ C/Desc','Quant','Total'],
    ['Tratamento',3999,10,'Produto A','3304.99.90',7896609545317,25,61.25,45.9375,null,0],
    [null,5701,20,'Produto B','3401.20.10',7896609544044,18,27.14,20.355,6,122.13],
    [null,91001,20,'PV Produto C','3304.99.90',7896609544051,25,0,0,2,0],
    ['TOTAL DO PEDIDO',null,null,null,null,null,null,null,null,null,122.13],
  ]);
  assert.deepEqual([parsed.row_count,parsed.catalogue_row_count,parsed.unselected_count], [2,3,1]);
  assert.deepEqual(parsed.items.map(item => [item.row,item.target_code,item.sale_qty]), [[8,'5701',6],[9,'91001',2]]);
  assert.deepEqual(parsed.metadata, {client_name:'Loja teste',delivery_date:'2026-11-18',supplier:'PAYOT'});
});

test('quantidade inválida aparece para correção e catálogo sem quantidade tem erro específico', () => {
  const parsed = parseRows([['Descrição','Código ERP','Quant'],['Produto','1234','duas']]);
  assert.ok(parsed.items[0].input_errors.length);
  assert.throws(() => parseRows([['Descrição','Código ERP','Quant'],['Produto','1234',null]]), /Nenhuma quantidade/);
});

test('tabela compacta lê CÓD, EAN sem título e razão social sem usar data do pedido como entrega', () => {
  const parsed = parseRows([
    ['Razão Social:','Loja teste','OPERAÇÃO LOGÍSTICA VIA MEDEXPRESS'],['Cnpj:','11.222.333/0001-81'],
    [null,null,null,'Data Pedido:','21/10/2026'], ['CÓD',null,'DESCRIÇÃO','QTDE','DESC.','TABELA','TOTAL'],
    ['LINHA DE TRATAMENTO'], ['5701','789660954404-4','Produto B',6,0.25,27.14,122.13],
    ['5702','789660954405-1','Produto C',null,0.25,34.67,0],
  ]);
  assert.deepEqual([parsed.row_count,parsed.catalogue_row_count,parsed.unselected_count], [1,2,1]);
  assert.deepEqual(parsed.items.map(item=>[item.target_code,item.ean,item.sale_qty]), [['5701','7896609544044',6]]);
  assert.equal(parsed.metadata.order_date, '2026-10-21');
  assert.equal(parsed.metadata.client_name, 'Loja teste');
  assert.equal(parsed.metadata.cnpj, undefined);
  assert.ok(parsed.leitura.celulas.every(cell=>cell.valor!=='11.222.333/0001-81'));
  assert.equal(parsed.metadata.note, 'OPERAÇÃO LOGÍSTICA VIA MEDEXPRESS');
  assert.equal(parsed.metadata.delivery_date, undefined);
});

test('abas de referência indicam elegibilidade sem duplicar pedido nem classificar venda como provador', () => {
  const source = {sheet:'TOTOS OS PROD',data:[['Descrição','Código ERP','QTD VD'],['Batom','48603',12],['Sabonete','5701',6]]};
  const parsed = parseWorkbook([
    {sheet:'PRODUTOS NÃO TESTER',data:[
      ['', 'Código ERP', 'EAN', 'Descrição', 'Quantidade'],
      [null,'5701','123','Sabonete',50],
    ]}, source,
    {sheet:'PRODUTOS TESTER',data:[[],[null,'48603','789','Batom'],[null,'48603','789','Outro nome']]},
  ]);
  assert.equal(parsed.source_sheet, source.sheet);
  assert.equal(parsed.items.length, 2);
  assert.deepEqual(parsed.items.map(item=>[item.is_tester,item.permite_provador]), [[false,true],[false,false]]);
  assert.equal(parsed.warnings.length, 1);
  const orders = prepareOrders(parsed,{...metadata,modalities:['normal','tester']},'lista.xlsx')
    .map(order=>validate(order,{...settingsDefaults,tester_enabled:true},
      [{supplier:'PAYOT',description:'Batom',source_code:'ABC',normal_code:'48603',tester_code:'98603'}]));
  assert.deepEqual(orders.map(order=>[order.modality,order.units,order.items.length]), [['normal',18,2],['tester',2,1]]);
  assert.equal(orders[1].items[0].target_code, '98603');
});

test('um XLSX danificado tem a mesma mensagem de erro na importação e na configuração', async () => {
  const input = {filename:'danificada.xlsx',content:Buffer.from('arquivo incompleto').toString('base64')};
  const expected = /Não foi possível abrir o XLSX/;
  await assert.rejects(parseFile(input), expected);
  await assert.rejects(parseFile({...input,perfil_leitura:{leitura_automatica:true}}), expected);
  await assert.rejects(analyzeCompanyFile(input,{}), expected);
});

test('marca no título identifica os sete fornecedores e mantém comprador vazio', () => {
  for (const supplier of ['PAYOT','BR BRAND','BELLIZ','INTERBRILHO','VOLK','HIDRAMAIS','BRASKIM']) {
    const parsed = parseRows([[`FORMULÁRIO DE PEDIDO ${supplier}`],['CLIENTE',null,null,'OBSERVAÇÕES:'],
      ['Descrição','Código ERP','Quant'],['Produto','1234',2]],{},'pedido.csv');
    assert.deepEqual(parsed.metadata, {supplier});
    assert.equal(parsed.leitura.origem_fornecedor, 'A1');
    assert.equal(parsed.leitura.campos[0].valor, '');
  }
});

test('cabeçalho e valores originais permanecem vinculados ao pedido', () => {
  const parsed = parseWorkbook([{sheet:'Pedido',data:[
    ['FORMULÁRIO DE PEDIDO PAYOT'],['Razão Social:','Loja teste'],['CNPJ:','11.222.333/0001-81'],
    ['Endereço:','Rua da Loja, 10','TELEFONE: 081999999999'],['Cidade:','RECIFE','UF:','PE'],
    ['Prazo:','45/60/75 dd','loja@example.com','Frete:','CIF'],['Contato Loja:','Maria','Representante:','João'],
    ['Descrição','Código ERP','Quant','NCM','ICMS','Preço Liq.','DESC.','Total'],
    ['Produto','1234',2,'3304.99.90',18,'20,00','0,30','28,00'],
  ]}]);
  const campos = Object.fromEntries(parsed.leitura.campos.map(item=>[item.campo,item]));
  assert.equal(parsed.metadata.client_name, 'Loja teste');
  assert.equal(campos['Telefone'].valor, '081999999999');
  assert.equal(campos['Telefone'].celula, 'C4');
  assert.equal(campos['Prazo de pagamento'].celula, 'B6');
  assert.equal(campos['E-mail'].valor, 'loja@example.com');
  const order = validate(prepareOrders(parsed, metadata, 'pedido.xlsx')[0],settingsDefaults,[]);
  const source = order.items[0].dados_origem;
  assert.deepEqual(source.documento, parsed.leitura);
  assert.deepEqual([source.aba,source.linha_origem], ['Pedido',9]);
  assert.deepEqual(source.campos.at(-1), {campo:'Total',valor:'28,00',celula:'H9'});
  assert.equal(parsed.items[0].bonus_qty, 0);
});

test('ambiguidade de marca e conflitos de cliente exigem conferência', () => {
  const parsed = parseRows([['PEDIDO PAYOT BELLIZ'],['Descrição','Código ERP','Quant'],['Produto','1234',1]]);
  assert.equal(parsed.metadata.supplier, undefined);
  assert.equal(parsed.warnings.length, 1);
  assert.throws(()=>parseRows([['Cliente:','Loja A'],['Razão Social:','Loja B'],
    ['Descrição','Código ERP','Quant'],['Produto','1234',1]]), /informações diferentes/);
});

test('fornecedor explícito prevalece sobre nome do arquivo', () => {
  const parsed = parseRows([['Fornecedor:','BELLIZ'],['Descrição','Código ERP','Quant'],['Produto','1234',1]],{},'PAYOT.csv');
  assert.equal(parsed.metadata.supplier,'BELLIZ');
  assert.equal(parsed.leitura.origem_fornecedor,'B1');
});
