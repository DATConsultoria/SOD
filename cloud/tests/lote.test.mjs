import test from 'node:test';
import assert from 'node:assert/strict';
import {parseRows} from '../spreadsheet.mjs';
import {CloudApi} from '../api.mjs';
import {today} from '../business.mjs';

const header=['Pedido','Cliente / Empresa','CNPJ do Cliente','Cidade','UF','Produto','Qt. Pedida','Código Payot'];
const rows=[header,
 ['100','Loja A','11222333000181','Recife','PE','A',6,'5702'],
 ['100','Loja A','11222333000181','Recife','PE','B',12,'5811'],
 ['101','Loja B','11444777000161','Olinda','PE','C',3,'48901'],
 ['102','Loja A','11222333000181','Recife','PE','D',4,'48401']];

test('separa blocos em ordem e usa a identificação digitada para cada pedido', async () => {
  const parsed=parseRows(rows);
  assert.deepEqual(parsed.order_groups.map(g=>[g.reference,g.cnpj,g.rows]),[
    ['100','11222333000181',[2,3]],['101','11444777000161',[4]],['102','11222333000181',[5]]]);
  const records=new Map();
  const key=ref=>`${ref.group}/${ref.id}`;
  const storage={transaction:task=>task({get:async ref=>({data:()=>records.get(key(ref))}),set:(ref,value)=>records.set(key(ref),value)})};
  const api=new CloudApi(null,'test',storage);
  const company=await api.dispatch('empresas','POST',{nome:'Payot'});
  api.clients=[{cnpj:'11222333000181',name:'Cadastro da loja',representacao_id:company.id,code:'000012',shop:'02'}];
  const common={supplier:'PAYOT',reference:'ERRADA',cnpj:'99999999999999',client_name:'ERRADO',destination:'ERRADO',delivery_date:today(),modalities:['normal'],
    order_customers:{2:{cnpj:'11.444.777/0001-61',client_code:'001514',destination:'Loja Nordeste'},
      4:{cnpj:'11222333000181'},5:{client_code:'000073'}}};
  const result=await api.import(parsed,common,'lote.csv',company.id,false);
  const orders=result.ids.map(id=>records.get('orders/'+id));
  assert.deepEqual(orders.map(o=>[o.reference,o.cnpj,o.client_name,o.destination,o.items.length,o.seq]),[
    ['100','11444777000161','Loja A','Loja Nordeste',2,1],['101','11222333000181','Cadastro da loja','Olinda - PE',1,2],
    ['102','','Loja A','Recife - PE',1,3]]);
  assert.deepEqual(orders.map(o=>o.items.map(i=>i.supplied_target)),[['5702','5811'],['48901'],['48401']]);
  assert.deepEqual(orders.map(o=>o.client_code),['001514','','000073']);
  assert(orders.every(o=>o.client_shop===''&&o.delivery_date===today() && o.status!=='queued'));
  const again=await api.import(parsed,common,'lote.csv',company.id,false);
  assert.equal(again.duplicate,true);
});

test('separa pedidos sem CNPJ e rejeita blocos repetidos ou sem nome no lote',()=>{
  assert.throws(()=>parseRows([...rows,rows[1]]),/blocos separados/);
  const bad=rows.map(r=>[...r]); bad[2][2]='';
  assert.deepEqual(parseRows(bad).order_groups.map(g=>g.rows),[[2,3],[4],[5]]);
  assert.deepEqual(parseRows(rows.map(r=>r.filter((_,i)=>i!==2))).order_groups.map(g=>g.rows),[[2,3],[4],[5]]);
  bad[2][1]='';
  assert.throws(()=>parseRows(bad),/Linha 3/);
});

test('um pedido pendente impede que os seguintes do lote entrem na fila',async()=>{
  const parsed=parseRows(rows);
  parsed.items.at(-1).target_code='';
  const records=new Map(), key=ref=>`${ref.group}/${ref.id}`;
  const storage={transaction:task=>task({get:async ref=>({data:()=>records.get(key(ref))}),set:(ref,value)=>records.set(key(ref),value)})};
  const api=new CloudApi(null,'test',storage);
  const company=await api.dispatch('empresas','POST',{nome:'Payot'});
  records.set('config/agent',{versao_fila:6,ready:true,last_seen:new Date().toISOString()});
  const manual={supplier:'PAYOT',delivery_date:today(),modalities:['normal'],
    order_customers:{2:{cnpj:'11222333000181'},4:{cnpj:'11444777000161'},5:{client_code:'000073'}}};
  await assert.rejects(api.import(parsed,{...manual,order_customers:{2:{cnpj:'11222333000181'}}},'lote.csv',company.id,true),/Pedido 101.*Informe o CNPJ ou o código/);
  assert(![...records.keys()].some(key=>key.startsWith('orders/')));
  const result=await api.import(parsed,manual,'lote.csv',company.id,true);
  assert.equal(result.queued,0);
  assert(result.pending>0);
  assert.match(result.pilot_message,/revisão/);
  assert(result.ids.every(id=>records.get('orders/'+id).status!=='queued'));
});

test('planilha de pedido único usa os campos comuns preenchidos e deixa em branco a identificação ausente',async()=>{
  const records=new Map(), key=ref=>`${ref.group}/${ref.id}`;
  const storage={transaction:task=>task({get:async ref=>({data:()=>records.get(key(ref))}),set:(ref,value)=>records.set(key(ref),value)})};
  const api=new CloudApi(null,'test',storage);
  const company=await api.dispatch('empresas','POST',{nome:'Payot'});
  const data={filename:'unico.csv',empresa_id:company.id,content:Buffer.from(rows.slice(0,3).map(row=>row.join(';')).join('\n')).toString('base64')};
  const preview=await api.dispatch('preview','POST',data);
  assert.equal(preview.order_groups.length,1);
  await assert.rejects(api.dispatch('import','POST',{...data,send:true,metadata:{}}),/Informe o CNPJ ou o código/);
  const draft=await api.dispatch('import','POST',{...data,metadata:{reference:'REVISAR'}});
  const imported=await api.dispatch('import','POST',{...data,metadata:{reference:'MANUAL-100',cnpj:'11444777000161',client_code:'001514',destination:'Loja manual'}});
  assert.deepEqual([draft,imported].map(result=>{
    const order=records.get('orders/'+result.ids[0]);
    return [order.reference,order.cnpj,order.client_code,order.destination,order.items.length];
  }),[['REVISAR','','','Recife - PE',2],['MANUAL-100','11444777000161','001514','Loja manual',2]]);
});
