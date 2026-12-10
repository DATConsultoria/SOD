"""Runs on the Windows machine that can access Protheus."""
import argparse
import getpass
import json
import os
import re
import sys
import threading
import time
import uuid
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from datetime import date
from pathlib import Path

from nexo.executor import (MAX_ERP_WINDOWS, ErpSaveRejected, ErpSessionCloseError, ExecutionUncertain, OrderDataError, ProfileError, SubmissionPaused,
                           SeleniumExecutor, close_erp_session, create_driver, load_profile, profile_health,
                           supports_customer_lookup, validate_web_address)
from nexo.brbrand import BrBrandExecutor, normalized
from nexo.firebase_queue import BrBrandQueue, FirebaseError, FirebaseLoginError, FirestoreQueue, age, timestamp
from nexo.firebase_watch import QueueWatch
from nexo.importer import (PAYOT_TESTER_RATIO, generated_payot_tester, is_tester,
                           payot_tester_code, valid_cnpj)
from nexo.supabase_queue import SupabaseQueue, read_supabase_config

ROOT = Path(__file__).resolve().parent
ORDER_KEY = re.compile(r'[0-9a-f]{64}\Z')
ERP_RETRY_INITIAL = 30
ERP_RETRY_MAXIMUM = 600
PILOT_LEASE_SECONDS = 120
PILOT_RECONNECT_SECONDS = 5
DESKTOP_OUTPUT_LOCK = threading.Lock()


def pilot_health(path, *, credentials=None):
    return profile_health(path, stop_before_save=load_profile(path).get('allow_submit') is not True,
                          credentials=credentials, require_protheus_receipt=True)


def queue_config():
    config = json.loads((ROOT / 'cloud' / 'firebase-config.json').read_text(encoding='utf-8-sig'))
    supabase_path = ROOT / 'cloud' / 'supabase-config.json'
    if supabase_path.is_file():
        config['supabase'] = read_supabase_config(supabase_path)
    return config


def open_queue(config, email, password, company='', *, brbrand=False):
    if config.get('supabase'):
        if company or brbrand:
            raise ValueError('O código de empresa deste instalador usa a fila do Firestore.')
        return SupabaseQueue(config, email, password)
    queue = (BrBrandQueue if brbrand else FirestoreQueue)(config, email, password)
    queue.select_company(company)
    return queue


