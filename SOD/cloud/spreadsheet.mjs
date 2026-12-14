import readExcelFile from 'read-excel-file/browser';
import {barcodeDigits, clean, isTester, quantity, validCode} from './business.mjs';
import {cellAddress, isCnpjLabel, readDocumentHeader} from './documento.mjs';
import {profileMapping} from './empresas.mjs';
import {detectReading,clearRepeatedHeaders,isBarcodeReferenceSheet} from './leitura-automatica.mjs';
import {isBrBrand,readBrBrandWorkbook} from './brbrand.mjs';
import readingRules from '../config/leitura-colunas.json' with {type:'json'};

const aliases = {
  description:['descricao','descricaoproduto','produto','nome','description'],
  ean:['ean','ean13','eanvenda','codigobarras','codigodebarras','codbarras','codbarra','gtin','gtin8','gtin12','gtin13','gtin14','upc','upca'],
  source_code:['codproduto','cod','codigo','codigoproduto','codigoorigem','codigodeorigem','sku'],
  target_code:readingRules.codigo_erp,
  sale_qty:['qtdvd','qtdvenda','quantidade','quantidadevenda','qtd','quant','qtde','qtpedida'],
  bonus_qty:['qtdbnf','qtdbonificacao','quantidadebonificacao','bonificacao']
};
const orderColumns = {
  reference:['referenciadopedido','referenciapedido','numerodopedido'],
  client_name:['nomedocliente','nomecliente','cliente','razaosocial'],
  destination:['lojafisicadedestino','lojadestino','destino'],
  client_code:['codigodoclientenoerp','codigodoclientenototvs','codigodocliente','codigocliente','coddocliente','codcliente','codigoclienteerp','codclienteerp'],
  client_shop:['lojacadastral','lojacadastralnoerp','lojacadastralnototvs'],
  delivery_date:['datadeentrega','dataentrega'],
  order_date:['datapedido','datadopedido'],
  supplier:['fornecedor'],
  note:['observacao','observacaoparaanota','mensagemparanota','obs']
};
const normalized = value => clean(value).toLowerCase().normalize('NFKD').replace(/[^a-z0-9]/g, '');
const limitRows = 1010;

function csvRows(text, separator) {
  const rows = [];
  let row = [], field = '', quoted = false;
  for (let index = 0; index < text.length; index++) {
    const char = text[index];
    if (char === '"' && (quoted || !field)) {
      if (quoted && text[index + 1] === '"') { field += '"'; index++; }
      else quoted = !quoted;
    } else if (!quoted && (char === separator || char === '\r' || char === '\n')) {
      row.push(field); field = '';
      if (char !== separator) {
        rows.push(row); row = [];
        if (char === '\r' && text[index + 1] === '\n') index++;
        if (rows.length > limitRows) throw Error('Limite de 1.000 produtos por arquivo na versão online.');
      }
    } else field += char;
  }
  if (quoted) throw Error('CSV com aspas sem fechamento.');
  if (row.length || field) rows.push([...row, field]);
  return rows;
}

function findHeader(rows,profile={}) {
  return rows.slice(0, 40).findIndex(row => {
    const keys = row.map(normalized);
    return keys.some(key => aliases.description.includes(key)||aliases.ean.includes(key)||aliases.target_code.includes(key)
      ||profile.colunas?.descricao&&key===normalized(profile.colunas.descricao)
      ||profile.colunas?.ean&&key===normalized(profile.colunas.ean)
      ||profile.colunas?.codigo_erp&&key===normalized(profile.colunas.codigo_erp)) && keys.some(key => aliases.sale_qty.includes(key)||profile.colunas?.quantidade&&key===normalized(profile.colunas.quantidade));
  });
}

