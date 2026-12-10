import csv
import io
import math
import re
import unicodedata
import zipfile
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from zoneinfo import ZoneInfo

from .documento import celula, ler_cabecalho, rotulo_cnpj
from .empresas import mapear_perfil


def clean(value):
    return '' if value is None else str(value).strip()


def digits(value):
    return re.sub(r'\D', '', clean(value))


def identifier(value):
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return clean(value)


def normalized(value):
    value = unicodedata.normalize('NFKD', clean(value))
    return re.sub(r'[^a-z0-9]', '', ''.join(c for c in value if not unicodedata.combining(c)).lower())


def is_tester(item):
    return any(clean(item.get(field)).upper().startswith('PV')
               for field in ('description', 'descricao_provador_por_ean'))


PAYOT_TESTER_RATIO = 6
DEFAULT_PAYOT_BONUS_TYPE = 'B2'


def payot_bonus_type(value):
    if value is None or value == '':
        return DEFAULT_PAYOT_BONUS_TYPE
    if not isinstance(value, str) or not re.fullmatch(r'B(?:[1-9]|10)', value):
        raise ValueError('Selecione um tipo de bonificação válido.')
    return value


def payot_tester_code(code):
    if not isinstance(code, str) or not re.fullmatch(r'[a-zA-Z0-9._ /-]{1,60}', code):
        return ''
    first = re.search('[0-9]', code)
    if not first:
        return ''
    candidate = code[:first.start()] + str(int(first[0]) + 1) + code[first.end():]
    return candidate if len(candidate) <= 60 else ''


def generated_payot_tester(order, item):
    return (order.get('supplier') == 'PAYOT' and order.get('modality') == 'tester'
            and item.get('provador_payot') is True and not is_tester(item))


def product_name(value):
    return normalized(re.sub(r'^PV[\s_/-]*', '', clean(value), flags=re.IGNORECASE))


def valid_cnpj(value):
    value = digits(value)
    if len(value) != 14 or len(set(value)) == 1:
        return False
    for length, weights in [(12, [5,4,3,2,9,8,7,6,5,4,3,2]), (13, [6,5,4,3,2,9,8,7,6,5,4,3,2])]:
        remainder = sum(int(n)*w for n,w in zip(value[:length], weights)) % 11
        if int(value[length]) != (0 if remainder < 2 else 11-remainder):
            return False
    return True


def quantity(value):
    value = clean(value)
    if not value:
        return 0
    try:
        amount = Decimal(value.replace(' ', '').replace(',', '.'))
        if not amount.is_finite() or amount < 0 or amount != amount.to_integral_value() or amount > 1000000:
            raise ValueError()
        return int(amount)
    except (InvalidOperation, ValueError):
        raise ValueError(f'Quantidade inválida: {value[:40]}. Use um inteiro de 0 a 1.000.000.')


ALIASES = {
    'description': ['descricao', 'descricaoproduto', 'produto', 'nome', 'description'],
    'ean': ['ean', 'ean13', 'eanvenda', 'codigobarras', 'codigodebarras', 'gtin'],
    'source_code': ['codproduto', 'cod', 'codigo', 'codigoproduto', 'codigoorigem', 'codigodeorigem', 'sku'],
    'target_code': ['codigoerp', 'codigodoprodutonoerp', 'codigototvs', 'codtotvs', 'codigodestino', 'codigoprotheus', 'codigopayot'],
    'sale_qty': ['qtdvd', 'qtdvenda', 'quantidade', 'quantidadevenda', 'qtd', 'quant', 'qtde', 'qtpedida'],
    'bonus_qty': ['qtdbnf', 'qtdbonificacao', 'quantidadebonificacao', 'bonificacao'],
}


def metadata_value(field, value):
    value = clean(value)
    if field == 'supplier':
        return value.upper()
    if field in ('delivery_date', 'order_date'):
        return re.sub(r'^(\d{1,2})[/-](\d{1,2})[/-](\d{4})$',
                      lambda match: f'{match[3]}-{int(match[2]):02}-{int(match[1]):02}', value)
    return value