class CloudRunner:
    system_name = 'Protheus'
    default_window_count = 1

    def __init__(self, queue, profile, data_dir=ROOT / 'dados', credentials=None, report=None, on_paused=None,
                 unattended=False, *, on_resumed=None, on_review_error=None, coordinator=None, window=1,
                 prepare_on_start=False):
        self.queue = queue
        self.profile = profile
        self.data_dir = data_dir
        self.evidence_dir = data_dir / 'evidencias'
        self.coordinator = coordinator
        self.window = window
        self.prepare_on_start = coordinator.prepare_on_start if coordinator else prepare_on_start
        self.standby_verified = coordinator.standby_verified if coordinator else threading.Event()
        self.wake_heartbeat = coordinator.wake_heartbeat if coordinator else threading.Event()
        self.standby_driver = None
        self.worker_id = coordinator.worker_id if coordinator else uuid.uuid4().hex
        self.stop = coordinator.stop if coordinator else threading.Event()
        self.drain = coordinator.drain if coordinator else threading.Event()
        self.queue_changed = threading.Event()
        self.heartbeat = None
        self.credentials = credentials or {}
        self.report = report or (lambda message: print(message, flush=True))
        self.on_paused = on_paused or (lambda: None)
        self.on_resumed = on_resumed or (lambda: None)
        self.on_review_error = on_review_error or self.report
        self.order_attempted = threading.Event()
        self.review_finished = threading.Event()
        self.held_driver = None
        self.unattended = unattended
        self.block_reason = ''
        self.pending_failure = None
        self.pending_receipt = None
        self.erp_retry_at = None
        self.erp_retry_delay = ERP_RETRY_INITIAL
        self.recovery_driver = None
        self.reservation_lock = coordinator.reservation_lock if coordinator else threading.Lock()
        self.current_order = None
        self.windows = []
        self.selenium = None

    def window_count(self):
        count = load_profile(self.profile).get('parallel_windows', self.default_window_count)
        return count if type(count) is int and 1 <= count <= MAX_ERP_WINDOWS else 1

    def health(self):
        return pilot_health(self.profile, credentials=self.credentials)

    def allow_submit(self):
        return load_profile(self.profile).get('allow_submit') is True

    def executor(self):
        if self.selenium is None:
            self.selenium = SeleniumExecutor(self.profile, self.evidence_dir, credentials=self.credentials,
                                             window=self.window, require_protheus_receipt=True)
        return self.selenium

    def renew(self):
        record = self.queue.get('config', 'agent')
        if record and record[0].get('worker_id') != self.worker_id and age(record[0].get('last_seen')) < PILOT_LEASE_SECONDS:
            return False
        health = self.health()
        queue_version = 5 if health['ready'] and health.get('lookup_customer') else 2
        if queue_version == 5 and health.get('payot_tester'):
            queue_version = 7  # Remessa Payot com seleção de tipo de bonificação.
        if self.block_reason and health['ready']:
            health = {**health, 'ready': False, 'issues': [self.block_reason, *health['issues']]}
        session = self.windows[0].selenium if self.windows else self.selenium
        browser = getattr(session, 'last_working_browser', None) or health.get('browser', 'chrome')
        self.queue.patch('config', 'agent', {'worker_id': self.worker_id, 'last_seen': timestamp(),
                         'ready': health['ready'], 'browser': browser,
                         'issues': health['issues'][:8], 'versao_fila': queue_version}, record)
        self.heartbeat = time.monotonic()
        if not record or record[0].get('ready') != health['ready']:
            self.queue_changed.set()
        return True

    def acquire_queue(self, *, once):
        waiting = ''
        while not self.stop.is_set() and not self.drain.is_set():
            try:
                if self.renew():
                    return True
                message = ('Aguardando a liberação da fila pelo Piloto anterior. '
                           'A conexão será retomada automaticamente quando a fila ficar disponível.')
            except (OSError, FirebaseError) as exc:
                if isinstance(exc, FirebaseError) and exc.code not in (408, 409, 412, 429) and exc.code < 500:
                    raise
                if once or not self.prepare_on_start:
                    raise
                message = 'A fila ainda está indisponível. O Piloto tentará se conectar novamente.'
            if once or not self.prepare_on_start:
                raise RuntimeError('Outro Piloto enviou um sinal recente. A fila mantém uma conexão por empresa.')
            if waiting != message:
                waiting = message
                self.report(message)
            self.drain.wait(PILOT_RECONNECT_SECONDS)
        return False

    def beat(self):
        while not self.stop.is_set():
            self.wake_heartbeat.wait(25)
            self.wake_heartbeat.clear()
            if self.stop.is_set():
                return
            try:
                if not self.renew():
                    self.stop.set()
                    return
            except (OSError, FirebaseError):
                self.report('Sem resposta do banco. A conexão será verificada novamente.')

    def require_active(self):
        if self.coordinator is not None:
            return self.coordinator.require_active()
        if self.stop.is_set() or self.heartbeat is None or time.monotonic() - self.heartbeat > 60:
            raise RuntimeError('Conexão com a fila interrompida. Confira o estado do pedido no painel.')

    def finish_review(self, *, requested):
        from selenium.common.exceptions import InvalidSessionIdException, NoSuchWindowException, WebDriverException

        driver = self.held_driver
        if driver is None or self.unattended:
            return
        closed_session = (InvalidSessionIdException, NoSuchWindowException)
        if not requested:
            try:
                if driver.window_handles:
                    return
            except closed_session:
                pass
            except (OSError, WebDriverException):
                return
        try:
            close_erp_session(driver)
        except Exception:
            if requested:
                self.on_review_error(f'A ficha ainda está aberta. Feche a janela do {self.system_name} ou tente novamente.')
            return
        self.held_driver = None
        self.block_reason = ''
        self.order_attempted.clear()
        self.queue_changed.set()
        self.on_resumed()

    def save(self, previous, message, level='info', *, draft=None, **changes):
        order = previous[0]
        when = timestamp()
        event = {'message': message, 'level': level, 'created_at': when}
        if draft is not None:
            event['erp_draft'] = {**draft, 'attempt':order.get('attempts', 0)}
        events = [event, *order.get('events', [])]
        data = {**order, **changes, 'updated_at': when, 'events': events[:25]}
        return self.queue.patch('orders', order['id'], data, previous)

    def finish_failed_order(self):
        if not self.pending_failure:
            return
        record, message = self.pending_failure
        try:
            self.save(record, message, 'warning', status='failed', external_ref='', stage=message)
        except FirebaseError as exc:
            if exc.code not in (409, 412) and exc.label != 'FAILED_PRECONDITION':
                raise
            # A lost response may have committed the status. Only retry a record
            # still in progress under this worker and execution attempt.
            current = self.queue.get('orders', record[0]['id'])
            if (current and current[0].get('status') == 'running'
                    and current[0].get('worker_id') == self.worker_id
                    and current[0].get('attempts') == record[0].get('attempts')):
                if current[0].get('submission_started'):
                    self.pending_receipt = (current, 'Resultado da gravação precisa ser conferido no ERP.', 'review', '')
                else:
                    self.pending_failure = (current, message)
                    raise
        self.pending_failure = None
        self.report(f"{record[0].get('number', 'Pedido')}: {message}")

    def finish_receipt(self):
        if self.pending_receipt is None:
            return
        record, message, status, reference = self.pending_receipt
        level = {'confirmed': 'success', 'failed': 'error'}.get(status, 'warning')
        try:
            self.save(record, message, level,
                      status=status, external_ref=reference, stage=message)
        except FirebaseError as exc:
            if exc.code not in (409, 412) and exc.label != 'FAILED_PRECONDITION':
                raise
            current = self.queue.get('orders', record[0]['id'])
            if (current and current[0].get('status') == 'running'
                    and current[0].get('worker_id') == self.worker_id
                    and current[0].get('attempts') == record[0].get('attempts')):
                self.pending_receipt = (current, message, status, reference)
                raise
        self.pending_receipt = None
        self.report(f"{record[0].get('number', 'Pedido')}: {message}")

    def skip_failed_order(self, record, reason):
        if self.pending_failure:
            raise RuntimeError('Ainda há uma falha de pedido a registrar na fila.')
        next_step = ('A fila será retomada quando o acesso ao ERP for restabelecido.'
                     if self.erp_retry_at is not None else 'A fila seguirá para o próximo pedido.')
        self.pending_failure = (record, f'{reason} {next_step}')
        self.order_attempted.clear()
        self.queue_changed.set()
        self.finish_failed_order()

    def schedule_erp_recovery(self, reason):
        self.erp_retry_at = time.monotonic() + self.erp_retry_delay
        self.report(f'{reason} Nova verificação do acesso em {self.erp_retry_delay} segundos.')
        if self.prepare_on_start and self.window == 1:
            self.update_startup_status(reason)
        else:
            self.block_reason = reason

    def update_startup_status(self, reason):
        owner = self.coordinator or self
        if owner.block_reason != reason:
            owner.block_reason = reason
            self.wake_heartbeat.set()

    def ensure_startup_session(self):
        if not self.prepare_on_start:
            return self.recover_erp_access()
        primary = self.window == 1
        if not primary and not self.standby_verified.is_set():
            return False
        if self.erp_retry_at is not None and time.monotonic() < self.erp_retry_at:
            return False
        executor = self.executor()
        if self.standby_driver is not None and executor.session_is_ready(self.standby_driver):
            return True
        try:
            if self.standby_driver is not None:
                self.recovery_driver, self.standby_driver = self.standby_driver, None
            if self.recovery_driver is not None:
                close_erp_session(self.recovery_driver)
                self.recovery_driver = None
            self.require_active()
            if primary:
                self.update_startup_status(f'Entrando automaticamente no {self.system_name}.')
            self.standby_driver = executor.open_session(self.report, unattended=self.unattended)
        except ErpSessionCloseError as exc:
            self.recovery_driver = exc.driver
            reason = str(exc)
        except (RuntimeError, OSError, ProfileError) as exc:
            reason = str(exc)
        else:
            self.erp_retry_at = None
            self.erp_retry_delay = ERP_RETRY_INITIAL
            self.block_reason = ''
            if primary:
                self.standby_verified.set()
                self.update_startup_status('')
                self.wake_heartbeat.set()
                if self.coordinator is not None:
                    self.coordinator.queue_changed.set()
            self.report(f'Ambiente do {self.system_name} aberto. Piloto disponível para a fila.')
            return True
        self.schedule_erp_recovery(reason)
        self.erp_retry_delay = min(self.erp_retry_delay * 2, ERP_RETRY_MAXIMUM)
        return False

    def recover_erp_access(self):
        if self.erp_retry_at is None:
            return True
        if time.monotonic() < self.erp_retry_at:
            return False
        try:
            if self.recovery_driver is not None:
                close_erp_session(self.recovery_driver)
                self.recovery_driver = None
            self.require_active()
            executor = self.executor()
            executor.check_access(lambda _: None, unattended=self.unattended)
        except ErpSessionCloseError as exc:
            self.recovery_driver = exc.driver
            reason = str(exc)
        except Exception as exc:
            reason = str(exc) if isinstance(exc, ProfileError) else 'A sessão do ERP ainda está indisponível.'
        else:
            self.erp_retry_at = None
            self.erp_retry_delay = ERP_RETRY_INITIAL
            self.block_reason = ''
            self.report('Acesso ao Protheus restabelecido. A fila foi retomada.')
            return True
        self.erp_retry_delay = min(self.erp_retry_delay * 2, ERP_RETRY_MAXIMUM)
        self.schedule_erp_recovery(reason)
        return False

    def recover(self, active_orders=()):
        for record in self.queue.orders('running', 10):
            order = record[0]
            if order['id'] not in active_orders and ORDER_KEY.fullmatch(order['id']):
                if order.get('submission_started') is False:
                    message = 'Preparação interrompida antes de Salvar. Revise o pedido para colocá-lo na fila novamente.'
                    status = 'failed'
                else:
                    message = 'Execução interrompida. Confira o pedido no ERP antes de continuar.'
                    status = 'review'
                try:
                    self.save(record, message, 'warning', status=status, stage=message)
                except FirebaseError as exc:
                    if exc.code not in (409, 412) and exc.label != 'FAILED_PRECONDITION':
                        raise

    @staticmethod
    def check_order(order, *, lookup_customer=False):
        if order.get('execution_mode') != 'selenium' or order.get('is_demo') is not False:
            raise ValueError('Pedido de demonstração ou modo inválido para o robô.')
        if order.get('modality') not in {'normal','bonus','tester'} or order.get('issues'):
            raise ValueError('Modalidade inválida ou pedido com pendências.')
        cnpj=order.get('cnpj') or ''
        client_code=order.get('client_code') or ''
        if (cnpj and not valid_cnpj(cnpj)) or not order.get('destination'):
            raise ValueError('Dados do cliente ou do destino inválidos.')
        if client_code and (not isinstance(client_code,str) or not re.fullmatch(r'[a-zA-Z0-9._ /-]{1,60}',client_code.strip())):
            raise ValueError('Código do cliente inválido.')
        if not cnpj and not client_code:
            raise ValueError('Informe o CNPJ ou o código do cliente.')
        if not cnpj and not lookup_customer:
            raise ValueError('O perfil do Piloto precisa permitir a busca de cliente por código.')
        if not lookup_customer and any(not order.get(key) for key in ('client_name','client_code','client_shop')):
            raise ValueError('O perfil do Piloto exige código e loja do cliente, além do nome. Importe o perfil com busca por CNPJ ou informe esses dados.')
        try:
            date.fromisoformat(order.get('delivery_date', ''))
        except (TypeError, ValueError) as exc:
            raise ValueError('Data de entrega inválida.') from exc
        items = order.get('items', [])
        if not isinstance(items, list) or not 1 <= len(items) <= 1000:
            raise ValueError('Quantidade de itens fora do limite.')
        for item in items:
            if not isinstance(item, dict):
                raise ValueError('Item de planilha inválido.')
            if is_tester(item) and order['modality'] != 'tester':
                raise ValueError('Produto identificado como provador em outra modalidade. Reimporte a planilha.')
            payot = generated_payot_tester(order,item)
            if order['modality'] == 'tester' and not is_tester(item) and not payot and 'permite_provador' in item and item['permite_provador'] is not True:
                raise ValueError('A planilha precisa confirmar que o produto permite provador.')
            qty = item.get('qty')
            code = item.get('target_code', '')
            if (type(qty) is not int or not 0 < qty <= 1000000 or not isinstance(code, str)
                    or not code.strip() or not re.fullmatch(r'[a-zA-Z0-9._ /-]{1,60}', code)):
                raise ValueError('Código de produto ou quantidade inválidos.')
            if payot:
                source_qty = item.get('source_qty')
                if (type(source_qty) is not int or not PAYOT_TESTER_RATIO <= source_qty <= 1000000
                        or qty != source_qty // PAYOT_TESTER_RATIO or code != payot_tester_code(item.get('codigo_venda_provador'))):
                    raise ValueError('Código ou quantidade do provador Payot diverge da regra de venda.')

    def reserve(self, record):
        order = record[0]
        if order.get('status') != 'queued' or not ORDER_KEY.fullmatch(order['id']):
            return None
        try:
            return self.save(record, 'Robô assumiu o pedido.', status='running', stage='Iniciando no robô local.',
                             worker_id=self.worker_id, submission_started=False, attempts=order.get('attempts', 0) + 1)
        except FirebaseError as exc:
            if exc.code in (409, 412) or exc.label == 'FAILED_PRECONDITION':
                self.queue_changed.set()
                return None
            raise

    def execute(self, record):
        self.require_active()
        self.finish_failed_order()
        self.finish_receipt()
        if self.order_attempted.is_set() or self.erp_retry_at is not None:
            return
        record = self.reserve(record)
        if record is not None:
            self.execute_reserved(record)

    def execute_reserved(self, record):
        order = record[0]
        self.order_attempted.set()
        last_product_update = None

        draft_details = None

        def stage(message, submission=False, *, draft=None):
            nonlocal record, last_product_update, draft_details
            self.require_active()
            if submission and not self.allow_submit():
                raise RuntimeError('A gravação automática está desativada para este pedido.')
            if not submission and message.startswith('Preenchendo produto '):
                now = time.monotonic()
                if last_product_update is not None and now - last_product_update < 10:
                    self.report(message)
                    return
                last_product_update = now
            record = self.save(record, message, stage=message, draft=draft,
                               submission_started=record[0].get('submission_started', False) or submission)
            if draft is not None:
                draft_details = draft
            self.report(message)

        status, reference = 'failed', ''
        can_continue = False
        customer = {}
        paused_draft = None
        stop_before_save = True
        try:
            profile = load_profile(self.profile)
            lookup_customer = supports_customer_lookup(profile)
            stop_before_save = not self.allow_submit()
            self.check_order(record[0], lookup_customer=lookup_customer)
        except ValueError as exc:
            self.skip_failed_order(record, f'Pedido recusado antes de abrir o ERP. {exc}')
            return
        try:
            barcode_items = sum(item.get('codigo_encontrado_por_ean') is True for item in order.get('items', []))
            if barcode_items:
                stage('1 produto identificado pelo código de barras.' if barcode_items == 1 else
                      f'{barcode_items} produtos identificados pelo código de barras.')
            executor = self.executor()
            if self.standby_driver is None:
                reference = executor.run(record[0], stage, stop_before_save=stop_before_save, unattended=self.unattended)
            else:
                driver, self.standby_driver = self.standby_driver, None
                reference = executor.run_authenticated(record[0], stage, driver, stop_before_save=stop_before_save,
                                                       unattended=self.unattended)
            if stop_before_save:
                raise RuntimeError('O executor encerrou sem confirmar a pausa antes de Salvar.')
            if (not record[0].get('submission_started') or not isinstance(reference, str)
                    or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._/-]{0,39}', reference)
                    or (draft_details and reference != draft_details['reference'])):
                raise ExecutionUncertain('O Protheus não confirmou o número do pedido.')
            status, message = 'confirmed', f'Pedido gravado no ERP sob o número {reference}.'
            if draft_details and draft_details['omitted']:
                count = draft_details['item_count']
                total = count + len(draft_details['omitted'])
                message = f'Envio parcial sob o número {reference}. {count} de {total} itens gravados.'
        except SubmissionPaused as paused:
            self.held_driver = paused.driver
            customer = paused.customer
            paused_draft = paused.draft
            status = 'review'
            items_prepared = '1 item preenchido' if paused.item_count == 1 else f'{paused.item_count} itens preenchidos'
            if paused.skipped:
                items_prepared += f'. Produtos pulados: {len(paused.skipped)} ({", ".join(paused.skipped[:4])})'
            if paused.payot_skipped:
                items_prepared += f'. Provadores descartados: {len(paused.payot_skipped)} ({", ".join(paused.payot_skipped[:4])})'
            message = f'{items_prepared}. {paused.reason or "Aguardando conferência antes de Salvar."}'
            if paused.reason or self.unattended:
                try:
                    close_erp_session(paused.driver)
                except Exception:
                    self.recovery_driver = paused.driver
                    self.schedule_erp_recovery('A sessão em segundo plano ainda precisa ser fechada.')
                self.held_driver = None
                if paused.reason:
                    self.skip_failed_order(record, message)
                    return
                if paused.evidence is None or not paused.evidence.is_file():
                    self.skip_failed_order(record, 'A preparação terminou, mas não foi possível guardar a evidência da ficha.')
                    return
                can_continue = True
        except ErpSaveRejected as exc:
            status, message = 'review', f'Gravação recusada. {exc} A fila seguirá para o próximo pedido.'
        except ExecutionUncertain as exc:
            status, reference, message = 'review', '', str(exc) or 'Confira o resultado no ERP antes de qualquer nova tentativa.'
        except OrderDataError as exc:
            if record[0].get('submission_started'):
                status, message = 'review', 'Resultado do envio precisa ser conferido no ERP.'
            else:
                self.skip_failed_order(record, str(exc))
                return
        except (ValueError, RuntimeError, OSError) as exc:
            if isinstance(exc, ErpSessionCloseError):
                self.recovery_driver = exc.driver
            if record[0].get('submission_started'):
                if self.recovery_driver is not None:
                    self.schedule_erp_recovery('A sessão do ERP precisa ser fechada antes do próximo pedido.')
                status, message = 'review', 'Resultado do envio precisa ser conferido no ERP.'
            else:
                reason = str(exc) if isinstance(exc, ProfileError) else 'O navegador interrompeu a preparação.'
                self.schedule_erp_recovery(reason)
                self.skip_failed_order(record, f'Preparação interrompida antes de Salvar. {reason}')
                return
        if not stop_before_save and self.held_driver is None:
            self.pending_receipt = (record, message, status, reference)
            self.order_attempted.clear()
            self.queue_changed.set()
            self.finish_receipt()
            return
        self.save(record, message, 'warning', status=status, external_ref=reference, stage=message,
                  draft=paused_draft, **customer)
        self.report(f"{order.get('number', 'Pedido')}: {message}")
        if self.held_driver is not None or (self.unattended and status == 'review' and can_continue):
            self.on_paused()
        if can_continue:
            self.order_attempted.clear()
            self.queue_changed.set()
        elif self.held_driver is None or self.unattended:
            self.block_reason = message

    def run(self, once=False, on_connected=None):
        if self.prepare_on_start:
            self.block_reason = f'Entrando automaticamente no {self.system_name}.'
        if not self.acquire_queue(once=once):
            return
        heartbeat_thread = watch = None
        try:
            if self.drain.is_set():
                return
            if on_connected:
                on_connected()
            thread = threading.Thread(target=self.beat, daemon=True)
            thread.start()
            heartbeat_thread = thread
            if not once and isinstance(self.queue, FirestoreQueue) and not isinstance(self.queue, SupabaseQueue):
                watch = QueueWatch(self.queue, self.queue_changed)
            self.report('Robô conectado à fila da empresa.')
            self.queue_changed.set()
            windows = 1 if once else self.window_count()
            if windows == 1:
                self.run_queue(once, watch)
            else:
                self.run_windows(windows, watch)
        finally:
            self.stop.set()
            self.wake_heartbeat.set()
            if watch:
                watch.close()
            if heartbeat_thread:
                heartbeat_thread.join()
            self.close_browsers()
            try:
                record = self.queue.get('config', 'agent')
                if record and record[0].get('worker_id') == self.worker_id:
                    self.queue.patch('config', 'agent', {**record[0], 'last_seen': '', 'ready': False}, record)
            except (OSError, FirebaseError):
                pass

    def close_browsers(self):
        for driver in (self.held_driver, self.recovery_driver, self.standby_driver):
            if driver is not None:
                try:
                    close_erp_session(driver)
                except Exception:
                    pass

    def run_windows(self, count, watch):
        self.report(f'Até {count} pedidos em paralelo, um por janela do {self.system_name}.')
        for number in range(1, count + 1):
            def report(message, number=number):
                self.report(f'Janela {number}: {message}')

            self.windows.append(type(self)(self.queue, self.profile, self.data_dir, self.credentials, report,
                self.on_paused, self.unattended, on_resumed=self.on_resumed, on_review_error=self.on_review_error,
                coordinator=self, window=number))
        with ThreadPoolExecutor(max_workers=count, thread_name_prefix=self.system_name.lower()) as pool:
            futures = [pool.submit(window.run_queue, False, watch) for window in self.windows]
            try:
                while futures:
                    done, remaining = wait(futures, timeout=1, return_when=FIRST_COMPLETED)
                    if self.queue_changed.is_set():
                        self.queue_changed.clear()
                        for window in self.windows:
                            window.queue_changed.set()
                    for future in done:
                        future.result()
                    futures = list(remaining)
            finally:
                self.drain.set()
                for window in self.windows:
                    window.queue_changed.set()

    def run_queue(self, once, watch):
        retry_at = 0
        retry_after_error = False
        try:
            while not self.stop.is_set() and not self.drain.is_set():
                if self.order_attempted.is_set():
                    if self.held_driver is not None and not self.unattended:
                        requested = self.review_finished.wait(2)
                        self.review_finished.clear()
                        if not self.stop.is_set() and not self.drain.is_set():
                            self.finish_review(requested=requested)
                    else:
                        if watch and self.coordinator is None:
                            watch.close()
                            watch = None
                        self.drain.wait(1)
                    continue
                if not once and not self.queue_changed.wait(1):
                    if time.monotonic() < retry_at or (
                            watch and watch.ready.is_set() and not retry_after_error and self.erp_retry_at is None
                            and not (self.prepare_on_start and self.window == 1)):
                        continue
                self.queue_changed.clear()
                retry_at = time.monotonic() + 25
                retry_after_error = False
                try:
                    self.require_active()
                    self.finish_failed_order()
                    self.finish_receipt()
                    if self.coordinator is None:
                        self.run_next_order()
                    else:
                        self.run_next_window_order()
                except (OSError, FirebaseError, RuntimeError) as exc:
                    retry_after_error = True
                    self.report(f'Fila temporariamente indisponível. {type(exc).__name__}.')
                    if once:
                        raise
                if once:
                    break
        finally:
            if self.coordinator is not None:
                self.close_browsers()

    def next_order(self):
        if not self.can_reserve():
            return None
        return next(iter(self.queue.orders('queued', 1)), None)

    def can_reserve(self):
        settings = self.queue.get('config', 'settings')
        return not (self.stop.is_set() or self.drain.is_set() or
                    settings and settings[0].get('paused'))

    def run_next_order(self):
        self.recover()
        health = self.health()
        if health['ready'] and self.ensure_startup_session():
            record = self.next_order()
            if record is not None:
                self.execute(record)

    def run_next_window_order(self):
        health = self.health()
        if not health['ready']:
            return
        if self.prepare_on_start and self.window != 1:
            if not self.standby_verified.is_set():
                return
            with self.reservation_lock:
                if self.next_order() is None:
                    return
        if not self.ensure_startup_session():
            return
        with self.reservation_lock:
            self.require_active()
            self.current_order = None
            occupied = {window.current_order for window in self.coordinator.windows if window.current_order is not None}
            self.recover(occupied)
            record = self.next_order()
            if record is None:
                return
            reserved = self.reserve(record)
            if reserved is None:
                return
            self.current_order = reserved[0]['id']
        try:
            self.execute_reserved(reserved)
        finally:
            # Keep an order reserved to this slot while its review window is open,
            # even if the queue did not acknowledge the update to review status.
            if self.held_driver is None and self.pending_receipt is None and self.pending_failure is None:
                self.current_order = None
            self.coordinator.queue_changed.set()