function metadataValue(field, cell) {
  let value = clean(cell, field === 'note' ? 1500 : 300);
  if (field === 'supplier') value = value.toUpperCase();
  if (field === 'delivery_date' || field === 'order_date') {
    if (cell instanceof Date && Number.isFinite(cell.valueOf())) value = cell.toISOString().slice(0, 10);
    const date = /^(\d{1,2})[/-](\d{1,2})[/-](\d{4})$/.exec(value);
    if (date) value = [date[3], date[2].padStart(2, '0'), date[1].padStart(2, '0')].join('-');
  }
  return value;
}

function formMetadata(rows, reading) {
  const fields = {'Cliente':'client_name','Fornecedor':'supplier','Destino':'destination',
    'Código do cliente':'client_code','Loja cadastral':'client_shop','Data de entrega':'delivery_date',
    'Data':'delivery_date','Data do pedido':'order_date','Referência do pedido':'reference','Observações':'note'};
  const metadata = {};
  for (const item of reading.campos) {
    const field = fields[item.campo];
    if (!field || !item.valor) continue;
    const value = metadataValue(field,item.valor);
    if (metadata[field] && metadata[field] !== value) throw Error(`O campo “${item.campo}” contém informações diferentes no cabeçalho.`);
    metadata[field] = value;
  }
  const logistics = rows.flatMap(row => row.filter(cell => normalized(cell).startsWith('operacaologistica')));
  if (logistics.length) metadata.note = [...new Set([...logistics.map(cell => clean(cell,1500)), metadata.note])].filter(Boolean).join('\n');
  return metadata;
}

function orderMetadata(rows, headers, mapping, form = {}) {
  const keys = headers.map(normalized);
  const metadata = {...form};
  for (const [field, names] of Object.entries(orderColumns)) {
    const column = keys.findIndex(key => names.includes(key));
    if (column < 0 || Object.values(mapping).includes(column)) continue;
    const values = new Set(metadata[field] ? [metadata[field]] : []);
    for (const row of rows) {
      const value = metadataValue(field, row[column]);
      if (value) values.add(value);
    }
    if (values.size > 1) {
      const error = Error(`A coluna “${headers[column]}” tem valores diferentes. Envie uma planilha por pedido.`);
      error.details = {headers, mapping};
      throw error;
    }
    if (values.size) metadata[field] = values.values().next().value;
  }
  return metadata;
}

function addBarcodeReferences(index, rows, mapping) {
  if (mapping.ean == null || mapping.target_code == null) return;
  for (const row of rows) {
    const barcode = barcodeDigits(row[mapping.ean]);
    const targetCode = clean(row[mapping.target_code]);
    const description = clean(row[mapping.description]);
    if (!barcode || !validCode(targetCode)) continue;
    const key = (isTester({description}) ? 'provador:' : 'produto:') + barcode;
    if (!index.has(key)) index.set(key,new Map());
    const codes = index.get(key);
    if (!codes.get(targetCode)) codes.set(targetCode,description);
  }
}

