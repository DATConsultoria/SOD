"""Browser adapter for the Br Brand Mobagile SFA, independent of Protheus."""

from decimal import Decimal, InvalidOperation
from pathlib import Path
import re
import unicodedata
from uuid import uuid4
from urllib.parse import urlsplit

from selenium.common.exceptions import StaleElementReferenceException, TimeoutException, WebDriverException
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.support import expected_conditions as conditions
from selenium.webdriver.support.ui import Select, WebDriverWait

from .executor import OrderDataError, ProfileError, SubmissionPaused, browser_choices, close_erp_session, create_driver

PORTAL = 'https://mobagilebrbrand.vercel.app'
NEW_ORDER = PORTAL + '/invoice/new'
ORDERS = PORTAL + '/invoices'


def normalized(value):
    return ''.join(char for char in unicodedata.normalize('NFKD', str(value).upper())
                   if char.isascii() and char.isalnum())


def exact_identifier(text, code):
    if code.isdigit() and len(code) == 14:
        documents = re.findall(r'\b\d{2}[.]?\d{3}[.]?\d{3}/?\d{4}-?\d{2}\b', text)
        if any(re.sub(r'\D', '', document) == code for document in documents):
            return True
    return bool(code and re.search(r'(?<![A-Z0-9])' + re.escape(code.upper()) + r'(?![A-Z0-9])', text.upper()))


def amount(value):
    try:
        return Decimal(value.replace(' ', '').replace(',', '.'))
    except (AttributeError, InvalidOperation):
        return None


