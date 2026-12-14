import ExcelJS from 'exceljs';
import {zipSync} from 'fflate';
const orderColumns=['Pedido','Data','Cliente / Empresa','CNPJ do Cliente','Cidade','UF','Produto','QTD VD'];
const payotColumns=['Código Payot','Descrição na Tabela Payot','Conferência Payot'];
const sourceColumns=['Código de origem','EAN','Data de entrega','Referência do pedido','Nome do cliente','Destino'];
const dateBR=value=>{const m=/^(\d{4})-(\d{2})-(\d{2})$/.exec(value||'');return m?`${m[3]}/${m[2]}/${m[1]}`:'';};
export async function orderSpreadsheet(order){
  const wb=new ExcelJS.Workbook();
  const sheet=wb.addWorksheet('Pedido');
  sheet.views=[{state:'frozen',ySplit:1}];
  const payot=order.payot === true;
  const bonus=order.modality==='bonus';
  const originalBarcodes=order.items.some(item=>item.sourceEan);
  sheet.addRow([...orderColumns,...(payot?payotColumns:[]),...sourceColumns,...(bonus?['QTD BNF']:[]),
    ...(originalBarcodes?['Código de barras informado no pedido']:[])]);
  for(const item of order.items){
    const payotValues=payot?[item.payotCode || '',item.payotDescription || '',
      item.payotIssue?`Pendente — ${item.payotIssue}`:`Conferido pelo ${item.payotMatch || 'EAN'}`]:[];
    const row=sheet.addRow([order.reference,dateBR(order.orderDate),order.client,order.cnpj,order.city,order.uf,
      item.description,bonus?0:item.qty,...payotValues,item.source,item.ean,dateBR(order.deliveryDate),order.reference,order.client,
      order.destination || [order.city,order.uf].filter(Boolean).join(' - '),...(bonus?[item.qty]:[]),
      ...(originalBarcodes?[item.sourceEan || '']:[])]);
    if(payot&&item.payotIssue)row.getCell(11).fill={type:'pattern',pattern:'solid',fgColor:{argb:'FFFFE7B7'}};
  }
  const widths=[16,14,40,20,24,8,48,15,...(payot?[16,48,65]:[]),20,20,18,22,40,28,...(bonus?[15]:[]),
    ...(originalBarcodes?[30]:[])];
  sheet.columns=widths.map(width=>({width}));
  sheet.getRow(1).eachCell(cell=>{cell.font={bold:true,color:{argb:'FFFFFFFF'}};cell.fill={type:'pattern',pattern:'solid',fgColor:{argb:'FF203864'}};cell.alignment={vertical:'middle',wrapText:true};});
  sheet.getRow(1).height=28;
  sheet.autoFilter={from:{row:1,column:1},to:{row:1,column:widths.length}};
  for(const column of payot?[1,4,9,12,13]:[1,4,9,10])sheet.getColumn(column).numFmt='@';
  if(originalBarcodes)sheet.getColumn(widths.length).numFmt='@';
  return new Uint8Array(await wb.xlsx.writeBuffer());
}
export function orderFilename(order){
  const suffix=order.fileSuffix?`-${order.fileSuffix}`:'';
  return `Pedido-${String(order.reference).replace(/[^\w.-]/g,'_')}${suffix}${order.modality==='bonus'?'-Bonificacao':''}.xlsx`;
}
export async function orderArchive(orders){
  const files={};
  for(const order of orders){const name=orderFilename(order);if(Object.hasOwn(files,name))throw Error('Há pedidos com nomes de arquivo repetidos. Confira as referências.');files[name]=await orderSpreadsheet(order);}
  return zipSync(files,{level:4});
}