// Número e nome delimitam os blocos. O CNPJ da planilha é apenas consultivo.
function consecutiveOrders(body, headers, items, headerIndex, splitByDestination = false) {
  const keys = headers.map(normalized);
  const locate = names => keys.findIndex(key => names.includes(key));
  const ref = locate(['pedido','numerodopedido','numeropedido',...(splitByDestination?orderColumns.reference:[])]);
  const customer = locate(['clienteempresa','cliente','nomedocliente',...(splitByDestination?['nomecliente','razaosocial','empresa']:[])]);
  const taxId = locate(['cnpjdocliente','cnpjcliente','cnpj']);
  if (ref < 0 || customer < 0) return [];
  const references = keys.flatMap((key,column) => ['referenciadopedido','referenciapedido'].includes(key)?[column]:[]);
  const referenceAt = row => clean(row[ref]) || (references.length===1 ? clean(row[references[0]]) : '');
  const city = locate(['cidade','municipio']);
  const uf = locate(['uf','estado']);
  const date = locate(['data','datadopedido','datapedido']);
  const delivery = locate(['dataentrega','datadeentrega']);
  const destinationColumn = locate(splitByDestination
    ? [...orderColumns.destination,'loja','filial','lojaentrega'] : orderColumns.destination);
  const sourceRows = items.map(item => body[item.row - headerIndex - 2] || []);
  const distinct = read => new Set(sourceRows.map(row => normalized(read(row))).filter(Boolean)).size;
  const allIdentified = sourceRows.every(row => referenceAt(row) && clean(row[customer]));
  if (!allIdentified && distinct(referenceAt) <= 1 && distinct(row => row[customer]) <= 1) return [];
  const groups = [], seen = new Map();
  for (const item of items) {
    const row = body[item.row - headerIndex - 2] || [];
    const reference = referenceAt(row), client_name = clean(row[customer]);
    const cnpj = clean(row[taxId]).replace(/\D/g,'');
    if (!reference || !client_name)
      throw Error(`Linha ${item.row}: informe o número do pedido e o nome do cliente para separar os pedidos.`);
    const explicitDestination=clean(row[destinationColumn]);
    const key = JSON.stringify([reference.toUpperCase(),normalized(client_name),
      ...(splitByDestination?[normalized(explicitDestination),cnpj]:[])]);
    let group = splitByDestination ? seen.get(key) : groups.at(-1);
    if (!group || group.key !== key) {
      if (seen.has(key)) throw Error(`O pedido ${reference} do mesmo cliente aparece em blocos separados. Reúna as linhas antes de importar.`);
      group = {key, reference, client_name, cnpj, destination:explicitDestination || [city < 0 ? '' : clean(row[city]), uf < 0 ? '' : clean(row[uf])].filter(Boolean).join(' - '),
        order_date: date < 0 ? '' : metadataValue('order_date',row[date]),
        delivery_date: delivery < 0 ? '' : metadataValue('delivery_date',row[delivery]), rows:[]};
      groups.push(group);
      seen.set(key,group);
    } else if (delivery >= 0 && group.delivery_date !== metadataValue('delivery_date',row[delivery])) {
      throw Error(`Linha ${item.row}: a data de entrega mudou dentro do pedido ${reference}.`);
    }
    group.rows.push(item.row);
  }
  return groups.map(({key,...group}) => group);
}

