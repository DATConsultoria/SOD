export const settingsDefaults = {
  mode: 'selenium', paused: false, tester_enabled: false, tester_ratio: 6,
  tester_rounding: 'review', bonus_enabled: false, supplier: 'PAYOT', empresas_leitura:[]
};
export const editable = new Set(['ready', 'pending', 'failed']);
export const clean = (value, limit = 300) => String(value ?? '').trim().slice(0, limit);
export function organizationName(value) {
  const name = String(value ?? '').trim().replace(/\s+/g, ' ');
  if (name.length < 2 || name.length > 100) throw Error('Informe um nome de empresa de 2 a 100 caracteres.');
  return name;
}
export const digits = value => clean(value).replace(/\D/g, '');
export const now = () => new Date().toISOString();
export const today = () => new Intl.DateTimeFormat('sv-SE', { timeZone: 'America/Fortaleza' }).format(new Date());
export function validCnpj(value) {
  const code = digits(value);
  if (code.length !== 14 || new Set(code).size === 1) return false;
  return [[5,4,3,2,9,8,7,6,5,4,3,2],[6,5,4,3,2,9,8,7,6,5,4,3,2]].every(weights => {
    const remainder = weights.reduce((sum, weight, index) => sum + weight * Number(code[index]), 0) % 11;
    return Number(code[weights.length]) === (remainder < 2 ? 0 : 11 - remainder);
  });
}
export function quantity(value) {
  const raw = clean(value).replace(/ /g, '').replace(',', '.');
  const amount = Number(raw);
  if ((raw && !/^\+?\d+(?:\.0+)?$/.test(raw)) || !Number.isInteger(amount) || amount < 0 || amount > 1000000) {
    throw Error(`Quantidade inválida: ${raw.slice(0, 40)}. Use um inteiro de 0 a 1.000.000.`);
  }
  return amount;
}
export const validCode = value => typeof value === 'string' && /^[a-zA-Z0-9._ /-]{1,60}$/.test(value) && Boolean(value.trim());
export const payotTesterRatio = 6;
export const defaultPayotBonusType = 'B2';
export function payotTesterCode(code) {
  if (!validCode(code)) return '';
  if (!/[0-9]/.test(code)) return '';
  const candidate = code.replace(/[0-9]/, digit => String(Number(digit) + 1));
  return validCode(candidate) ? candidate : '';
}
export const generatedPayotTester = (order, item) =>
  order.supplier === 'PAYOT' && order.modality === 'tester' && item.provador_payot === true && !isTester(item);
export function barcodeDigits(value) {
  const raw = clean(value);
  return /^\d[\d\s.-]*$/.test(raw) ? raw.replace(/[\s.-]/g, '') : '';
}
export function isTester(item) {
  return [item.description, item.descricao_provador_por_ean].some(value => clean(value).toUpperCase().startsWith('PV'));
}
const productName = value => clean(value).normalize('NFKD').replace(/\p{M}/gu, '')
  .replace(/^PV[\s_/-]*/i, '').toLowerCase().replace(/[^a-z0-9]/g, '');
function catalogLookup(products, supplier) {
  const byProductCode = new Map(), byBarcode = new Map(), bySource = new Map(), byName = new Map();
  for (const product of products) {
    if (product.supplier !== supplier) continue;
    const keys = [[byProductCode,clean(product.normal_code).toUpperCase()], [byBarcode,barcodeDigits(product.ean)],
      [bySource,product.source_code], [byName,productName(product.description)]];
    for (const [index,key] of keys) {
      if (!key) continue;
      if (!index.has(key)) index.set(key,[]);
      index.get(key).push(product);
    }
  }
  return (item, productCode = '') => {
    if (productCode) return byProductCode.get(productCode.toUpperCase()) ?? [];
    if (item.ean) return byBarcode.get(barcodeDigits(item.ean)) ?? [];
    return bySource.get(item.source_code) ?? byName.get(productName(item.description)) ?? [];
  };
}

export function identifyBarcodeTesters(parsed, products, supplier) {
  const lookup = catalogLookup(products,supplier);
  return {...parsed, items:parsed.items.map(item => {
    if (item.pendencia_catalogo_payot || validCode(item.target_code) || !barcodeDigits(item.ean)) return item;
    const matches = lookup(item);
    if (matches.length !== 1) return item;
    const registered = matches[0];
    const description = item.description || registered.description || '';
    const testerByBarcode = isTester({description:registered.description});
    const tester = testerByBarcode || isTester(item);
    return {...item, description, is_tester:tester, codigo_erp_no_catalogo:catalogCode(registered,tester,true),
      ...(testerByBarcode ? {descricao_provador_por_ean:registered.description} : {})};
  })};
}

