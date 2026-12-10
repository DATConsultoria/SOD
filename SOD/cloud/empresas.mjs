const normal = value => String(value??'').normalize('NFKD').replace(/\p{M}/gu,'').toLowerCase().replace(/[^a-z0-9]/g,'');
const fields = {descricao:'description',ean:'ean',codigo_origem:'source_code',codigo_erp:'target_code',quantidade:'sale_qty',bonificacao:'bonus_qty'};
const slug = name => name.normalize('NFKD').replace(/\p{M}/gu,'').toLowerCase().replace(/[^a-z0-9]+/g,'-').replace(/^-|-$/g,'');

export function listCompanies(settings={}) {
  return (settings.empresas_leitura||[]).map(entry=>{
    const aliases={descricao:'description',codigo_origem:'source_code',quantidade:'qty'};
    const colunas=Object.fromEntries(Object.keys(fields).flatMap(field=>{
      const value=entry.colunas?.[field]??entry.colunas?.[aliases[field]];
      return value?[[field,value]]:[];
    }));
    return {id:entry.id,nome:entry.nome??entry.name,fornecedor:entry.fornecedor??entry.supplier,leitor:entry.id==='payot'?'payot':'colunas',
      aba:entry.aba||'',linha_cabecalho:entry.linha_cabecalho||0,colunas,leitura_automatica:entry.leitura_automatica===true};
  });
}

export function saveCompany(settings,data) {
  const companies = listCompanies(settings);
  const nome = String(data.nome??'').trim().replace(/\s+/g,' ');
  if(nome.length<2||nome.length>40||!normal(nome))throw Error('Informe um nome de representação de 2 a 40 caracteres.');
  const current = data.id ? companies.find(entry=>entry.id===data.id) : null;
  if(data.id&&!current)throw Error('Representação não encontrada.');
  if(companies.some(entry=>normal(entry.nome)===normal(nome)&&entry.id!==current?.id))throw Error('Esta representação já está cadastrada. Selecione-a para configurar a leitura.');
  if(data.leitor!=null&&!['payot','colunas'].includes(data.leitor))throw Error('Perfil de leitura inválido.');
  const linha_cabecalho = Number(data.linha_cabecalho||0);
  if(!Number.isInteger(linha_cabecalho)||linha_cabecalho<0||linha_cabecalho>100)throw Error('Use uma linha de cabeçalho de 1 a 100 ou deixe vazia para identificar automaticamente.');
  const colunas = {};
  for(const field of Object.keys(fields)) {
    const value = String(data.colunas?.[field]??'').trim();
    if(value.length>100)throw Error('O nome de uma coluna deve ter até 100 caracteres.');
    if(value)colunas[field]=value;
  }
  const aba = String(data.aba??'').trim();
  if(aba.length>80)throw Error('O nome da aba deve ter até 80 caracteres.');
  const id = current?.id||slug(nome);
  const company = {id,nome,fornecedor:current?.fornecedor||nome.toUpperCase(),leitor:id==='payot'?'payot':'colunas',aba,linha_cabecalho,colunas,
    leitura_automatica:'leitura_automatica' in data?data.leitura_automatica===true:current?.leitura_automatica===true};
  if(companies.some(entry=>entry.id===company.id&&entry.id!==current?.id))throw Error('Use outro nome para esta representação.');
  const overrides = [...(settings.empresas_leitura||[]).filter(entry=>entry.id!==company.id),company];
  if(overrides.length>100)throw Error('Limite de 100 perfis de representação.');
  return {company,overrides};
}

export function selectedCompany(settings,id) {
  if(!id)return null;
  const company = listCompanies(settings).find(entry=>entry.id===id);
  if(!company)throw Error('Selecione uma representação cadastrada antes de importar.');
  return company;
}

export function profileMapping(headers,columns={},profile={},equivalentHeaders={}) {
  const result = {...columns};
  for(const [name,value] of Object.entries(profile.colunas||{})) {
    const field = fields[name];
    if(!field||field in result||!value)continue;
    let matches = headers.flatMap((header,index)=>normal(header)===normal(value)?[index]:[]);
    const equivalents = equivalentHeaders[field];
    if (!matches.length && equivalents?.includes(normal(value))) {
      matches = headers.flatMap((header,index)=>equivalents.includes(normal(header))?[index]:[]);
    }
    if(matches.length!==1) {
      const error = Error(matches.length ? `A coluna “${value}” está repetida. Confira as colunas deste arquivo.` : `A coluna “${value}” configurada para ${profile.nome||'a empresa'} não foi encontrada. Confira o perfil ou ajuste as colunas deste arquivo.`);
      error.details={headers,mapping:result};throw error;
    }
    result[field]=matches[0];
  }
  return result;
}

export function bindCompany(parsed,company) {
  if(!company)return parsed;
  const supplier = parsed.metadata.supplier||'';
  if(supplier&&normal(supplier)!==normal(company.fornecedor))throw Error(`A planilha identifica ${supplier}, mas a representação selecionada é ${company.nome}. Selecione a representação correspondente ao arquivo.`);
  parsed.metadata.supplier=company.fornecedor;
  parsed.leitura={...parsed.leitura,empresa_leitura:{...company}};
  return parsed;
}
