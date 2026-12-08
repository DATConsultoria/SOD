// Conversão de pedidos de compra emitidos no formato tabular Mundo dos Cosméticos.
// Apenas texto extraível é aceito; um arquivo digitalizado precisa de conferência/OCR.
const norm = value => String(value ?? '').normalize('NFD').replace(/[\u0300-\u036f]/g,'').toUpperCase();
function linesFrom(items) {
  const entries=items.filter(item=>typeof item.str==='string' && item.str.trim()).map(item=>({
    text:item.str.trim(),x:item.transform[4],y:item.transform[5]
  })).sort((a,b)=>b.y-a.y || a.x-b.x);
  const lines=[];
  for(const item of entries){
    let line=lines.at(-1);
    if(!line || Math.abs(line.y-item.y)>3.2){line={y:item.y,items:[]};lines.push(line);}
    line.items.push(item);
  }
  for(const line of lines){line.items.sort((a,b)=>a.x-b.x);line.text=line.items.map(item=>item.text).join(' ').replace(/\s+/g,' ').trim();}
  return lines;
}
const dateISO = value => {const m=/^(\d{2})\/(\d{2})\/(\d{4})$/.exec(value||'');return m?`${m[3]}-${m[2]}-${m[1]}`:'';};
export function readPurchasePages(pages) {
  const orders=[], byNumber=new Map();
  for(const [pageIndex,items] of pages.entries()){
    const lines=linesFrom(items);
    const head=lines.find(line=>/NUMERO DO PEDIDO\s*:/i.test(norm(line.text)));
    const orderMatch=head && norm(head.text).match(/NUMERO DO PEDIDO\s*:\s*([0-9]+).*?DATA\s*:\s*(\d{2}\/\d{2}\/\d{4})/);
    const company=lines.find(line=>/^EMPRESA\s/i.test(norm(line.text)) && /CNPJ\s*:/i.test(norm(line.text)));
    const companyMatch=company && company.text.match(/^Empresa\s+\S+\s+(.+?)\s+(COMPRA\s+MERC\.?|BONIFICADO|BONIFICA[ÇC][ÃA]O)\s+CNPJ\s*:\s*([\d./-]+)/i);
    const city=lines.find(line=>/^CIDADE\s/i.test(norm(line.text)) && /\bUF\b/i.test(norm(line.text)));
    const cityMatch=city && city.text.match(/^Cidade\s+(.+?)\s+UF\s+([A-Z]{2})\b/i);
    const delivery=lines.find(line=>/\bENTREGA\s*:/i.test(norm(line.text)));
    const deliveryMatch=delivery && delivery.text.match(/Entrega\s*:\s*(\d{2}\/\d{2}\/\d{4})/i);
    const table=lines.find(line=>/COD\.\s*BARRAS/i.test(norm(line.text)) && /QT\.\s*PEDIDA/i.test(norm(line.text)));
    const cnpj=companyMatch?.[3].replace(/\D/g,'');
    if(!orderMatch||!/^\d{14}$/.test(cnpj||'')||!cityMatch||!deliveryMatch||!table)throw Error(`Página ${pageIndex+1}: não foi possível identificar o pedido, cliente ou a tabela. Confira se o PDF é deste modelo e contém texto selecionável.`);
    const reference=orderMatch[1], client=companyMatch[1].trim(), orderDate=dateISO(orderMatch[2]), deliveryDate=dateISO(deliveryMatch[1]);
    const modality=norm(companyMatch[2]).startsWith('BONIFIC')?'bonus':'normal';
    let order=byNumber.get(reference);
    if(!order){
      order={reference,client,cnpj,modality,city:cityMatch[1].trim(),uf:cityMatch[2].toUpperCase(),orderDate,deliveryDate,items:[],expected:null,pages:[]};
      byNumber.set(reference,order);orders.push(order);
    } else if(order.modality!==modality || order.cnpj!==cnpj || norm(order.client)!==norm(client) || order.orderDate!==orderDate || order.deliveryDate!==deliveryDate || norm(order.city)!==norm(cityMatch[1]) || order.uf!==cityMatch[2].toUpperCase()) {
      throw Error(`Página ${pageIndex+1}: os dados do pedido ${reference} divergem das páginas anteriores.`);
    }
    order.pages.push(pageIndex+1);
    const column = pattern => table.items.find(item=>pattern.test(norm(item.text)))?.x;
    const xBarcode=column(/^COD\.\s*BARRAS$/),xCode=column(/^CODIGO$/),xDesc=column(/^PRODUTO$/),xQty=column(/^QT\.\s*PEDIDA$/),xTax=column(/^VLR\s*IPI$/);
    if([xBarcode,xCode,xDesc,xQty,xTax].some(v=>v===undefined) || !(xBarcode<xCode&&xCode<xDesc&&xDesc<xQty&&xQty<xTax))throw Error(`Página ${pageIndex+1}: colunas da tabela não reconhecidas.`);
    for(const line of lines.filter(line=>line.y<table.y-3)){
      const read=(from,to)=>line.items.filter(item=>item.x>=from-1 && item.x<to-1).map(item=>item.text).join(' ').trim();
      const barcode=read(xBarcode,xCode).replace(/\s/g,'');
      if(!/^\d{8,14}$/.test(barcode))continue;
      const source=read(xCode,xDesc),description=read(xDesc,xQty),qty=read(xQty,xTax).replace(/\s/g,'');
      if(!/^\d+$/.test(source)||!description||!/^\d+$/.test(qty)||Number(qty)<1)throw Error(`Página ${pageIndex+1}: produto com código de barras ${barcode} não pôde ser lido com segurança.`);
      order.items.push({ean:barcode,source,description,qty:Number(qty),page:pageIndex+1});
    }
    const totals=lines.filter(line=>line.y<table.y).map(line=>norm(line.text).match(/^(\d+)\s+ITENS\b/)).filter(Boolean);
    for(const total of totals){const amount=Number(total[1]);if(order.expected!==null&&order.expected!==amount)throw Error(`Pedido ${reference}: totais de itens divergentes no PDF.`);order.expected=amount;}
  }
  if(!orders.length)throw Error('Não foram encontrados pedidos neste PDF.');
  for(const order of orders){
    if(order.expected===null||order.items.length!==order.expected)throw Error(`Pedido ${order.reference}: o PDF informa ${order.expected ?? 'um total não identificado'} itens, mas ${order.items.length} foram lidos. Não foi gerada planilha; confira o PDF.`);
  }
  return orders;
}
export async function readPurchasePdf(pdfjs, bytes, onProgress=()=>{}) {
  if(bytes.byteLength>20*1024*1024)throw Error('O PDF deve ter até 20 MB.');
  const task=pdfjs.getDocument({data:bytes,isEvalSupported:false,useSystemFonts:true});
  const pdf=await task.promise;
  try {
    if(pdf.numPages>200)throw Error('O PDF deve ter até 200 páginas.');
    const pages=[];
    for(let page=1;page<=pdf.numPages;page++){
      const documentPage=await pdf.getPage(page);
      pages.push((await documentPage.getTextContent()).items);
      onProgress(page,pdf.numPages);
      documentPage.cleanup();
    }
    return readPurchasePages(pages);
  } finally {await task.destroy();}
}