class BrBrandExecutor:
    options = 'button,[role="option"],[role="menuitem"],div[style*="cursor: pointer"]'

    def __init__(self, data_dir, credentials, browser='auto', *, window=1):
        self.data_dir = Path(data_dir)
        self.credentials = credentials
        self.browser = browser
        self.window = window
        self.last_working_browser = None

    def open_session(self, stage, *, unattended=False):
        driver = None
        try:
            for name in browser_choices(self.browser):
                try:
                    profile_name = f'navegador-{name}' if self.window == 1 else f'navegador-{name}-janela-{self.window}'
                    driver = create_driver({'browser': name, 'headless': unattended},
                                           data_dir=self.data_dir / profile_name)
                    self.last_working_browser = name
                    break
                except WebDriverException:
                    if self.browser != 'auto':
                        raise
            if driver is None:
                raise ProfileError('Nenhum navegador compatível abriu o Mobagile.')
            driver.set_page_load_timeout(35)
            stage('Br Brand: abrindo o Mobagile.')
            driver.get(PORTAL + '/')
            wait = WebDriverWait(driver, 30)
            wait.until(lambda current: self.orders_are_ready(current) or self.visible(current, '#br-email'))
            if not self.orders_are_ready(driver):
                if not self.on_portal(driver):
                    raise ProfileError('O formulário de login não pertence ao endereço oficial do Mobagile.')
                self.fill(self.one(driver, '#br-email', 'E-mail do portal'), self.credentials['username'])
                self.fill(self.one(driver, '#br-password', 'Senha do portal'), self.credentials['password'])
                self.one(driver, 'button[type="submit"]', 'Entrar no portal').click()
                try:
                    wait.until(self.orders_are_ready)
                except TimeoutException as exc:
                    raise ProfileError('O Mobagile permaneceu na tela de login. Confira os acessos da Br Brand.') from exc
            new_order = (By.XPATH, "//button[normalize-space()='Novo' or normalize-space()='Novo Pedido']")
            wait.until(conditions.element_to_be_clickable(new_order)).click()
            wait.until(self.session_is_ready)
            return driver
        except (KeyError, WebDriverException, RuntimeError, ProfileError) as exc:
            if driver is not None:
                close_erp_session(driver)
            if isinstance(exc, ProfileError):
                raise
            raise ProfileError('O portal Br Brand não abriu a ficha de novo pedido.') from exc

    @staticmethod
    def visible(root, selector):
        return [element for element in root.find_elements(By.CSS_SELECTOR, selector) if element.is_displayed()]

    def one(self, root, selector, name):
        items = self.visible(root, selector)
        if len(items) != 1:
            raise OrderDataError(f'O Mobagile não apresentou um único controle para {name}.')
        return items[0]

    @staticmethod
    def on_portal(driver):
        uri = urlsplit(driver.current_url)
        return uri.scheme == 'https' and uri.netloc == urlsplit(PORTAL).netloc

    def on_screen(self, driver, path, title):
        try:
            return (self.on_portal(driver) and urlsplit(driver.current_url).path == path and
                    any(normalized(element.text) == title for element in self.visible(driver, 'h1,h2,[role="heading"]')))
        except WebDriverException:
            return False

    def orders_are_ready(self, driver):
        return self.on_screen(driver, urlsplit(ORDERS).path, 'PEDIDOSSFA')

    def session_is_ready(self, driver):
        if not self.on_screen(driver, urlsplit(NEW_ORDER).path, 'NOVOPEDIDOSFA'):
            return False
        try:
            labels = {normalized(element.text) for element in self.visible(driver, 'label')}
            return {'CLIENTE', 'CONDICAODEPAGAMENTO', 'TIPODEPEDIDO', 'OBSERVACOES'} <= labels
        except WebDriverException:
            return False

    @staticmethod
    def fill(control, text):
        control.send_keys(Keys.CONTROL, 'a')
        control.send_keys(Keys.BACKSPACE)
        if text != '':
            control.send_keys(str(text))

    def named_button(self, root, name):
        buttons = [item for item in self.visible(root, 'button,[role="button"]') if normalized(item.text) == normalized(name)]
        if len(buttons) != 1:
            raise OrderDataError(f'O Mobagile não apresentou um único botão {name}.')
        return buttons[0]

    def control(self, driver, root, label):
        matches = [item for item in self.visible(root, 'label,[data-field-label],legend')
                   if normalized(item.text) == normalized(label)]
        if len(matches) != 1:
            raise OrderDataError(f'O campo {label} precisa ser conferido no Mobagile.')
        return driver.execute_script("""
            const label = arguments[0];
            const selector = 'input:not([type=hidden]), textarea, select, button, [role=combobox]';
            const visible = el => el.getClientRects().length > 0;
            if (label.control && label.control.matches(selector) && visible(label.control)) return label.control;
            const field = label.nextElementSibling;
            if (!field || !visible(field)) return null;
            if (field.matches(selector)) return field;
            const controls = [...field.querySelectorAll(selector)].filter(visible);
            const editors = controls.filter(el => el.matches('input:not([readonly]):not([disabled]),textarea,select'));
            if (editors.length === 1) return editors[0];
            return controls.length === 1 ? controls[0] : field;
        """, matches[0])

    def dialog(self, driver, title):
        def locate(current):
            return current.execute_script("""
                const clean = s => (s || '').normalize('NFD').replace(/[\u0300-\u036f]/g,'').toUpperCase().replace(/[^A-Z0-9]/g,'');
                const heading = [...document.querySelectorAll('h1,h2,h3,h4,[role=heading]')]
                    .find(e => e.getClientRects().length && clean(e.textContent) === arguments[0]);
                if (!heading) return null;
                const modal = heading.closest('[role=dialog],dialog');
                if (modal) return modal;
                for (let p=heading.parentElement,i=0; p && i<4; p=p.parentElement,i++) {
                    if (p.querySelector('input:not([type=hidden])')) return p;
                }
                return null;
            """, normalized(title))
        return WebDriverWait(driver, 12).until(locate)

    def lookup(self, driver, panel, identifier, *, tester=False, description=''):
        def search_input(_):
            fields = self.visible(panel, 'input:not([type="hidden"]):not([readonly]):not([disabled])')
            searches = [field for field in fields if normalized(field.get_attribute('placeholder')).startswith(
                ('PESQUIS', 'BUSC', 'DIGITE'))]
            candidates = searches or fields
            return candidates[0] if len(candidates) == 1 else False

        try:
            lookup = WebDriverWait(driver, 10, ignored_exceptions=(StaleElementReferenceException,)).until(search_input)
        except TimeoutException as exc:
            raise OrderDataError('O Mobagile não apresentou um único campo de pesquisa na janela de seleção.') from exc
        tester_code = identifier + 'T'
        searches = [tester_code, 'TESTER ' + description] if tester and description else [tester_code if tester else identifier]

        def find(current):
            options = self.visible(panel, self.options)
            if tester:
                wanted = normalized(description)
                options = [option for option in options if 'TESTER' in normalized(option.text) and
                           (exact_identifier(option.text, tester_code)
                            or (wanted and normalized(option.text).startswith('TESTER' + wanted)))]
            else:
                options = [option for option in options if exact_identifier(option.text, identifier)
                           or normalized(identifier) in [normalized(text) for text in option.text.splitlines()]]
            if len(options) > 1:
                raise OrderDataError('O portal retornou mais de uma correspondência para o identificador informado.')
            return options[0] if options else False
        for search in searches:
            self.fill(lookup, search)
            try:
                option = WebDriverWait(driver, 12 if len(searches) == 1 else 7).until(find)
            except TimeoutException:
                continue
            option.click()
            return
        raise OrderDataError('O Mobagile não encontrou uma correspondência exata na pesquisa.')

    def choose(self, driver, label, desired):
        control = self.control(driver, driver, label)
        if control is None:
            raise OrderDataError(f'O campo {label} precisa ser conferido no Mobagile.')
        if control.tag_name == 'select':
            selection = Select(control)
            if not desired and selection.first_selected_option.get_attribute('value'):
                return
            options = selection.options
        else:
            displayed = normalized(control.text)
            has_value = displayed and not displayed.startswith(('SELECIONE','CLIQUEPARA','PESQUISAR'))
            if has_value and (not desired or displayed == normalized(desired) or exact_identifier(control.text, desired)):
                return
            if not desired:
                raise OrderDataError(f'Informe a opção de {label} para este pedido Br Brand.')
            trigger = self.visible(control, 'div[style*="cursor: pointer"]')
            (trigger[0] if len(trigger) == 1 else control).click()
            search = WebDriverWait(driver, 10).until(lambda _: next(iter(self.visible(control, 'input')), False))
            self.fill(search, desired)
            area = search.find_element(By.XPATH, '../..')
            try:
                WebDriverWait(driver, 12).until(lambda _: self.match_option(self.visible(area, self.options), desired)).click()
                return
            except TimeoutException as exc:
                if label == 'Condição de pagamento' and 'NENHUMACONDICAODEPAGAMENTOENCONTRADA' in normalized(area.text):
                    raise OrderDataError(
                        f'O Mobagile não encontrou a condição de pagamento “{desired}”. '
                        'Informe o código ou a descrição da condição cadastrada no portal. '
                        'A forma de pagamento fica em outro campo.'
                    ) from exc
                raise OrderDataError(f'Confira a opção de {label} para este pedido Br Brand.') from exc
        option = self.match_option(options, desired)
        if not option:
            raise OrderDataError(f'Confira a opção de {label} para este pedido Br Brand.')
        option.click()

    @staticmethod
    def match_option(options, desired):
        target = normalized(desired)
        exact = [option for option in options if target and normalized(option.text) == target]
        by_code = [option for option in options if target and normalized(option.text.partition(' - ')[0]) == target]
        by_description = [option for option in options if target and normalized(option.text.partition(' - ')[2]) == target]
        matching = exact or by_code or by_description or [option for option in options if target and exact_identifier(option.text, desired)]
        if len(matching) > 1:
            raise OrderDataError(f'O Mobagile retornou múltiplas opções para “{desired}”. Informe o código exato.')
        return matching[0] if matching else False

    def prepare(self, order, stage, driver):
        def choose_customer():
            customer = self.control(driver, driver, 'Cliente')
            if customer is None:
                raise OrderDataError('O controle Cliente precisa ser conferido no Mobagile.')
            customer.click()
            self.lookup(driver, self.dialog(driver, 'Selecionar cliente'), order.get('client_code') or order['cnpj'])

        stage('Br Brand: localizando cliente.')
        choose_customer()
        for field, label in (
            ('brbrand_payment', 'Forma de pagamento'), ('brbrand_payment_condition', 'Condição de pagamento'),
            ('brbrand_price_table', 'Tabela de preços'), ('brbrand_order_type', 'Tipo de pedido')
        ):
            stage(f'Br Brand: conferindo {label.lower()}.')
            desired = order.get(field, '')
            self.choose(driver, label, desired)
        note = self.control(driver, driver, 'Observações')
        if note is None:
            raise OrderDataError('O campo Observações precisa ser conferido no Mobagile.')
        self.fill(note, order.get('note', ''))
        for index, item in enumerate(order['items'], 1):
            stage(f"Preenchendo produto {index} de {len(order['items'])}")
            self.named_button(driver, 'Adicionar').click()
            code = item.get('target_code') or item.get('ean')
            self.lookup(driver, self.dialog(driver, 'Selecionar produto'), code,
                        tester=item.get('brbrand_search_tester') is True, description=item.get('description',''))
            panel = self.dialog(driver, 'Configurar produto')
            for label, value in (('Quantidade', item['qty']), ('Desconto (%)', item.get('brbrand_discount'))):
                if value is None:
                    continue
                control = self.control(driver, panel, label)
                if control is None or control.tag_name not in {'input','textarea'}:
                    raise OrderDataError(f'O portal não apresentou o campo {label} do item {index}.')
                self.fill(control, value)
                if amount(control.get_attribute('value')) != Decimal(str(value)):
                    raise OrderDataError(f'O Mobagile alterou {label.lower()} do item {index}.')
            self.named_button(panel, 'Adicionar').click()
            WebDriverWait(driver, 12).until(conditions.invisibility_of_element(panel))
        stage('Br Brand: ficha preenchida. Confira o pedido no Mobagile.')

    def run_authenticated(self, order, stage, driver, *, stop_before_save, unattended):
        try:
            self.prepare(order, stage, driver)
            evidence = self.data_dir / (uuid4().hex + '-brbrand.png')
            if not driver.save_screenshot(str(evidence)):
                evidence = None
            raise SubmissionPaused(driver, evidence, item_count=len(order['items']))
        except SubmissionPaused:
            raise
        except (WebDriverException, RuntimeError, ProfileError) as exc:
            close_erp_session(driver)
            if isinstance(exc, OrderDataError):
                raise
            raise OrderDataError('A ficha da Br Brand precisa ser conferida. Revise os controles e os cadastros no Mobagile.') from exc

    def run(self, order, stage, *, stop_before_save, unattended):
        return self.run_authenticated(order, stage, self.open_session(stage, unattended=unattended),
                                      stop_before_save=stop_before_save, unattended=unattended)
