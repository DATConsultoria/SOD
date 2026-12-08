const suppliers = ['PAYOT','BR BRAND','BELLIZ','INTERBRILHO','VOLK','HIDRAMAIS','BRASKIM'];
const fields = {
  'Cliente':['cliente','nomecliente','nomedocliente','razaosocial'],
  'CNPJ':['cnpj','cnpjdocliente'], 'Fornecedor':['fornecedor','marca'],
  'Endereço':['endereco','enderecocliente','enderecodocliente'], 'Complemento':['complemento'],
  'Cidade':['cidade','municipio'], 'UF':['uf','estado'], 'CEP':['cep'],
  'Inscrição estadual':['inscricaoestadual','increstadual','inscestadual','ie'],
  'Telefone':['telefone','fone','celular'], 'E-mail':['email','emails'],
  'Contato':['contato','contatoloja','contatodaloja'], 'Representante':['representante','vendedor'],
  'Prazo de pagamento':['prazo','prazodepagamento','condicaodepagamento','condicaopagamento'],
  'Frete':['frete','tipofrete'], 'Data do pedido':['datapedido','datadopedido'],
  'Data de entrega':['dataentrega','datadeentrega'], 'Data':['data'],
  'Referência do pedido':['referenciadopedido','referenciapedido','numerodopedido'],
  'Destino':['destino','lojadestino','lojafisicadedestino'],
  'Código do cliente':['codigodoclientenoerp','codigodoclientenototvs','codigodocliente','codigocliente','coddocliente','codcliente','codigoclienteerp','codclienteerp'],
  'Loja cadastral':['lojacadastral','lojacadastralnoerp','lojacadastralnototvs'],
  'Observações':['obs','observacao','observacoes','observacaoparaanota','mensagemparanota'],
};
const text = value => value instanceof Date ? value.toISOString().slice(0,10) : String(value ?? '').trim();
const key = value => text(value).normalize('NFKD').toLowerCase().replace(/[^a-z0-9]/g,'');
const field = value => Object.keys(fields).find(name => fields[name].includes(key(text(value).split(':')[0])));
export const isCnpjLabel = value => field(value) === 'CNPJ';
export function cellAddress(column,row) {
  let name = '';
  for (let number = column + 1; number > 0; number = Math.floor((number - 1) / 26)) {
    name = String.fromCharCode(65 + (number - 1) % 26) + name;
  }
  return name + row;
}
function brands(value) {
  const words = text(value).normalize('NFKD').toUpperCase().replace(/[^A-Z0-9]+/g,' ').trim();
  return suppliers.filter(supplier => ` ${words} `.includes(` ${supplier} `));
}
export function readDocumentHeader(rows, filename='') {
  const campos = [], celulas = [], titles = [], avisos = [];
  const ignoredCells = new Set();
  for (const [rowIndex,row] of rows.entries()) {
    for (const [column,cell] of row.entries()) {
      const value = text(cell);
      if (!value) continue;
      const address = cellAddress(column,rowIndex + 1);
      celulas.push({celula:address,valor:value});
      if (/\b(formul[aá]rio|pedido|marca|fornecedor)\b/i.test(value) || suppliers.includes(value.toUpperCase())) {
        titles.push(...brands(value).map(supplier => ({valor:supplier,celula:address,texto:value})));
      }
      const name = field(value);
      if (name) {
        const [, ...inline] = value.split(':');
        let answer = inline.join(':').trim(), source = address;
        if (!answer) {
          for (let next = column + 1; next < row.length; next++) {
            const candidate = text(row[next]);
            if (!candidate) continue;
            if (field(candidate) || key(candidate).startsWith('operacaologistica')) break;
            answer = candidate;
            source = cellAddress(next,rowIndex + 1);
            break;
          }
        }
        if (name === 'CNPJ') {
          ignoredCells.add(address);
          ignoredCells.add(source);
          continue;
        }
        campos.push({campo:name,valor:answer,celula:source,rotulo:address});
      } else if (/[^\s;]+@[^\s;]+\.[^\s;]+/.test(value)) {
        campos.push({campo:'E-mail',valor:value,celula:address,rotulo:address});
      }
    }
  }
  const explicit = campos.filter(item => item.campo === 'Fornecedor' && item.valor);
  let candidates = new Set(explicit.flatMap(item => brands(item.valor)));
  if (!candidates.size) candidates = new Set(titles.map(item => item.valor));
  let origin = explicit[0]?.celula || titles[0]?.celula || '';
  if (!candidates.size) {
    candidates = new Set(brands(filename));
    if (candidates.size) origin = 'Nome do arquivo';
  }
  if (candidates.size > 1) avisos.push('O documento menciona fornecedores diferentes. Confira o fornecedor do pedido.');
  const supplier = candidates.size === 1 ? [...candidates][0] : '';
  return {campos,celulas:celulas.filter(cell => !ignoredCells.has(cell.celula)),fornecedor_identificado:supplier,origem_fornecedor:supplier ? origin : '',avisos};
}
