import test from 'node:test';
import assert from 'node:assert/strict';
import {readBrBrandWorkbook,prepareBrBrandOrders,validateBrBrandOrder,isBrBrand,displayStatus} from '../brbrand.mjs';

test('reúne todas as marcas em uma venda, separa provadores e mantém o desconto da linha', () => {
  const header = ['ITEM','DESCRIÇÃO','COD BARRA','DESCONTO (%)','QTDE','PROVADOR'];
  const sheets = [
    {sheet:'RESUMO',data:[header,['NÃO É UM ITEM','TOTAL GERAL','','',999,99]]},
    {sheet:'LA RIVE',data:[['CLIENTE','Loja Exemplo','CNPJ','11.222.333/0001-81'],['PRAZO','42/56/70'], header,
      ['5000','Perfume A','7890000000001',0.12,12,1],['5001','Perfume B','','',0,null]]},
    {sheet:'I SCENTS',data:[header,['IS001','Perfume C','','',6,null],['IS002T','Tester Perfume C','','',1,null],
      ['', 'TOTAL FINAL','','',19,null]]}
  ];
  const parsed = readBrBrandWorkbook(sheets, 'Pedido.xlsx');
  assert.deepEqual(parsed.items.map(item=>[item.target_code,item.sale_qty,item.tester_qty]),
    [['5000',12,1],['IS001',6,1],['IS002T',0,1]]);
  const [sale,testers] = prepareBrBrandOrders(parsed, {
    cnpj:'11222333000181',brbrand_order_type:'VENDASEMST',brbrand_tester_type:'TESTER',brbrand_discount_default:'8'
  }, 'Pedido.xlsx');
  assert.equal(sale.supplier, 'BR BRAND');
  assert.equal(sale.execution_mode,'brbrand');
  assert.equal(sale.brbrand_payment_condition,'42/56/70');
  assert.deepEqual(sale.items.map(item=>item.brbrand_discount),[12,8]);
  assert.equal(testers.brbrand_order_type,'TESTER');
  assert.deepEqual(testers.items.map(item=>item.brbrand_search_tester),[true,true,false]);
  assert.equal(validateBrBrandOrder(sale).status, 'ready');
  assert.equal(validateBrBrandOrder(testers).status, 'ready');
  assert.equal(displayStatus('brbrand_queued'),'queued');
  assert.equal(displayStatus('brbrand_running'),'running');
  assert.equal(isBrBrand('Br Brand'),true);
  assert.equal(isBrBrand('Payot'),false);
});

test('preserva a quantidade de provador zero quando a planilha informa zero', () => {
  const parsed = readBrBrandWorkbook([{sheet:'LA RIVE',data:[
    ['ITEM','DESCRIÇÃO','QTDE','PROVADOR'],['5000','Perfume A',12,0]
  ]}], 'Pedido.xlsx');
  assert.equal(parsed.items[0].tester_qty,0);
});

test('usa o provador já listado para o mesmo código de venda sem duplicar a sua quantidade', () => {
  const parsed = readBrBrandWorkbook([{sheet:'I SCENTS',data:[
    ['ITEM','DESCRIÇÃO','QTDE','PROVADOR'],['IS001','Perfume A',12,null],['IS001T','Tester Perfume A',1,null]
  ]}], 'Pedido.xlsx');
  const testers = prepareBrBrandOrders(parsed,{brbrand_tester_type:'BONIFICAÇÃO TESTER'},'Pedido.xlsx').find(order=>order.modality==='tester');
  assert.deepEqual(testers.items.map(item=>[item.target_code,item.qty]),[['IS001T',1]]);
});
