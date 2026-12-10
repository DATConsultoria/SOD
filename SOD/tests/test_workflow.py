import base64
import io
import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from datetime import date
from pathlib import Path
from unittest.mock import patch

from app import Application, Handler, ThreadingHTTPServer
from nexo.store import Store, Conflict
from nexo.importer import read_spreadsheet, valid_cnpj, quantity
from nexo.executor import Worker, profile_health, ExecutionUncertain
from nexo.demo import seed_demo


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.store=Store(self.temp.name)
        self.meta=dict(reference='TESTE-1',client_name='Loja de teste',cnpj='11222333000181',client_code='000001',client_shop='01',supplier='PAYOT',destination='Destino de teste',delivery_date=date.today().isoformat(),note='Teste',modalities=['normal'])
        self.raw='COD PRODUTO;DESCRICAO;EAN VENDA;CODIGO TOTVS;QTD VD;QTD BNF\n860252;Batom Nude;7896609547335;48603;12;6\n'.encode()
        self.parsed=read_spreadsheet('pedido.csv',self.raw)

    def tearDown(self): self.temp.cleanup()

    def add(self,meta=None,parsed=None):
        r=self.store.import_orders(parsed or self.parsed,meta or self.meta,'pedido.csv')
        return self.store.order(r['ids'][0])

    def product(self,**overrides):
        return self.store.save_product(dict(supplier='PAYOT',ean='7896609547335',source_code='860252',description='Batom Nude',normal_code='48603',tester_code='58603',**overrides))

    def test_cnpj_and_quantities(self):
        self.assertTrue(valid_cnpj('11.222.333/0001-81'))
        self.assertFalse(valid_cnpj('11111111111111'))
        self.assertFalse(valid_cnpj('11222333000182'))
        self.assertEqual(quantity('6,0'),6)
        for value in ['NaN','inf','-1','0.5','1000001']:
            with self.assertRaises(ValueError):quantity(value)

    def test_import_and_duplicate_reference(self):
        order=self.add()
        self.assertEqual(order['status'],'ready')
        self.assertEqual(order['units'],12)
        self.assertTrue(self.store.import_orders(self.parsed,self.meta,'outro-nome.csv')['duplicate'])
        self.assertEqual(len(self.store.orders()),1)
        self.add({**self.meta,'reference':'NOVA-REFERENCIA'})
        self.assertEqual(len(self.store.orders()),2)

    def test_payot_generates_a_separate_tester_order_from_sales(self):
        rows = ('DESCRICAO;CODIGO PAYOT;QTD VD\nBase;49102;18\nBruma;4004;10\n'
                'Sabonete;5906;6\nBatom;0042;5\n').encode()
        parsed = read_spreadsheet('pedido.csv',rows)
        metadata = {**self.meta,'gerar_provadores_payot':True}
        result = self.store.import_orders(parsed,metadata,'pedido.csv')
        sale, testers = [self.store.order(id_) for id_ in result['ids']]
        self.assertEqual((sale['modality'],sale['units']),('normal',39))
        self.assertEqual((testers['modality'],testers['status']),('tester','ready'))
        self.assertEqual([(item['target_code'],item['qty']) for item in testers['items']],
                         [('59102',3),('5004',1),('6906',1)])
        self.assertTrue(self.store.import_orders(parsed,metadata,'pedido.csv')['duplicate'])

    def test_payot_selects_a_store_column_instead_of_the_total(self):
        raw = ('PEDIDO PAYOT\nCódigo Payot;Descrição;L1 ZM;L3 GG MATRIZ;Total Geral\n'
               '49102;Base Retinol;6;18;24\n').encode()
        profile = {'fornecedor':'PAYOT','leitura_automatica':True}
        with self.assertRaisesRegex(ValueError,'Escolha a coluna da loja'):
            read_spreadsheet('pedido.csv',raw,{'sale_qty':4},profile)
        parsed = read_spreadsheet('pedido.csv',raw,{'sale_qty':3},profile)
        self.assertEqual([(item['target_code'],item['sale_qty']) for item in parsed['items']],[('49102',18)])

    def test_missing_mapping_blocks_then_revalidates(self):
        p=read_spreadsheet('pedido.csv',self.raw.replace(b';48603;',b';#N/D;'))
        order=self.add(parsed=p)
        self.assertEqual(order['status'],'pending')
        self.assertFalse(order['items'][0]['target_code'])
        self.product()
        self.assertEqual(self.store.order(order['id'])['status'],'ready')

    def test_invalid_quantity_is_not_silently_dropped(self):
        p=read_spreadsheet('pedido.csv',self.raw.replace(b';12;6',b';duas;6'))
        order=self.add(parsed=p)
        self.assertEqual(order['status'],'pending')
        self.assertTrue(any('inválida' in i for i in order['issues']))
        self.assertEqual(len(order['items']),1)
        corrected=self.store.update_item(order['id'],order['items'][0]['id'],{'quantity':12})
        self.assertEqual(corrected['status'],'ready')
        self.assertEqual(corrected['units'],12)

    def test_manual_mapping_can_unset_a_detected_column(self):
        parsed=read_spreadsheet('pedido.csv',self.raw,{'target_code':''})
        self.assertNotIn('target_code',parsed['mapping'])
        self.assertEqual(parsed['items'][0]['target_code'],'')

    def test_modes_separate_and_require_confirmed_rules(self):
        self.product()
        result=self.store.import_orders(self.parsed,{**self.meta,'modalities':['normal','bonus','tester']},'pedido.csv')
        orders=[self.store.order(id_) for id_ in result['ids']]
        bymode={o['modality']:o for o in orders}
        self.assertEqual(bymode['normal']['units'],12)
        self.assertEqual(bymode['bonus']['bonus_type'],'B2')
        self.assertEqual(bymode['bonus']['units'],6)
        self.assertEqual(bymode['tester']['units'],2)
        self.assertEqual(bymode['tester']['items'][0]['target_code'],'58603')
        self.assertEqual(bymode['tester']['status'],'pending')
        self.store.save_settings({'tester_enabled':True,'bonus_enabled':True})
        self.assertTrue(all(self.store.order(id_)['status']=='ready' for id_ in result['ids']))

    def test_payot_bonus_type_is_persisted_without_duplicating_the_order(self):
        metadata={**self.meta,'modalities':['bonus'],'bonus_type':'B7'}
        order=self.add(metadata)
        self.assertEqual(self.store.order(order['id'])['bonus_type'],'B7')
        self.assertTrue(self.store.import_orders(self.parsed,metadata,'pedido.csv')['duplicate'])
        with self.assertRaisesRegex(Conflict,'outro tipo de bonificação'):
            self.add({**metadata,'bonus_type':'B10'})
        self.assertEqual(len(self.store.orders()),1)

    def test_payot_bonus_only_uses_general_quantity_without_opening_sale_or_tester(self):
        parsed=read_spreadsheet('pedido.csv',b'Produto;Codigo Payot;Qt. Pedida\nSabonete;5813;6\n')
        metadata={**self.meta,'modalities':['bonus'],'gerar_provadores_payot':True,'bonus_type':'B7'}
        order=self.add(metadata,parsed)
        self.assertEqual((order['modality'],order['bonus_type'],order['units']),('bonus','B7',6))
        self.assertEqual(len(self.store.orders()),1)

    def test_mixed_payot_without_bonus_quantities_rolls_back_the_sale(self):
        parsed=read_spreadsheet('pedido.csv',b'Produto;Codigo Payot;QTD VD;QTD BNF\nSabonete;5813;6;0\n')
        with self.assertRaisesRegex(ValueError,'Nenhum pedido de bonificação foi gerado'):
            self.add({**self.meta,'modalities':['normal','bonus']},parsed)
        self.assertFalse(self.store.orders())

    def test_tester_remainder_requires_review(self):
        self.product();self.store.save_settings({'tester_enabled':True})
        p=read_spreadsheet('pedido.csv',self.raw.replace(b';12;6',b';7;6'))
        order=self.add({**self.meta,'modalities':['tester']},p)
        self.assertEqual(order['status'],'pending')
        self.assertEqual(order['units'],1)
        self.store.save_settings({'tester_rounding':'floor'})
        self.assertEqual(self.store.order(order['id'])['status'],'ready')

    def test_product_identifier_conflict_is_blocked(self):
        self.product()
        self.store.save_product(dict(supplier='PAYOT',ean='222',source_code='OTHER',description='Outro',normal_code='222'))
        with self.assertRaises(Conflict):
            self.store.save_product(dict(supplier='PAYOT',ean='7896609547335',source_code='OTHER',description='Conflito',normal_code='333'))

    def test_queue_is_atomic_and_pauses(self):
        order=self.add()
        self.store.enqueue([order['id']],'simulation')
        with self.assertRaises(Conflict): self.store.enqueue([order['id']],'simulation')
        self.store.save_settings({'paused':True})
        self.assertIsNone(self.store.claim())
        self.store.save_settings({'paused':False})
        self.assertEqual(self.store.claim()['id'],order['id'])
        self.assertIsNone(self.store.claim())

    def test_simulation_cannot_be_confirmed_as_real(self):
        order=self.add();self.store.enqueue([order['id']],'simulation')
        worker=Worker(self.store,Path(self.temp.name)/'absent.json',delay=0)
        worker.process(self.store.claim())
        result=self.store.order(order['id'])
        self.assertEqual(result['status'],'simulated')
        self.assertTrue(result['external_ref'].startswith('SIM-'))
        with self.assertRaises(ValueError):self.store.finish(order['id'],'confirmed','Fake','123')

    def test_restart_requires_reconciliation_for_real_submission(self):
        order=self.add()
        self.store.enqueue([order['id']],'selenium',True)
        self.store.claim();self.store.stage(order['id'],'Salvando',submission=True)
        recovered=Store(self.temp.name)
        self.assertEqual(recovered.order(order['id'])['status'],'review')
        with self.assertRaises(Conflict):recovered.enqueue([order['id']],'selenium',True)
        with self.assertRaisesRegex(ValueError,'CNPJ'):
            recovered.reconcile(order['id'],'123456')
        self.assertEqual(recovered.order(order['id'])['status'],'review')
        with self.assertRaisesRegex(ValueError,'número do pedido'):
            recovered.reconcile(order['id'],order['cnpj'])
        recovered.reconcile(order['id'],order['cnpj'],'000432')
        confirmed = recovered.order(order['id'])
        self.assertEqual(confirmed['status'],'confirmed')
        self.assertEqual(confirmed['external_ref'],'000432')
        self.assertIn('000432',confirmed['events'][0]['message'])

    def test_uncertain_selenium_result_is_never_retried_automatically(self):
        order=self.add();self.store.enqueue([order['id']],'selenium',True)
        worker=Worker(self.store,'missing.json',delay=0)
        with patch('nexo.executor.SeleniumExecutor.run',side_effect=ExecutionUncertain('Confira o destino.')):
            worker.process(self.store.claim())
        self.assertEqual(self.store.order(order['id'])['status'],'review')
        self.assertIsNone(self.store.claim())

    def test_demo_never_goes_to_real_connector(self):
        seed_demo(self.store)
        order=next(o for o in self.store.orders() if o['status']=='ready')
        with self.assertRaises(Conflict):self.store.enqueue([order['id']],'selenium',True)
        self.assertEqual(seed_demo(self.store),0)

    def test_xlsx_identifiers_and_formula_errors(self):
        from openpyxl import Workbook
        wb=Workbook();ws=wb.active
        ws.append(['Descrição','EAN','Código origem','Código TOTVS','QTD VD'])
        ws.append(['Batom','07896609547335','000151','=VLOOKUP(A2,B2:C3,2,FALSE)',6])
        buf=io.BytesIO();wb.save(buf)
        parsed=read_spreadsheet('teste.xlsx',buf.getvalue())
        self.assertEqual(parsed['items'][0]['ean'],'07896609547335')
        self.assertEqual(parsed['items'][0]['source_code'],'000151')
        self.assertEqual(parsed['items'][0]['target_code'],'')

    def test_unconfigured_connector_fails_closed(self):
        self.assertFalse(profile_health('config/selenium.json')['ready'])
        order=self.add()
        with self.assertRaises(ValueError):self.store.enqueue([order['id']],'selenium',False)

    def test_cancel_before_submission(self):
        order=self.add();self.store.enqueue([order['id']],'simulation');self.store.cancel(order['id'])
        self.assertIsNone(self.store.claim())
        self.assertEqual(self.store.order(order['id'])['status'],'cancelled')
        self.assertEqual(self.store.snapshot()['orders'],[])
        self.assertEqual(self.store.snapshot()['events'],[])
        replacement=self.store.import_orders(self.parsed,self.meta,'pedido.csv')
        self.assertFalse(replacement['duplicate'])
        self.assertEqual(replacement['reimported'],1)
        new=self.store.order(replacement['ids'][0])
        self.assertNotEqual(new['id'],order['id'])
        self.assertEqual(new['seq'],order['seq']+1)
        self.assertEqual(new['status'],'ready')
        self.assertEqual(self.store.import_orders(self.parsed,self.meta,'pedido.csv'),{'duplicate':True,'ids':[new['id']]})
        self.assertIsNone(self.store.claim())

    def test_reimport_replaces_only_the_cancelled_modality(self):
        metadata={**self.meta,'modalities':['normal','bonus']}
        original=self.store.import_orders(self.parsed,metadata,'misto.csv')
        normal,bonus=original['ids']
        self.store.cancel(normal)
        result=self.store.import_orders(self.parsed,metadata,'misto.csv')
        self.assertEqual(result['reimported'],1)
        self.assertIn(bonus,result['ids'])
        self.assertNotIn(normal,result['ids'])
        replacement=next(id_ for id_ in result['ids'] if id_!=bonus)
        self.assertEqual(self.store.order(replacement)['modality'],'normal')


class HttpTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp=tempfile.TemporaryDirectory()
        cls.application=Application(cls.temp.name,start_worker=False)
        cls.server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
        cls.server.application=cls.application
        cls.thread=threading.Thread(target=cls.server.serve_forever,daemon=True);cls.thread.start()
        cls.base=f'http://127.0.0.1:{cls.server.server_port}'

    @classmethod
    def tearDownClass(cls):cls.server.shutdown();cls.server.server_close();cls.temp.cleanup()

    def request(self,path,body=None,headers=None):
        data=json.dumps(body).encode() if body is not None else None
        req=urllib.request.Request(self.base+path,data=data,headers=headers or {})
        with urllib.request.urlopen(req) as r:return r.status,r.read()

    def test_static_and_api(self):
        status,body=self.request('/')
        self.assertEqual(status,200);self.assertIn(b'<title>SALESORDERDESK</title>',body)
        _,body=self.request('/api/state');self.assertEqual(json.loads(body)['settings']['mode'],'simulation')

    def test_mutations_require_local_header_and_origin(self):
        with self.assertRaises(urllib.error.HTTPError) as cm:self.request('/api/demo',{})
        self.assertEqual(cm.exception.code,403)
        with self.assertRaises(urllib.error.HTTPError) as cm:self.request('/api/demo',{}, {'X-Nexo-Local':'1','Origin':'https://example.org'})
        self.assertEqual(cm.exception.code,403)

    def test_import_through_http(self):
        raw=b'DESCRICAO;CODIGO TOTVS;QTD VD\nProduto;123;6\n'
        body={'empresa_id':'payot','filename':'http.csv','content':base64.b64encode(raw).decode(),'metadata':dict(reference='HTTP-1',client_name='Loja teste',cnpj='11222333000181',client_code='1',client_shop='01',destination='Loja teste',delivery_date=date.today().isoformat())}
        _,result=self.request('/api/import',body,{'X-Nexo-Local':'1'})
        self.assertFalse(json.loads(result)['duplicate'])
        _,result=self.request('/api/import',body,{'X-Nexo-Local':'1'})
        self.assertTrue(json.loads(result)['duplicate'])


if __name__=='__main__':unittest.main(verbosity=2)
