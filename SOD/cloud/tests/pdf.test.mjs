import test from 'node:test';
import assert from 'node:assert/strict';
import {unzipSync} from 'fflate';
import ExcelJS from 'exceljs';
import {readPurchasePages} from '../pdf-converter.mjs';
import {orderSpreadsheet,orderArchive} from '../pdf-spreadsheet.mjs';
import {parseFile,readPurchaseWorkbook} from '../spreadsheet.mjs';
import {analyzePayotCatalog,readPayotCatalogFile,reconcilePayotOrders} from '../payot-catalog.mjs';
import {prepareOrders,validate,settingsDefaults} from '../business.mjs';
const token=(text,x,y)=>({str:text,transform:[1,0,0,1,x,y]});
function page(reference,clientCnpj,items,total,modality='COMPRA MERC.'){
 const out=[token('Número do Pedido:',187,802),token(reference,329,802),token('Data:',490,802),token('04/12/2026',524,802),
  token('Empresa',94,771),token('2',141,771),token('CLIENTE TESTE',160,771),token(modality,344,769),token('CNPJ:',468,771),token(clientCnpj,502,771),
  token('Cidade',94,743),token('RECIFE',142,743),token('UF',344,743),token('PE',359,743),
  token('Entrega:',466,708),token('09/12/2026',504,708),token('Cód.Barras',23,694),token('Código',76,694),token('Produto',115,694),token('Qt. Pedida',273,694),token('Vlr IPI',321,694)];
 for(let i=0;i<items.length;i++){
  const y=680-i*22, item=items[i];
  out.push(token(item.ean,25,y),token(item.source,81,y),token(item.description,115,y),token(String(item.qty),304,y));
 }
 if(total!=null)out.push(token(String(total),77,100),token('Itens',95,100));
 return out;
}
const itemA={ean:'7896609546611',source:'861506',description:'PO COMPACTO 20',qty:18};
const itemB={ean:'7896609546628',source:'861507',description:'PO COMPACTO 30',qty:6};
test('reconcilia páginas do mesmo pedido e mantém quantidade, código e identificação na planilha',async()=>{
 const orders=readPurchasePages([page('911422','02786558000250',[itemA],null),page('911422','02786558000250',[itemB],2)]);
 assert.equal(orders.length,1);assert.deepEqual(orders[0].items.map(({ean,source,qty})=>[ean,source,qty]),[[itemA.ean,itemA.source,18],[itemB.ean,itemB.source,6]]);
 const bytes=await orderSpreadsheet(orders[0]);
 const parsed=await parseFile({filename:'pedido.xlsx',content:Buffer.from(bytes).toString('base64'),perfil_leitura:{id:'payot',nome:'Payot',fornecedor:'PAYOT',leitura_automatica:true}});
 assert.deepEqual([parsed.order_groups[0].reference,parsed.order_groups[0].cnpj,parsed.order_groups[0].delivery_date],['911422','02786558000250','2026-12-09']);
 assert.deepEqual(parsed.items.map(({ean,source_code,sale_qty,target_code})=>[ean,source_code,sale_qty,target_code]),[[itemA.ean,itemA.source,18,''],[itemB.ean,itemB.source,6,'']]);
 assert.deepEqual(Object.keys(unzipSync(await orderArchive(orders))),['Pedido-911422.xlsx']);
});
test('converte pedido bonificado em QTD BNF e preserva um pedido de venda no mesmo PDF', async()=>{
 const orders=readPurchasePages([
  page('911422','02786558000250',[itemA],null,'BONIFICADO'),
  page('911422','02.786.558/0002-50',[itemB],2,'BONIFICAÇÃO'),
  page('911423','02786558000250',[itemA],1),
 ]);
 assert.deepEqual(orders.map(order=>[order.reference,order.modality]),[['911422','bonus'],['911423','normal']]);
 assert.equal(orders[0].client,'CLIENTE TESTE');
 const bytes=await orderSpreadsheet(orders[0]);
 const parsed=await parseFile({filename:'pedido.xlsx',content:Buffer.from(bytes).toString('base64'),
   perfil_leitura:{fornecedor:'PAYOT',leitura_automatica:true}});
 assert.deepEqual(parsed.items.map(({ean,sale_qty,bonus_qty})=>[ean,sale_qty,bonus_qty]),
   [[itemA.ean,0,18],[itemB.ean,0,6]]);
 const prepared=prepareOrders(parsed,{supplier:'PAYOT',reference:'911422',modalities:['normal','bonus'],
   client_name:'Loja teste',cnpj:'02786558000250',client_code:'1',client_shop:'01',destination:'Loja teste',
   delivery_date:'2026-12-09'},'pedido.xlsx');
 assert.deepEqual(prepared.map(order=>[order.modality,order.items.map(item=>item.qty)]),[['bonus',[18,6]]]);
 assert.deepEqual(Object.keys(unzipSync(await orderArchive(orders))),['Pedido-911422-Bonificacao.xlsx','Pedido-911423.xlsx']);
 assert.throws(()=>readPurchasePages([page('1','02786558000250',[itemA],null,'BONIFICADO'),
   page('1','02786558000250',[itemB],2)]),/divergem/);
});