def form_metadata(rows, leitura=None):
    fields = {'Cliente':'client_name', 'Fornecedor':'supplier', 'Destino':'destination',
              'Código do cliente':'client_code', 'Loja cadastral':'client_shop',
              'Data de entrega':'delivery_date', 'Data':'delivery_date', 'Data do pedido':'order_date',
              'Referência do pedido':'reference', 'Observações':'note'}
    metadata = {}
    for item in (leitura or ler_cabecalho(rows))['campos']:
        field = fields.get(item['campo'])
        if not field or not item['valor']:
            continue
        value = metadata_value(field, item['valor'])
        if metadata.get(field) and metadata[field] != value:
            raise ValueError(f'O campo “{item["campo"]}” contém informações diferentes no cabeçalho.')
        metadata[field] = value
    logistics = [clean(cell) for row in rows for cell in row if
                 normalized(cell).startswith('operacaologistica')]
    if logistics:
        metadata['note'] = '\n'.join(dict.fromkeys([*logistics, metadata.get('note', '')])).strip()
    return metadata

ORDER_COLUMNS = {
    'reference': ['referenciadopedido', 'referenciapedido', 'numerodopedido'],
    'client_name': ['nomedocliente', 'nomecliente', 'cliente', 'razaosocial'],
    'destination': ['lojafisicadedestino', 'lojadestino', 'destino'],
    'client_code': ['codigodoclientenoerp', 'codigodoclientenototvs', 'codigodocliente', 'codigocliente'],
    'client_shop': ['lojacadastral', 'lojacadastralnoerp', 'lojacadastralnototvs'],
    'delivery_date': ['datadeentrega', 'dataentrega'],
    'order_date': ['datapedido', 'datadopedido'],
    'supplier': ['fornecedor'],
    'note': ['observacao', 'observacaoparaanota', 'mensagemparanota', 'obs'],
}


def consecutive_orders(rows, headers, items, header_index):
    keys = [normalized(header) for header in headers]
    def locate(names):
        return next((index for index,key in enumerate(keys) if key in names), None)
    ref = locate(['pedido','numerodopedido','numeropedido'])
    customer = locate(['clienteempresa','cliente','nomedocliente'])
    tax_id = locate(['cnpjdocliente','cnpjcliente','cnpj'])
    if ref is None or customer is None:
        return []
    references = [column for column, key in enumerate(keys) if key in ('referenciadopedido','referenciapedido')]
    def value_at(row,column):
        return clean(row[column]) if column is not None and column < len(row) else ''
    def reference_at(row):
        return value_at(row,ref) or (value_at(row,references[0]) if len(references)==1 else '')
    city, uf, date = locate(['cidade','municipio']), locate(['uf','estado']), locate(['data','datadopedido','datapedido'])
    delivery = locate(['dataentrega','datadeentrega'])
    source_rows = [rows[item['row']-1] for item in items]
    def customer_at(row): return value_at(row,customer)
    def distinct(read): return {normalized(value) for row in source_rows if (value := read(row))}
    identified = all(reference_at(row) and customer_at(row) for row in source_rows)
    if not identified and len(distinct(reference_at)) <= 1 and len(distinct(customer_at)) <= 1:
        return []
    groups, seen = [], set()
    for item in items:
        row = rows[item['row'] - 1]
        def value(column): return value_at(row,column)
        reference, client_name, raw_cnpj = reference_at(row), customer_at(row), value(tax_id)
        cnpj = digits(raw_cnpj)
        if not reference or not client_name:
            raise ValueError(f'Linha {item["row"]}: informe o número do pedido e o nome do cliente para separar os pedidos.')
        key = (reference.upper(),normalized(client_name))
        if not groups or groups[-1]['_key'] != key:
            if key in seen:
                raise ValueError(f'O pedido {reference} do mesmo cliente aparece em blocos separados. Reúna as linhas antes de importar.')
            seen.add(key)
            groups.append({'_key':key,'reference':reference,'client_name':client_name,'cnpj':cnpj,
                           'destination':' - '.join(filter(None,[value(city),value(uf)])),
                           'order_date':metadata_value('order_date',value(date)),
                           'delivery_date':metadata_value('delivery_date',value(delivery)), 'rows':[]})
        elif delivery is not None and groups[-1]['delivery_date'] != metadata_value('delivery_date',value(delivery)):
            raise ValueError(f'Linha {item["row"]}: a data de entrega mudou dentro do pedido {reference}.')
        groups[-1]['rows'].append(item['row'])
    return [{k:v for k,v in group.items() if k != '_key'} for group in groups]


