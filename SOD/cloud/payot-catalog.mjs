import {barcodeDigits, clean, validCode} from './business.mjs';
import {readInputSheets, readWorkbook} from './spreadsheet.mjs';

const label = value => clean(value).normalize('NFD').replace(/\p{M}/gu, '')
  .toLowerCase().replace(/[^a-z0-9]/g, '');

export function validEan13(ean) {
  return /^[0-9]{13}$/.test(ean) && !/^0+$/.test(ean)
    && [...ean].reduce((sum, digit, index) => sum + Number(digit) * (index % 2 ? 3 : 1), 0) % 10 === 0;
}

export function analyzePayotCatalog(sheets) {
  const located = sheets.flatMap(({sheet, data}) => {
    const header = data.slice(0, 100).findIndex(row => {
      const [code, ean, description, qty, discount, price, total] = row.map(label);
      return code === 'cod' && (!ean || ['ean','ean13','codigodebarras'].includes(ean))
        && description === 'descricao' && qty === 'qtde' && discount === 'desc'
        && price === 'tabela' && total === 'total';
    });
    return header < 0 ? [] : [{sheet, data, header}];
  });
  if (located.length !== 1) throw Error('Use uma planilha Payot com uma única tabela de catálogo (CÓD, código de barras, DESCRIÇÃO, QTDE, DESC., TABELA e TOTAL).');

  const [{sheet, data, header}] = located;
  const pairs = new Map();
  let rows = 0;
  for (let index = header + 1; index < data.length; index++) {
    const [rawCode, rawEan, rawName] = data[index];
    const normal_code = clean(rawCode);
    if (!/^\d{1,60}$/.test(normal_code)) continue;
    rows++;
    const original = clean(rawEan);
    const ean = barcodeDigits(original);
    const description = clean(rawName).replace(/\s+/g, ' ');
    const key = JSON.stringify([normal_code, ean || original, label(description)]);
    if (!pairs.has(key)) pairs.set(key, {normal_code, ean, original, description, lines:[]});
    pairs.get(key).lines.push(index + 1);
  }
  if (!rows || rows > 240) throw Error('O catálogo precisa ter de 1 a 240 linhas de produtos por arquivo.');

  const entries = [...pairs.values()];
  const eanCounts = new Map(), codeCounts = new Map();
  for (const entry of entries) {
    if (!validEan13(entry.ean)) continue;
    eanCounts.set(entry.ean, (eanCounts.get(entry.ean) || 0) + 1);
    codeCounts.set(entry.normal_code, (codeCounts.get(entry.normal_code) || 0) + 1);
  }
  const issues = [], products = [];
  for (const entry of entries) {
    let reason;
    if (!validEan13(entry.ean)) reason = 'EAN-13 inválido ou ausente';
    else if (!entry.description) reason = 'Descrição ausente';
    else if (eanCounts.get(entry.ean) > 1) reason = 'EAN ligado a mais de um cadastro';
    else if (codeCounts.get(entry.normal_code) > 1) reason = 'Código Payot repetido em produtos diferentes';
    if (reason) issues.push({...entry, reason});
    else products.push(entry);
  }
  return {sheet, rows, duplicates:rows - entries.length, products, issues};
}

export async function readPayotCatalog(data) {
  if (!/\.xlsx$/i.test(data.filename || '')) throw Error('Escolha o catálogo Payot em formato XLSX.');
  return analyzePayotCatalog(await readInputSheets(data));
}

export async function readPayotCatalogFile(file) {
  if (!/\.xlsx$/i.test(file.name)) throw Error('Escolha o catálogo Payot em formato XLSX.');
  if (file.size > 12 * 1024 * 1024) throw Error('O catálogo deve ter até 12 MB.');
  return analyzePayotCatalog(await readWorkbook(file));
}

export function savedPayotProducts(products) {
  return products.filter(product => product.supplier === 'PAYOT' && validEan13(barcodeDigits(product.ean))
    && validCode(product.normal_code));
}

export function reconcilePayotOrders(orders, saved, catalog = null) {
  const savedByEan = new Map(), itemsByEan = new Map(), eansByCode = new Map();
  for (const entry of savedPayotProducts(saved)) {
    const ean = barcodeDigits(entry.ean);
    const codes = savedByEan.get(ean) || new Map();
    codes.set(entry.normal_code.toUpperCase(), entry);
    savedByEan.set(ean, codes);
  }
  for (const entry of catalog?.products ?? [...savedByEan.values()].flatMap(codes => [...codes.values()])) {
    const ean = barcodeDigits(entry.ean), code = entry.normal_code.toUpperCase();
    itemsByEan.set(ean, entry);
    const eans = eansByCode.get(code) || new Set();
    eans.add(ean);
    eansByCode.set(code, eans);
  }
  const catalogIssues = new Map((catalog?.issues || []).map(issue => [issue.ean, issue.reason]));
  return orders.map(order => ({...order, payot: true, items:order.items.map(item => {
    const ean = barcodeDigits(item.ean);
    const match = itemsByEan.get(ean);
    const registered = savedByEan.get(ean);
    let issue;
    if (!validEan13(ean)) issue = 'O código de barras do PDF não é um EAN-13 válido.';
    else if (catalogIssues.has(ean)) issue = catalogIssues.get(ean);
    else if (!match) issue = 'EAN não encontrado no catálogo Payot.';
    else if (registered && (registered.size > 1 || !registered.has(match.normal_code.toUpperCase()))) {
      issue = 'O EAN tem outro código Payot no cadastro do SOD.';
    } else if (eansByCode.get(match.normal_code.toUpperCase()).size !== 1) {
      issue = 'O código Payot está associado a mais de um EAN.';
    }
    return issue ? {...item, payotIssue:issue} : {...item, payotCode:match.normal_code, payotDescription:match.description || ''};
  })}));
}
