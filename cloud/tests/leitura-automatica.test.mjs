import test from 'node:test';
import assert from 'node:assert/strict';
import {detectReading} from '../leitura-automatica.mjs';
import {saveCompany} from '../empresas.mjs';
import {parseRows,parseWorkbook} from '../spreadsheet.mjs';
import {CloudApi} from '../api.mjs';

const company=saveCompany({}, {nome:'Belliz'}).company;
const header=['ITEM','DESCRIÇÃO DO ITEM','CÓDIGO NO ERP','QUANTIDADE SOLICITADA','ESTOQUE','PREÇO','QTD BNF'];
const rows=[['PEDIDO BELLIZ'],['CLIENTE','Loja teste'],header,[1,'Escova','ERP-1',4,999,29.9,0]];
const sheets=[{sheet:'Pedidos',data:rows}];
test('detecta aba, cabeçalho e colunas sem confundir preço ou estoque com quantidade',()=>{
  const reading=detectReading(sheets,company,'pedido.xlsx');
  assert.equal(reading.linha_cabecalho,3);
  assert.equal(reading.colunas.descricao,'DESCRIÇÃO DO ITEM');
  assert.equal(reading.colunas.quantidade,'QUANTIDADE SOLICITADA');
  assert.equal(reading.diagnostico.produtos_com_quantidade,1);
  const parsed=parseWorkbook(sheets,{},'pedido.xlsx',{...company,...reading});
  assert.equal(parsed.items[0].sale_qty,4);
  assert.equal(parsed.items[0].target_code,'ERP-1');
});
test('nova planilha reconhece mudança de aba, posição de coluna e linha do cabeçalho',()=>{
  const profile={...company,...detectReading(sheets,company)};
  const parsed=parseWorkbook([{sheet:'Novo pedido',data:[['PEDIDO BELLIZ'],[],['CLIENTE','Outra loja'],[],
    ['PREÇO','QUANTIDADE SOLICITADA','CÓDIGO NO ERP','DESCRIÇÃO DO ITEM','ESTOQUE'],[99.9,7,'ERP-2','Escova nova',800]]}],{},'novo.xlsx',profile);
  assert.deepEqual([parsed.source_sheet,parsed.items[0].row,parsed.items[0].sale_qty,parsed.items[0].target_code],['Novo pedido',6,7,'ERP-2']);
});
test('não inventa coluna quando falta identificador ou há duas quantidades possíveis',()=>{
  assert.throws(()=>detectReading([{sheet:'Pedido',data:[['Descrição','Quantidade','Preço'],['Escova',3,25.9]]}],company),/código do produto/);
  assert.throws(()=>detectReading([{sheet:'Pedido',data:[['Descrição','Código ERP','Quantidade','Quantidade'],['Escova','ABC',4,8]]}],company),/mais de uma coluna/);
});
test('duas lojas com pedido são bloqueadas; abas de referência não geram pedidos',()=>{
  assert.throws(()=>detectReading([...sheets,{sheet:'Outra loja',data:rows}],company),/mais de uma tabela/);
  const reading=detectReading([{sheet:'PRODUTOS TESTER',data:rows},...sheets],company);
  assert.equal(reading.aba,'Pedidos');
});
test('modelo sem quantidades pode ser aprendido e cabeçalhos repetidos são ignorados',()=>{
  const blank=detectReading([{sheet:'Modelo',data:[header,[1,'Escova','ERP-1',null,999,29.9,0]]}],company);
  assert.equal(blank.diagnostico.produtos_com_quantidade,0);
  const repeated=[...rows,header,[2,'Outra escova','ERP-2',3,700,25,0]];
  const parsed=parseWorkbook([{sheet:'Pedidos',data:repeated}],{},'pedido.xlsx',{...company,leitura_automatica:true});
  assert.equal(parsed.items.length,2);
  assert.equal(parsed.items.reduce((total,item)=>total+item.sale_qty,0),7);
});
test('arquivo de outra empresa é rejeitado antes de aprender',()=>{
  assert.throws(()=>detectReading([{sheet:'Pedidos',data:[['PEDIDO PAYOT'],...rows.slice(1)]}],company),/representação selecionada/);
});

test('perfil aprendido não esconde novas ambiguidades e outra tabela não é ignorada',()=>{
  const learned={...company,...detectReading(sheets,company)};
  const ambiguous={sheet:'Outro pedido',data:[['Descrição','Código ERP','QUANTIDADE SOLICITADA','Quantidade'],['Escova','ABC',3,8]]};
  assert.throws(()=>detectReading([ambiguous],learned),/mais de uma coluna/);
  assert.throws(()=>detectReading([...sheets,ambiguous],company),/mais de uma coluna/);
});
test('API aprende, salva e lê a amostra; erro não altera configurações; operador não configura',async()=>{
  const records=new Map();const key=ref=>ref.group+'/'+ref.id;
  const storage={transaction:async task=>task({get:async ref=>({exists:()=>records.has(key(ref)),data:()=>records.get(key(ref))}),set:(ref,data)=>records.set(key(ref),data)})};
  const admin=new CloudApi(null,'teste',storage,'administrador');
  const content=Buffer.from('PEDIDO BELLIZ\nCLIENTE;Loja teste\nITEM;DESCRIÇÃO DO ITEM;CÓDIGO NO ERP;QUANTIDADE SOLICITADA;ESTOQUE;PREÇO;QTD BNF\n1;Escova;ERP-1;4;999;29,90;0\n').toString('base64');
  const payload={nome:'Belliz',filename:'pedido.csv',content};
  const result=await admin.dispatch('empresas/configurar','POST',payload);
  assert.equal(result.empresa.leitura_automatica,true);
  const preview=await admin.dispatch('preview','POST',{...payload,empresa_id:result.empresa.id});
  assert.equal(preview.items[0].sale_qty,4);
  assert.equal(records.size,1);
  const before=JSON.stringify(records.get('config/settings'));
  await assert.rejects(admin.dispatch('empresas/configurar','POST',{...payload,empresa_id:result.empresa.id,content:Buffer.from('Descrição;Código ERP;Quantidade;Quantidade\nEscova;ERP-1;4;8\n').toString('base64')}),/mais de uma coluna/);
  assert.equal(JSON.stringify(records.get('config/settings')),before);
  const operator=new CloudApi(null,'teste',storage,'operador');
  await assert.rejects(operator.dispatch('empresas/configurar','POST',payload),/administrador/);
});