class BrBrandRunner(CloudRunner):
    system_name = 'Mobagile'
    default_window_count = MAX_ERP_WINDOWS

    def allow_submit(self):
        return False

    def health(self):
        browser = load_profile(self.profile).get('browser', 'auto')
        issues = [] if self.credentials.get('username') and self.credentials.get('password') else [
            'Informe o e-mail e a senha do portal Br Brand.']
        return {'ready': not issues, 'issues': issues, 'browser': browser}

    def executor(self):
        if self.selenium is None:
            self.evidence_dir.mkdir(parents=True, exist_ok=True)
            self.selenium = BrBrandExecutor(self.evidence_dir, self.credentials, self.health()['browser'], window=self.window)
        return self.selenium

    @staticmethod
    def check_order(order, *, lookup_customer=False):
        if (order.get('execution_mode') != 'brbrand' or normalized(order.get('supplier', '')) != 'BRBRAND'
                or order.get('is_demo') is not False or order.get('issues')):
            raise ValueError('O robô Br Brand só pode assumir pedidos válidos da sua representação.')
        if order.get('modality') not in {'normal','tester','bonus'}:
            raise ValueError('Modalidade inválida para a Br Brand.')
        code = order.get('client_code') or ''
        if not (re.fullmatch(r'[a-zA-Z0-9._ /-]{1,60}', code) if code else valid_cnpj(order.get('cnpj') or '')):
            raise ValueError('Informe o CNPJ de faturamento ou o código do cliente no Mobagile.')
        items = order.get('items', [])
        if not isinstance(items, list) or not 1 <= len(items) <= 1000:
            raise ValueError('O pedido precisa ter de 1 a 1.000 itens.')
        for item in items:
            identifier = item.get('target_code') or item.get('ean', '')
            qty, discount = item.get('qty'), item.get('brbrand_discount')
            if (not isinstance(identifier, str) or not re.fullmatch(r'[a-zA-Z0-9._ /-]{1,60}', identifier.strip())
                    or type(qty) is not int or not 1 <= qty <= 1000000
                    or (discount is not None and (type(discount) not in (int,float) or not 0 <= discount <= 100))):
                raise ValueError('Confira o código, a quantidade e o desconto dos produtos da Br Brand.')


