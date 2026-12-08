import {clean, digits, headFields, now, quantity, validCnpj, validCode} from './business.mjs';
import {readDocumentHeader} from './documento.mjs';

const normalize = value => clean(value).normalize('NFKD').toLowerCase().replace(/[^a-z0-9]/g, '');
export const isBrBrand = supplier => normalize(supplier) === 'brbrand';
export const waitingBrBrand = 'brbrand_queued';
export const runningBrBrand = 'brbrand_running';
export const displayStatus = status => ({
  [waitingBrBrand]:'queued', [runningBrBrand]:'running'
})[status] || status;

const columns = {
  target_code:['item','codigo','codigoitem','codigoproduto','codproduto','sku','codigonoerp'],
  description:['descricao','descricaodoproduto','produto','description'],
  ean:['ean','ean13','gtin','codbarra','codbarras','codigodebarras','codigobarras'],
  sale_qty:['qtde','qtd','quantidade','quantidadevenda','qtdped','qtdepedido','quantidadesolicitada'],
  bonus_qty:['qtdbonificacao','quantidadebonificacao','qtdbnf'],
  tester_qty:['provador','provadores','qtdprovador','qtdtester','quantidadeprovador','tester'],
  discount:['desc','desconto','descpercentual','descontopercentual']
};

function layout(rows) {
  for (const [index,row] of rows.slice(0,100).entries()) {
    const keys = row.map(normalize);
    const mapping = Object.fromEntries(Object.entries(columns).map(([field,aliases])=>
      [field,keys.findIndex(key=>aliases.includes(key))]));
    if (mapping.description >= 0 && mapping.sale_qty >= 0 && (mapping.target_code >= 0 || mapping.ean >= 0))
      return {index,mapping};
  }
  return null;
}

function discountPercent(value) {
  if (value == null || value === '') return null;
  const text = clean(value);
  const result = typeof value === 'number' && value > 0 && value < 1
    ? value * 100 : Number(text.replace(/\s|%/g,'').replace(',','.'));
  if (!Number.isFinite(result) || result < 0 || result > 100)
    throw Error('Confira o percentual de desconto.');
  return Math.round(result * 10000) / 10000;
}

export function readBrBrandWorkbook(sheets, filename) {
  const items = [], sources = [];
  const metadata = {};
  let document;
  for (const {sheet,data} of sheets) {
    if (/^(resumo|instru|cadastro|catalogo)/.test(normalize(sheet))) continue;
    const detected = layout(data);
    if (!detected) continue;
    const {index,mapping} = detected;
    sources.push(sheet);
    const heading = readDocumentHeader(data.slice(0,index), filename);
    if (heading.fornecedor_identificado && !isBrBrand(heading.fornecedor_identificado))
      throw Error(`A aba ${sheet || 'da planilha'} identifica ${heading.fornecedor_identificado}. Confira a representação selecionada.`);
    document ||= heading;
    for (const [offset,row] of data.slice(index+1).entries()) {
      const target_code = clean(row[mapping.target_code]);
      const description = clean(row[mapping.description]);
      const ean = clean(row[mapping.ean]);
      if (/^total/.test(normalize(description)) || !(target_code || ean || description)) continue;
      const rowNumber = index + offset + 2;
      const input_errors = [];
      const amount = field => {
        try { return quantity(row[mapping[field]]); }
        catch (error) { input_errors.push(error.message); return 0; }
      };
      const sale_qty = amount('sale_qty');
      const bonus_qty = amount('bonus_qty');
      let tester_qty = amount('tester_qty');
      if (!sale_qty && !bonus_qty && !tester_qty && !input_errors.length) continue;
      const tester = /^(?:tester|provador)\b/i.test(description) || /^[a-z]*\d+t$/i.test(target_code);
      if (tester) tester_qty ||= sale_qty || bonus_qty;
      else if (row[mapping.tester_qty] == null || row[mapping.tester_qty] === '') tester_qty = Math.floor(sale_qty / 6);
      let brbrand_discount = null;
      try { brbrand_discount = discountPercent(row[mapping.discount]); }
      catch (error) { input_errors.push(error.message); }
      if (target_code && !validCode(target_code)) input_errors.push('Confira o código do item no Mobagile.');
      items.push({
        row:rowNumber, description, ean, source_code:target_code, target_code, is_tester:tester,
        sale_qty:tester ? 0 : sale_qty, bonus_qty:tester ? 0 : bonus_qty, tester_qty, brbrand_discount, input_errors,
        dados_origem:{aba:sheet,linha_origem:rowNumber}
      });
    }
  }
  if (!sources.length) throw Error('Identifiquei a representação Br Brand, mas nenhuma aba trouxe o código, a descrição e a quantidade dos itens.');
  if (!items.length) throw Error('Preencha as quantidades dos itens nas abas de marcas da Br Brand.');
  if (items.length > 1000) throw Error('Limite de 1.000 produtos por arquivo na versão online.');
  const explicitTesterCodes = new Set(items.filter(item=>item.is_tester && item.tester_qty > 0)
    .map(item=>normalize(item.target_code)).filter(Boolean));
  for (const item of items) {
    if (!item.is_tester && item.target_code && explicitTesterCodes.has(normalize(item.target_code) + 't'))
      item.tester_qty = 0;
  }
  const first = sheets.find(entry => entry.sheet === sources[0]);
  const {index,mapping} = layout(first.data);
  for (const row of first.data.slice(0,index)) {
    for (const [i,value] of row.entries()) {
      const key = normalize(value);
      const fields = {cliente:'client_name',razaosocial:'client_name',cnpj:'cnpj',cidade:'destination',
        destino:'destination',prazo:'brbrand_payment_condition',forma:'brbrand_payment',observacoes:'note',
        observacao:'note',tabeladeprecos:'brbrand_price_table',tipodepedido:'brbrand_order_type'};
      if (!fields[key] || metadata[fields[key]]) continue;
      const next = clean(row.slice(i+1).find(cell=>clean(cell)));
      if (next) metadata[fields[key]] = next;
    }
  }
  return {
    headers:first.data[index].map(value=>clean(value)), mapping:Object.fromEntries(Object.entries(mapping).filter(([,i])=>i>=0)),
    items, metadata:{...metadata,supplier:'BR BRAND'}, row_count:items.length, source_sheet:sources.join(', '),
    leitura:document, warnings:[]
  };
}