def header_row(rows,profile=None):
    profile = profile or {}
    columns = profile.get('colunas',{})
    descriptions = set(ALIASES['description'])
    quantities = set(ALIASES['sale_qty'])
    if columns.get('descricao'):descriptions.add(normalized(columns['descricao']))
    if columns.get('quantidade'):quantities.add(normalized(columns['quantidade']))
    for index, row in enumerate(rows[:40]):
        keys = {normalized(cell) for cell in row}
        if keys.intersection(descriptions) and keys.intersection(quantities):
            return index
    return None


def worksheet_rows(sheet):
    if sheet.max_row and sheet.max_row > 10010 or sheet.max_column and sheet.max_column > 100:
        raise ValueError('Limite de 10.000 linhas e 100 colunas.')
    return [[cell.date().isoformat() if isinstance(cell, datetime) else cell.isoformat() if isinstance(cell, date)
             else identifier(cell) for cell in row] for row in sheet.iter_rows(values_only=True)]


TESTER_REFERENCE_SHEETS = {'produtostester', 'produtosnaotester'}


def tester_catalogues(sheets):
    catalogues, warnings = {}, []
    for name, rows in sheets:
        key = normalized(name)
        if key not in TESTER_REFERENCE_SHEETS:
            continue
        eligible = key == 'produtostester'
        for row in rows:
            if len(row) < 4 or not clean(row[1]).isdigit() or not clean(row[3]):
                continue
            code = clean(row[1])
            previous = catalogues.get(code)
            description = clean(row[3])
            if previous and (previous[0] != eligible or product_name(previous[1]) != product_name(description)):
                warnings.append(f'O código {code} aparece com informações diferentes nas listas de provadores. Confira o cadastro.')
            if previous and previous[0] != eligible:
                catalogues[code] = (None, description)
            elif not previous:
                catalogues[code] = (eligible, description)
    return catalogues, list(dict.fromkeys(warnings))


def import_metadata(parsed, clients, filename, manual_cnpj=''):
    metadata = dict(parsed.get('metadata', {}))
    metadata.pop('cnpj', None)
    cnpj = digits(manual_cnpj)
    matches = [client for client in clients if digits(client['cnpj']) == cnpj] if valid_cnpj(cnpj) else []
    if len(matches) == 1:
        client = matches[0]
        for field, key in [('client_name', 'name'), ('client_code', 'code'),
                           ('client_shop', 'shop'), ('destination', 'destination')]:
            if not metadata.get(field) and client.get(key):
                metadata[field] = client[key]
    metadata.setdefault('reference', clean(filename).rsplit('.', 1)[0])
    metadata.setdefault('delivery_date', datetime.now(ZoneInfo('America/Fortaleza')).date().isoformat())
    return metadata


def payot_shop_table(sheets, profile, columns):
    for name, rows in sheets:
        if normalized(name) not in {'', 'pedidoporloja'}:
            continue
        for index, row in enumerate(rows[:40]):
            if not any(normalized(value) == 'codigopayot' for value in row):
                continue
            shops = [column for column, header in enumerate(row) if re.match(r'^L\s*\d+\s+\S',clean(header),re.I)]
            if not shops:
                continue
            selected = (columns or {}).get('sale_qty')
            try:
                chosen = (shops[0] if len(shops) == 1 else -1) if selected in (None,'') else int(selected)
            except (TypeError,ValueError):
                chosen = -1
            if chosen not in shops:
                headers = [clean(header) or f'Coluna {column+1}' for column, header in enumerate(row)]
                mapping = {}
                for field, aliases in ALIASES.items():
                    position = next((column for column, header in enumerate(row) if normalized(header) in aliases), None)
                    if position is not None:
                        mapping[field] = position
                raise ValueError('Escolha a coluna da loja em Quantidade de venda e aplique as colunas.',
                                 {'headers':headers,'mapping':mapping})
            return ({**profile,'aba':name,'linha_cabecalho':index+1,'colunas':{},'leitura_automatica':False},
                    {**(columns or {}),'sale_qty':chosen})
    return None


