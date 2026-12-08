import csv
import io
import json
from pathlib import Path
import re
import unicodedata
import zipfile
from datetime import date,datetime
from .documento import ler_cabecalho

REGRAS=json.loads((Path(__file__).resolve().parents[1]/'config/leitura-colunas.json').read_text(encoding='utf-8'))
CODIGOS=['codigo_erp','codigo_origem','ean']
ROTULOS={'descricao':'descrição do produto','quantidade':'quantidade do pedido','ean':'EAN','codigo_erp':'código no ERP','codigo_origem':'código de origem','bonificacao':'quantidade de bonificação'}

def texto(value):return str(value if value is not None else '').strip()
def normal(value):return re.sub('[^a-z0-9]','',unicodedata.normalize('NFKD',texto(value)).lower())
def positivo(value):
    try:
        number=float(texto(value).replace(',','.'))
        return number.is_integer() and 0<number<=1000000
    except (ValueError,OverflowError):return False
def celula(row,index):return row[index] if index is not None and index<len(row) else ''

def ler_tabelas(filename,raw,company=None):
    if len(raw)>12*1024*1024:raise ValueError('O arquivo deve ter até 12 MB.')
    if filename.lower().endswith('.xlsx'):
        from openpyxl import load_workbook
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            if sum(item.file_size for item in archive.infolist())>60*1024*1024:raise ValueError('A planilha descompactada excede o limite de 60 MB.')
        workbook=load_workbook(io.BytesIO(raw),read_only=True,data_only=True,keep_links=False)
        try:
            sheets=[]
            for sheet in workbook.worksheets:
                if sheet.max_row and sheet.max_row>10010 or sheet.max_column and sheet.max_column>100:raise ValueError('Limite de 10.000 linhas e 100 colunas.')
                rows=[]
                for row in sheet.iter_rows(values_only=True):
                    rows.append([value.date().isoformat() if isinstance(value,datetime) else value.isoformat() if isinstance(value,date)
                        else str(int(value)) if isinstance(value,float) and value.is_integer() else texto(value) for value in row])
                sheets.append((sheet.title,rows))
            return sheets
        finally:workbook.close()
    if not filename.lower().endswith('.csv'):raise ValueError('Selecione um arquivo XLSX ou CSV.')
    try:text=raw.decode('utf-8-sig')
    except UnicodeDecodeError:text=raw.decode('cp1252')
    known={value for values in REGRAS.values() for value in values}|{normal(value) for value in (company or {}).get('colunas',{}).values()}
    candidates=[]
    for separator in [';',',','\t']:
        try:
            rows=list(csv.reader(io.StringIO(text),delimiter=separator,strict=True))
            if len(rows)>10010 or any(len(row)>100 for row in rows):continue
            score=max([sum(normal(value) in known for value in row) for row in rows[:100]] or [0])*1000+sum(len(row)>1 for row in rows[:100])
            candidates.append((score,rows))
        except csv.Error:pass
    if not candidates:raise ValueError('Não foi possível ler o CSV. Confira as aspas e os separadores do arquivo.')
    return [('',max(candidates,key=lambda entry:entry[0])[1])]

