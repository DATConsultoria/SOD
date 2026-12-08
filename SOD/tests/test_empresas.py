import base64
import tempfile
import unittest
from app import Application
from nexo.empresas import listar_empresas, salvar_empresa, selecionar_empresa, vincular_empresa
from nexo.importer import read_spreadsheet
from nexo.store import Store

class EmpresasTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.app=Application(self.temp.name,start_worker=False)

    def test_sete_empresas_e_perfil_payot_preservados(self):
        companies=listar_empresas({})
        self.assertEqual([entry['nome'] for entry in companies],['Payot','Br Brand','Belliz','Interbrilho','Volk','Hidramais','Braskim'])
        self.assertEqual(companies[0]['leitor'],'payot')
        self.assertTrue(all(entry['leitor']=='colunas' for entry in companies[1:]))

    def test_leitura_da_empresa_e_preservada_sem_seletor(self):
        self.assertEqual(salvar_empresa({}, {'id':'payot','nome':'Payot'})[0]['leitor'],'payot')
        self.assertEqual(salvar_empresa({}, {'nome':'Nova empresa'})[0]['leitor'],'colunas')
        self.assertEqual(salvar_empresa({}, {'id':'belliz','nome':'Belliz','leitor':'payot'})[0]['leitor'],'colunas')

    def test_cadastro_persiste_e_nao_modifica_outra_empresa(self):
        company=self.app.dispatch('POST','/api/empresas',{'nome':'Nova empresa','leitor':'colunas','colunas':{'descricao':'Item','quantidade':'Unidades','codigo_erp':'Referência'}})
        saved=Store(self.temp.name)
        self.assertEqual(selecionar_empresa(saved.settings(),company['id'])['colunas']['quantidade'],'Unidades')
        self.assertEqual(selecionar_empresa(saved.settings(),'payot')['colunas'],{})
        state=self.app.dispatch('GET','/api/state',{})
        self.assertEqual(len(state['empresas']),8)

    def test_nome_duplicado_e_perfil_invalido_sao_rejeitados(self):
        for data in [{'nome':'  BÉLLIZ ','leitor':'colunas'}, {'nome':'Outra','leitor':'inventado'},
                     {'nome':'Outra','leitor':'colunas','linha_cabecalho':1.5}]:
            with self.subTest(data=data),self.assertRaises(ValueError):salvar_empresa({},data)

    def test_leitura_usa_colunas_e_cabecalho_da_empresa(self):
        company=self.app.dispatch('POST','/api/empresas',{'id':'belliz','nome':'Belliz','leitor':'colunas',
            'linha_cabecalho':3,'colunas':{'descricao':'Item pedido','quantidade':'Unidades','codigo_erp':'Referência'}})
        data='PEDIDO BELLIZ\nCliente:;Loja teste\nReferência;Item pedido;Unidades\nABC;Escova;7\n'
        payload={'filename':'pedido.csv','content':base64.b64encode(data.encode()).decode(),'empresa_id':'belliz'}
        parsed=self.app.dispatch('POST','/api/preview',payload)
        self.assertEqual((parsed['items'][0]['description'],parsed['items'][0]['sale_qty'],parsed['items'][0]['target_code']),('Escova',7,'ABC'))
        self.assertEqual(parsed['metadata']['supplier'],'BELLIZ')
        self.assertEqual(parsed['leitura']['empresa_leitura'],company)
        self.assertEqual(selecionar_empresa(self.app.store.settings(),'br-brand')['colunas'],{})
        result=self.app.dispatch('POST','/api/import',{**payload,'metadata':{'reference':'PED-1'}})
        order=self.app.store.order(result['ids'][0])
        self.assertEqual(order['supplier'],'BELLIZ')
        self.assertEqual(order['items'][0]['dados_origem']['documento']['empresa_leitura']['id'],'belliz')

    def test_empresa_diferente_da_planilha_nao_importa(self):
        raw='FORMULÁRIO DE PEDIDO PAYOT\nDescrição;Código ERP;Quant\nProduto;1234;1\n'.encode()
        with self.assertRaisesRegex(ValueError,'representação selecionada'):
            self.app.dispatch('POST','/api/import',{'filename':'pedido.csv','content':base64.b64encode(raw).decode(),'empresa_id':'belliz'})
        self.assertEqual(self.app.store.orders(),[])
        with self.assertRaises(ValueError):selecionar_empresa({},'inexistente')
        for path in ['/api/preview','/api/import']:
            with self.assertRaisesRegex(ValueError,'Selecione a representação'):
                self.app.dispatch('POST',path,{'filename':'pedido.csv','content':base64.b64encode(raw).decode()})

    def test_coluna_configurada_ausente_nao_faz_leitura_silenciosa(self):
        company={'nome':'Belliz','leitor':'colunas','colunas':{'quantidade':'Unidades'}}
        raw=b'Descricao;Codigo ERP;Quant\nEscova;1234;2\n'
        with self.assertRaisesRegex(ValueError,'Unidades'):read_spreadsheet('pedido.csv',raw,reading_profile=company)
        parsed=read_spreadsheet('pedido.csv',raw,{'sale_qty':2},company)
        self.assertEqual(parsed['items'][0]['sale_qty'],2)

    def test_marca_selecionada_nao_substitui_cliente_comprador(self):
        company=selecionar_empresa({},'volk')
        parsed=vincular_empresa(read_spreadsheet('pedido.csv',b'Descricao;Codigo ERP;Quant\nLuva;1234;2\n'),company)
        self.assertEqual(parsed['metadata']['supplier'],'VOLK')
        self.assertNotIn('client_name',parsed['metadata'])