test('rejeita total divergente e cliente diferente no mesmo pedido',()=>{
 assert.throws(()=>readPurchasePages([page('1','02786558000250',[itemA],2)]),/2 itens, mas 1/);
 assert.throws(()=>readPurchasePages([page('1','02786558000250',[itemA],null),page('1','02786558000331',[itemB],2)]),/divergem/);
 assert.throws(()=>readPurchasePages([[]]),/não foi possível identificar/);
});

test('exporta o código Payot pelo EAN e mantém o item divergente pendente na importação',async()=>{
 const [order]=readPurchasePages([page('911422','02786558000250',[itemA,itemB],2)]);
 const catalog=analyzePayotCatalog([{sheet:'Payot',data:[['CÓD','','DESCRIÇÃO','QTDE','DESC.','TABELA','TOTAL'],
  ['48202',itemA.ean,'Pó compacto retinol 20','','','','']]}]);
 const registered=[{ean:itemB.ean,supplier:'PAYOT',normal_code:'99999'}];
 const [reconciled]=reconcilePayotOrders([order],registered,catalog);
 assert.equal(reconciled.items[0].payotCode,'48202');
 assert.match(reconciled.items[1].payotIssue,/não encontrado/);
 const bytes=await orderSpreadsheet(reconciled);
 const parsed=await parseFile({filename:'pedido.xlsx',content:Buffer.from(bytes).toString('base64'),perfil_leitura:{fornecedor:'PAYOT',leitura_automatica:true}});
 assert.deepEqual(parsed.items.map(({ean,source_code,sale_qty,target_code})=>[ean,source_code,sale_qty,target_code]),[[itemA.ean,itemA.source,18,'48202'],[itemB.ean,itemB.source,6,'']]);
 const [prepared]=prepareOrders(parsed,{supplier:'PAYOT',reference:order.reference,client_name:'Loja teste',cnpj:order.cnpj,client_code:'1',client_shop:'01',destination:'Loja teste',delivery_date:order.deliveryDate},'pedido.xlsx');
 const result=validate(prepared,settingsDefaults,registered);
 assert.equal(result.status,'pending');
 assert.equal(result.items[1].target_code,'');
 assert.match(result.issues.find(issue=>issue.includes('não encontrado')),/Linha 3/);
});