export function parseRows(rows, columns = {}, filename = '',profile={},referenceCodes=new Map(), {allowNameOnly=false}={}) {
  if (!rows.length) throw Error('O arquivo está vazio.');
  if (rows.length > limitRows || rows.some(row => row.length > 100)) throw Error('Limite de 1.000 produtos e 100 colunas.');
  const index = profile.linha_cabecalho ? profile.linha_cabecalho-1 : Math.max(0,findHeader(rows,profile));
  if(!rows[index])throw Error('A linha do cabeçalho configurada não existe nesta planilha.');
  const headers = rows[index].map((cell, offset) => clean(cell) || `Coluna ${offset + 1}`);
  const cnpjColumns = headers.map(isCnpjLabel);
  const payot = profile.fornecedor === 'PAYOT';
  columns=profileMapping(headers,columns,profile,payot ? aliases : {});
  const mapping = {};
  for (const [key, patterns] of Object.entries(aliases)) {
    const detected = headers.findIndex(header => patterns.includes(normalized(header)));
    if (key in columns) {
      const index = Number(columns[key]);
      if (columns[key] === '' || columns[key] == null) continue;
      if (!Number.isInteger(index) || index < 0 || index >= headers.length) throw Error('Coluna selecionada fora da planilha.');
      mapping[key] = index;
    } else if (detected >= 0) mapping[key] = detected;
  }
  const headerKeys = headers.map(normalized);
  const payotForm = profile.leitor!=='colunas'&&['codigo','descricao','ean13','quant','ncm','icms'].every(key => headerKeys.includes(key));
  const compactForm = profile.leitor!=='colunas'&&['cod','descricao','qtde','desc','tabela','total'].every(key => headerKeys.includes(key));
  if ((payotForm || compactForm) && !('target_code' in columns) && !('target_code' in mapping)) {
    mapping.target_code = headerKeys.indexOf(compactForm ? 'cod' : 'codigo');
    if (!('source_code' in columns)) delete mapping.source_code;
  }
  if (compactForm && !('ean' in columns) && mapping.ean == null && !clean(rows[index][1])) {
    const codes = rows.slice(index + 1).filter(row => /^\d+$/.test(clean(row[0])) && clean(row[2]) && clean(row[1]))
      .map(row => clean(row[1]).replace(/[\s-]/g,''));
    if (codes.some(code => /^\d{13}$/.test(code)) && codes.every(code => /^(?:\d{8}|\d{12,14})$/.test(code))) mapping.ean = 1;
  }
  if (!('target_code' in mapping) && !('target_code' in columns) && mapping.ean != null && mapping.sale_qty != null) {
    const candidates = rows[index].flatMap((header, column) => {
      if (clean(header) || column <= mapping.ean || column >= mapping.sale_qty) return [];
      const codes = rows.slice(index + 1).map(row => clean(row[column])).filter(Boolean);
      return codes.some(code => /^\d{4,8}$/.test(code)) && codes.every(code => /^\d{4,8}$/.test(code) || /^#(N\/D|N\/A|REF!|VALOR!)$/i.test(code)) ? [column] : [];
    });
    if (candidates.length === 1) mapping.target_code = candidates[0];
  }
  if (!('sale_qty' in mapping) || !('target_code' in mapping || 'ean' in mapping ||
    'description' in mapping && (allowNameOnly || 'source_code' in mapping))) {
    const error = Error('Identifique a quantidade e o código do produto no ERP, o código de barras ou o código de origem com descrição.');
    error.details = {headers, mapping};
    throw error;
  }
  const body = rows.slice(index + 1);
  const catalogStatus = headerKeys.includes('codigopayot') && headerKeys.includes('codigodeorigem')
    ? headerKeys.indexOf('conferenciapayot') : -1;
  const codeColumn = mapping.target_code;
  const occupied = new Set(Object.values(mapping));
  const misplacedColumns = headerKeys.includes('codigopayot') && aliases.target_code.includes(headerKeys[codeColumn]) &&
    (!profile.fornecedor || payot)
    ? rows[index].flatMap((header,column) => !occupied.has(column) &&
      (aliases.target_code.includes(headerKeys[column]) || headerKeys[column] === 'descricaonatabelapayot' ||
        (!clean(header) && Math.abs(column-codeColumn)===1)) ? [column] : [])
    : [];
  const codesByBarcode = referenceCodes;
  addBarcodeReferences(codesByBarcode,body,mapping);
  let catalogueRows = 0;
  const items = body.flatMap((row, offset) => {
    const item = Object.fromEntries(Object.keys(aliases).map(key => [key, clean(row[mapping[key]])]));
    const hasProduct = item.ean || item.description && (item.target_code || item.source_code);
    if (!hasProduct && !item.sale_qty && !item.bonus_qty) return [];
    const barcode = barcodeDigits(item.ean);
    if (barcode) item.ean = barcode;
    catalogueRows++;
    item.row = index + offset + 2;
    item.input_errors = [];
    for (const field of ['sale_qty','bonus_qty']) {
      try { item[field] = quantity(item[field]); }
      catch (error) { item.input_errors.push(error.message); item[field] = 0; }
    }
    if (!validCode(item.target_code)) item.target_code = '';
    const issue = catalogStatus >= 0 && /^Pendente — (.+)$/i.exec(clean(row[catalogStatus]));
    if (issue) {
      item.pendencia_catalogo_payot = issue[1];
      item.target_code = '';
    }
    let recoveredColumn;
    if (!item.target_code && !issue && (item.sale_qty || item.bonus_qty) && (item.ean || item.description)) {
      const candidates = new Map(misplacedColumns.flatMap(column => {
        const code = clean(row[column]);
        return /^[0-9]{4,7}$/.test(code) ? [[code,column]] : [];
      }));
      if (candidates.size === 1) {
        [item.target_code,recoveredColumn] = candidates.entries().next().value;
      } else if (candidates.size > 1) {
        item.input_errors.push('Há mais de um código Payot fora da coluna nesta linha. Confira o produto.');
      }
    }
    item.is_tester = isTester(item);
    if (!item.target_code && barcode && !issue) {
      const candidates = codesByBarcode.get((item.is_tester ? 'provador:' : 'produto:') + barcode)
        ?? (!item.is_tester ? codesByBarcode.get('provador:' + barcode) : undefined);
      if (candidates?.size === 1) {
        const [code, description] = candidates.entries().next().value;
        item.target_code = code;
        item.codigo_erp_por_ean_na_planilha = true;
        if (isTester({description})) item.descricao_provador_por_ean = description;
        item.description ||= description;
        item.is_tester = isTester(item);
      }
      if (candidates?.size > 1 && (item.sale_qty || item.bonus_qty)) {
        item.input_errors.push('A planilha associa este código de barras a mais de um código ERP.');
      }
    }
    if (!item.sale_qty && !item.bonus_qty && !item.input_errors.length) return [];
    item.dados_origem = {aba:'',linha_origem:item.row,
      ...(recoveredColumn == null ? {} : {codigo_payot_recuperado_de:cellAddress(recoveredColumn,item.row)}),
      campos:row.slice(0,headers.length).flatMap((value,column) => {
      if (cnpjColumns[column]) return [];
      const source = value instanceof Date ? value.toISOString().slice(0,10) : clean(value,10000);
      return source ? [{campo:headers[column],valor:source,celula:cellAddress(column,item.row)}] : [];
    })};
    return [item];
  });
  if (!items.length) throw Error(catalogueRows
    ? 'Nenhuma quantidade de pedido informada. Preencha Quant, Quantidade ou QTD VD nos produtos desejados.'
    : 'Nenhum produto encontrado na planilha.');
  if (items.length > 1000) throw Error('Limite de 1.000 produtos por arquivo na versão online.');
  const reading = readDocumentHeader(rows.slice(0,index),filename);
  const order_groups = !profile.fornecedor||profile.fornecedor==='PAYOT'?consecutiveOrders(body,headers,items,index,allowNameOnly):[];
  const form = formMetadata(rows.slice(0,index),reading);
  const metadata = order_groups.length ? form : orderMetadata(body, headers, mapping, form);
  if (!metadata.supplier && reading.fornecedor_identificado) metadata.supplier = reading.fornecedor_identificado;
  return {headers, mapping, items, metadata, order_groups, row_count:items.length, leitura:reading, warnings:reading.avisos,
    catalogue_row_count:catalogueRows, unselected_count:catalogueRows - items.length};
}

const testerReferenceSheets = new Set(['produtostester','produtosnaotester']);
function* payotShopTables(sheets) {
  for (const source of sheets) {
    for (const [index, row] of source.data.slice(0,40).entries()) {
      if (!row.some(value => aliases.target_code.includes(normalized(value)) ||
        aliases.ean.includes(normalized(value)) || aliases.description.includes(normalized(value)))) continue;
      const shops = row.flatMap((header,column) => /^L\s*\d+\s+\S/i.test(clean(header)) ? [column] : []);
      if (shops.length) { yield {source,index,row,shops}; break; }
    }
  }
}

function payotShopTable(sheets, profile, mapping) {
  if (profile.fornecedor !== 'PAYOT') return null;
  for (const {source,index,row,shops} of payotShopTables(sheets.filter(sheet => ['', 'pedidoporloja'].includes(normalized(sheet.sheet))))) {
      const selected = mapping?.sale_qty;
      const quantityColumn = selected == null || selected === '' ? (shops.length === 1 ? shops[0] : -1) : Number(selected);
      if (!shops.includes(quantityColumn)) {
        const error = Error('Escolha a coluna da loja em Quantidade de venda e aplique as colunas.');
        const recognized = Object.fromEntries(Object.entries(aliases).flatMap(([field,names]) => {
          const position = row.findIndex(value => names.includes(normalized(value)));
          return position < 0 ? [] : [[field,position]];
        }));
        error.details = {headers:row.map((value,column) => clean(value) || `Coluna ${column+1}`),mapping:recognized};
        throw error;
      }
      return {profile:{...profile,aba:source.sheet,linha_cabecalho:index+1,colunas:{},leitura_automatica:false},
        mapping:{...mapping,sale_qty:quantityColumn}};
  }
  return null;
}

export async function readPurchaseWorkbook(file) {
  if (!/\.xlsx$/i.test(file.name)) throw Error('Escolha uma planilha de pedidos em formato XLSX.');
  if (file.size > 12 * 1024 * 1024) throw Error('A planilha de pedidos deve ter até 12 MB.');
  const sheets = (await readWorkbook(file)).filter(({sheet}) => !testerReferenceSheets.has(normalized(sheet))
    && !isBarcodeReferenceSheet(sheet));
  const matrices = new Map([...payotShopTables(sheets)].map(table => [table.source,table]));
  const name = file.name.replace(/\.xlsx$/i,'');
  const orders = [];
  const profile = {fornecedor:'PAYOT'};

  function addOrders(parsed, sheet, shop = '', shopKey = '') {
    const groups = parsed.order_groups.length ? parsed.order_groups : [{
      ...parsed.metadata, reference:parsed.metadata.reference || [name,shopKey || sheet].filter(Boolean).join('-'),
      rows:parsed.items.map(item => item.row),
    }];
    const byRow = new Map(parsed.items.map(item => [item.row,item]));
    for (const group of groups) {
      const selected = group.rows.map(row => byRow.get(row));
      for (const [modality,quantityColumn] of [['normal','sale_qty'],['bonus','bonus_qty']]) {
        const items = selected.filter(item => item[quantityColumn]).map(item => ({
          ean:item.ean, source:item.source_code, description:item.description, qty:item[quantityColumn],
          payotCode:item.target_code, payotIssue:item.pendencia_catalogo_payot,
        }));
        if (!items.length) continue;
        orders.push({reference:group.reference, client:group.client_name || shop || '',
          cnpj:group.cnpj || '', destination:shop || group.destination || '', city:'',uf:'',
          orderDate:group.order_date || parsed.metadata.order_date || '',
          deliveryDate:group.delivery_date || '', modality, items, spreadsheet:true});
      }
    }
  }

  for (const sheet of sheets) {
    const matrix = matrices.get(sheet);
    const index = matrix?.index ?? findHeader(sheet.data,profile);
    if (index < 0) continue;
    const header = sheet.data[index];
    const table = header.map(normalized);
    const rows = sheet.data.filter((row,line) => line <= index || row.length !== table.length ||
      row.some((value,column) => normalized(value) !== table[column]));
    for (const column of matrix?.shops ?? [null]) {
      if (column !== null && !rows.slice(index+1).some(row => clean(row[column]) && Number(row[column]) !== 0)) continue;
      const mapping = column === null ? {} : {sale_qty:column,bonus_qty:''};
      const parsed = parseRows(rows,mapping,file.name,{...profile,linha_cabecalho:index+1},new Map(),{allowNameOnly:true});
      const invalid = parsed.items.find(item => item.input_errors.length);
      if (invalid) throw Error(`Aba “${sheet.sheet}”, linha ${invalid.row}: ${invalid.input_errors.join(' ')}`);
      const shop = column === null ? '' : clean(header[column]);
      const shopKey = column === null ? '' : `${sheet.sheet}-${column+1}-${shop}`;
      addOrders(parsed,sheet.sheet,shop,shopKey);
    }
  }
  if (!orders.length) throw Error('A planilha não mostrou pedidos com quantidades. Confira os cabeçalhos de produto e quantidade ou as colunas das lojas.');
  const fileKeys = new Set(), repeated = new Set();
  for (const order of orders) {
    const key = JSON.stringify([order.reference,order.modality]);
    if (fileKeys.has(key)) repeated.add(key);
    fileKeys.add(key);
  }
  return orders.map((order,index) => repeated.has(JSON.stringify([order.reference,order.modality]))
    ? {...order,fileSuffix:String(index+1)} : order);
}

export function parseWorkbook(sheets, mapping, filename = '',profile={}) {
  if (isBrBrand(profile.fornecedor)) return readBrBrandWorkbook(sheets, filename);
  const shopTable = payotShopTable(sheets,profile,mapping);
  if (shopTable) ({profile,mapping} = shopTable);
  if(profile.leitura_automatica){
    profile={...profile,...detectReading(sheets,profile,filename)};
    sheets=clearRepeatedHeaders(sheets,profile);
  }
  const orderSheets = sheets.filter(sheet => {
    const name = normalized(sheet.sheet);
    return !testerReferenceSheets.has(name) && !isBarcodeReferenceSheet(sheet.sheet);
  });
  const source = profile.aba ? sheets.find(sheet=>sheet.sheet===profile.aba) :
    orderSheets.find(sheet => findHeader(sheet.data,profile) >= 0) || orderSheets[0];
  if(profile.aba&&!source)throw Error(`A aba “${profile.aba}” configurada para ${profile.nome||'a empresa'} não foi encontrada.`);
  if (!source) throw Error('O arquivo precisa ter uma aba com produtos.');
  const referenceCodes = new Map();
  for (const sheet of sheets) {
    if (sheet === source || !isBarcodeReferenceSheet(sheet.sheet)) continue;
    const headerIndex = sheet.data.slice(0,40).findIndex(row => [aliases.ean, aliases.target_code].every(names => row.some(header => names.includes(normalized(header)))));
    if (headerIndex < 0) continue;
    const supplier = readDocumentHeader(sheet.data.slice(0,headerIndex),'').fornecedor_identificado;
    if (supplier && profile.fornecedor && normalized(supplier) !== normalized(profile.fornecedor)) continue;
    const header = sheet.data[headerIndex].map(normalized);
    const columns = Object.fromEntries(['description','ean','target_code'].map(key =>
      [key,header.findIndex(label => aliases[key].includes(label))]));
    addBarcodeReferences(referenceCodes,sheet.data.slice(headerIndex+1),columns);
  }
  const parsed = parseRows(source.data, mapping, filename,profile,referenceCodes);
  parsed.items = parsed.items.map(item => ({...item,dados_origem:{...item.dados_origem,aba:source.sheet}}));
  const catalogues = new Map();
  const warnings = new Set(parsed.warnings);
  const productName = value => normalized(clean(value).replace(/^PV[\s_/-]*/i,''));
  for (const sheet of sheets) {
    const name = normalized(sheet.sheet);
    if (!testerReferenceSheets.has(name)) continue;
    const eligible = name === 'produtostester';
    for (const row of sheet.data) {
      const code = clean(row[1]);
      if (!/^\d+$/.test(code) || !clean(row[3])) continue;
      const description = clean(row[3]);
      const previous = catalogues.get(code);
      if (previous && (previous.eligible !== eligible || productName(previous.description) !== productName(description))) {
        warnings.add(`O código ${code} aparece com informações diferentes nas listas de provadores. Confira o cadastro.`);
      }
      if (previous && previous.eligible !== eligible) catalogues.set(code, {eligible:null,description});
      else if (!previous) catalogues.set(code, {eligible,description});
    }
  }
  if (catalogues.size) parsed.items = parsed.items.map(item => ({...item,
    permite_provador:catalogues.get(item.target_code || item.source_code)?.eligible ?? null}));
  if(profile.leitura_automatica)parsed.leitura={...parsed.leitura,configuracao_automatica:{...profile.diagnostico,colunas:profile.colunas}};
  return {...parsed,source_sheet:source.sheet,warnings:[...warnings]};
}

export async function readWorkbook(input) {
  try {
    return await readExcelFile(new Blob([input]));
  } catch {
    throw Error('Não foi possível abrir o XLSX. Confira se o arquivo é uma planilha válida.');
  }
}

export async function readInputSheets({filename='',content='',perfil_leitura={}}){
  if(content.length>16*1024*1024)throw Error('O arquivo deve ter até 12 MB.');
  const input=Uint8Array.from(atob(content),char=>char.charCodeAt(0));
  if(/\.xlsx$/i.test(filename))return readWorkbook(input);
  if(!/\.csv$/i.test(filename))throw Error('Selecione um arquivo XLSX ou CSV.');
  let text;
  try{text=new TextDecoder('utf-8',{fatal:true}).decode(input);}catch{text=new TextDecoder('windows-1252').decode(input);}
  const known=new Set([...Object.values(readingRules).flat(),...Object.values(perfil_leitura.colunas||{}).map(normalized)]);
  const candidates=[];
  for(const separator of [';',',','\t']){
    try{
      const rows=csvRows(text,separator);
      const score=Math.max(0,...rows.slice(0,100).map(row=>row.filter(value=>known.has(normalized(value))).length))*1000+
        rows.slice(0,100).filter(row=>row.length>1).length;
      candidates.push({rows,score});
    }catch{}
  }
  candidates.sort((a,b)=>b.score-a.score);
  if(!candidates.length)throw Error('Não foi possível ler o CSV. Confira as aspas e os separadores do arquivo.');
  return [{sheet:'',data:candidates[0].rows}];
}

export async function analyzeCompanyFile(data,company){
  const sheets=await readInputSheets({...data,perfil_leitura:company});
  return detectReading(sheets,company,data.filename);
}

export async function parseFile({filename = '', content = '', mapping,perfil_leitura={}}) {
  if(perfil_leitura.leitura_automatica || isBrBrand(perfil_leitura.fornecedor) || perfil_leitura.fornecedor === 'PAYOT')
    return parseWorkbook(await readInputSheets({filename,content,perfil_leitura}),mapping,filename,perfil_leitura);
  if (content.length > 16 * 1024 * 1024) throw Error('O arquivo deve ter até 12 MB.');
  const input = Uint8Array.from(atob(content), char => char.charCodeAt(0));
  if (/\.xlsx$/i.test(filename)) return parseWorkbook(await readWorkbook(input), mapping, filename,perfil_leitura);
  if (!/\.csv$/i.test(filename)) throw Error('Selecione um arquivo XLSX ou CSV.');
  let text;
  try { text = new TextDecoder('utf-8', {fatal:true}).decode(input); }
  catch { text = new TextDecoder('windows-1252').decode(input); }
  const formats = [';',',','\t'];
  let best = null;
  for (const separator of formats) {
    try {
      const rows = csvRows(text, separator);
      if (findHeader(rows,perfil_leitura) >= 0||perfil_leitura.linha_cabecalho&&rows[perfil_leitura.linha_cabecalho-1]?.length>1) return parseRows(rows, mapping, filename,perfil_leitura);
      if (!best || (rows[0]?.length || 0) > (best[0]?.length || 0)) best = rows;
    } catch (error) { if (error.details) throw error; }
  }
  return parseRows(best || csvRows(text, ';'), mapping, filename,perfil_leitura);
}