function catalogCode(product, tester, explicitTester) {
  if (!tester) return product?.normal_code;
  if (explicitTester && product && isTester({description:product.description})) return product.normal_code;
  return product?.tester_code;
}

export function importMetadata(parsed, clients, filename, manualCnpj = '', lookupCode = '', {useSavedClientCodes = true} = {}) {
  const metadata = {...parsed.metadata};
  delete metadata.cnpj;
  const cnpj = digits(manualCnpj);
  const code = clean(lookupCode).toUpperCase();
  const matches = validCode(code) ? clients.filter(client => clean(client.code).toUpperCase() === code)
    : validCnpj(cnpj) ? clients.filter(client => digits(client.cnpj) === cnpj) : [];
  if (matches.length === 1) {
    const fields = [['client_name','name'],['destination','destination']];
    if (useSavedClientCodes) fields.push(['client_code','code'],['client_shop','shop']);
    for (const [field, key] of fields) {
      if (!metadata[field] && matches[0][key]) metadata[field] = matches[0][key];
    }
  }
  if (!metadata.reference) metadata.reference = clean(filename).replace(/\.[^.]+$/, '');
  if (!metadata.delivery_date) metadata.delivery_date = today();
  return metadata;
}
export function deliveryDateValid(value) {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(value)) return false;
  const parsed = new Date(`${value}T12:00:00Z`);
  return Number.isFinite(parsed.getTime()) && parsed.toISOString().slice(0, 10) === value;
}
export function validate(order, settings, products, {lookupCustomer = false, resolvesCustomerName = false, earliestDelivery = ''} = {}) {
  const issues = [];
  if (!resolvesCustomerName && !order.client_name) issues.push('Informe o nome do cliente.');
  if (order.cnpj && !validCnpj(order.cnpj)) issues.push('CNPJ do cliente inválido.');
  if (!order.cnpj && !order.client_code) issues.push('Informe o CNPJ ou o código do cliente.');
  if (order.client_code && !validCode(order.client_code)) issues.push('Código do cliente inválido.');
  if (!lookupCustomer && (!order.client_code || !order.client_shop)) issues.push('Informe código ERP e loja cadastral do cliente.');
  if (!order.destination) issues.push('Informe a loja física de destino.');
  if (!deliveryDateValid(order.delivery_date)) issues.push('Data de entrega inválida.');
  else if (earliestDelivery && order.delivery_date < earliestDelivery) issues.push('A data de entrega da Payot precisa ser de hoje ou posterior. Corrija a data antes de enviar.');
  if (order.modality === 'bonus' && !settings.bonus_enabled) issues.push('Confirme as regras de bonificação em Configurações.');
  if (order.modality === 'tester' && !settings.tester_enabled && order.items.some(item => !isTester(item) && !generatedPayotTester(order,item))) issues.push('Confirme as regras de provador em Configurações.');
  const lookup = catalogLookup(products,order.supplier);
  const items = order.items.map(source => {
    const item = { ...source };
    const errors = [...(item.input_errors || [])];
    const catalogIssue = clean(item.pendencia_catalogo_payot);
    if (catalogIssue) errors.push(catalogIssue);
    const barcode = barcodeDigits(item.ean);
    const tester = order.modality === 'tester';
    const explicitTester = isTester(item);
    const payot = generatedPayotTester(order,item);
    const providedCode = !catalogIssue && validCode(clean(item.supplied_target)) ? clean(item.supplied_target) : '';
    if (order.supplier === 'PAYOT' && barcode && providedCode) {
      const knownByEan = lookup(item).filter(product => product.payot_catalog_ean === true);
      const knownByCode = lookup(item, providedCode).filter(product => product.payot_catalog_ean === true);
      const wrongCode = knownByEan.some(product => product.normal_code.toUpperCase() !== providedCode.toUpperCase());
      const wrongEan = knownByCode.length && !knownByCode.some(product => barcodeDigits(product.ean) === barcode);
      if (wrongCode || wrongEan) {
        errors.push(`O EAN ${barcode} não corresponde ao código Payot ${providedCode} no catálogo. Confira os dois códigos.`);
      }
    }
    const useProvidedCode = Boolean(providedCode && (!tester || explicitTester));
    const matches = useProvidedCode || catalogIssue ? [] : lookup(item,providedCode);
    if (explicitTester && !tester) errors.push('Produto identificado como provador. Reimporte a planilha para separar as modalidades.');
    if (tester && !explicitTester && !payot && 'permite_provador' in item && item.permite_provador !== true) {
      errors.push('A lista da planilha precisa confirmar que este produto permite provador.');
    }
    const registered = matches[0];
    if (barcode && matches.length === 1 && !item.description) item.description = registered.description;
    if (payot) item.codigo_venda_provador = providedCode || registered?.normal_code || '';
    const code = payot ? payotTesterCode(item.codigo_venda_provador)
      : useProvidedCode ? providedCode : catalogCode(registered,tester,explicitTester);
    const ambiguous = matches.length > 1 && !(payot && providedCode);
    item.target_code = !ambiguous && validCode(code) ? code : '';
    item.codigo_encontrado_por_ean = Boolean(barcode && item.target_code &&
      (providedCode ? item.codigo_erp_por_ean_na_planilha : matches.length === 1));
    if (ambiguous) {
      if (providedCode) errors.push('Código do produto com mais de uma correspondência nesta representação.');
      else if (barcode) errors.push('Código de barras com mais de uma correspondência nesta representação.');
      else errors.push('Mais de um produto corresponde aos identificadores ou à descrição. Confira o cadastro.');
    } else if (!item.target_code && !catalogIssue) {
      errors.push(payot ? 'Informe ou cadastre um código de venda válido para calcular o provador.'
        : tester ? 'Código de provador não cadastrado.' : barcode ? 'Código de barras sem correspondência nesta representação.' : 'Produto sem correspondência de código.');
    }
    if (!item.description && item.target_code) item.description = item.codigo_encontrado_por_ean
      ? 'EAN ' + barcode : 'Código ' + item.target_code;
    if (!item.description && !barcode && !item.target_code) errors.push('Produto sem descrição.');
    if (payot) {
      item.qty = Math.floor(item.source_qty / payotTesterRatio);
    } else if (tester && !explicitTester) {
      item.qty = Math.floor(item.source_qty / settings.tester_ratio);
      if (item.source_qty % settings.tester_ratio && settings.tester_rounding === 'review') {
        errors.push(`Quantidade ${item.source_qty} não é múltipla de ${settings.tester_ratio}. Confira a regra de provador.`);
      }
    } else {
      item.qty = item.source_qty;
    }
    if (!item.qty) errors.push('Quantidade deve ser maior que zero.');
    item.issues = errors;
    issues.push(...errors.map(error => `Linha ${item.row}: ${error}`));
    return item;
  });
  if (!items.length) issues.push('Pedido sem produtos.');
  return { ...order, items, issues, status: issues.length ? 'pending' : 'ready',
    item_count: items.length, units: items.reduce((sum, item) => sum + item.qty, 0) };
}
export function headFields(data) {
  return Object.fromEntries(['client_name','cnpj','client_code','client_shop','destination','delivery_date','note']
    .filter(key => key in data).map(key => [key, key === 'cnpj' ? digits(data[key]) : clean(data[key], key === 'note' ? 1500 : 300)]));
}
export function prepareOrders(parsed, metadata, filename) {
  const manualCnpj = digits(metadata?.cnpj);
  const clientCode = clean(metadata?.client_code ?? parsed.metadata?.client_code);
  const parsedCode = clean(parsed.metadata?.client_code);
  const clientShop = clean(metadata?.client_shop ?? (clientCode === parsedCode ? parsed.metadata?.client_shop : ''));
  metadata = {...parsed.metadata, ...Object.fromEntries(Object.entries(metadata || {}).filter(([, value]) => value != null && value !== '')), cnpj:manualCnpj, client_code:clientCode, client_shop:clientShop};
  const reference = clean(metadata.reference);
  if (!reference) throw Error('Informe a referência do pedido de origem.');
  const requested = metadata.modalities ?? ['normal'];
  if (!Array.isArray(requested) || requested.some(mode => !['normal','bonus','tester'].includes(mode))) {
    throw Error('Selecione uma modalidade válida.');
  }
  const modes = [...new Set(requested)];
  const explicitTesters = parsed.items.some(isTester);
  const supplier = clean(metadata.supplier || 'PAYOT', 40).toUpperCase();
  const bonusOnly = supplier === 'PAYOT' && modes.length === 1 && modes[0] === 'bonus';
  const useOrderQtyForBonus = bonusOnly && !Object.hasOwn(parsed.mapping || {}, 'bonus_qty')
    && !parsed.items.some(row => row.bonus_qty > 0);
  const bonusType = supplier === 'PAYOT' && modes.includes('bonus')
    ? metadata.bonus_type ?? defaultPayotBonusType : null;
  if (bonusType !== null && (typeof bonusType !== 'string' || !/^B(?:[1-9]|10)$/.test(bonusType))) {
    throw Error('Selecione um tipo de bonificação válido.');
  }
  const generatePayot = !bonusOnly && supplier === 'PAYOT' && metadata.gerar_provadores_payot === true && !explicitTesters;
  if (!bonusOnly && (explicitTesters || generatePayot) && !modes.includes('tester')) modes.push('tester');
  if (!modes.length) throw Error('Selecione uma modalidade válida.');
  const header = {client_name:'', cnpj:'', client_code:'', client_shop:'', destination:'', delivery_date:'', note:'', ...headFields(metadata)};
  return modes.flatMap(modality => {
    const items = parsed.items.flatMap(row => {
      const detected = isTester(row);
      if ((!bonusOnly && modality !== 'tester' && detected) || (modality === 'tester' && explicitTesters && !detected)) return [];
      const payot = modality === 'tester' && generatePayot;
      if (modality === 'tester' && !detected && !payot && row.permite_provador === false) return [];
      const qty = modality === 'bonus' && !useOrderQtyForBonus ? row.bonus_qty
        : modality === 'tester' && detected ? (row.sale_qty || row.bonus_qty) : row.sale_qty;
      if (payot && qty < payotTesterRatio) return [];
      if (!qty && !row.input_errors.length) return [];
      return [{id: crypto.randomUUID(), row:row.row, description:row.description, ean:row.ean,
        source_code:row.source_code, supplied_target:row.target_code || '', target_code:'',
        ...(row.pendencia_catalogo_payot ? {pendencia_catalogo_payot:row.pendencia_catalogo_payot} : {}),
        ...(row.codigo_erp_por_ean_na_planilha ? {codigo_erp_por_ean_na_planilha:true} : {}),
        ...(row.descricao_provador_por_ean ? {descricao_provador_por_ean:row.descricao_provador_por_ean} : {}),
        ...(payot ? {provador_payot:true} : {}),
        ...('permite_provador' in row ? {permite_provador:row.permite_provador} : {}),
        ...(row.dados_origem ? {dados_origem:{...row.dados_origem}} : {}),
        source_qty:qty, qty, input_errors:row.input_errors, issues:[]}];
    });
    if (!items.length) return [];
    if (parsed.leitura) items[0].dados_origem = {...items[0].dados_origem,documento:parsed.leitura};
    return [{...header, reference, filename:clean(filename), supplier, modality, items, is_demo:false,
      ...(modality === 'bonus' && bonusType ? {bonus_type:bonusType} : {}),
      external_ref:'', execution_mode:'', submission_started:false, attempts:0, stage:'', created_at:now(), updated_at:now()}];
  });
}
export function addEvent(order, message, level = 'info') {
  const updated_at = now();
  return {...order, updated_at, events:[{ message, level, created_at:updated_at }, ...(order.events || [])].slice(0, 25)};
}
export function orderErpDraft(order) {
  return order.events?.find(event => event.erp_draft?.attempt === (order.attempts ?? 0))?.erp_draft;
}
export async function digest(value) {
  const bytes = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(value));
  return [...new Uint8Array(bytes)].map(byte => byte.toString(16).padStart(2, '0')).join('');
}
export function csvReport(orders) {
  const headers = ['Pedido','Referencia','Cliente','CNPJ','Destino','Modalidade','Status','Numero destino','Modo','Atualizado'];
  const keys = ['number','reference','client_name','cnpj','destination','modality','status','external_ref','execution_mode','updated_at'];
  const quote = cell => {
    const value = String(cell ?? '');
    const unsafe = /^[\t\r\n]|^[\s\p{Cf}]*[=+@\-＝＋－＠]/u.test(value);
    const safe = unsafe ? `'${value}` : value;
    return `"${safe.replaceAll('"', '""')}"`;
  };
  const rows = orders.filter(order => order.status !== 'cancelled').map(order =>
    keys.map(key => key === 'status' && order.status === 'confirmed' && orderErpDraft(order)?.omitted?.length
      ? 'Envio parcial' : order[key]));
  return '\ufeff' + [headers, ...rows].map(row => row.map(quote).join(';')).join('\r\n');
}