test('reconcilia o mesmo PDF com duas versões de XLSX com o mesmo nome e novos cabeçalhos',async()=>{
 const orders=readPurchasePages([page('911422','02786558000250',[itemA,itemB],2,'BONIFICAÇÃO')]);
 const readVersion=async book=>readPayotCatalogFile(new File([await book.xlsx.writeBuffer()],'Tabela Payot (1).xlsx'));
 const previousBook=new ExcelJS.Workbook();
 previousBook.addWorksheet('Tabela').addRows([['CÓD','','DESCRIÇÃO','QTDE','DESC.','TABELA','TOTAL'],
  ['48202',itemA.ean,'Pó compacto retinol 20'],['48203',itemB.ean,'Pó compacto retinol 30']]);
 const old=await readVersion(previousBook);
 const wb=new ExcelJS.Workbook();
 wb.addWorksheet('Instruções').addRow(['Catálogo atualizado']);
 const sheet=wb.addWorksheet('Linha de produtos');
 sheet.addRow(['Tabela atualizada']);
 sheet.addRow(['Nome do produto','Preço','Código de barras','Código Payot']);
 sheet.addRow(['Pó compacto 20 reformulado',10,itemA.ean,'00A-57321']);
 for(let index=0;index<250;index++){
  const prefix=String(789123000000+index);
  const sum=[...prefix].reduce((total,digit,col)=>total+Number(digit)*(col%2?3:1),0);
  sheet.addRow([`Produto ${index}`,10,`${prefix}${(10-sum%10)%10}`,String(60000+index)]);
 }
 const next=await readVersion(wb);
 assert.equal(next.products.length,251);
 const [previous]=reconcilePayotOrders(orders,[],old);
 const stored=[{supplier:'PAYOT',ean:itemA.ean,normal_code:'48202'},{supplier:'PAYOT',ean:itemB.ean,normal_code:'48203'}];
 const [current]=reconcilePayotOrders([previous],stored,next);
 assert.equal(previous.items[0].payotCode,'48202');
 assert.equal(current.items[0].payotCode,'00A-57321');
 assert.equal(current.items[0].payotDescription,'Pó compacto 20 reformulado');
 assert.equal(current.items[1].payotCode,undefined);
 assert.match(current.items[1].payotIssue,/não encontrado/);
 assert.deepEqual(current.items.map(item=>item.qty),[18,6]);
 const parsed=await parseFile({filename:'pedido.xlsx',content:Buffer.from(await orderSpreadsheet(current)).toString('base64'),
  perfil_leitura:{fornecedor:'PAYOT',leitura_automatica:true}});
 assert.deepEqual(parsed.items.map(item=>[item.target_code,item.bonus_qty]),[['00A-57321',18],['',6]]);
});

test('confere abas com colunas diferentes sem aceitar EAN ambíguo entre elas',()=>{
 const catalog=analyzePayotCatalog([
  {sheet:'Vendas',data:[['Cód.','EAN-13','Descrição'],['48202',itemA.ean,'Pó compacto 20'],['48203',itemB.ean,'Pó compacto 30']]},
  {sheet:'Adicionados',data:[['Produto','Cód. Barras','Cód. Payot'],['Pó compacto 20','7896609546611','48204'],
    ['Pó compacto 30 reformulado',itemB.ean,'48203']]},
 ]);
 assert.equal(catalog.duplicates,1);
 assert.deepEqual(catalog.products.map(item=>item.normal_code),['48203']);
 assert.equal(catalog.issues.length,2);
 assert.ok(catalog.issues.every(item=>/mais de um cadastro/.test(item.reason)));
});

test('confere com o cadastro Payot por EAN e recusa códigos compartilhados',()=>{
 const [order]=readPurchasePages([page('911422','02786558000250',[itemA,itemB],2)]);
 const product={supplier:'PAYOT',ean:itemA.ean,normal_code:'48202',description:'Pó compacto'};
 const [matched]=reconcilePayotOrders([order],[product,{...product,supplier:'OUTRO',ean:itemB.ean}]);
 assert.equal(matched.items[0].payotCode,'48202');
 assert.match(matched.items[1].payotIssue,/não encontrado/);
 const [shared]=reconcilePayotOrders([order],[product,{...product,ean:itemB.ean}]);
 assert.ok(shared.items.every(item=>/mais de um EAN/.test(item.payotIssue)));
});