export const brBrandFields = data => Object.fromEntries(
  ['brbrand_payment','brbrand_payment_condition','brbrand_price_table','brbrand_order_type']
    .filter(key=>key in data).map(key=>[key,clean(data[key],120)])
);

export function prepareBrBrandOrders(parsed, metadata = {}, filename) {
  const data = {...parsed.metadata,...metadata};
  const reference = clean(data.reference || filename?.replace(/\.[^.]+$/,''));
  if (!reference) throw Error('Informe a referência do pedido Br Brand.');
  const fields = {...headFields(data),...brBrandFields(data)};
  const discountDefault = discountPercent(data.brbrand_discount_default);
  return ['normal','tester','bonus'].flatMap(modality => {
    const items = parsed.items.flatMap(row => {
      const amount = modality === 'normal' ? row.sale_qty :
        modality === 'bonus' ? row.bonus_qty : row.tester_qty;
      if (!amount && !(modality === 'normal' && row.input_errors?.length)) return [];
      return [{
        id:crypto.randomUUID(), row:row.row, description:row.description, ean:row.ean, source_code:row.source_code,
        supplied_target:row.target_code, target_code:row.target_code, source_qty:amount, qty:amount,
        brbrand_discount:modality === 'normal' ? (row.brbrand_discount ?? discountDefault) : null,
        brbrand_search_tester:modality === 'tester' && !row.is_tester,
        dados_origem:row.dados_origem, input_errors:row.input_errors, issues:[]
      }];
    });
    if (!items.length) return [];
    return [{
      client_name:'',cnpj:'',client_code:'',client_shop:'',destination:'',delivery_date:'',note:'', ...fields,
      ...(modality === 'tester' ? {brbrand_order_type:clean(data.brbrand_tester_type,120)} : {}),
      reference, filename:clean(filename), supplier:'BR BRAND', modality, items, is_demo:false,
      status:'pending', external_ref:'', execution_mode:'brbrand', submission_started:false, attempts:0,
      stage:'', created_at:now(), updated_at:now()
    }];
  });
}

export function validateBrBrandOrder(order) {
  const issues = [];
  if (order.cnpj && !validCnpj(order.cnpj)) issues.push('CNPJ do cliente inválido.');
  if (order.client_code && !validCode(order.client_code)) issues.push('Código do cliente inválido.');
  if (!digits(order.cnpj) && !order.client_code) issues.push('Informe o CNPJ de faturamento ou o código do cliente no Mobagile.');
  if (!order.brbrand_payment_condition) issues.push('Informe a condição de pagamento usada no Mobagile.');
  if (!order.brbrand_order_type) issues.push('Informe o tipo de pedido no Mobagile para esta modalidade.');
  const items = order.items.map(item => {
    const errors = [...(item.input_errors || [])];
    const qty = item.source_qty;
    if (!Number.isSafeInteger(qty) || qty < 1 || qty > 1000000) errors.push('Confira a quantidade do item.');
    if (!validCode(item.target_code) && !/^\d{8,14}$/.test(digits(item.ean))) errors.push('Informe o código do produto ou um código de barras válido.');
    issues.push(...errors.map(message=>`${item.dados_origem?.aba || 'Planilha'}, linha ${item.row}: ${message}`));
    return {...item,qty,issues:errors};
  });
  if (!items.length) issues.push('Pedido sem produtos.');
  return {...order, items, issues, status:issues.length ? 'pending' : 'ready',
    item_count:items.length, units:items.reduce((total,item)=>total+(item.qty || 0),0)};
}
