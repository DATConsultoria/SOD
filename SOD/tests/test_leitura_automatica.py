import base64
import tempfile
import unittest
from app import Application
from nexo.empresas import selecionar_empresa
from nexo.leitura_automatica import detectar_leitura

class LeituraAutomaticaTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.app=Application(self.temp.name,start_worker=False)
        self.company=selecionar_empresa({},'belliz')
        self.raw='PEDIDO BELLIZ\nCLIENTE;Loja teste\nITEM;DESCRIÇÃO DO ITEM;CÓDIGO NO ERP;QUANTIDADE SOLICITADA;ESTOQUE;PREÇO;QTD BNF\n1;Escova;ERP-1;4;999;29,90;0\n'

    def payload(self,raw=None,**extra):
        return {'empresa_id':'belliz','filename':'pedido.csv','content':base64.b64encode((raw or self.raw).encode()).decode(),**extra}

    def configure(self,raw=None,**extra):return self.app.dispatch('POST','/api/empresas/configurar',self.payload(raw,**extra))

    def test_detecta_cabecalho_sem_confundir_item_estoque_preco_e_quantidade(self):
        result=self.configure()
        self.assertEqual(result['empresa']['linha_cabecalho'],3)
        self.assertEqual(result['empresa']['colunas']['quantidade'],'QUANTIDADE SOLICITADA')
        self.assertEqual(result['empresa']['colunas']['descricao'],'DESCRIÇÃO DO ITEM')
        self.assertEqual(result['diagnostico']['produtos_com_quantidade'],1)
        parsed=self.app.dispatch('POST','/api/preview',self.payload())
        self.assertEqual((parsed['items'][0]['sale_qty'],parsed['items'][0]['target_code']),(4,'ERP-1'))
        self.assertEqual(self.app.store.orders(),[])

    def test_novo_arquivo_reconhece_colunas_reordenadas_e_cabecalho_em_outra_linha(self):
        self.configure()
        raw='PEDIDO BELLIZ\n\nCLIENTE;Outra loja\n\nPREÇO;QUANTIDADE SOLICITADA;CÓDIGO NO ERP;DESCRIÇÃO DO ITEM;ESTOQUE\n99,90;7;ERP-2;Escova nova;800\n'
        parsed=self.app.dispatch('POST','/api/preview',self.payload(raw))
        self.assertEqual((parsed['items'][0]['row'],parsed['items'][0]['sale_qty'],parsed['items'][0]['target_code']),(6,7,'ERP-2'))
        self.assertEqual(parsed['metadata']['client_name'],'Outra loja')

    def test_modelo_sem_quantidades_configura_sem_gerar_pedido(self):
        result=self.configure(self.raw.replace(';4;999;',';;999;'))
        self.assertTrue(result['empresa']['leitura_automatica'])
        self.assertEqual(result['diagnostico']['produtos_com_quantidade'],0)
        self.assertEqual(self.app.store.orders(),[])

    def test_ambiguidade_nao_altera_configuracao_existente(self):
        self.configure()
        before=self.app.store.settings()['empresas_leitura']
        raw='DESCRIÇÃO;CÓDIGO ERP;QUANTIDADE;QUANTIDADE\nEscova;ABC;4;8\n'
        with self.assertRaisesRegex(ValueError,'mais de uma coluna'):self.configure(raw)
        self.assertEqual(self.app.store.settings()['empresas_leitura'],before)

    def test_duas_abas_de_pedidos_nao_sao_escolhidas_por_quantidade_de_itens(self):
        rows=[['Descrição','Código ERP','Quantidade'],['Escova','ABC',4]]
        with self.assertRaisesRegex(ValueError,'mais de uma tabela'):
            detectar_leitura([('Loja A',rows),('Loja B',rows)],self.company)

    def test_perfil_aprendido_nao_esconde_novas_ambiguidades_ou_outra_tabela(self):
        learned=self.configure()['empresa']
        ambiguous=[['Descrição','Código ERP','QUANTIDADE SOLICITADA','Quantidade'],['Escova','ABC',3,8]]
        with self.assertRaisesRegex(ValueError,'mais de uma coluna'):
            detectar_leitura([('Pedido',ambiguous)],learned)
        complete=[['Descrição','Código ERP','Quantidade'],['Escova','ABC',4]]
        with self.assertRaisesRegex(ValueError,'mais de uma coluna'):
            detectar_leitura([('Pedido',complete),('Outro pedido',ambiguous)],self.company)

    def test_abas_auxiliares_e_tabelas_sem_pedido_nao_superam_pedido_preenchido(self):
        header=['Descrição','Código ERP','Quantidade']
        result=detectar_leitura([('Catálogo',[header,['Escova','ABC','']]),('Pedidos',[header,['Escova','ABC',4]]),
            ('PRODUTOS TESTER',[header,['Escova','ABC',10]])],self.company)
        self.assertEqual(result['aba'],'Pedidos')

    def test_cabecalhos_repetidos_nao_viram_produtos(self):
        self.configure()
        header='ITEM;DESCRIÇÃO DO ITEM;CÓDIGO NO ERP;QUANTIDADE SOLICITADA;ESTOQUE;PREÇO;QTD BNF'
        parsed=self.app.dispatch('POST','/api/preview',self.payload(self.raw+header+'\n2;Outra escova;ERP-2;3;700;25;0\n'))
        self.assertEqual(len(parsed['items']),2)
        self.assertEqual(sum(item['sale_qty'] for item in parsed['items']),7)

    def test_empresa_incompativel_e_arquivo_sem_codigo_nao_salvam(self):
        with self.assertRaisesRegex(ValueError,'representação selecionada'):self.configure(self.raw.replace('PEDIDO BELLIZ','PEDIDO PAYOT'))
        with self.assertRaisesRegex(ValueError,'código do produto'):
            self.configure('Descrição;Quantidade;Preço\nEscova;3;25,90\n')
        self.assertEqual(self.app.store.settings()['empresas_leitura'],[])

    def test_cria_empresa_a_partir_de_amostra_sem_cadastro_previo(self):
        payload=self.payload(self.raw.replace('PEDIDO BELLIZ','PEDIDO'),empresa_id='',nome='Nova empresa')
        result=self.app.dispatch('POST','/api/empresas/configurar',payload)
        self.assertEqual(result['empresa']['id'],'nova-empresa')
        self.assertEqual(len(self.app.dispatch('GET','/api/state',{})['empresas']),8)