test('transforma uma matriz de 32 lojas, cruza os produtos e mantém quantidades e provadores',async()=>{
 const workbook=new ExcelJS.Workbook();
 const sheet=workbook.addWorksheet('Pedidos dezembro');
 const shops=Array.from({length:32},(_,i)=>`L${i+1} Loja ${i+1}`);
 sheet.addRows([
  ['Descrição','EAN','Código Payot',...shops,'Total Geral'],
  ['Pó compacto 20',itemA.ean,'48202',...shops.map(()=>12),384],
  ['Pó compacto 30','7891234567802','',...shops.map(()=>6),192],
  ['PV Base','','',...shops.map(()=>2),64],
  ['Item fora de linha','','',...shops.map(()=>1),32],
 ]);
 const file=new File([await workbook.xlsx.writeBuffer()],'Pedidos de dezembro.xlsx');
 const orders=await readPurchaseWorkbook(file);
 assert.equal(orders.length,32);
 assert.equal(orders[0].destination,shops[0]);
 assert.equal(orders.at(-1).destination,shops.at(-1));
 assert.deepEqual(orders[0].items.map(item=>item.qty),[12,6,2,1]);
 const catalog={products:[
  {normal_code:'48202',ean:itemA.ean,description:'Pó compacto 20'},
  {normal_code:'48203',ean:itemB.ean,description:'Pó compacto 30'},
  {normal_code:'55555',ean:'7891234567895',description:'PV Base'},
 ]};
 const reconciled=reconcilePayotOrders(orders,[],catalog);
 assert.deepEqual(reconciled[0].items.map(item=>item.payotMatch),['código','nome','nome',undefined]);
 assert.equal(reconciled[0].items[1].ean,itemB.ean);
 assert.equal(reconciled[0].items[1].sourceEan,'7891234567802');
 assert.match(reconciled[0].items[3].payotIssue,/não encontrado/);
 assert.equal(Object.keys(unzipSync(await orderArchive(reconciled))).length,32);
 const parsed=await parseFile({filename:'pedido.xlsx',content:Buffer.from(await orderSpreadsheet(reconciled[0])).toString('base64'),
  perfil_leitura:{fornecedor:'PAYOT',leitura_automatica:true}});
 assert.equal(parsed.items[2].is_tester,true);
 assert.deepEqual(parsed.items.map(item=>item.sale_qty),[12,6,2,1]);
 assert.equal(parsed.items[1].ean,itemB.ean);
 assert.equal(parsed.order_groups[0].destination,'L1 Loja 1');
});

test('busca pelo nome exato só libera correspondência única para uma planilha',()=>{
 const [order]=reconcilePayotOrders([{spreadsheet:true,items:[
  {description:'Pó compacto',ean:'',qty:1},
  {description:'Pó compacto 2',ean:'',qty:3},
 ]}],[],{products:[
  {normal_code:'10001',ean:itemA.ean,description:'Pó compacto'},
  {normal_code:'10002',ean:itemB.ean,description:'Po compacto'},
 ]});
 assert.ok(order.items.every(item=>!item.payotCode));
 assert.match(order.items[0].payotIssue,/mais de um/);
 assert.match(order.items[1].payotIssue,/não encontrado/);
});

test('separa lojas com a mesma referência e reúne linhas intercaladas sem misturar quantidades',async()=>{
 const workbook=new ExcelJS.Workbook();
 workbook.addWorksheet('Pedidos').addRows([
  ['Pedido','Cliente','Loja','Descrição','EAN','Quantidade'],
  ['123','Cliente Teste','Loja A','Primeiro',itemA.ean,12],
  ['123','Cliente Teste','Loja B','Segundo',itemB.ean,6],
  ['123','Cliente Teste','Loja A','Terceiro',itemB.ean,15],
 ]);
 const orders=await readPurchaseWorkbook(new File([await workbook.xlsx.writeBuffer()],'Pedidos.xlsx'));
 assert.deepEqual(orders.map(order=>[order.destination,order.items.map(item=>item.qty)]),[['Loja A',[12,15]],['Loja B',[6]]]);
 assert.equal(Object.keys(unzipSync(await orderArchive(orders))).length,2);
});