def candidato(name,rows,line,company,filename):
    raw=rows[line]
    headers=[texto(value) or f'Coluna {index+1}' for index,value in enumerate(raw)]
    mapping,ambiguous={},[]
    for field,aliases in REGRAS.items():
        matches=[index for index,value in enumerate(raw) if normal(value) in aliases]
        learned=company.get('colunas',{}).get(field)
        if learned:
            exact=[index for index,value in enumerate(raw) if normal(value)==normal(learned)]
            matches=list(dict.fromkeys(matches+exact))
        if field=='descricao' and any(normal(raw[index])!='item' for index in matches):matches=[index for index in matches if normal(raw[index])!='item']
        if len(matches)==1:mapping[field]=matches[0]
        elif len(matches)>1:ambiguous.append(field)
    keys=[normal(value) for value in raw]
    if company['id']=='payot' and (set(['cod','descricao','qtde','desc','tabela','total']).issubset(keys) or set(['codigo','descricao','ean13','quant','ncm','icms']).issubset(keys)):
        mapping['codigo_erp']=keys.index('cod' if 'cod' in keys else 'codigo');mapping.pop('codigo_origem',None)
        if 'ean' not in mapping and len(keys)>1 and not keys[1]:
            values=[re.sub(r'[\s.-]','',texto(celula(row,1))) for row in rows[line+1:] if texto(celula(row,0)) and texto(celula(row,mapping.get('descricao'))) and texto(celula(row,1))]
            if any(re.fullmatch(r'\d{13}',value) for value in values) and all(re.fullmatch(r'(\d{8}|\d{12,14})',value) for value in values):mapping['ean']=1
    if company['id']=='payot' and 'codigo_erp' not in mapping and 'ean' in mapping and 'quantidade' in mapping:
        blanks=[]
        for index,value in enumerate(raw):
            if texto(value) or not mapping['ean']<index<mapping['quantidade']:continue
            values=[texto(celula(row,index)) for row in rows[line+1:] if texto(celula(row,index))]
            if any(re.fullmatch(r'\d{4,8}',value) for value in values) and all(re.fullmatch(r'(\d{4,8}|#N/D|#N/A|#REF!|#VALOR!)',value,re.I) for value in values):blanks.append(index)
        if len(blanks)==1:mapping['codigo_erp']=blanks[0]
    if not ('descricao' in mapping or 'descricao' in ambiguous) or not ('quantidade' in mapping or 'quantidade' in ambiguous):return None
    codes=[field for field in CODIGOS if field in mapping]
    missing=[]
    if 'descricao' not in mapping:missing.append('descrição do produto')
    if 'quantidade' not in mapping:missing.append('quantidade do pedido')
    if not codes:missing.append('código do produto ou EAN')
    if len(set(mapping.values()))!=len(mapping):missing.append('colunas distintas para cada informação')
    signature=[normal(value) for value in raw]
    items=[row for row in rows[line+1:] if [normal(value) for value in row]!=signature and texto(celula(row,mapping.get('descricao'))) and any(texto(celula(row,mapping[field])) for field in codes)]
    ordered=[row for row in items if positivo(celula(row,mapping.get('quantidade'))) or positivo(celula(row,mapping.get('bonificacao')))]
    supplier=ler_cabecalho(rows[:line],filename)['fornecedor_identificado']
    return {'sheet':name,'line':line,'headers':headers,'mapping':mapping,'ambiguous':ambiguous,'missing':missing,
            'items':len(items),'ordered':len(ordered),'supplier':supplier,'wrong':bool(supplier and normal(supplier)!=normal(company['fornecedor']))}

def detectar_leitura(sheets,company,filename=''):
    candidates=[]
    for name,rows in sheets:
        if normal(name) in ('produtostester','produtosnaotester'):continue
        for line in range(min(100,len(rows))):
            found=candidato(name,rows,line,company,filename)
            if found:candidates.append(found)
    if not candidates:raise ValueError('Não foi possível reconhecer uma tabela de produtos com descrição e quantidade do pedido. Envie uma planilha XLSX ou CSV com os títulos das colunas.')
    own=[entry for entry in candidates if not entry['wrong']]
    if not own:raise ValueError(f'A planilha identifica {candidates[0]["supplier"]}, mas a representação selecionada é {company["nome"]}.')
    complete=[entry for entry in own if not entry['missing'] and not entry['ambiguous']]
    uncertain=[entry for entry in own if entry['missing'] or entry['ambiguous']]
    if uncertain:
        found=max(uncertain,key=lambda entry:len(entry['mapping']))
        message='Há mais de uma coluna para '+', '.join(ROTULOS[field] for field in found['ambiguous'])+'.' if found['ambiguous'] else 'Falta identificar '+', '.join(found['missing'])+'.'
        raise ValueError('A leitura não foi salva. '+message+' O sistema não escolheu uma coluna por suposição.')
    unique=[]
    for entry in complete:
        if not any(previous['sheet']==entry['sheet'] and [normal(value) for value in previous['headers']]==[normal(value) for value in entry['headers']] for previous in unique):unique.append(entry)
    with_orders=[entry for entry in unique if entry['ordered']>0]
    with_products=[entry for entry in unique if entry['items']>0]
    choices=with_orders or with_products or unique
    if len(choices)!=1:raise ValueError('A leitura não foi salva porque o arquivo contém mais de uma tabela ou aba de pedidos. Envie um arquivo com um único pedido para evitar misturar lojas ou quantidades.')
    selected=choices[0]
    if any(sum(normal(value)==normal(selected['headers'][index]) for value in selected['headers'])>1 for index in selected['mapping'].values()):raise ValueError('A leitura não foi salva porque existem títulos de coluna repetidos. As colunas precisam ter nomes distintos.')
    return {'aba':selected['sheet'],'linha_cabecalho':selected['line']+1,'colunas':{field:selected['headers'][index] for field,index in selected['mapping'].items()},'leitura_automatica':True,
            'diagnostico':{'produtos_identificados':selected['items'],'produtos_com_quantidade':selected['ordered'],'aba':selected['sheet'],'linha_cabecalho':selected['line']+1}}

def limpar_cabecalhos_repetidos(sheets,profile):
    result=[]
    for name,rows in sheets:
        if name==profile['aba']:
            index=profile['linha_cabecalho']-1
            signature=[normal(value) for value in rows[index]]
            rows=[[] if line>index and [normal(value) for value in row]==signature else row for line,row in enumerate(rows)]
        result.append((name,rows))
    return result
