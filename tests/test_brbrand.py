import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch
from pathlib import Path

from nexo.brbrand import BrBrandExecutor, PORTAL, exact_identifier
from nexo.executor import OrderDataError
from nexo.firebase_queue import BrBrandQueue, FirestoreQueue
from robo_firebase import BrBrandRunner, CloudRunner


class BrBrandTests(unittest.TestCase):
    def test_query_and_agent_are_distinct_from_protheus(self):
        original = FirestoreQueue.order_query('queued', 1)
        brbrand = BrBrandQueue.order_query('queued', 1)
        self.assertEqual(original['structuredQuery']['where']['fieldFilter']['value']['stringValue'], 'queued')
        self.assertEqual(brbrand['structuredQuery']['where']['fieldFilter']['value']['stringValue'], 'brbrand_queued')
        self.assertEqual(BrBrandQueue.agent_document('config', 'agent'), 'agent_brbrand')
        self.assertEqual(brbrand['structuredQuery']['orderBy'], original['structuredQuery']['orderBy'])

    def test_scoped_reservation_uses_its_own_status_and_keeps_priority(self):
        queue = BrBrandQueue.__new__(BrBrandQueue)
        queue.priority_revision = 'revision'
        original = {'execution_mode': 'brbrand', 'status': 'queued'}
        updated = {**original, 'status': 'running'}
        with patch.object(FirestoreQueue, 'patch', return_value=({
            **updated, 'status': 'brbrand_running'
        }, 'two')) as update:
            result = queue.patch('orders', 'one', updated, (original, 'one'))
        self.assertEqual(update.call_args.args[2]['status'], 'brbrand_running')
        self.assertEqual(update.call_args.args[2]['revisao_prioridade'], 'revision')
        self.assertEqual(update.call_args.args[3][0]['status'], 'brbrand_queued')
        self.assertEqual(result[0]['status'], 'running')

    def test_protheus_rejects_brbrand_payload_and_brbrand_cannot_submit(self):
        payload = {'execution_mode':'brbrand', 'supplier':'BR BRAND', 'is_demo':False, 'modality':'normal',
                   'client_code':'000123', 'items':[{'target_code':'IS001', 'qty':6, 'brbrand_discount':12}]}
        BrBrandRunner.check_order(payload)
        with self.assertRaises(ValueError):
            CloudRunner.check_order(payload)
        with self.assertRaises(ValueError):
            BrBrandRunner.check_order({**payload, 'supplier':'PAYOT'})
        self.assertFalse(BrBrandRunner(None, Path('unused.json')).allow_submit())

    def test_matching_distinguishes_formatted_cnpj_and_product_prefix(self):
        self.assertTrue(exact_identifier('Cliente: 11.222.333/0001-81 • 0123', '11222333000181'))
        self.assertTrue(exact_identifier('IS001T • Estoque: 20', 'IS001T'))
        self.assertFalse(exact_identifier('IS001T • Estoque: 20', 'IS001'))

    def test_payment_code_disambiguates_identical_terms(self):
        choices = [SimpleNamespace(text='128 - 42/56/70'), SimpleNamespace(text='308 - 42/56/70')]
        with self.assertRaisesRegex(OrderDataError, 'múltiplas opções'):
            BrBrandExecutor.match_option(choices, '42/56/70')
        self.assertIs(BrBrandExecutor.match_option(choices, '128'), choices[0])
        self.assertIs(BrBrandExecutor.match_option(choices[:1], '42-56-70'), choices[0])
        types = [SimpleNamespace(text='OUTRAS_SAIDAS - Bonificação - Tester (6949)'),
                 SimpleNamespace(text='OUTRAS_SAIDAS_5949 - Bonificação - Tester (5949)')]
        self.assertIs(BrBrandExecutor.match_option(types, 'OUTRAS_SAIDAS'), types[0])

    def test_open_session_starts_from_home_and_uses_new_order_button(self):
        executor = BrBrandExecutor(Path('unused'), {'username':'tester','password':'tester'}, 'chrome')
        driver, wait, new_order = Mock(), Mock(), Mock()
        with patch('nexo.brbrand.create_driver', return_value=driver), \
             patch('nexo.brbrand.WebDriverWait', return_value=wait), \
             patch.object(executor, 'orders_are_ready', return_value=True):
            wait.until.side_effect = [True, new_order, True]
            self.assertIs(executor.open_session(Mock(), unattended=True), driver)
        driver.get.assert_called_once_with(PORTAL + '/')
        new_order.click.assert_called_once()

    def test_chrome_profiles_remain_distinct_for_parallel_windows(self):
        drivers = [Mock() for _ in range(3)]
        with patch('nexo.brbrand.create_driver', side_effect=drivers) as create, \
             patch('nexo.brbrand.WebDriverWait'), patch.object(BrBrandExecutor, 'orders_are_ready', return_value=True):
            for number, driver in enumerate(drivers, 1):
                executor = BrBrandExecutor('unused', {}, 'chrome', window=number)
                self.assertIs(executor.open_session(Mock()), driver)
        self.assertEqual([call.kwargs['data_dir'].name for call in create.call_args_list],
                         ['navegador-chrome', 'navegador-chrome-janela-2', 'navegador-chrome-janela-3'])


if __name__ == '__main__':
    unittest.main()
