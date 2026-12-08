import rules from '../config/leitura-colunas.json' with {type:'json'};
import {readDocumentHeader} from './documento.mjs';

const text=value=>String(value??'').trim();
const normal=value=>text(value).normalize('NFKD').replace(/\p{M}/gu,'').toLowerCase().replace(/[^a-z0-9]/g,'');
const codeFields=['codigo_erp','codigo_origem','ean'];
const labels={descricao:'descrição do produto',quantidade:'quantidade do pedido',ean:'EAN',codigo_erp:'código no ERP',codigo_origem:'código de origem',bonificacao:'quantidade de bonificação'};
const auxiliary=new Set(['produtostester','produtosnaotester']);
const barcodeReferences=new Set(['catalogo','catalogodeprodutos','cadastrodeprodutos','referenciasdeprodutos','codigoserp']);
export const isBarcodeReferenceSheet=name=>barcodeReferences.has(normal(name));
function positive(value){const number=Number(text(value).replace(',','.'));return Number.isInteger(number)&&number>0&&number<=1000000;}
function candidate(sheet,line,company,filename){
  const raw=sheet.data[line];
  const headers=raw.map((value,index)=>text(value)||`Coluna ${index+1}`);
  const mapping={},ambiguous=[];
  for(const [field,aliases] of Object.entries(rules)){
    let matches=raw.flatMap((value,index)=>aliases.includes(normal(value))?[index]:[]);
    const learned=company.colunas?.[field];
    if(learned)matches=[...new Set([...matches,...raw.flatMap((value,index)=>normal(value)===normal(learned)?[index]:[])])];
    if(field==='descricao'&&matches.some(index=>normal(raw[index])!=='item'))matches=matches.filter(index=>normal(raw[index])!=='item');
    if(matches.length===1)mapping[field]=matches[0];
    if(matches.length>1)ambiguous.push(field);
  }
  const keys=raw.map(normal);
  if(company.id==='payot'&&((['cod','descricao','qtde','desc','tabela','total'].every(key=>keys.includes(key)))||['codigo','descricao','ean13','quant','ncm','icms'].every(key=>keys.includes(key)))){
    mapping.codigo_erp=keys.indexOf(keys.includes('cod')?'cod':'codigo');delete mapping.codigo_origem;
    if(mapping.ean==null&&keys[1]===''){
      const values=sheet.data.slice(line+1).filter(row=>text(row[0])&&text(row[mapping.descricao])).map(row=>text(row[1]).replace(/[\s.-]/g,'')).filter(Boolean);
      if(values.some(value=>/^\d{13}$/.test(value))&&values.every(value=>/^(\d{8}|\d{12,14})$/.test(value)))mapping.ean=1;
    }
  }
  if(company.id==='payot'&&mapping.codigo_erp==null&&mapping.ean!=null&&mapping.quantidade!=null){
    const blanks=raw.flatMap((value,index)=>{
      if(text(value)||index<=mapping.ean||index>=mapping.quantidade)return [];
      const values=sheet.data.slice(line+1).map(row=>text(row[index])).filter(Boolean);
      return values.some(value=>/^\d{4,8}$/.test(value))&&values.every(value=>/^(\d{4,8}|#N\/D|#N\/A|#REF!|#VALOR!)$/i.test(value))?[index]:[];
    });
    if(blanks.length===1)mapping.codigo_erp=blanks[0];
  }
  const description=mapping.descricao!=null||ambiguous.includes('descricao');
  const quantity=mapping.quantidade!=null||ambiguous.includes('quantidade');
  const barcode=mapping.ean!=null||ambiguous.includes('ean');
  const erpCode=mapping.codigo_erp!=null||ambiguous.includes('codigo_erp');
  if((!description&&!barcode&&!erpCode)||!quantity)return null;
  const codes=codeFields.filter(field=>mapping[field]!=null);
  const missing=[];
  if(mapping.descricao==null&&mapping.ean==null&&mapping.codigo_erp==null)missing.push('descrição do produto');
  if(mapping.quantidade==null)missing.push('quantidade do pedido');
  if(!codes.length)missing.push('código do produto ou EAN');
  const assigned=Object.values(mapping);
  if(new Set(assigned).size!==assigned.length)missing.push('colunas distintas para cada informação');
  const signature=JSON.stringify(raw.map(normal));
  const items=sheet.data.slice(line+1).filter(row=>JSON.stringify(row.map(normal))!==signature&&
    (text(row[mapping.codigo_erp])||text(row[mapping.ean])||text(row[mapping.descricao])&&text(row[mapping.codigo_origem])));
  const ordered=items.filter(row=>positive(row[mapping.quantidade])||positive(row[mapping.bonificacao]));
  const reading=readDocumentHeader(sheet.data.slice(0,line),filename);
  const supplier=reading.fornecedor_identificado;
  const wrong=supplier&&normal(supplier)!==normal(company.fornecedor);
  return {sheet,line,headers,mapping,ambiguous,missing,items:items.length,ordered:ordered.length,wrong,supplier};
}

export function detectReading(sheets,company,filename=''){
  const candidates=[];
  for(const sheet of sheets){
    if(auxiliary.has(normal(sheet.sheet))||isBarcodeReferenceSheet(sheet.sheet)&&sheet.sheet!==company.aba)continue;
    for(let line=0;line<Math.min(100,sheet.data.length);line++){
      const found=candidate(sheet,line,company,filename);
      if(found)candidates.push(found);
    }
  }
  if(!candidates.length)throw Error('Não foi possível reconhecer uma tabela de produtos com descrição ou código de barras e quantidade. Envie uma planilha XLSX ou CSV com os títulos das colunas.');
  const own=candidates.filter(entry=>!entry.wrong);
  if(!own.length)throw Error(`A planilha identifica ${candidates[0].supplier}, mas a representação selecionada é ${company.nome}.`);
  const complete=own.filter(entry=>!entry.missing.length&&!entry.ambiguous.length);
  const uncertain=own.filter(entry=>entry.missing.length||entry.ambiguous.length);
  if(uncertain.length){
    const found=uncertain.sort((a,b)=>Object.keys(b.mapping).length-Object.keys(a.mapping).length)[0];
    const message=found.ambiguous.length?`Há mais de uma coluna para ${found.ambiguous.map(field=>labels[field]).join(', ')}.`:`Falta identificar ${found.missing.join(', ')}.`;
    throw Error(`A leitura não foi salva. ${message} O sistema não escolheu uma coluna por suposição.`);
  }
  const unique=[];
  for(const entry of complete){
    if(!unique.some(previous=>previous.sheet.sheet===entry.sheet.sheet&&JSON.stringify(previous.headers.map(normal))===JSON.stringify(entry.headers.map(normal))))unique.push(entry);
  }
  const withOrders=unique.filter(entry=>entry.ordered>0);
  const withProducts=unique.filter(entry=>entry.items>0);
  const choices=withOrders.length?withOrders:withProducts.length?withProducts:unique;
  if(choices.length!==1)throw Error('A leitura não foi salva porque o arquivo contém mais de uma tabela ou aba de pedidos. Envie um arquivo com um único pedido para evitar misturar lojas ou quantidades.');
  const selected=choices[0];
  const duplicates=Object.values(selected.mapping).some(index=>selected.headers.filter(value=>normal(value)===normal(selected.headers[index])).length>1);
  if(duplicates)throw Error('A leitura não foi salva porque existem títulos de coluna repetidos. As colunas precisam ter nomes distintos.');
  const colunas=Object.fromEntries(Object.entries(selected.mapping).map(([field,index])=>[field,selected.headers[index]]));
  return {aba:selected.sheet.sheet,linha_cabecalho:selected.line+1,colunas,leitura_automatica:true,
    diagnostico:{produtos_identificados:selected.items,produtos_com_quantidade:selected.ordered,aba:selected.sheet.sheet,linha_cabecalho:selected.line+1}};
}

export function clearRepeatedHeaders(sheets,profile){
  return sheets.map(sheet=>{
    if(sheet.sheet!==profile.aba)return sheet;
    const index=profile.linha_cabecalho-1;
    const header=JSON.stringify((sheet.data[index]||[]).map(normal));
    return {...sheet,data:sheet.data.map((row,line)=>line>index&&JSON.stringify(row.map(normal))===header?[]:row)};
  });
}
