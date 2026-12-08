import re
import unicodedata


FORNECEDORES = ('PAYOT', 'BR BRAND', 'BELLIZ', 'INTERBRILHO', 'VOLK', 'HIDRAMAIS', 'BRASKIM')
CAMPOS = {
    'Cliente': ('cliente', 'nomecliente', 'nomedocliente', 'razaosocial'),
    'CNPJ': ('cnpj', 'cnpjdocliente'),
    'Fornecedor': ('fornecedor', 'marca'),
    'Endereço': ('endereco', 'enderecocliente', 'enderecodocliente'),
    'Complemento': ('complemento',),
    'Cidade': ('cidade', 'municipio'),
    'UF': ('uf', 'estado'),
    'CEP': ('cep',),
    'Inscrição estadual': ('inscricaoestadual', 'increstadual', 'inscestadual', 'ie'),
    'Telefone': ('telefone', 'fone', 'celular'),
    'E-mail': ('email', 'emails'),
    'Contato': ('contato', 'contatoloja', 'contatodaloja'),
    'Representante': ('representante', 'vendedor'),
    'Prazo de pagamento': ('prazo', 'prazodepagamento', 'condicaodepagamento', 'condicaopagamento'),
    'Frete': ('frete', 'tipofrete'),
    'Data do pedido': ('datapedido', 'datadopedido'),
    'Data de entrega': ('dataentrega', 'datadeentrega'),
    'Data': ('data',),
    'Referência do pedido': ('referenciadopedido', 'referenciapedido', 'numerodopedido'),
    'Destino': ('destino', 'lojadestino', 'lojafisicadedestino'),
    'Código do cliente': ('codigodoclientenoerp', 'codigodoclientenototvs', 'codigodocliente', 'codigocliente'),
    'Loja cadastral': ('lojacadastral', 'lojacadastralnoerp', 'lojacadastralnototvs'),
    'Observações': ('obs', 'observacao', 'observacoes', 'observacaoparaanota', 'mensagemparanota'),
}


def texto(value):
    return str(value if value is not None else '').strip()


def chave(value):
    value = unicodedata.normalize('NFKD', texto(value)).lower()
    return re.sub('[^a-z0-9]', '', value)


def celula(coluna, linha):
    resultado = ''
    coluna += 1
    while coluna:
        coluna, resto = divmod(coluna - 1, 26)
        resultado = chr(65 + resto) + resultado
    return f'{resultado}{linha}'


def campo(value):
    label = texto(value).partition(':')[0]
    return next((nome for nome, aliases in CAMPOS.items() if chave(label) in aliases), None)


def rotulo_cnpj(value):
    return campo(value) == 'CNPJ'


def marcas(value):
    value = unicodedata.normalize('NFKD', texto(value)).upper()
    value = re.sub('[^A-Z0-9]+', ' ', value).strip()
    return [marca for marca in FORNECEDORES if f' {marca} ' in f' {value} ']


def ler_cabecalho(rows, filename=''):
    campos, celulas, titulos, avisos = [], [], [], []
    ignoradas = set()
    for linha, row in enumerate(rows, 1):
        for coluna, value in enumerate(row):
            value = texto(value)
            if not value:
                continue
            origem = celula(coluna, linha)
            celulas.append({'celula': origem, 'valor': value})
            if re.search(r'\b(formul[aá]rio|pedido|marca|fornecedor)\b', value, re.I) or value.upper() in FORNECEDORES:
                for marca in marcas(value):
                    titulos.append({'valor': marca, 'celula': origem, 'texto': value})
            nome = campo(value)
            if nome:
                label, separator, inline = value.partition(':')
                resposta = inline.strip() if separator else ''
                referencia = origem
                if not resposta:
                    for proxima in range(coluna + 1, len(row)):
                        candidato = texto(row[proxima])
                        if not candidato:
                            continue
                        if campo(candidato) or chave(candidato).startswith('operacaologistica'):
                            break
                        resposta, referencia = candidato, celula(proxima, linha)
                        break
                if nome == 'CNPJ':
                    ignoradas.update((origem, referencia))
                    continue
                campos.append({'campo': nome, 'valor': resposta, 'celula': referencia, 'rotulo': origem})
            elif '@' in value and re.search(r'[^\s;]+@[^\s;]+\.[^\s;]+', value):
                campos.append({'campo': 'E-mail', 'valor': value, 'celula': origem, 'rotulo': origem})
    explicitos = [item for item in campos if item['campo'] == 'Fornecedor' and item['valor']]
    candidatos = {marca for item in explicitos for marca in marcas(item['valor'])} or {item['valor'] for item in titulos}
    origem = next((item['celula'] for item in explicitos), titulos[0]['celula'] if titulos else '')
    if not candidatos:
        candidatos = set(marcas(filename))
        if candidatos:
            origem = 'Nome do arquivo'
    if len(candidatos) > 1:
        avisos.append('O documento menciona fornecedores diferentes. Confira o fornecedor do pedido.')
    fornecedor = next(iter(candidatos)) if len(candidatos) == 1 else ''
    return {'campos': campos, 'celulas': [item for item in celulas if item['celula'] not in ignoradas], 'fornecedor_identificado': fornecedor,
            'origem_fornecedor': origem if fornecedor else '', 'avisos': avisos}


def contexto_documento(order):
    variaveis = {'Cliente':'cliente_planilha', 'Fornecedor':'fornecedor_planilha',
                 'Endereço':'endereco_cliente', 'Complemento':'complemento_cliente', 'Cidade':'cidade_cliente',
                 'UF':'uf_cliente', 'CEP':'cep_cliente', 'Inscrição estadual':'inscricao_estadual_cliente',
                 'Telefone':'telefone_cliente', 'E-mail':'email_cliente', 'Contato':'contato_cliente',
                 'Representante':'representante', 'Prazo de pagamento':'prazo_pagamento', 'Frete':'frete',
                 'Data do pedido':'data_pedido', 'Observações':'observacoes_planilha'}
    leitura = next((item['dados_origem']['documento'] for item in order.get('items', [])
                    if item.get('dados_origem', {}).get('documento')), {})
    resultado = {variavel:'' for variavel in variaveis.values()}
    for item in leitura.get('campos', []):
        variavel = variaveis.get(item.get('campo'))
        if variavel and item.get('valor'):
            anterior = resultado[variavel]
            if anterior and anterior != item['valor']:
                raise ValueError(f'Confira o campo {item["campo"]} com informações diferentes na planilha.')
            resultado[variavel] = item['valor']
    resultado['fornecedor_planilha'] = leitura.get('fornecedor_identificado') or resultado['fornecedor_planilha']
    resultado['cnpj_planilha'] = order.get('cnpj') or ''
    return resultado


def contexto_item(item):
    variaveis = {'ncm':'planilha_ncm', 'icms':'planilha_icms', 'precoliq':'planilha_preco_liquido',
                 'precoliquido':'planilha_preco_liquido', 'rscdesc':'planilha_preco_desconto',
                 'desc':'planilha_desconto', 'tabela':'planilha_valor_tabela', 'total':'planilha_total_item'}
    resultado = {variavel:'' for variavel in variaveis.values()}
    for campo_original in item.get('dados_origem', {}).get('campos', []):
        variavel = variaveis.get(chave(campo_original.get('campo')))
        if variavel:
            resultado[variavel] = campo_original.get('valor', '')
    return resultado
