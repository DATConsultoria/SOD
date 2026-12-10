import re
import unicodedata

NOMES = ['Payot','Br Brand','Belliz','Interbrilho','Volk','Hidramais','Braskim']
CAMPOS = {'descricao':'description','ean':'ean','codigo_origem':'source_code','codigo_erp':'target_code','quantidade':'sale_qty','bonificacao':'bonus_qty'}

def normal(value):
    return re.sub('[^a-z0-9]','',unicodedata.normalize('NFKD',str(value or '')).lower())

def slug(value):
    return re.sub('[^a-z0-9]+','-',unicodedata.normalize('NFKD',value).encode('ascii','ignore').decode().lower()).strip('-')

def listar_empresas(settings):
    entries = [{'id':slug(nome),'nome':nome,'fornecedor':nome.upper(),'leitor':'payot' if nome=='Payot' else 'colunas','aba':'','linha_cabecalho':0,'colunas':{}} for nome in NOMES]
    for entry in settings.get('empresas_leitura',[]):
        entry = {**entry,'leitor':'payot' if entry['id']=='payot' else 'colunas','leitura_automatica':entry.get('leitura_automatica') is True}
        index = next((i for i,current in enumerate(entries) if current['id']==entry['id']),None)
        if index is None:entries.append(entry)
        else:entries[index]=entry
    return entries

def salvar_empresa(settings,data):
    companies = listar_empresas(settings)
    nome = ' '.join(str(data.get('nome','')).split())
    if not 2<=len(nome)<=40 or not normal(nome):raise ValueError('Informe um nome de representação de 2 a 40 caracteres.')
    current = next((entry for entry in companies if entry['id']==data.get('id')),None)
    if data.get('id') and not current:raise ValueError('Representação não encontrada.')
    if any(normal(entry['nome'])==normal(nome) and entry['id']!=(current or {}).get('id') for entry in companies):raise ValueError('Esta representação já está cadastrada. Selecione-a para configurar a leitura.')
    if data.get('leitor') is not None and data['leitor'] not in ('payot','colunas'):raise ValueError('Perfil de leitura inválido.')
    try:
        line = int(data.get('linha_cabecalho') or 0)
        if str(data.get('linha_cabecalho') or 0)!=str(line) or not 0<=line<=100:raise ValueError()
    except (TypeError,ValueError):raise ValueError('Use uma linha de cabeçalho de 1 a 100 ou deixe vazia para identificar automaticamente.')
    colunas = {}
    for field in CAMPOS:
        value = str(data.get('colunas',{}).get(field,'')).strip()
        if len(value)>100:raise ValueError('O nome de uma coluna deve ter até 100 caracteres.')
        if value:colunas[field]=value
    aba = str(data.get('aba','')).strip()
    if len(aba)>80:raise ValueError('O nome da aba deve ter até 80 caracteres.')
    company = {'id':current['id'] if current else slug(nome),'nome':nome,'fornecedor':current['fornecedor'] if current else nome.upper(),
               'leitor':'payot' if current and current['id']=='payot' else 'colunas','aba':aba,'linha_cabecalho':line,'colunas':colunas,
               'leitura_automatica':data['leitura_automatica'] is True if 'leitura_automatica' in data else (current or {}).get('leitura_automatica') is True}
    if any(entry['id']==company['id'] and entry['id']!=(current or {}).get('id') for entry in companies):raise ValueError('Use outro nome para esta representação.')
    overrides = [entry for entry in settings.get('empresas_leitura',[]) if entry['id']!=company['id']]+[company]
    if len(overrides)>100:raise ValueError('Limite de 100 perfis de representação.')
    return company,overrides

def selecionar_empresa(settings,identifier):
    if not identifier:return None
    company = next((entry for entry in listar_empresas(settings) if entry['id']==identifier),None)
    if not company:raise ValueError('Selecione uma representação cadastrada antes de importar.')
    return company

def mapear_perfil(headers,columns,profile,equivalent_headers=None):
    result = dict(columns or {})
    for name,value in profile.get('colunas',{}).items():
        field = CAMPOS.get(name)
        if not field or field in result or not value:continue
        matches = [index for index,header in enumerate(headers) if normal(header)==normal(value)]
        equivalents = (equivalent_headers or {}).get(field,())
        if not matches and normal(value) in equivalents:
            matches = [index for index,header in enumerate(headers) if normal(header) in equivalents]
        if len(matches)!=1:
            message = f'A coluna “{value}” está repetida. Confira as colunas deste arquivo.' if matches else f'A coluna “{value}” configurada para {profile.get("nome","a empresa")} não foi encontrada. Confira o perfil ou ajuste as colunas deste arquivo.'
            raise ValueError(message,{'headers':headers,'mapping':result})
        result[field]=matches[0]
    return result

def vincular_empresa(parsed,company):
    if not company:return parsed
    supplier = parsed['metadata'].get('supplier','')
    if supplier and normal(supplier)!=normal(company['fornecedor']):raise ValueError(f'A planilha identifica {supplier}, mas a representação selecionada é {company["nome"]}. Selecione a representação correspondente ao arquivo.')
    parsed['metadata']['supplier']=company['fornecedor']
    parsed['leitura']={**parsed.get('leitura',{}),'empresa_leitura':dict(company)}
    return parsed
