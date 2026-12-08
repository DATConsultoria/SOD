import tempfile
import unittest
from nexo.importer import read_spreadsheet
from nexo.store import Store

CSV = ('Pedido;Cliente / Empresa;CNPJ do Cliente;Cidade;UF;Produto;Qt. Pedida;Código Payot\n'
       '100;Loja A;11222333000181;Recife;PE;A;6;5702\n'
       '100;Loja A;11222333000181;Recife;PE;B;12;5811\n'
       '101;Loja B;11444777000161;Olinda;PE;C;3;48901\n'
       '102;Loja A;11222333000181;Recife;PE;D;4;48401\n')

class LoteTests(unittest.TestCase):
    def test_bloco_por_pedido_preserva_cliente_e_ordem(self):
        parsed=read_spreadsheet('lote.csv', CSV.encode())
        self.assertEqual([(g['reference'],g['rows']) for g in parsed['order_groups']], [('100',[2,3]),('101',[4]),('102',[5])])
        with tempfile.TemporaryDirectory() as root:
            store=Store(root)
            meta={'supplier':'PAYOT','reference':'ERRADA','cnpj':'99999999999999','client_name':'ERRADO',
                  'destination':'ERRADO','delivery_date':'2026-12-12','modalities':['normal'],
                  'order_customers':{'2':{'cnpj':'11444777000161','client_code':'001514','destination':'Loja manual'},
                                     '4':{'cnpj':'11222333000181'},'5':{'client_code':'000073'}}}
            result=store.import_orders(parsed,meta,'lote.csv')
            orders=[store.order(order_id) for order_id in result['ids']]
            self.assertEqual([(o['reference'],o['cnpj'],o['client_name'],o['destination'],len(o['items']),o['seq']) for o in orders],
                [('100','11444777000161','Loja A','Loja manual',2,1),('101','11222333000181','Loja B','Olinda - PE',1,2),('102','','Loja A','Recife - PE',1,3)])
            self.assertEqual([o['client_code'] for o in orders],['001514','','000073'])
            self.assertTrue(store.import_orders(parsed,meta,'lote.csv')['duplicate'])

    def test_bloco_repetido_e_identificacao_ausente_sao_rejeitados(self):
        with self.assertRaisesRegex(ValueError,'blocos separados'):
            read_spreadsheet('lote.csv',(CSV+'100;Loja A;11222333000181;Recife;PE;A;6;5702\n').encode())
        parsed=read_spreadsheet('lote.csv',CSV.replace('100;Loja A;11222333000181;Recife;PE;B','100;Loja A;;Recife;PE;B').encode())
        self.assertEqual([g['rows'] for g in parsed['order_groups']],[[2,3],[4],[5]])
        with self.assertRaisesRegex(ValueError,'Linha 3'):
            read_spreadsheet('lote.csv',CSV.replace('100;Loja A;11222333000181;Recife;PE;B','100;;11222333000181;Recife;PE;B').encode())
