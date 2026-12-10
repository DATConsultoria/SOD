import io
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, PropertyMock, patch
from urllib.error import HTTPError

from selenium.common.exceptions import InvalidSessionIdException, WebDriverException

from nexo.executor import (CLIENT_LOOKUP_FIELDS, PROTHEUS_PRODUCTS, PROTHEUS_SUBMIT, ErpOrderDialogError, ErpSaveRejected, ErpSessionCloseError, ItemProcessingError, OrderDataError,
                           ProfileError, SubmissionPaused, browser_data_dir, profile_health)
from nexo.firebase_queue import FirebaseError, FirebaseLoginError, FirestoreQueue
from robo_firebase import BrBrandRunner, CloudRunner, desktop_main


class FirestorePilotAccessTests(unittest.TestCase):
    def test_desktop_distinguishes_invalid_sod_credentials_from_denied_queue_access(self):
        body = b'{"error":{"status":"INVALID_ARGUMENT","message":"INVALID_LOGIN_CREDENTIALS"}}'
        error = HTTPError('https://example.test', 400, 'Bad Request', None, io.BytesIO(body))
        with patch('nexo.firebase_queue.urllib.request.urlopen', side_effect=error):
            with self.assertRaises(FirebaseLoginError) as rejected:
                FirestoreQueue({'projectId':'test','apiKey':'fake-key'}, 'sod@example.test', 'example-secret')
        for failure, expected in (
                (rejected.exception, 'O SOD recusou o e-mail ou a senha.'),
                (FirebaseError(403, 'PERMISSION_DENIED'), 'O SOD não liberou o acesso à fila.')):
            with self.subTest(reason=failure.label):
                payload = {'command':'connect','email':'sod@example.test','password':'example-secret'}
                with patch('robo_firebase.sys.stdin', io.StringIO(json.dumps(payload))), \
                        patch('robo_firebase.queue_config'), patch('robo_firebase.open_queue', side_effect=failure), \
                        patch('robo_firebase.SeleniumExecutor') as executor, patch('robo_firebase.desktop_event') as events:
                    self.assertEqual(desktop_main(SimpleNamespace()), 1)
                executor.assert_not_called()
                self.assertIn(expected, events.call_args.kwargs['message'])
                self.assertNotIn(payload['password'], events.call_args.kwargs['message'])

    def test_administrator_binds_the_company_without_overwriting_the_profile(self):
        queue = FirestoreQueue.__new__(FirestoreQueue)
        queue.database = 'https://firestore.example.test/v1/projects/test/databases/(default)/documents'
        queue.uid = 'conta-convidada'
        queue.email = 'admin@example.test'
        queue.get_token = Mock(return_value='test-token')
        queue.owner_url = f'{queue.database}/users/{queue.uid}'
        company_record = {'name': 'codigos_empresa/1234567890', 'updateTime': '1',
                          'fields': {'empresa': {'stringValue': 'empresa-da-fila'}}}

        for profile in ('administrador', 'piloto', 'operador', 'consulta'):
            with self.subTest(profile=profile):
                queue.owner_url = f'{queue.database}/users/{queue.uid}'
                access = {'name': 'users/empresa-da-fila/acessos/admin@example.test', 'updateTime': '2',
                          'fields': {'perfil': {'stringValue': profile}, 'usuario_id': {'stringValue': ''}}}
                with patch('nexo.firebase_queue.request', side_effect=[company_record, access, {}]) as fetch:
                    if profile in ('operador', 'consulta'):
                        with self.assertRaisesRegex(ValueError, 'Piloto ou Administrador'):
                            queue.select_company('1234567890')
                        self.assertEqual(fetch.call_count, 2)
                        self.assertTrue(queue.owner_url.endswith('/users/conta-convidada'))
                        continue
                    queue.select_company('1234567890')

                self.assertTrue(queue.owner_url.endswith('/users/empresa-da-fila'))
                request_url, payload, method, token = fetch.call_args.args
                self.assertEqual((request_url, method, token), (f'{queue.database}:commit', 'POST', 'test-token'))
                self.assertEqual(payload['writes'], [{
                    'update': {'name': access['name'], 'fields': {'usuario_id': {'stringValue': queue.uid}}},
                    'updateMask': {'fieldPaths': ['usuario_id']},
                    'currentDocument': {'updateTime': access['updateTime']},
                }])