def read_spreadsheet(filename, raw, custom_mapping=None,reading_profile=None,_sheets=None):
    reading_profile = reading_profile or {}
    if reading_profile.get('leitura_automatica'):
        from .leitura_automatica import ler_tabelas,detectar_leitura,limpar_cabecalhos_repetidos
        sheets=ler_tabelas(filename,raw,reading_profile)
        shops=payot_shop_table(sheets,reading_profile,custom_mapping) if reading_profile.get('fornecedor') == 'PAYOT' else None
        if shops:
            resolved, columns = shops
            return read_spreadsheet(filename,raw,columns,resolved,sheets)
        detected=detectar_leitura(sheets,reading_profile,filename)
        resolved={**reading_profile,**detected,'leitura_automatica':False}
        parsed=read_spreadsheet(filename,raw,custom_mapping,resolved,limpar_cabecalhos_repetidos(sheets,detected))
        parsed['leitura']['configuracao_automatica']={**detected['diagnostico'],'colunas':detected['colunas']}
        return parsed
    if len(raw) > 12 * 1024 * 1024:
        raise ValueError('O arquivo deve ter até 12 MB.')
    suffix = filename.lower().rsplit('.', 1)[-1]
    sheets = []
    source_sheet = ''
    if _sheets is not None:
        sheets=_sheets
        source_sheet,rows=next((name,data) for name,data in sheets if name==reading_profile['aba'])
    elif suffix == 'xlsx':
        from openpyxl import load_workbook
        try:
            with zipfile.ZipFile(io.BytesIO(raw)) as archive:
                if sum(i.file_size for i in archive.infolist()) > 60 * 1024 * 1024:
                    raise ValueError('A planilha descompactada excede o limite de 60 MB.')
            workbook = load_workbook(io.BytesIO(raw), read_only=True, data_only=True, keep_links=False)
            try:
                sheets = [(sheet.title, worksheet_rows(sheet)) for sheet in workbook.worksheets]
                if reading_profile.get('aba'):
                    selected = next(((name,data) for name,data in sheets if name==reading_profile['aba']),None)
                    if not selected:raise ValueError(f'A aba “{reading_profile["aba"]}” configurada para {reading_profile.get("nome","a empresa")} não foi encontrada.')
                    source_sheet,rows = selected
                else:
                    order_sheets = [(name, data) for name, data in sheets if normalized(name) not in TESTER_REFERENCE_SHEETS]
                    if not order_sheets:
                        raise ValueError('O arquivo precisa ter uma aba com produtos.')
                    source_sheet, rows = next(
                        ((name, data) for name, data in order_sheets if header_row(data, reading_profile) is not None),
                        order_sheets[0],
                    )
            finally:
                workbook.close()
        except (zipfile.BadZipFile, KeyError) as exc:
            raise ValueError('Arquivo XLSX inválido.') from exc
    elif suffix == 'csv':
        try:
            text = raw.decode('utf-8-sig')
        except UnicodeDecodeError:
            text = raw.decode('cp1252')
        try:
            dialect = csv.Sniffer().sniff(text[:8000], delimiters=';,\t')
        except csv.Error:
            dialect = csv.excel
            dialect.delimiter = ';'
        rows = list(csv.reader(io.StringIO(text), dialect))
        if len(rows) > 10010 or any(len(r) > 100 for r in rows):
            raise ValueError('Limite de 10.000 linhas e 100 colunas.')
    else:
        raise ValueError('Formato não suportado. Selecione .xlsx ou .csv.')
    if _sheets is None and reading_profile.get('fornecedor') == 'PAYOT':
        tables = sheets or [(source_sheet,rows)]
        shops = payot_shop_table(tables,reading_profile,custom_mapping)
        if shops:
            resolved, columns = shops
            return read_spreadsheet(filename,raw,columns,resolved,tables)
    if not rows:
        raise ValueError('O arquivo está vazio.')
    header_index = reading_profile['linha_cabecalho']-1 if reading_profile.get('linha_cabecalho') else header_row(rows,reading_profile) or 0
    if header_index>=len(rows):raise ValueError('A linha do cabeçalho configurada não existe nesta planilha.')
    headers = [clean(h) or f'Coluna {i+1}' for i,h in enumerate(rows[header_index])]
    cnpj_columns = [rotulo_cnpj(header) for header in headers]
    supplier = reading_profile.get('fornecedor')
    equivalents = ALIASES if supplier == 'PAYOT' else {}
    custom_mapping = mapear_perfil(headers,custom_mapping,reading_profile,equivalents)
    mapping = {}
    for field, aliases in ALIASES.items():
        found = [i for i,h in enumerate(headers) if normalized(h) in aliases]
        if found:
            mapping[field] = found[0]
    header_keys = {normalized(header) for header in headers}
    payot_form = reading_profile.get('leitor')!='colunas' and {'codigo', 'descricao', 'ean13', 'quant', 'ncm', 'icms'}.issubset(header_keys)
    compact_form = reading_profile.get('leitor')!='colunas' and {'cod', 'descricao', 'qtde', 'desc', 'tabela', 'total'}.issubset(header_keys)
    if (payot_form or compact_form) and 'target_code' not in mapping:
        mapping['target_code'] = next(i for i, header in enumerate(headers) if normalized(header) == ('cod' if compact_form else 'codigo'))
        mapping.pop('source_code', None)
    if compact_form and 'ean' not in mapping and clean(rows[header_index][1]) == '':
        codes = [clean(row[1]).replace('-', '').replace(' ', '') for row in rows[header_index+1:]
                 if len(row) > 2 and clean(row[0]).isdigit() and clean(row[2]) and clean(row[1])]
        if any(re.fullmatch(r'\d{13}', code) for code in codes) and all(re.fullmatch(r'\d{8}|\d{12,14}', code) for code in codes):
            mapping['ean'] = 1
    if 'target_code' not in mapping and not (custom_mapping and 'target_code' in custom_mapping) and 'ean' in mapping and 'sale_qty' in mapping:
        candidates = []
        for column, value in enumerate(rows[header_index]):
            if clean(value) or not mapping['ean'] < column < mapping['sale_qty']:
                continue
            codes = [clean(row[column]) for row in rows[header_index+1:] if column < len(row) and clean(row[column])]
            if any(re.fullmatch(r'\d{4,8}', code) for code in codes) and all(
                    re.fullmatch(r'\d{4,8}|#(?:N/D|N/A|REF!|VALOR!)', code, re.IGNORECASE) for code in codes):
                candidates.append(column)
        if len(candidates) == 1:
            mapping['target_code'] = candidates[0]
    if custom_mapping:
        for field, index in custom_mapping.items():
            if field in ALIASES and index in (None, ''):
                mapping.pop(field,None)
            elif field in ALIASES:
                index = int(index)
                if 0 <= index < len(headers):
                    mapping[field] = index
                else:
                    raise ValueError('Coluna selecionada fora da planilha.')
    if 'description' not in mapping or 'sale_qty' not in mapping:
        raise ValueError('Identifique as colunas Descrição e Quantidade de venda.', {'headers':headers, 'mapping':mapping})
    if 'ean' not in mapping and 'source_code' not in mapping and 'target_code' not in mapping:
        raise ValueError('A planilha precisa ter EAN, código de origem ou código ERP.')
    code_column = mapping.get('target_code')
    labels = [normalized(header) for header in headers]
    misplaced_columns = []
    if (supplier in (None,'PAYOT') and 'codigopayot' in labels and code_column is not None
            and labels[code_column] in ALIASES['target_code']):
        occupied = set(mapping.values())
        misplaced_columns = [
            column for column, header in enumerate(rows[header_index]) if column not in occupied and (
                labels[column] in ALIASES['target_code'] or labels[column]=='descricaonatabelapayot'
                or (not clean(header) and abs(column-code_column)==1))
        ]
    catalog_status = labels.index('conferenciapayot') if 'conferenciapayot' in labels else None
    items = []
    catalogue_rows = 0
    catalogues, warnings = tester_catalogues(sheets)
    for index, row in enumerate(rows[header_index+1:], header_index+2):
        if not any(clean(v) for v in row):
            continue
        def cell(key):
            col = mapping.get(key)
            return clean(row[col]) if col is not None and col < len(row) else ''
        item = {key:cell(key) for key in ALIASES}
        has_product = item['description'] and (item['ean'] or item['source_code'] or item['target_code'])
        if not has_product and not item['sale_qty'] and not item['bonus_qty']:
            continue
        if re.fullmatch(r'[\d\s.-]+', item['ean']):
            item['ean'] = digits(item['ean'])
        catalogue_rows += 1
        item['row'] = index
        item['input_errors'] = []
        for field in ['sale_qty','bonus_qty']:
            try:
                item[field] = quantity(item[field])
            except ValueError as exc:
                item[field] = 0
                item['input_errors'].append(str(exc))
        if item['target_code'].upper() in ['#N/D','#N/A','#REF!','#VALOR!'] or item['target_code'].startswith('='):
            item['target_code'] = ''
        recovered_column = None
        catalog_pending = (catalog_status is not None and catalog_status < len(row)
                           and clean(row[catalog_status]).lower().startswith('pendente — '))
        if (not item['target_code'] and not catalog_pending and (item['sale_qty'] or item['bonus_qty'])
                and (item['ean'] or item['description'])):
            candidates = {code:column for column in misplaced_columns if column < len(row)
                          and re.fullmatch(r'[0-9]{4,7}',code := identifier(row[column]))}
            if len(candidates) == 1:
                item['target_code'],recovered_column = next(iter(candidates.items()))
            elif len(candidates) > 1:
                item['input_errors'].append('Há mais de um código Payot fora da coluna nesta linha. Confira o produto.')
        if not item['sale_qty'] and not item['bonus_qty'] and not item['input_errors']:
            continue
        if catalogues:
            match = catalogues.get(item['target_code'] or item['source_code'])
            item['permite_provador'] = match[0] if match else None
        item['dados_origem'] = {'aba':source_sheet, 'linha_origem':index, 'campos':[
            {'campo':headers[column], 'valor':clean(value), 'celula':celula(column,index)}
            for column, value in enumerate(row[:len(headers)]) if not cnpj_columns[column] and clean(value)]}
        if recovered_column is not None:
            item['dados_origem']['codigo_payot_recuperado_de'] = celula(recovered_column,index)
        items.append(item)
    if not items:
        if catalogue_rows:
            raise ValueError('Nenhuma quantidade de pedido informada. Preencha Quant, Quantidade ou QTD VD nos produtos desejados.')
        raise ValueError('Nenhum produto encontrado na planilha.')
    leitura = ler_cabecalho(rows[:header_index], filename)
    metadata = form_metadata(rows[:header_index], leitura)
    order_groups = consecutive_orders(rows,headers,items,header_index) if reading_profile.get('fornecedor') in (None,'PAYOT') else []
    keys = [normalized(header) for header in headers]
    for field, names in ([] if order_groups else ORDER_COLUMNS.items()):
        column = next((index for index, key in enumerate(keys) if key in names), None)
        if column is None or column in mapping.values():
            continue
        values = {metadata_value(field, row[column]) for row in rows[header_index+1:] if column < len(row) and clean(row[column])}
        if metadata.get(field):
            values.add(metadata[field])
        if len(values) > 1:
            raise ValueError(f'A coluna “{headers[column]}” tem valores diferentes. Envie uma planilha por pedido.')
        if values:
            metadata[field] = values.pop()
    if not metadata.get('supplier') and leitura['fornecedor_identificado']:
        metadata['supplier'] = leitura['fornecedor_identificado']
    warnings.extend(leitura['avisos'])
    for item in items:
        item['is_tester'] = is_tester(item)
    return {'headers':headers, 'mapping':mapping, 'items':items, 'metadata':metadata, 'order_groups':order_groups, 'row_count':len(items),
            'catalogue_row_count':catalogue_rows, 'unselected_count':catalogue_rows-len(items),
            'source_sheet':source_sheet, 'warnings':warnings, 'leitura':leitura}
