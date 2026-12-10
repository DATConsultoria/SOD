import tempfile
import unittest
import json
from pathlib import Path

from nexo.importer import import_metadata, is_tester, payot_tester_code, read_spreadsheet, tester_catalogues
from nexo.store import Store


class ImportDetectionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = Store(self.temp.name)
        self.metadata = {'reference':'MISTO', 'client_name':'Loja teste', 'cnpj':'11222333000181',
                         'client_code':'001', 'client_shop':'01', 'destination':'Recife',
                         'delivery_date':'2026-11-18', 'modalities':['normal']}

    def test_quantidade_qt_pedida_e_lida_sem_mapeamento_manual(self):
        parsed = read_spreadsheet('pedido.csv', 'Produto;Qt. Pedida;Código Payot\nProduto A;6;5702\nProduto B;12;48613\n'.encode())
        self.assertEqual([(item['target_code'],item['sale_qty']) for item in parsed['items']], [('5702',6),('48613',12)])

    def test_codigo_payot_deslocado_e_referencia_alternativa_preservam_a_bonificacao(self):
        data = (
            'Pedido;Cliente / Empresa;Produto;QTD VD;Código Payot;Descrição na Tabela Payot;'
            'Código de origem;EAN;Referência do pedido;QTD BNF\n'
            '912102;Loja teste;Chocolate;0;49805;;871895;7896609551363;912102;9\n'
            ';Loja teste;Canela;0;;049802;871896;7896609551370;912102;9\n'
            '912102;Loja teste;Produto sem código;0;;;771204;7896609549766;912102;6\n'
        )
        profile = {'fornecedor':'PAYOT','colunas':{'descricao':'Descrição','codigo_erp':'Código ERP','quantidade':'Quantidade'}}
        parsed = read_spreadsheet('pedido.csv',data.encode(),reading_profile=profile)
        self.assertEqual([(item['target_code'],item['bonus_qty']) for item in parsed['items']],
                         [('49805',9),('049802',9),('',6)])
        self.assertEqual(parsed['items'][1]['dados_origem']['codigo_payot_recuperado_de'],'F3')
        self.assertEqual(parsed['order_groups'][0]['reference'],'912102')
        self.assertEqual(parsed['order_groups'][0]['rows'],[2,3,4])

    def test_identifica_pela_descricao_pv_independente_do_codigo(self):
        for item in [{'description':'PV Batom'}, {'description':'  pv-Batom'},
                     {'description':'Base','descricao_provador_por_ean':'PV Base'}]:
            self.assertTrue(is_tester(item))
        self.assertFalse(is_tester({'description':'Batom','target_code':'94603','provador_por_codigo_de_barras':True}))
        self.assertFalse(is_tester({'description':'Batom (PV)','target_code':'48603'}))
        self.assertFalse(is_tester({'description':'APV Batom','ean':'9789000000000','target_code':'48603'}))
        self.assertEqual(payot_tester_code('91234'),'101234')

    def test_separa_provadores_explicitos_e_preserva_quantidade(self):
        data = 'DESCRICAO;CODIGO ERP;QTD VD\nBatom;48603;12\nPV Batom;58603;2\nCreme;91234;3\n'
        parsed = read_spreadsheet('misto.csv', data.encode())
        result = self.store.import_orders(parsed, self.metadata, 'misto.csv')
        orders = {self.store.order(key)['modality']:self.store.order(key) for key in result['ids']}
        self.assertEqual(orders['normal']['units'], 15)
        self.assertEqual(orders['tester']['units'], 2)
        self.assertEqual(orders['tester']['status'], 'ready')
        self.assertEqual([item['target_code'] for item in orders['tester']['items']], ['58603'])
        self.assertEqual([item['target_code'] for item in orders['normal']['items']], ['48603','91234'])
        self.store.revalidate_all()
        self.assertEqual(self.store.order(orders['tester']['id'])['units'], 2)

    def test_planilha_so_de_provadores_dispensa_selecao_de_modalidade(self):
        parsed = read_spreadsheet('provadores.csv',
                                  b'Descricao;Codigo ERP;QTD VD;QTD BNF\nPV Batom;58603;0;2\nPV Base;91234;3;4\n')
        result = self.store.import_orders(parsed, {**self.metadata, 'modalities': []}, 'provadores.csv')
        order = self.store.order(result['ids'][0])
        self.assertEqual((order['modality'], order['units'], order['status']), ('tester', 5, 'ready'))
        self.assertEqual([(item['target_code'], item['qty']) for item in order['items']], [('58603', 2), ('91234', 3)])

    def test_codigo_normal_nao_vira_codigo_provador_por_calculo(self):
        parsed = read_spreadsheet('venda.csv', b'DESCRICAO;CODIGO ERP;QTD VD\nBatom;48603;12\n')
        result = self.store.import_orders(parsed, {**self.metadata,'modalities':['tester']}, 'venda.csv')
        order = self.store.order(result['ids'][0])
        self.assertEqual(order['items'][0]['target_code'], '')
        self.assertEqual(order['status'], 'pending')

    def test_cnpj_da_planilha_e_ignorado_e_cnpj_manual_seleciona_o_cadastro(self):
        self.store.save_client({'name':'Loja teste','cnpj':'11222333000181','code':'000123','shop':'02','destination':'Recife'})
        data = ('DESCRICAO;CODIGO ERP;QTD VD;CNPJ;NOME DO CLIENTE\n'
                'Batom;48603;6;12345678000100;Loja teste\nBlush;48604;1;98765432000100;Loja teste\n')
        parsed = read_spreadsheet('Pedido-123.csv', data.encode())
        self.assertNotIn('cnpj', parsed['metadata'])
        self.assertNotIn('client_code', import_metadata(parsed, self.store.clients(), 'Pedido-123.csv'))
        self.assertTrue(all(source['campo'] != 'CNPJ' for item in parsed['items'] for source in item['dados_origem']['campos']))
        draft = self.store.import_orders(parsed, {}, 'Pedido-123.csv')
        self.assertEqual(self.store.order(draft['ids'][0])['cnpj'], '')
        manual_cnpj = '11.222.333/0001-81'
        result = self.store.import_orders(parsed, {'client_name':'','client_code':'','cnpj':manual_cnpj}, 'Pedido-123.csv')
        order = self.store.order(result['ids'][0])
        self.assertEqual(order['cnpj'], '11222333000181')
        self.assertEqual((order['client_name'],order['client_code'],order['client_shop']), ('Loja teste','000123','02'))
        self.assertEqual((order['reference'], order['status']), ('Pedido-123','ready'))
        metadata = import_metadata(parsed, self.store.clients(), 'Pedido-123.csv', manual_cnpj)
        self.assertEqual(metadata['destination'], 'Recife')

    def test_coluna_sem_titulo_do_video_e_reconhecida_sem_ignorar_ajuste_manual(self):
        data = b'DESCRICAO;EAN VENDA;;QTD VD\nBatom;7896609547335;48603;6\n'
        parsed = read_spreadsheet('video.csv', data)
        self.assertEqual(parsed['items'][0]['target_code'], '48603')
        self.assertEqual(read_spreadsheet('video.csv', data, {'target_code':''})['items'][0]['target_code'], '')

    def test_codigo_provador_pode_ser_recuperado_por_descricao_cadastrada(self):
        self.store.save_product({'supplier':'PAYOT','description':'Batom rosé','source_code':'ABC',
                                 'normal_code':'48613','tester_code':'98613'})
        parsed = read_spreadsheet('descricao.csv', 'DESCRICAO;CODIGO ORIGEM;QTD VD\nPV BATOM ROSE;SEM-CODIGO;2\n'.encode())
        result = self.store.import_orders(parsed, self.metadata, 'descricao.csv')
        order = self.store.order(result['ids'][0])
        self.assertEqual((order['modality'],order['items'][0]['target_code'],order['units']), ('tester','98613',2))

    def test_formulario_payot_seleciona_apenas_quantidades_e_le_cabecalho(self):
        data = ('FORMULÁRIO DE PEDIDO PAYOT\nCLIENTE;Loja teste\nDATA;18/11/2026\nPRAZO;30 dias\nFRETE;CIF\n'
                'Linhas;Código;Grupo;Descrição;NCM;EAN13;ICMS;Preço Liq.;R$ C/Desc;Quant;Total\n'
                'Tratamento;3999;10;Produto A;3304.99.90;7896609545317;25;61,25;45,93;;0\n'
                ';5701;20;Produto B;3401.20.10;7896609544044;18;27,14;20,35;6;122,10\n'
                ';91001;20;PV Produto C;3304.99.90;7896609544051;25;0;0;2;0\n'
                'TOTAL DO PEDIDO;;;;;;;;;;122,10\n')
        parsed = read_spreadsheet('real.csv', data.encode())
        self.assertEqual((parsed['row_count'],parsed['catalogue_row_count'],parsed['unselected_count']), (2,3,1))
        self.assertEqual([item['row'] for item in parsed['items']], [8,9])
        self.assertEqual([item['target_code'] for item in parsed['items']], ['5701','91001'])
        self.assertEqual(parsed['items'][0]['ean'], '7896609544044')
        self.assertEqual(parsed['metadata'], {'client_name':'Loja teste','delivery_date':'2026-11-18','supplier':'PAYOT'})
        result = self.store.import_orders(parsed, self.metadata, 'real.csv')
        orders = {self.store.order(key)['modality']:self.store.order(key) for key in result['ids']}
        self.assertEqual((orders['normal']['units'], orders['tester']['units']), (6,2))

    def test_quantidade_invalida_fica_visivel_e_catalogo_vazio_de_pedido_e_informado(self):
        parsed = read_spreadsheet('invalido.csv', b'Descricao;Codigo ERP;Quant\nProduto;1234;duas\n')
        self.assertTrue(parsed['items'][0]['input_errors'])
        with self.assertRaisesRegex(ValueError, 'Nenhuma quantidade'):
            read_spreadsheet('catalogo.csv', b'Descricao;Codigo ERP;Quant\nProduto;1234;\n')

    def test_tabela_compacta_le_codigo_ean_sem_titulo_e_dados_do_cliente(self):
        data = ('Razão Social:;Loja teste;OPERAÇÃO LOGÍSTICA VIA MEDEXPRESS\nCnpj:;11.222.333/0001-81\n'
                ';;;Data Pedido:;21/10/2026\nCÓD;;DESCRIÇÃO;QTDE;DESC.;TABELA;TOTAL\n'
                'LINHA DE TRATAMENTO\n5701;789660954404-4;Produto B;6;0,25;27,14;122,13\n'
                '5702;789660954405-1;Produto C;;0,25;34,67;0\n')
        parsed = read_spreadsheet('compacto.csv', data.encode())
        self.assertEqual((parsed['row_count'], parsed['catalogue_row_count'], parsed['unselected_count']), (1,2,1))
        item, = parsed['items']
        self.assertEqual((item['target_code'], item['ean'], item['sale_qty']), ('5701','7896609544044',6))
        self.assertEqual(parsed['metadata']['client_name'], 'Loja teste')
        self.assertNotIn('cnpj', parsed['metadata'])
        self.assertTrue(all(cell['valor'] != '11.222.333/0001-81' for cell in parsed['leitura']['celulas']))
        self.assertEqual(parsed['metadata']['order_date'], '2026-10-21')
        self.assertNotIn('delivery_date', parsed['metadata'])
        self.assertEqual(parsed['metadata']['note'], 'OPERAÇÃO LOGÍSTICA VIA MEDEXPRESS')

    def test_listas_confirmam_elegibilidade_sem_transformar_codigo_de_venda_em_provador(self):
        catalogues, warnings = tester_catalogues([
            ('PRODUTOS TESTER', [[], ['', '48603', '789', 'Batom'], ['', '48603', '789', 'Outro nome']]),
            ('PRODUTOS NÃO TESTER', [[], ['', '5701', '123', 'Sabonete']]),
        ])
        self.assertTrue(catalogues['48603'][0])
        self.assertFalse(catalogues['5701'][0])
        self.assertEqual(len(warnings), 1)
        parsed = read_spreadsheet('lista.csv', b'Descricao;Codigo ERP;QTD VD\nBatom;48603;12\nSabonete;5701;6\n')
        parsed['items'][0]['permite_provador'] = True
        parsed['items'][1]['permite_provador'] = False
        self.store.save_settings({'tester_enabled':True})
        self.store.save_product({'supplier':'PAYOT','description':'Batom','source_code':'ABC',
                                 'normal_code':'48603','tester_code':'98603'})
        result = self.store.import_orders(parsed, {**self.metadata,'modalities':['normal','tester']}, 'lista.csv')
        orders = {self.store.order(key)['modality']:self.store.order(key) for key in result['ids']}
        self.assertEqual((orders['normal']['units'],orders['tester']['units']), (18,2))
        self.assertEqual(len(orders['tester']['items']), 1)
        self.assertEqual(orders['tester']['items'][0]['target_code'], '98603')

    def test_titulo_identifica_cada_marca_sem_criar_cliente(self):
        for supplier in ['PAYOT','BR BRAND','BELLIZ','INTERBRILHO','VOLK','HIDRAMAIS','BRASKIM']:
            with self.subTest(supplier=supplier):
                data = f'FORMULÁRIO DE PEDIDO {supplier}\nCLIENTE;;;OBSERVAÇÕES:\nDescrição;Código ERP;Quant\nProduto;1234;2\n'
                parsed = read_spreadsheet('pedido.csv', data.encode())
                self.assertEqual(parsed['metadata'], {'supplier':supplier})
                self.assertEqual(parsed['leitura']['origem_fornecedor'], 'A1')
                self.assertEqual(parsed['leitura']['campos'][0]['valor'], '')

    def test_cabecalho_guarda_contatos_prazo_celulas_e_separa_cliente_da_marca(self):
        data = ('FORMULÁRIO DE PEDIDO PAYOT\nRazão Social:;Loja teste\nCNPJ:;11.222.333/0001-81\n'
                'Endereço:;Rua da Loja, 10;TELEFONE: 081999999999\nCidade:;RECIFE;UF:;PE\n'
                'Prazo:;45/60/75 dd;loja@example.com;Frete:;CIF\nContato Loja:;Maria;Representante:;João\n'
                'Descrição;Código ERP;Quant;NCM;ICMS;Preço Liq.;DESC.;Total\n'
                'Produto;1234;2;3304.99.90;18;20,00;0,30;28,00\n')
        parsed = read_spreadsheet('pedido.csv', data.encode())
        campos = {item['campo']:item for item in parsed['leitura']['campos']}
        self.assertEqual(parsed['metadata']['client_name'], 'Loja teste')
        self.assertEqual(parsed['metadata']['supplier'], 'PAYOT')
        self.assertEqual((campos['Telefone']['valor'],campos['Telefone']['celula']), ('081999999999','C4'))
        self.assertEqual((campos['Prazo de pagamento']['valor'],campos['Prazo de pagamento']['celula']), ('45/60/75 dd','B6'))
        self.assertEqual(campos['E-mail']['valor'], 'loja@example.com')
        result = self.store.import_orders(parsed, self.metadata, 'pedido.csv')
        self.store.revalidate_all()
        source = self.store.order(result['ids'][0])['items'][0]['dados_origem']
        self.assertEqual(source['documento'], parsed['leitura'])
        self.assertEqual(source['linha_origem'], 9)
        self.assertEqual(source['campos'][-1], {'campo':'Total','valor':'28,00','celula':'H9'})
        self.assertEqual(source['campos'][-2]['valor'], '0,30')
        self.assertEqual(parsed['items'][0]['bonus_qty'], 0)
        sql = (Path(__file__).resolve().parents[1] / 'supabase/migrations/20261117000100_nomes_em_portugues.sql').read_text(encoding='utf-8')
        nomes = json.loads(sql.split("nomes jsonb := '",1)[1].split("'::jsonb",1)[0])
        def chaves(value):
            if isinstance(value,list):
                return set().union(*(chaves(item) for item in value))
            if isinstance(value,dict):
                return set(value).union(*(chaves(item) for item in value.values()))
            return set()
        self.assertFalse(chaves(source).intersection(set(nomes) | set(nomes.values())))

    def test_marca_ambigua_nao_e_assumida_e_campos_conflitantes_pedem_correcao(self):
        parsed = read_spreadsheet('pedido.csv', 'PEDIDO PAYOT BELLIZ\nDescrição;Código ERP;Quant\nProduto;1234;1\n'.encode())
        self.assertNotIn('supplier', parsed['metadata'])
        self.assertEqual(len(parsed['warnings']), 1)
        data = 'Cliente:;Loja A\nRazão Social:;Loja B\nDescrição;Código ERP;Quant\nProduto;1234;1\n'
        with self.assertRaisesRegex(ValueError, 'informações diferentes'):
            read_spreadsheet('pedido.csv', data.encode())

    def test_fornecedor_explicito_prevalece_sobre_nome_do_arquivo(self):
        data = 'Fornecedor:;BELLIZ\nDescrição;Código ERP;Quant\nProduto;1234;1\n'
        parsed = read_spreadsheet('PAYOT.csv', data.encode())
        self.assertEqual(parsed['metadata']['supplier'], 'BELLIZ')
        self.assertEqual(parsed['leitura']['origem_fornecedor'], 'B1')


if __name__ == '__main__':
    unittest.main()