def desktop_event(event, **values):
    with DESKTOP_OUTPUT_LOCK:
        print(json.dumps({'event': event, **values}, ensure_ascii=False), flush=True)


def verify_desktop_erp(args, profile, credentials):
    executor = SeleniumExecutor(args.profile, Path(args.data_dir) / 'evidencias', credentials=credentials)
    executor.check_access(lambda message: desktop_event('log', message=message))
    filled = {str(step.get('value', '')) for step in profile['login_steps'] if step.get('action') == 'fill'}
    desktop_event('access_checked', message='Acesso ao ERP verificado. Nenhum pedido foi aberto.',
                  protheus='{{password}}' in filled and bool(credentials['password']),
                  seller='{{seller_password}}' in filled and bool(credentials['seller_password']))


def desktop_main(args):
    try:
        payload = json.loads(sys.stdin.readline())
        command = payload.pop('command', '')
        brbrand = getattr(args, 'brbrand', False)
        if brbrand and command == 'diagnose':
            credentials = {'username':payload.get('username',''), 'password':payload.get('totvs_password','')}
            if not all(credentials.values()):
                raise ValueError('Informe o e-mail e a senha do portal Br Brand.')
            executor = BrBrandExecutor(Path(args.data_dir) / 'evidencias', credentials,
                                       load_profile(args.profile).get('browser','auto'))
            driver = executor.open_session(lambda message: desktop_event('log', message=message))
            close_erp_session(driver)
            desktop_event('access_checked', message='Acesso ao Mobagile verificado.', protheus=True, seller=False)
            return 0
        if command == 'diagnose':
            from selenium.common.exceptions import InsecureCertificateException, WebDriverException
            profile = load_profile(args.profile)
            if not re.match(r'^https?://', profile.get('url', '')):
                raise ValueError('Informe o endereço do ERP no perfil.')
            if profile.get('login_steps'):
                credentials = {
                    'username': payload.get('username', ''),
                    'password': payload.get('totvs_password', ''),
                    'seller_username': payload.get('seller_username', ''),
                    'seller_password': payload.get('seller_password', ''),
                }
                verify_desktop_erp(args, profile, credentials)
                return 0
            desktop_event('log', message='Verificando a abertura do navegador e do endereço configurado.')
            driver = None
            try:
                driver = create_driver({**profile, 'headless': True})
                driver.set_page_load_timeout(35)
                driver.get(profile['url'])
                validate_web_address(driver)
                desktop_event('diagnosis', message='O navegador carregou o endereço. Ainda é preciso verificar o perfil e os logins do ERP.')
            except InsecureCertificateException:
                raise RuntimeError('O certificado do ERP precisa de confiança nesta máquina. Confira o certificado com a cliente ou use a opção de certificado próprio para esse ambiente.') from None
            except WebDriverException as exc:
                detail = (exc.msg or type(exc).__name__).strip().splitlines()[0]
                raise RuntimeError(f'Não foi possível abrir o endereço no navegador. {detail}') from None
            finally:
                if driver:
                    driver.quit()
            return 0
        if command not in ('connect', 'automatic'):
            raise ValueError('Comando do robô inválido.')
        config = queue_config()
        email, password = payload.pop('email', '').strip(), payload.pop('password', '')
        if not email or not password:
            raise ValueError('Informe o e-mail e a senha usados no salesorderdesk.')
        company = payload.pop('empresa', '').strip()
        queue = open_queue(config, email, password, company, brbrand=True) if brbrand else open_queue(config, email, password, company)
        del password
        queue.get('config', 'settings')
        if command == 'connect':
            desktop_event('flow_access_checked')
        credentials = {
            'username': payload.pop('username', ''),
            'password': payload.pop('totvs_password', ''),
            'seller_username': payload.pop('seller_username', ''),
            'seller_password': payload.pop('seller_password', ''),
        }
        unattended = command == 'automatic' and payload.get('show_browser') is not True
        runner_class = BrBrandRunner if brbrand else CloudRunner

        def paused():
            if unattended:
                message = 'Preenchimento interrompido antes de Salvar. Consulte as evidências no computador da empresa.'
            elif command == 'automatic' or runner.window_count() > 1:
                message = f'Confira a ficha e feche a janela correspondente no {runner.system_name} para liberar o próximo pedido.'
            else:
                message = f'Confira a ficha do {runner.system_name} antes de voltar à fila.'
            desktop_event('paused', message=message)

        runner = runner_class(queue, args.profile, args.data_dir, credentials,
                             lambda message: desktop_event('log', message=message),
                             paused,
                             unattended=unattended,
                             prepare_on_start=command == 'automatic' or brbrand,
                             on_resumed=lambda: desktop_event('resumed', message='Conferência encerrada. Janela disponível para o próximo pedido.'),
                             on_review_error=lambda message: desktop_event('review_error', message=message))

        def receive_commands():
            for line in sys.stdin:
                try:
                    action = json.loads(line).get('command')
                except (ValueError, AttributeError):
                    continue
                if action == 'stop':
                    desktop_event('log', message='Encerrando após os pedidos em andamento.')
                    break
                if action == 'finish_review' and command == 'connect' and runner.held_driver is not None:
                    runner.review_finished.set()
            runner.drain.set()

        threading.Thread(target=receive_commands, daemon=True).start()
        if brbrand and payload.get('verify_erp_access') is True and runner.health()['ready']:
            driver = runner.executor().open_session(lambda message: desktop_event('log', message=message))
            close_erp_session(driver)
            desktop_event('access_checked', message='Acesso ao Mobagile verificado.', protheus=True, seller=False)
        elif command == 'connect' and payload.get('verify_erp_access') is True:
            profile = load_profile(args.profile)
            if profile.get('login_steps'):
                verify_desktop_erp(args, profile, credentials)
        if runner.drain.is_set():
            desktop_event('disconnected', message='Robô desconectado.')
            return 0
        health = runner.health() if brbrand else pilot_health(args.profile, credentials=credentials)
        runner.run(on_connected=lambda: desktop_event('connected', ready=health['ready'], issues=health['issues'],
                    parallel_windows=runner.window_count(),
                    automatic_save=False if brbrand else load_profile(args.profile).get('allow_submit') is True))
        desktop_event('disconnected', message='Robô desconectado.')
        return 0
    except FirebaseLoginError as exc:
        if exc.label in ('INVALID_LOGIN_CREDENTIALS', 'INVALID_PASSWORD', 'EMAIL_NOT_FOUND', 'INVALID_EMAIL'):
            message = 'O SOD recusou o e-mail ou a senha. Use os mesmos dados com que você entra no painel do SOD.'
        elif exc.label == 'USER_DISABLED':
            message = 'A conta do SOD está desativada.'
        elif exc.code == 429 or exc.label == 'TOO_MANY_ATTEMPTS_TRY_LATER':
            message = 'O SOD recebeu muitas tentativas de entrada. Aguarde antes de tentar novamente.'
        else:
            message = f'O serviço de login do SOD retornou HTTP {exc.code}. Confira se é possível entrar pelo painel.'
        desktop_event('error', message=message)
    except FirebaseError as exc:
        if exc.label == '42501' or exc.code in (401, 403):
            message = 'O SOD não liberou o acesso à fila. Confira o código da empresa, a confirmação do e-mail e o perfil do Piloto.'
        else:
            message = f'A conexão com a fila do SOD retornou HTTP {exc.code}. Confira a conexão e tente novamente.'
        desktop_event('error', message=message)
    except (OSError, ValueError, RuntimeError) as exc:
        desktop_event('error', message=str(exc) if not isinstance(exc, OSError) else 'Confira a conexão e os arquivos do robô.')
    except Exception as exc:
        desktop_event('error', message=f'Falha ao iniciar o navegador ou o robô ({type(exc).__name__}). Confira o perfil e o navegador instalado.')
    return 1