class RobotRuntimeTests(unittest.TestCase):
    def test_rejected_save_keeps_review_and_releases_the_next_order(self):
        queue=Queue()
        runner=CloudRunner(queue,Path('missing.json'),report=lambda _:None)
        runner.renew()
        first=({'id':'a'*64,'status':'queued'},'version-a')
        second=({'id':'b'*64,'status':'queued'},'version-b')

        def save(order, stage, **options):
            stage('Gravando pedido no ERP',submission=True)
            if order['id']==first[0]['id']:
                raise ErpSaveRejected('O Protheus recusou a gravação após as tentativas.')
            return '001235'

        with patch.object(runner,'check_order'), patch.object(runner,'allow_submit',return_value=True), \
                patch('robo_firebase.SeleniumExecutor') as executor:
            executor.return_value.run.side_effect=save
            runner.execute(first)
            runner.execute(second)
        statuses=[(key[0],data['status']) for group,key,data in queue.writes if group=='orders']
        self.assertEqual(statuses,[('a','running'),('a','running'),('a','review'),
                                  ('b','running'),('b','running'),('b','confirmed')])
        rejected=next(data for group,key,data in queue.writes
                      if group=='orders' and key==first[0]['id'] and data['status']=='review')
        self.assertTrue(rejected['submission_started'])
        self.assertIn('Gravação recusada',rejected['stage'])

    def test_item_error_releases_all_windows_and_keeps_the_next_order_available(self):
        queue = Queue()
        owner = CloudRunner(queue, Path('missing.json'), report=lambda _: None)
        slot = CloudRunner(queue, owner.profile, coordinator=owner, report=lambda _: None)
        owner.renew()
        record = ({'id':'a' * 64,'status':'queued'}, 'queued')
        with patch.object(slot, 'check_order'), patch('robo_firebase.SeleniumExecutor') as executor:
            executor.return_value.run.side_effect = ItemProcessingError('Produto 9 de 20: aviso do ERP.')
            slot.execute(record)
        self.assertTrue(owner.can_reserve())
        self.assertTrue(slot.can_reserve())
        self.assertFalse(slot.order_attempted.is_set())
        self.assertIn('próximo pedido', queue.writes[-1][2]['stage'])
        self.assertEqual(queue.writes[-1][2]['status'], 'failed')

    def test_failed_draft_releases_its_window_and_prepares_the_next_order(self):
        queue=Queue()
        runner=CloudRunner(queue,Path('missing.json'),report=lambda _:None)
        runner.renew()
        first=({'id':'a'*64,'status':'queued'},'version-a')
        second=({'id':'b'*64,'status':'queued'},'version-b')
        blocked,next_driver=Mock(),Mock()
        with patch.object(runner,'check_order'), patch('robo_firebase.SeleniumExecutor') as executor:
            executor.return_value.run.side_effect=[
                SubmissionPaused(blocked,None,reason='O botão do aviso não respondeu.'),
                SubmissionPaused(next_driver,None),
            ]
            runner.execute(first)
            self.assertFalse(runner.order_attempted.is_set())
            runner.execute(second)
        blocked.quit.assert_called_once()
        next_driver.quit.assert_not_called()
        self.assertIs(runner.held_driver,next_driver)
        self.assertEqual([(name,data['status']) for group,name,data in queue.writes if group=='orders'],
                         [('a'*64,'running'),('a'*64,'failed'),('b'*64,'running'),('b'*64,'review')])

    def test_unreleased_product_editor_fails_the_order_and_releases_the_worker(self):
        queue=Queue()
        owner=CloudRunner(queue,Path('missing.json'),report=lambda _:None)
        slot=CloudRunner(queue,owner.profile,coordinator=owner,report=lambda _:None)
        owner.renew()
        record=({'id':'a'*64,'status':'queued'},'version-a')
        draft=Mock()
        with patch.object(slot,'check_order'), patch('robo_firebase.SeleniumExecutor') as executor:
            executor.return_value.run.side_effect=SubmissionPaused(
                draft,None,reason='A grade do pedido continua bloqueada.')
            slot.execute(record)
        draft.quit.assert_called_once_with()
        self.assertIsNone(slot.held_driver)
        self.assertFalse(slot.order_attempted.is_set())
        self.assertTrue(owner.can_reserve())
        self.assertEqual(queue.writes[-1][2]['status'],'failed')

    def test_startup_opens_erp_with_an_empty_queue_and_reuses_session(self):
        queue, driver = Queue(), Mock()
        runner = CloudRunner(queue, Path('missing.json'), unattended=True, prepare_on_start=True, report=lambda _: None)
        runner.heartbeat = time.monotonic()
        queue.orders = lambda *_: []
        with patch('robo_firebase.pilot_health', return_value={'ready': True, 'issues': []}), \
             patch('robo_firebase.SeleniumExecutor') as factory, patch.object(runner, 'check_order'):
            executor = factory.return_value
            executor.open_session.return_value = driver
            executor.session_is_ready.return_value = True
            runner.run_next_order()
            self.assertIs(runner.standby_driver, driver)
            self.assertTrue(runner.standby_verified.is_set())
            executor.open_session.assert_called_once_with(runner.report, unattended=True)
            self.assertEqual(queue.writes, [])

            order = {'id':'a' * 64, 'status':'queued'}
            queue.orders = lambda status, _: [(order, 'queued')] if status == 'queued' else []
            executor.run_authenticated.side_effect = OrderDataError('Pedido inválido no teste.')
            runner.run_next_order()
            self.assertIs(executor.run_authenticated.call_args.args[2], driver)
            self.assertTrue(executor.run_authenticated.call_args.kwargs['stop_before_save'])
            executor.run.assert_not_called()
            executor.open_session.assert_called_once()
            self.assertIsNone(runner.standby_driver)
            self.assertFalse(queue.writes[-1][2]['submission_started'])

    def test_automatic_startup_opens_the_browser_with_the_saved_visibility(self):
        def run_with_queue_connection(runner, **_):
            runner.heartbeat = time.monotonic()
            runner.run_next_order()

        for settings, unattended in (({}, True), ({'show_browser': False}, True), ({'show_browser': True}, False)):
            with self.subTest(settings=settings):
                queue, driver = Queue(), Mock()
                queue.orders = lambda *_: []
                payload = {'command': 'automatic', 'email': 'loja@example.test',
                           'password': 'teste-fluxo', 'empresa': '1000000001', **settings}
                args = SimpleNamespace(profile=Path('unused.json'), data_dir=Path('unused'))
                with patch('robo_firebase.sys.stdin', io.StringIO(json.dumps(payload) + '\n')), \
                     patch('robo_firebase.queue_config'), patch('robo_firebase.open_queue', return_value=queue), \
                     patch('robo_firebase.load_profile', return_value={}), \
                     patch('robo_firebase.pilot_health', return_value={'ready': True, 'issues': []}), \
                     patch('robo_firebase.threading.Thread'), patch('robo_firebase.desktop_event'), \
                     patch('robo_firebase.SeleniumExecutor') as factory, \
                     patch.object(CloudRunner, 'run', autospec=True,
                                  side_effect=run_with_queue_connection):
                    factory.return_value.open_session.return_value = driver
                    self.assertEqual(desktop_main(args), 0)
                    self.assertIs(factory.return_value.open_session.call_args.kwargs['unattended'], unattended)
                    self.assertEqual(queue.writes, [])

    def test_startup_keeps_order_queued_if_erp_login_fails(self):
        queue = Queue()
        runner = CloudRunner(queue, Path('missing.json'), unattended=True, prepare_on_start=True, report=lambda _: None)
        runner.heartbeat = time.monotonic()
        with patch('robo_firebase.pilot_health', return_value={'ready': True, 'issues': []}), \
             patch('robo_firebase.SeleniumExecutor') as factory:
            factory.return_value.open_session.side_effect = RuntimeError('Falha ao entrar no ERP.')
            runner.run_next_order()
            runner.run_next_order()
            factory.return_value.open_session.assert_called_once()
            self.assertEqual(queue.writes, [])
            self.assertFalse(runner.standby_verified.is_set())
            self.assertIsNotNone(runner.erp_retry_at)
            self.assertIn('Falha ao entrar', runner.block_reason)

    def test_extra_window_picks_priority_only_after_its_login_succeeds(self):
        queue = Queue()
        regular = ({'id':'a' * 64,'status':'queued'}, 'a')
        priority = ({'id':'b' * 64,'status':'queued','prioridade_fila':True}, 'b')
        pending = [regular,priority]
        queue.orders = lambda status,limit: pending[:limit] if status == 'queued' else []
        owner = CloudRunner(queue, Path('missing.json'), unattended=True, prepare_on_start=True, report=lambda _: None)
        owner.standby_verified.set()
        owner.heartbeat = time.monotonic()
        slot = CloudRunner(queue, owner.profile, unattended=True, report=lambda _: None, coordinator=owner, window=2)
        owner.windows = [slot]

        def open_session(*args, **kwargs):
            self.assertEqual(queue.writes, [])
            pending.reverse()
            return Mock()

        with patch('robo_firebase.pilot_health', return_value={'ready':True,'issues':[]}), \
             patch.object(slot,'executor') as factory, patch.object(slot,'execute_reserved') as execute:
            factory.return_value.open_session.side_effect = open_session
            slot.run_next_window_order()
            self.assertEqual(queue.writes[0][1], priority[0]['id'])
            self.assertIsNotNone(slot.standby_driver)
            execute.assert_called_once()

    def test_manual_connection_verifies_new_erp_access_before_taking_orders(self):
        profile = {'login_steps': [{'action': 'fill', 'value': '{{password}}'},
                                   {'action': 'fill', 'value': '{{seller_password}}'}]}
        for verifies, fails in ((True, False), (True, True), (False, False)):
            with self.subTest(verifies=verifies, fails=fails):
                payload = {'command': 'connect', 'email': 'loja@example.test', 'password': 'teste-fluxo',
                           'empresa': '1000000001', 'totvs_password': 'teste-erp', 'seller_password': 'teste-vendedor',
                           'verify_erp_access': verifies}
                args = SimpleNamespace(profile=Path('unused.json'), data_dir=Path('unused'))
                with patch('robo_firebase.sys.stdin', io.StringIO(json.dumps(payload) + '\n')), \
                     patch('robo_firebase.queue_config'), patch('robo_firebase.open_queue'), \
                     patch('robo_firebase.load_profile', return_value=profile), \
                     patch('robo_firebase.profile_health', return_value={'ready': True, 'issues': []}), \
                     patch('robo_firebase.threading.Thread'), patch('robo_firebase.CloudRunner') as runner, \
                     patch('robo_firebase.SeleniumExecutor') as executor, patch('robo_firebase.desktop_event') as events:
                    runner.return_value.drain.is_set.return_value = False
                    runner.return_value.run.side_effect = lambda on_connected: on_connected()
                    if fails:
                        executor.return_value.check_access.side_effect = ProfileError('Verificação recusada.')
                    result = desktop_main(args)
                kinds = [call.args[0] for call in events.call_args_list]
                if fails:
                    self.assertEqual((result, kinds), (1, ['flow_access_checked', 'error']))
                    runner.return_value.run.assert_not_called()
                elif verifies:
                    self.assertEqual((result, kinds), (0, ['flow_access_checked', 'access_checked', 'connected', 'disconnected']))
                    self.assertTrue(events.call_args_list[1].kwargs['protheus'])
                    self.assertTrue(events.call_args_list[1].kwargs['seller'])
                else:
                    self.assertEqual((result, kinds), (0, ['flow_access_checked', 'connected', 'disconnected']))
                    executor.assert_not_called()

    def test_browser_diagnosis_reports_http_404_instead_of_success(self):
        driver = Mock(current_url='http://127.0.0.1/erp')
        driver.execute_script.return_value = 404
        args = SimpleNamespace(profile=Path('unused.json'))
        with patch('robo_firebase.sys.stdin', io.StringIO('{"command":"diagnose"}\n')), \
             patch('robo_firebase.load_profile', return_value={'url': driver.current_url}), \
             patch('robo_firebase.create_driver', return_value=driver), \
             patch('robo_firebase.desktop_event') as events:
            self.assertEqual(desktop_main(args), 1)
        self.assertEqual([call.args[0] for call in events.call_args_list], ['log', 'error'])
        self.assertIn('HTTP 404', events.call_args.kwargs['message'])
        driver.quit.assert_called_once()

    def test_automatic_runner_continues_the_queue_after_safely_recording_evidence(self):
        with tempfile.TemporaryDirectory() as folder:
            evidence = Path(folder) / 'primeiro-item.png'
            evidence.touch()
            queue = Queue()
            runner = CloudRunner(queue, Path('missing.json'), unattended=True, report=lambda _: None)
            runner.renew()
            closed = []
            driver = type('Driver', (), {'quit': lambda self: closed.append(True)})()
            record = ({'id': 'a' * 64, 'status': 'queued'}, 'queued')
            with patch.object(runner, 'check_order'), patch('robo_firebase.SeleniumExecutor') as executor:
                executor.return_value.run.side_effect = SubmissionPaused(driver, evidence)
                runner.execute(record)
            self.assertEqual(closed, [True])
            self.assertFalse(runner.order_attempted.is_set())
            self.assertEqual(queue.writes[-1][2]['status'], 'review')
            self.assertFalse(queue.writes[-1][2]['submission_started'])

    def test_missing_customer_records_the_reason_and_keeps_the_queue_available(self):
        queue = Queue()
        paused = Mock()
        runner = CloudRunner(queue, Path('missing.json'), report=lambda _: None, on_paused=paused)
        runner.renew()
        record = ({'id': 'a' * 64, 'status': 'queued'}, 'queued')
        reason = 'O CNPJ do pedido não apareceu na consulta de clientes do Protheus.'
        with patch.object(runner, 'check_order'), patch('robo_firebase.SeleniumExecutor') as executor:
            executor.return_value.run.side_effect = OrderDataError(reason)
            runner.execute(record)
        self.assertFalse(runner.order_attempted.is_set())
        self.assertEqual(runner.block_reason, '')
        self.assertIn(reason, queue.writes[-1][2]['stage'])
        self.assertIn('próximo pedido', queue.writes[-1][2]['stage'])
        self.assertEqual(queue.writes[-1][2]['status'], 'failed')
        paused.assert_not_called()

    def test_order_failure_is_saved_before_the_next_order_even_after_a_lost_connection(self):
        queue = Queue()
        runner = CloudRunner(queue, Path('missing.json'), report=lambda _: None)
        runner.renew()
        first = ({'id': 'a' * 64, 'status': 'queued'}, 'version-a')
        second = ({'id': 'b' * 64, 'status': 'queued'}, 'version-b')
        original_patch = queue.patch
        rejected_write = False

        def fail_first_write(group, name, data, previous=None):
            nonlocal rejected_write
            if data.get('status') == 'failed' and not rejected_write:
                rejected_write = True
                raise OSError('Conexão indisponível.')
            return original_patch(group, name, data, previous)

        with patch.object(queue, 'patch', side_effect=fail_first_write), patch.object(runner, 'check_order'), \
             patch('robo_firebase.SeleniumExecutor') as executor:
            executor.return_value.run.side_effect = [ErpOrderDialogError('REGBLOQ. Aviso do Protheus fechado.'), SubmissionPaused(Mock(), None)]
            with self.assertRaises(OSError):
                runner.execute(first)
            self.assertIsNotNone(runner.pending_failure)
            self.assertFalse(runner.order_attempted.is_set())
            runner.execute(second)
        self.assertIsNone(runner.pending_failure)
        recorded = [(name, data['status']) for group, name, data in queue.writes if group == 'orders']
        self.assertEqual(recorded, [('a' * 64, 'running'), ('a' * 64, 'failed'),
                                    ('b' * 64, 'running'), ('b' * 64, 'review')])
        self.assertIn('REGBLOQ', queue.writes[-3][2]['events'][0]['message'])
        self.assertIn('próximo pedido', queue.writes[-3][2]['stage'])
        self.assertFalse(queue.writes[-3][2]['submission_started'])

    def test_automatic_save_records_intent_and_retries_receipt_without_resending(self):
        queue = Queue()
        runner = CloudRunner(queue, Path('missing.json'), report=lambda _: None)
        runner.renew()
        first = ({'id': 'a' * 64, 'status': 'queued'}, 'version-a')
        second = ({'id': 'b' * 64, 'status': 'queued'}, 'version-b')
        original_patch = queue.patch
        rejected_write = False

        def fail_once(group, name, data, previous=None):
            nonlocal rejected_write
            if data.get('status') == 'confirmed' and not rejected_write:
                rejected_write = True
                raise OSError('Conexão temporariamente indisponível.')
            return original_patch(group, name, data, previous)

        def run(order, stage, *, stop_before_save, unattended):
            self.assertFalse(stop_before_save)
            reference = '001234' if order['id'] == first[0]['id'] else '001235'
            omitted = [{'position':2,'code':'777','reason':'rejected'}] if reference=='001234' else []
            stage('Gravando pedido no ERP', submission=True,
                  draft={'reference':reference,'item_count':1,'units':6,'omitted':omitted})
            return reference

        with patch.object(queue, 'patch', side_effect=fail_once), patch.object(runner, 'check_order'), \
             patch('robo_firebase.load_profile', return_value={'allow_submit': True}), \
             patch('robo_firebase.SeleniumExecutor') as executor:
            executor.return_value.run.side_effect = run
            with self.assertRaises(OSError):
                runner.execute(first)
            self.assertIsNotNone(runner.pending_receipt)
            runner.execute(second)
        self.assertIsNone(runner.pending_receipt)
        writes = [(key, data['status'], data['submission_started'], data.get('external_ref'))
                  for group, key, data in queue.writes if group == 'orders']
        self.assertEqual(writes, [
            ('a' * 64, 'running', False, None), ('a' * 64, 'running', True, None),
            ('a' * 64, 'confirmed', True, '001234'), ('b' * 64, 'running', False, None),
            ('b' * 64, 'running', True, None), ('b' * 64, 'confirmed', True, '001235')
        ])
        partial=next(data for group,key,data in queue.writes
                     if group=='orders' and key==first[0]['id'] and data['status']=='confirmed')
        self.assertIn('1 de 2 itens gravados',partial['stage'])
        draft=next(event['erp_draft'] for event in partial['events'] if 'erp_draft' in event)
        self.assertEqual(draft['omitted'],[{'position':2,'code':'777','reason':'rejected'}])

    def test_technical_failure_recovers_without_claiming_another_order_while_unavailable(self):
        queue = Queue()
        runner = CloudRunner(queue, Path('missing.json'), report=lambda _: None)
        runner.renew()
        first = ({'id': 'a' * 64, 'status': 'queued'}, 'version-a')
        second = ({'id': 'b' * 64, 'status': 'queued'}, 'version-b')
        with patch.object(runner, 'check_order'), patch('robo_firebase.SeleniumExecutor') as executor:
            executor.return_value.run.side_effect = [ProfileError('Falha ao autenticar no ERP.'), SubmissionPaused(Mock(),None)]
            runner.execute(first)
            runner.execute(second)
            executor.return_value.run.assert_called_once()
            self.assertFalse(runner.recover_erp_access())
            executor.return_value.check_access.assert_not_called()
            self.assertIn('Falha ao autenticar', runner.block_reason)
            executor.return_value.check_access.side_effect = [ProfileError('ERP em manutenção.'), None]
            with patch('robo_firebase.time.monotonic', return_value=runner.erp_retry_at):
                self.assertFalse(runner.recover_erp_access())
                self.assertIn('manutenção',runner.block_reason)
            self.assertEqual(runner.erp_retry_delay,60)
            with patch('robo_firebase.time.monotonic', return_value=runner.erp_retry_at):
                runner.renew()
                self.assertTrue(runner.recover_erp_access())
                runner.execute(second)
            self.assertEqual(executor.return_value.check_access.call_count,2)
            self.assertEqual(executor.return_value.run.call_count,2)
            self.assertEqual(executor.return_value.run.call_args.args[0]['id'],'b'*64)
            self.assertEqual(runner.block_reason,'')
        self.assertEqual([(name,data['status']) for group,name,data in queue.writes if group=='orders'],
                         [('a'*64,'running'),('a'*64,'failed'),('b'*64,'running'),('b'*64,'review')])

    def test_recovery_closes_the_previous_session_before_another_browser_opens(self):
        runner = CloudRunner(Queue(), Path('missing.json'), report=lambda _:None)
        runner.renew()
        driver = Mock()
        driver.quit.side_effect = [OSError('Janela ocupada'), None]
        pending = ({'id':'a'*64,'status':'queued'}, 'version-a')
        with patch.object(runner,'check_order'), patch('robo_firebase.SeleniumExecutor') as executor:
            executor.return_value.run.side_effect = ErpSessionCloseError(driver)
            runner.execute(pending)
            with patch('robo_firebase.time.monotonic',return_value=runner.erp_retry_at):
                self.assertFalse(runner.recover_erp_access())
            executor.return_value.check_access.assert_not_called()
            with patch('robo_firebase.time.monotonic',return_value=runner.erp_retry_at):
                runner.renew()
                self.assertTrue(runner.recover_erp_access())
            executor.return_value.check_access.assert_called_once()
        self.assertEqual(driver.quit.call_count,2)
        self.assertIsNone(runner.recovery_driver)

    def test_automatic_runner_records_failure_if_the_screenshot_is_missing_and_keeps_listening(self):
        queue = Queue()
        runner = CloudRunner(queue, Path('missing.json'), unattended=True, report=lambda _:None)
        runner.renew()
        driver = Mock()
        with patch.object(runner,'check_order'), patch('robo_firebase.SeleniumExecutor') as executor:
            executor.return_value.run.side_effect = SubmissionPaused(driver,None)
            runner.execute(({'id':'a'*64,'status':'queued'},'version-a'))
        driver.quit.assert_called_once()
        self.assertEqual(queue.writes[-1][2]['status'],'failed')
        self.assertIn('evidência',queue.writes[-1][2]['stage'])
        self.assertFalse(runner.order_attempted.is_set())

    def test_utf8_bom_profile_and_missing_modalities(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'perfil.json'
            profile = {
                'enabled': True, 'allow_submit': True, 'url': 'http://127.0.0.1',
                'prepare_steps': [{'selector': '#cliente'}], 'item_steps': [{'selector': '#produto'}],
                'submit': {'selector': '#salvar'}, 'success': {'selector': '#sucesso'},
                'confirmation': {'selector': '#numero'}, 'modalities': {'normal': {}}
            }
            path.write_text(json.dumps(profile), encoding='utf-8-sig')
            self.assertTrue(profile_health(path)['ready'])
            profile['modalities'] = {}
            path.write_text(json.dumps(profile), encoding='utf-8')
            self.assertFalse(profile_health(path)['ready'])

    def test_malformed_profile_reports_issues(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'perfil.json'
            path.write_text('{"enabled":true,"timeout":0,"submit":[],"confirmation":null,"item_steps":"bad"}')
            health = profile_health(path)
            self.assertFalse(health['ready'])
            self.assertGreater(len(health['issues']), 3)

    def test_customer_lookup_profile_accepts_order_without_erp_code_or_store(self):
        order = {'execution_mode':'selenium', 'is_demo':False, 'modality':'normal', 'cnpj':'11222333000181',
                 'destination':'Recife', 'delivery_date':'2026-11-26',
                 'items':[{'target_code':'1234','qty':6}]}
        CloudRunner.check_order(order, lookup_customer=True)
        with self.assertRaisesRegex(ValueError, 'código e loja do cliente'):
            CloudRunner.check_order(order, lookup_customer=False)
        with self.assertRaisesRegex(ValueError, 'CNPJ ou o código'):
            CloudRunner.check_order({**order,'cnpj':''}, lookup_customer=True)
        code_only={**order,'cnpj':'','client_code':'000123'}
        CloudRunner.check_order(code_only, lookup_customer=True)
        with self.assertRaisesRegex(ValueError, 'busca de cliente por código'):
            CloudRunner.check_order(code_only, lookup_customer=False)
        with self.assertRaisesRegex(ValueError, 'Código do cliente inválido'):
            CloudRunner.check_order({**code_only,'client_code':'##'}, lookup_customer=True)
        with self.assertRaisesRegex(ValueError, 'Dados do cliente'):
            CloudRunner.check_order({**code_only,'cnpj':'1234'}, lookup_customer=True)

    def test_worker_announces_cnpj_lookup_only_when_the_profile_supports_it(self):
        for settings, version in (({'ready':True,'lookup_customer':True},5),
                                  ({'ready':True,'lookup_customer':False},2),
                                  ({'ready':False,'lookup_customer':True},2)):
            with self.subTest(settings=settings):
                queue = Queue()
                runner = CloudRunner(queue, Path('missing.json'), report=lambda _:None)
                with patch('robo_firebase.profile_health', return_value={'issues':[],**settings}):
                    self.assertTrue(runner.renew())
                self.assertEqual(queue.agent[0]['versao_fila'], version)

    def test_legacy_protheus_profile_announces_payot_without_changing_the_file(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/'perfil.json'
            profile = {
                'enabled':True,'url':'https://erp.example.test','allow_submit':False,
                'modalities':{'normal':{}},
                'submit':{'by':'deep_css','selector':PROTHEUS_SUBMIT},
                'prepare_steps':[{'action':'lookup_customer','by':'deep_css','selector':'button',
                                  'lookup':dict.fromkeys(CLIENT_LOOKUP_FIELDS,'campo')}],
                'item_steps':[{'action':'fill_cell','by':'deep_css','value':'{{target_code}}',
                               'selector':PROTHEUS_PRODUCTS+'td[id="1"]'}],
            }
            config = json.dumps(profile)
            path.write_text(config)
            queue = Queue()
            runner = CloudRunner(queue,path,report=lambda _:None)
            runner.block_reason = 'Localizando Pedidos de Venda.'
            self.assertTrue(runner.renew())
            self.assertEqual(queue.agent[0]['versao_fila'],7)
            self.assertFalse(queue.agent[0]['ready'])
            self.assertFalse(runner.allow_submit())
            self.assertEqual(path.read_text(),config)

            for change in (
                {'modalities':{'normal':{},'tester':{'payot_remittance':False}}},
                {'item_steps':[{'action':'fill_cell','by':'id','value':'{{target_code}}','selector':'produto'}]},
            ):
                path.write_text(json.dumps({**profile, **change}))
                self.assertTrue(runner.renew())
                self.assertEqual(queue.agent[0]['versao_fila'],5)

    def test_runner_records_customer_resolved_in_erp_when_ready_for_review(self):
        queue = Queue()
        runner = CloudRunner(queue, Path('missing.json'), report=lambda _:None)
        runner.renew()
        record = ({'id':'a'*64,'status':'queued','cnpj':'11222333000181','client_name':''}, 'version-a')
        customer = {'client_name':'Cliente localizado', 'client_code':'00001', 'client_shop':'02'}
        with patch.object(runner, 'check_order'), patch('robo_firebase.SeleniumExecutor') as executor:
            executor.return_value.run.side_effect = SubmissionPaused(Mock(), None, customer=customer)
            runner.execute(record)
        saved = queue.writes[-1][2]
        self.assertEqual(saved['status'], 'review')
        self.assertEqual(saved['cnpj'], record[0]['cnpj'])
        self.assertEqual({key:saved[key] for key in customer}, customer)
        self.assertFalse(saved['submission_started'])

    def test_concurrent_robot_cannot_take_active_account(self):
        queue = Queue()
        queue.agent = ({'worker_id': 'other', 'last_seen': current_timestamp()}, 'one')
        runner = CloudRunner(queue, Path('missing.json'))
        self.assertFalse(runner.renew())
        self.assertEqual(queue.writes, [])

    def test_automatic_pilot_waits_for_previous_connection_then_starts_queue(self):
        queue = Queue()
        queue.agent = ({'worker_id': 'previous', 'last_seen': current_timestamp(), 'ready': False}, 'old')
        connected, report = Mock(), Mock()
        runner = CloudRunner(queue, Path('missing.json'), report=report, prepare_on_start=True)

        def release_previous_connection(_):
            connected.assert_not_called()
            self.assertEqual(queue.writes, [])
            queue.agent = ({**queue.agent[0], 'last_seen': ''}, 'released')

        with patch.object(runner.drain, 'wait', side_effect=release_previous_connection) as wait, \
             patch.object(runner, 'run_queue') as process:
            runner.run(on_connected=connected)
        wait.assert_called_once()
        connected.assert_called_once()
        process.assert_called_once()
        self.assertIn('retomada automaticamente', report.call_args_list[0].args[0])
        self.assertEqual(queue.agent[0]['last_seen'], '')

    def test_automatic_pilot_retries_connection_race_and_yields_to_active_pilot(self):
        queue = Queue()
        runner = CloudRunner(queue, Path('missing.json'), report=Mock(), prepare_on_start=True)

        def competing_write(*_):
            queue.agent = ({'worker_id': 'other', 'last_seen': current_timestamp()}, 'updated')
            raise FirebaseError(412, 'FAILED_PRECONDITION')

        def stop_after_detecting_other_pilot(_):
            if queue.agent[0]['worker_id'] == 'other' and wait.call_count == 2:
                runner.drain.set()

        with patch.object(queue, 'patch', side_effect=competing_write) as write, \
             patch.object(runner.drain, 'wait', side_effect=stop_after_detecting_other_pilot) as wait:
            self.assertFalse(runner.acquire_queue(once=False))
        write.assert_called_once()
        self.assertEqual(wait.call_count, 2)
        self.assertEqual(queue.agent[0]['worker_id'], 'other')

    def test_restart_takes_over_an_expired_connection(self):
        queue = Queue()
        queue.agent = ({'worker_id': 'previous', 'last_seen': '2020-01-01T00:00:00Z'}, 'expired')
        runner = CloudRunner(queue, Path('missing.json'), prepare_on_start=True)
        self.assertTrue(runner.acquire_queue(once=False))
        self.assertEqual(queue.agent[0]['worker_id'], runner.worker_id)

    def test_startup_failure_releases_the_connection_before_retry(self):
        queue = Queue()
        runner = CloudRunner(queue, Path('missing.json'), report=Mock(), prepare_on_start=True)
        with self.assertRaisesRegex(RuntimeError, 'falha na inicialização'):
            runner.run(on_connected=Mock(side_effect=RuntimeError('falha na inicialização')))
        self.assertFalse(queue.agent[0]['ready'])
        self.assertEqual(queue.agent[0]['last_seen'], '')

    def test_parallel_windows_reserve_once_and_continue_independently(self):
        class ParallelQueue(Queue):
            def __init__(self):
                super().__init__()
                self.lock = threading.Lock()
                self.records = {name * 64: ({'id': name * 64, 'status': 'queued', 'number': name}, name)
                                for name in ('a', 'b', 'c')}

            def orders(self, status, limit):
                with self.lock:
                    return [record for record in self.records.values() if record[0]['status'] == status][:limit]

            def patch(self, collection, name, data, previous=None):
                with self.lock:
                    if collection == 'orders' and self.records[name] != previous:
                        raise FirebaseError(412, 'FAILED_PRECONDITION')
                    saved = super().patch(collection, name, data, previous)
                    if collection == 'orders':
                        self.records[name] = saved
                    return saved

        queue = ParallelQueue()
        profile_dir = tempfile.TemporaryDirectory()
        self.addCleanup(profile_dir.cleanup)
        profile = Path(profile_dir.name) / 'perfil.json'
        profile.write_text(json.dumps({'parallel_windows': 2, 'allow_submit': False}), encoding='utf8')
        runner = CloudRunner(queue, profile, report=lambda _: None)
        together = threading.Barrier(2, timeout=8)
        drivers = {name: Mock() for name in ('a', 'b', 'c')}
        drivers['a'].window_handles = []  # Only the first completed review is closed.
        drivers['b'].window_handles = ['ficha em conferência']
        runs = []

        def executor(*args, window, **kwargs):
            def run(order, stage, *, stop_before_save, unattended):
                self.assertTrue(stop_before_save)
                self.assertFalse(unattended)
                name = order['number']
                runs.append((name, window))
                if name in ('a', 'b'):
                    together.wait()
                else:
                    self.assertEqual(queue.records['b' * 64][0]['status'], 'review')
                    runner.drain.set()
                raise SubmissionPaused(drivers[name], None)
            return SimpleNamespace(run=run)

        stop_test = threading.Timer(20, runner.drain.set)
        stop_test.start()
        try:
            with patch.object(CloudRunner, 'check_order'), \
                 patch('robo_firebase.pilot_health', return_value={'ready': True, 'issues': []}), \
                 patch('robo_firebase.SeleniumExecutor', side_effect=executor):
                runner.run()
        finally:
            stop_test.cancel()
        reservations = [data for group, _, data in queue.writes
                        if group == 'orders' and data['stage'] == 'Iniciando no robô local.']
        self.assertEqual([order['number'] for order in reservations], ['a', 'b', 'c'])
        self.assertEqual({order['worker_id'] for order in reservations}, {runner.worker_id})
        self.assertNotEqual(dict(runs)['a'], dict(runs)['b'])
        self.assertEqual(dict(runs)['a'], dict(runs)['c'])
        self.assertTrue(all(record[0]['status'] == 'review' and not record[0]['submission_started']
                            for record in queue.records.values()))
        self.assertFalse(queue.agent[0]['ready'])

    def test_brbrand_opens_three_independent_reviews_then_continues_without_saving(self):
        queue = Queue()
        lock = threading.Lock()
        records = {
            name * 64: ({'id': name * 64, 'status': 'queued', 'number': name, 'supplier': 'BR BRAND',
                         'execution_mode': 'brbrand', 'is_demo': False, 'modality': 'normal', 'client_code': '000001',
                         'items': [{'target_code': 'IS001', 'qty': 2}]}, name)
            for name in ('a', 'b', 'c', 'd')
        }
        write = queue.patch

        def orders(status, limit):
            with lock:
                return [record for record in records.values() if record[0]['status'] == status][:limit]

        def commit(collection, name, data, previous=None):
            with lock:
                if collection == 'orders' and records[name] != previous:
                    raise FirebaseError(412, 'FAILED_PRECONDITION')
                saved = write(collection, name, data, previous)
                if collection == 'orders':
                    records[name] = saved
                return saved

        queue.orders, queue.patch = orders, commit
        opened = threading.Barrier(3, timeout=10)
        runs = {}

        def executor(_directory, _credentials, _browser, *, window):
            def open_session(*args, **kwargs):
                return Mock(window_handles=['ficha aberta'])

            def prepare(order, _stage, driver, *, stop_before_save, unattended):
                self.assertTrue(stop_before_save)
                self.assertFalse(unattended)
                name = order['number']
                runs[name] = window
                if name != 'd':
                    if name == 'a':
                        driver.window_handles = []
                    opened.wait()
                else:
                    self.assertEqual(len(orders('review', 4)), 3)
                    runner.drain.set()
                raise SubmissionPaused(driver, None, item_count=1)

            return SimpleNamespace(open_session=open_session, session_is_ready=lambda _driver: True,
                                   run_authenticated=prepare)

        with tempfile.TemporaryDirectory() as folder:
            runner = BrBrandRunner(queue, Path(folder)/'profile.json', Path(folder),
                                   {'username':'teste','password':'teste'}, report=lambda _: None, prepare_on_start=True)
            self.assertEqual(runner.window_count(), 3)
            stop_test = threading.Timer(16, runner.drain.set)
            stop_test.start()
            try:
                with patch('robo_firebase.BrBrandExecutor', side_effect=executor):
                    runner.run()
            finally:
                stop_test.cancel()
        self.assertEqual(set(runs.values()), {1, 2, 3})
        self.assertEqual(runs.get('a'), runs.get('d'))
        self.assertEqual(len(orders('review', 4)), 4)
        self.assertTrue(all(record[0]['submission_started'] is False for record in records.values()))
        self.assertEqual([data['number'] for group, _, data in queue.writes
                          if group == 'orders' and data['stage'] == 'Iniciando no robô local.'], ['a', 'b', 'c', 'd'])

    def test_additional_chromium_windows_reuse_only_erp_permissions(self):
        with tempfile.TemporaryDirectory() as folder:
            profile = {'browser': 'chrome', 'url': 'https://erp.example.test:8443/webapp/'}
            origin = 'https://erp.example.test:8443'
            primary = browser_data_dir(profile, folder) / 'Default' / 'Preferences'
            primary.parent.mkdir(parents=True)
            primary.write_text(json.dumps({
                'profile': {'content_settings': {'exceptions': {
                    'loopback_network': {origin + ',*': {'setting': 1}, 'https://other.example.test,*': {'setting': 1}}
                }}},
                'protocol_handler': {'allowed_origin_protocol_pairs': {origin: {'webagent': True}}},
                'account_info': [{'email': 'privado@example.test'}],
            }), encoding='utf-8')
            paths = [browser_data_dir(profile, folder, window=number) for number in (2, 3)]
            self.assertEqual(len({primary.parent.parent, *paths}), 3)
            for path in paths:
                prefs = json.loads((path / 'Default' / 'Preferences').read_text(encoding='utf-8'))
                self.assertEqual(prefs['profile']['content_settings']['exceptions']['loopback_network'],
                                 {origin + ',*': {'setting': 1}})
                self.assertEqual(prefs['protocol_handler']['allowed_origin_protocol_pairs'],
                                 {origin: {'webagent': True}})
                self.assertNotIn('account_info', prefs)

    def test_disconnect_finishes_current_order_before_release(self):
        queue = Queue()
        runner = CloudRunner(queue, Path('missing.json'), report=lambda message: None)

        def execute(record):
            runner.drain.set()
            runner.require_active()
            queue.completed = True

        runner.execute = execute
        with patch('robo_firebase.profile_health', return_value={'ready': True, 'issues': []}):
            runner.run()
        self.assertTrue(queue.completed)
        self.assertEqual(queue.agent[0]['last_seen'], '')
        self.assertFalse(queue.agent[0]['ready'])

    def test_recovery_records_uncertain_order_and_preserves_submission(self):
        queue = Queue()
        queue.orphan = ({'id': 'a' * 64, 'status': 'running', 'submission_started': True}, 'old')
        runner = CloudRunner(queue, Path('missing.json'))
        runner.recover()
        record = queue.writes[0][2]
        self.assertEqual(record['status'], 'review')
        self.assertTrue(record['submission_started'])

    def test_recovery_after_restart_makes_unsaved_order_editable(self):
        queue = Queue()
        queue.orphan = ({'id': 'a' * 64, 'status': 'running', 'submission_started': False}, 'old')
        runner = CloudRunner(queue, Path('missing.json'))
        runner.recover()
        record = queue.writes[0][2]
        self.assertEqual(record['status'], 'failed')
        self.assertFalse(record['submission_started'])
        self.assertIn('antes de Salvar', record['stage'])

    def test_order_checks_every_item_before_opening_erp(self):
        base = {'execution_mode': 'selenium', 'is_demo': False, 'modality': 'normal',
                'cnpj': '11222333000181', 'client_name': 'Loja de teste', 'client_code': '01',
                'client_shop': '02', 'destination': 'Recife', 'delivery_date': '2026-11-25'}
        first = {'target_code': '1234', 'qty': 6}
        CloudRunner.check_order({**base, 'items': [first, {'target_code': '1235', 'qty': 2}]})
        for invalid in (None, {'target_code': ' ', 'qty': 1}, {'target_code': 123, 'qty': 2},
                        {'target_code': '1235', 'qty': False}, {'target_code': '1235', 'qty': 0}):
            with self.subTest(item=invalid), self.assertRaises(ValueError):
                CloudRunner.check_order({**base, 'items': [first, invalid]})
        with self.assertRaisesRegex(ValueError, 'Data de entrega inválida'):
            CloudRunner.check_order({**base, 'delivery_date': None, 'items': [first]})

    def test_preview_limits_cloud_runner_to_one_order_and_keeps_submission_false(self):
        queue=Queue()
        runner=CloudRunner(queue,Path('missing.json'),report=lambda _:None)
        runner.renew()
        driver=type('PreviewDriver',(),{})()
        record=({'id':'a'*64,'status':'queued','items':[{'target_code':'FIRST','qty':1},{'target_code':'SECOND','qty':2}]},'queued')
        with patch.object(runner,'check_order'), patch('robo_firebase.SeleniumExecutor') as executor:
            executor.return_value.run.side_effect=SubmissionPaused(driver,None)
            runner.execute(record)
            runner.execute(({'id':'b'*64},'another'))
        executor.return_value.run.assert_called_once()
        self.assertTrue(executor.return_value.run.call_args.kwargs['stop_before_save'])
        order_writes=[data for collection,_,data in queue.writes if collection=='orders']
        self.assertEqual(order_writes[-1]['status'],'review')
        self.assertTrue(all(not item['submission_started'] for item in order_writes))
        self.assertTrue(all(item.get('external_ref','')=='' for item in order_writes))
        self.assertIs(runner.held_driver,driver)
        self.assertTrue(runner.order_attempted.is_set())

    def test_product_progress_is_visible_locally_and_periodically_in_the_queue(self):
        queue = Queue()
        report = Mock()
        runner = CloudRunner(queue, Path('missing.json'), report=report)
        statuses = [f'Preenchendo produto {number} de 3' for number in range(1, 4)]
        order = ({'id': 'a' * 64, 'status': 'queued'}, 'queued')

        def prepare(order, stage, *, stop_before_save, unattended):
            self.assertTrue(stop_before_save)
            with patch('robo_firebase.time.monotonic', side_effect=[1, 5, 12]):
                for message in statuses:
                    stage(message)
            raise SubmissionPaused(Mock(), None, item_count=3)

        with patch.object(runner, 'require_active'), patch.object(runner, 'check_order'), \
             patch.object(runner.executor(), 'run', side_effect=prepare):
            runner.execute(order)
        self.assertEqual([call.args[0] for call in report.call_args_list if call.args[0] in statuses], statuses)
        stored = [data['stage'] for group, _, data in queue.writes if group == 'orders']
        self.assertEqual([stage for stage in stored if stage in statuses], [statuses[0], statuses[2]])
        self.assertIn('Aguardando conferência antes de Salvar', stored[-1])

    def test_review_can_end_by_button_or_browser_close_without_another_login(self):
        queue = Queue()
        first, second = Mock(), Mock()
        type(second).window_handles = PropertyMock(side_effect=InvalidSessionIdException())
        pending = iter((({'id':'a'*64, 'status':'queued'}, 'first'),
                        ({'id':'b'*64, 'status':'queued'}, 'second')))
        queue.orders = lambda status, _: [next(pending)] if status == 'queued' else []
        paused, resumed = [], []

        def after_preparing():
            paused.append(runner.held_driver)
            self.assertTrue(runner.order_attempted.is_set())
            self.assertTrue(queue.agent[0]['ready'])
            if runner.held_driver is first:
                runner.review_finished.set()

        def after_review():
            self.assertIsNone(runner.held_driver)
            self.assertFalse(runner.order_attempted.is_set())
            self.assertEqual(queue.agent[0]['worker_id'], runner.worker_id)
            self.assertTrue(queue.agent[0]['last_seen'])
            resumed.append(runner.queue)
            if len(resumed) == 2:
                runner.drain.set()

        connected = Mock()
        runner = CloudRunner(queue, Path('missing.json'), report=lambda _: None,
                             on_paused=after_preparing, on_resumed=after_review)
        with patch.object(runner, 'check_order'), \
             patch('robo_firebase.profile_health', return_value={'ready':True, 'issues':[]}), \
             patch('robo_firebase.SeleniumExecutor') as executor:
            executor.return_value.run.side_effect = [SubmissionPaused(first, None), SubmissionPaused(second, None)]
            runner.run(on_connected=connected)

        connected.assert_called_once()
        self.assertEqual(paused, [first, second])
        self.assertEqual(resumed, [queue, queue])
        first.quit.assert_called_once()
        second.quit.assert_called_once()
        self.assertTrue(all(call.kwargs['stop_before_save'] for call in executor.return_value.run.call_args_list))
        reviewed = [data for group, _, data in queue.writes if group == 'orders' and data['status'] == 'review']
        self.assertEqual([order['id'] for order in reviewed], ['a'*64, 'b'*64])
        self.assertTrue(all(not order['submission_started'] for order in reviewed))

    def test_review_stays_open_if_browser_cannot_close(self):
        driver, resumed, error = Mock(), Mock(), Mock()
        runner = CloudRunner(Queue(), Path('missing.json'), on_resumed=resumed, on_review_error=error)
        runner.held_driver = driver
        runner.order_attempted.set()
        driver.window_handles = ['ficha']
        runner.finish_review(requested=False)
        driver.quit.assert_not_called()

        driver.quit.side_effect = WebDriverException('Falha de teste')
        runner.finish_review(requested=True)
        error.assert_called_once()
        resumed.assert_not_called()
        self.assertTrue(runner.order_attempted.is_set())
        self.assertIs(runner.held_driver, driver)

    def test_cancelled_order_never_reaches_erp_even_with_a_stale_queue_read(self):
        queue = Queue()
        runner = CloudRunner(queue, Path('missing.json'), report=lambda _: None)
        runner.renew()
        runner.queue_changed.clear()
        with patch.object(queue, 'patch', side_effect=FirebaseError(412, 'FAILED_PRECONDITION')) as claim, \
             patch('robo_firebase.SeleniumExecutor') as executor:
            runner.execute(({'id':'a'*64,'status':'cancelled'}, 'cancelled'))
            claim.assert_not_called()
            runner.execute(({'id':'a'*64,'status':'queued'}, 'stale'))
            claim.assert_called_once()
            executor.assert_not_called()
        self.assertTrue(runner.queue_changed.is_set())
        self.assertFalse(runner.order_attempted.is_set())

    def test_invalid_order_does_not_block_the_next_order(self):
        queue = Queue()
        runner = CloudRunner(queue, Path('missing.json'), report=lambda _:None)
        runner.renew()
        first = ({'id':'a'*64,'status':'queued'}, 'version-a')
        second = ({'id':'b'*64,'status':'queued'}, 'version-b')
        with patch.object(runner, 'check_order', side_effect=[ValueError('Pedido inválido'),None]), \
             patch('robo_firebase.SeleniumExecutor') as executor:
            executor.return_value.run.side_effect = SubmissionPaused(Mock(),None)
            runner.execute(first)
            self.assertFalse(runner.order_attempted.is_set())
            runner.execute(second)
        executor.return_value.run.assert_called_once()
        self.assertEqual(executor.return_value.run.call_args.args[0]['id'], 'b'*64)
        status = [(data['id'],data['status']) for group,_,data in queue.writes if group=='orders']
        self.assertIn(('a'*64,'failed'),status)
        self.assertIn(('b'*64,'review'),status)

    def test_supabase_does_not_start_firestore_observer(self):
        from nexo.supabase_queue import SupabaseQueue
        queue = Mock(spec=SupabaseQueue)
        queue.get.return_value = None
        runner = CloudRunner(queue, Path('missing.json'), report=lambda _:None)
        with patch.object(runner,'renew',return_value=True), patch('robo_firebase.QueueWatch') as watch:
            runner.run(on_connected=runner.drain.set)
        watch.assert_not_called()


def current_timestamp():
    from nexo.firebase_queue import timestamp
    return timestamp()


class Queue:
    def __init__(self):
        self.agent = None
        self.orphan = None
        self.writes = []
        self.completed = False

    def get(self, collection, name):
        return self.agent if name == 'agent' else None

    def patch(self, collection, name, data, previous=None):
        self.writes.append((collection, name, data))
        record = (data, str(len(self.writes)))
        if name == 'agent':
            self.agent = record
        return record

    def orders(self, status, limit):
        if status == 'running':
            return [self.orphan] if self.orphan else []
        return [({'id': 'a' * 64}, 'queued')]


if __name__ == '__main__':
    unittest.main()
