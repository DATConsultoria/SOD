import {barcodeDigits, clean, validCode} from './business.mjs';
import {readInputSheets, readWorkbook} from './spreadsheet.mjs';

const label = value => clean(value).normalize('NFD').replace(/\p{M}/gu, '')
  .toLowerCase().replace(/[^a-z0-9]/g, '');

export function validEan13(ean) {
  return /^[0-9]{13}$/.test(ean) && !/^0+$/.test(ean)
    && [...ean].reduce((sum, digit, index) => sum + Number(digit) * (index % 2 ? 3 : 1), 0) % 10 === 0;
}

const payotCodeLabels = ['codigopayot', 'codpayot', 'codigoerp', 'codtotvs', 'codigototvs'];
const codeLabels = ['cod', 'codigo', 'codproduto', 'codigoproduto', 'codigodoproduto', 'referencia', 'sku'];
const eanLabels = ['ean', 'ean13', 'gtin', 'gtin13', 'codbarras', 'codbarra', 'codigobarras',
  'codigodebarras', 'codigodebarra', 'barras', 'codigoean', 'eanproduto', 'eanvenda'];
const descriptionLabels = ['descricao', 'produto', 'descricaoproduto', 'descricaodoproduto',
  'nomedoproduto', 'nomeproduto', 'descricaopayot', 'descricaonatabelapayot'];

function catalogColumns(row) {
  const headers = row.map(label);
  const find = labels => headers.flatMap((value, index) => labels.includes(value) ? [index] : []);
  const dedicatedCodes = find(payotCodeLabels);
  const codes = dedicatedCodes.length ? dedicatedCodes : find(codeLabels);
  const eans = find(eanLabels);
  const descriptions = find(descriptionLabels);
  if (codes.length !== 1 || descriptions.length !== 1) return null;
  const [code] = codes, [description] = descriptions;
  if (eans.length === 1) return {code, ean:eans[0], description};
  // Alguns catálogos Payot deixam em branco o cabeçalho da coluna de barras.
  if (!eans.length && code + 2 === description && !headers[code + 1]
      && find(['qtde', 'qtd', 'quantidade']).length && find(['tabela', 'total']).length) {
    return {code, ean:code + 1, description};
  }
  return null;
}

export function analyzePayotCatalog(sheets) {
  const pairs = new Map();
  const catalogSheets = [];
  let rows = 0;
  for (const {sheet, data} of sheets) {
    let columns;
    for (const [index, row] of data.entries()) {
      const header = catalogColumns(row);
      if (header) {
        if (!columns) catalogSheets.push(sheet);
        columns = header;
        continue;
      }
      if (!columns) continue;
      const normal_code = clean(row[columns.code]);
      const original = clean(row[columns.ean]);
      const ean = barcodeDigits(original);
      const description = clean(row[columns.description]).replace(/\s+/g, ' ');
      if (!validCode(normal_code) || (!/^\d+$/.test(normal_code) && !ean)) continue;
      rows++;
      const key = JSON.stringify([normal_code, ean || original]);
      const entry = pairs.get(key) || {normal_code, ean, original, description, lines:[], sheet};
      if (!entry.description) entry.description = description;
      entry.lines.push(index + 1);
      pairs.set(key, entry);
    }
  }
  if (!catalogSheets.length) throw Error('A planilha Payot precisa ter colunas de código do produto, EAN ou código de barras e descrição.');
  if (!rows) throw Error('A planilha Payot não contém linhas de produtos.');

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
  return {sheet:catalogSheets.join(', '), rows, duplicates:rows - entries.length, products, issues};
}

export async function readPayotCatalog(data) {
  if (!/\.xlsx$/i.test(data.filename || '')) throw Error('Escolha o catálogo Payot em formato XLSX.');
  const catalog = analyzePayotCatalog(await readInputSheets(data));
  if (catalog.rows > 240) {
    throw Error('Cadastro em lote limitado a 240 linhas por arquivo. Para conferir um PDF, use a planilha completa no conversor.');
  }
  return catalog;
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
  const byEan = new Map(), byCode = new Map(), byDescription = new Map();
  // A planilha selecionada representa o catálogo desta conferência.
  // Um produto retirado dela não deve voltar pelo cadastro anterior.
  for (const entry of catalog ? catalog.products : savedPayotProducts(saved)) {
    const ean = barcodeDigits(entry.ean);
    const code = entry.normal_code.toUpperCase();
    const codes = byEan.get(ean) || new Map();
    codes.set(code, entry);
    byEan.set(ean, codes);
    const eans = byCode.get(code) || new Map();
    eans.set(ean,entry);
    byCode.set(code,eans);
    const description = label(entry.description);
    if (description) {
      const matches = byDescription.get(description) || new Map();
      matches.set(JSON.stringify([code,ean]),entry);
      byDescription.set(description,matches);
    }
  }
  const catalogIssues = new Map((catalog?.issues || []).map(issue => [issue.ean, issue.reason]));
  return orders.map(order => ({...order, payot: true, items:order.items.map(item => {
    const {payotCode, payotDescription, payotIssue, payotMatch, ...source} = item;
    const ean = barcodeDigits(item.ean);
    const codes = byEan.get(ean);
    if (order.spreadsheet) {
      const explicit = byCode.get(clean(payotCode).toUpperCase());
      const named = byDescription.get(label(item.description));
      const routes = [[explicit,'código'],[codes,'EAN'],[named,'nome']];
      const [matches, method] = routes.find(([options]) => options?.size) || [];
      let issue = catalogIssues.get(ean);
      if (!issue && (matches?.size > 1 || codes?.size > 1 ||
          explicit?.size === 1 && codes?.size === 1 && explicit.values().next().value !== codes.values().next().value)) {
        issue = 'Os dados identificam mais de um produto no catálogo Payot.';
      }
      if (!issue && !matches) issue = 'Produto não encontrado pelo código, EAN ou nome no catálogo Payot.';
      if (issue) return {...source,payotIssue:issue};
      const match = matches.values().next().value;
      if (byCode.get(match.normal_code.toUpperCase()).size !== 1) {
        return {...source,payotIssue:'O código Payot está associado a mais de um EAN.'};
      }
      return {...source, ean:match.ean, ...(ean && ean !== match.ean ? {sourceEan:ean} : {}),
        payotCode:match.normal_code,payotDescription:match.description || '',payotMatch:method};
    }
    const match = codes?.values().next().value;
    let issue;
    if (!validEan13(ean)) issue = 'O código de barras do PDF não é um EAN-13 válido.';
    else if (catalogIssues.has(ean)) issue = catalogIssues.get(ean);
    else if (!match) issue = 'EAN não encontrado no catálogo Payot.';
    else if (codes.size > 1) {
      issue = 'O EAN tem mais de um código Payot no cadastro do SOD.';
    } else if (byCode.get(match.normal_code.toUpperCase()).size !== 1) {
      issue = 'O código Payot está associado a mais de um EAN.';
    }
    return issue ? {...source, payotIssue:issue} : {...source, payotCode:match.normal_code, payotDescription:match.description || ''};
  })}));
}