def main():
    parser = argparse.ArgumentParser(description='Robô local do salesorderdesk conectado à fila online')
    parser.add_argument('--profile', type=Path, default=ROOT / 'config' / 'selenium.json')
    parser.add_argument('--data-dir', type=Path, default=ROOT / 'dados', help='Pasta para as evidências do robô.')
    parser.add_argument('--once', action='store_true', help='Conecta e verifica a fila uma vez.')
    parser.add_argument('--desktop', action='store_true', help=argparse.SUPPRESS)
    parser.add_argument('--brbrand', action='store_true', help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.desktop:
        sys.stdin.reconfigure(encoding='utf-8')
        sys.stdout.reconfigure(encoding='utf-8', write_through=True)
        sys.stderr.reconfigure(encoding='utf-8', write_through=True)
        return desktop_main(args)
    config = queue_config()
    email = os.environ.get('NEXO_FIREBASE_EMAIL') or input('E-mail da conta salesorderdesk: ').strip()
    password = os.environ.get('NEXO_FIREBASE_PASSWORD') or getpass.getpass('Senha da conta salesorderdesk: ')
    try:
        queue = open_queue(config, email, password)
        del password
        if not pilot_health(args.profile, credentials={})['ready']:
            print('Perfil Selenium pendente. O robô poderá se conectar, mas ficará sem executar pedidos.', flush=True)
        CloudRunner(queue, args.profile, args.data_dir).run(args.once)
    except KeyboardInterrupt:
        print('\nRobô encerrado.')
    except (OSError, RuntimeError) as exc:
        print(f'Falha ao conectar o robô. Confira e-mail verificado, senha e conexão. {exc}')
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
