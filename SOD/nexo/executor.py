"""Executor sequencial. O perfil real usa seletores do ambiente do cliente.

Nenhum seletor ou credencial do ERP da cliente foi presumido. O perfil
fornecido é deliberadamente desabilitado até a configuração e homologação.
"""
import base64
import json
import os
import re
import threading
import time
import unicodedata
from datetime import date, datetime
from hashlib import sha256
from html import unescape
from pathlib import Path
from urllib.parse import urlsplit

from .documento import contexto_documento, contexto_item
from .importer import generated_payot_tester, payot_bonus_type, valid_cnpj

MAX_ERP_WINDOWS = 3


class ExecutionUncertain(Exception):
    pass


class SubmissionPaused(Exception):
    def __init__(self, driver, evidence, *, item_count=1, customer=None, skipped=(), payot_skipped=(), reason='',
                 draft=None):
        super().__init__(reason or 'Preenchimento concluído. Parado antes de Salvar.')
        self.driver = driver
        self.evidence = evidence
        self.item_count = item_count
        self.customer = customer or {}
        self.skipped = tuple(skipped)
        self.payot_skipped = tuple(payot_skipped)
        self.reason = reason
        self.draft = draft


class ProfileError(ValueError):
    pass


class BrowserUnavailable(ProfileError):
    pass


class OrderDataError(ProfileError):
    pass


class ErpOrderDialogError(OrderDataError):
    """Um aviso do Protheus interrompeu a ficha atual antes da gravação."""


class ErpProductDialogError(ErpOrderDialogError):
    """O Protheus recusou o produto que está sendo editado."""

    def __init__(self, message, *, warning_closed):
        self.warning_closed = warning_closed
        super().__init__(message)


class ErpSaveRejected(OrderDataError):
    """O Protheus informou que a gravação não ocorreu."""

    def __init__(self, message, *, warning_closed=False):
        super().__init__(message)
        self.warning_closed = warning_closed


class ItemProcessingError(OrderDataError):
    """Falha de edição ou validação localizada na linha do produto."""


class ProductEditorUnavailable(ItemProcessingError):
    """O código ainda não foi digitado e sua célula não abriu para edição."""


class NotPayotTester(OrderDataError):
    """O código retornado pela consulta não é um provador Payot."""


class ErpSessionCloseError(ProfileError):
    def __init__(self, driver, message='A sessão do Protheus ainda precisa ser fechada.'):
        super().__init__(message)
        self.driver = driver


def close_erp_session(driver):
    from selenium.common.exceptions import InvalidSessionIdException, NoSuchWindowException

    try:
        driver.quit()
    except (InvalidSessionIdException, NoSuchWindowException):
        pass


def capture_order_evidence(driver, path):
    browser = getattr(driver, 'capabilities', {}).get('browserName', '').lower()
    if browser in ('chrome', 'microsoftedge'):
        # Selenium's screenshot command can restore a minimized Chromium window.
        screenshot = driver.execute_cdp_cmd('Page.captureScreenshot', {'format': 'png'})
        Path(path).write_bytes(base64.b64decode(screenshot['data'], validate=True))
        return True
    return driver.save_screenshot(str(path))


def protheus_receipt_reader(number, client, read_rows, search_sale, read_search_rows):
    from selenium.common.exceptions import ElementClickInterceptedException, StaleElementReferenceException, TimeoutException

    search_count=0
    searched=False
    next_search_at=0

    def read_receipt(_):
        nonlocal search_count,next_search_at,searched
        rows=read_search_rows() if searched else read_rows()
        if searched and rows is not None:
            matches=[code for order_number,code in rows if order_number==number]
            if matches==[client]:
                return number
            if matches:
                raise ExecutionUncertain('O número encontrado no ERP está associado a outro cadastro ou aparece duplicado.')
        if rows is None and (not searched or read_rows() is None):
            return False
        if search_count<3 and time.monotonic()>=next_search_at:
            search_count+=1
            searched=False
            try:
                search_sale(number)
            except (TimeoutException,ElementClickInterceptedException,StaleElementReferenceException):
                pass
            else:
                searched=True
            next_search_at=time.monotonic()+6
        return False

    return read_receipt


def read_protheus_rejection(wait, rejection, read_receipt, find_same_draft):
    """Retorna o número localizado ou autoriza outra tentativa na ficha rejeitada."""
    def resolve(driver):
        reference=read_receipt(driver)
        if reference:
            return (reference,)
        if rejection.warning_closed and find_same_draft(driver):
            return (None,)
        return False

    reference,=wait.until(resolve)
    return reference


def with_invoice_quantity(steps):
    """Adapta o perfil MATA410 já instalado para o campo Qtde Ped/NF."""
    expanded=[]
    for step in steps:
        selector=step.get('selector','')
        if (step.get('action')!='fill_cell' or step.get('value')!='{{qty}}' or
            'wa-tgetdados[data-advpl="msbrgetdbase"]' not in selector or not selector.endswith('td[id="3"]')):
            expanded.append(step)
            continue
        grid, _, _=selector.rpartition(' >>> ')
        expanded.extend([
            {**step,'next_row':False},
            {'action':'assert_text','by':'deep_css','selector':grid+' >>> thead th[id="4"]',
             'label':'conferir a coluna Qtde Ped/NF','value':'Qtde Ped/NF'},
            {**step,'selector':selector.removesuffix('td[id="3"]')+'td[id="4"]',
             'label':'preencher e conferir a Qtde Ped/NF'},
        ])
    return expanded


def protheus_order_items(order):
    """Agrupa códigos repetidos de uma bonificação Payot na ordem da primeira ocorrência."""
    items = list(enumerate(order['items'], 1))
    if order.get('supplier') != 'PAYOT' or order.get('modality') != 'bonus':
        return items

    by_code = {}
    for position, source in items:
        code = source['target_code'].strip().upper()
        if code not in by_code:
            by_code[code] = (position, {**source})
        else:
            _, product = by_code[code]
            product['qty'] += source['qty']
            if product['qty'] > 1000000:
                raise OrderDataError(f'A quantidade somada do código {code} excede o limite de 1.000.000.')
    return list(by_code.values())


LOGIN_FIELDS = {
    'username': ('NEXO_TOTVS_USER', 'o usuário do Protheus'),
    'password': ('NEXO_TOTVS_PASSWORD', 'a senha do Protheus'),
    'seller_username': ('NEXO_TOTVS_SELLER_USER', 'o usuário do vendedor'),
    'seller_password': ('NEXO_TOTVS_SELLER_PASSWORD', 'a senha do vendedor'),
}
VARIABLE = re.compile(r'\{\{([a-zA-Z_][a-zA-Z_0-9]*)\}\}')
CLIENT_LOOKUP_FIELDS = ('dialog','heading','index_button','index_option','index_active','search_field','search_button',
                        'results','confirm','client_code','client_shop','client_name')


def login_values(credentials):
    return {key: credentials.get(key, os.environ.get(environment, ''))
            for key, (environment, _) in LOGIN_FIELDS.items()}


def load_profile(path):
    try:
        profile=json.loads(Path(path).read_text(encoding='utf-8-sig'))
    except (OSError,ValueError):
        return {}
    return profile if isinstance(profile,dict) else {}


def supports_customer_lookup(profile):
    steps=profile.get('prepare_steps')
    return isinstance(steps,list) and any(
        isinstance(step,dict) and step.get('action')=='lookup_customer' for step in steps
    )


def protheus_login_steps(steps):
    # The WebApp allocates component IDs again when its navigation changes.
    menu = {
        '#COMP3069': ('wa-menu-item[caption]', r'Atualizações(?:\s*\(\d+\))?'),
        'wa-menu-item#COMP3069': ('wa-menu-item[caption]', r'Atualizações(?:\s*\(\d+\))?'),
        'wa-text-view#COMP3085': ('wa-text-view', r'Pedidos de Venda'),
    }
    for step in steps:
        replacement = menu.get(step.get('selector'))
        if step.get('by') == 'deep_css' and step.get('action') in ('find_document','click') and replacement:
            selector, caption = replacement
            yield {**step,'selector':selector,'text':re.compile(caption,re.I),'scroll_to_menu':True}
        else:
            yield step


ORDER_DIALOG = 'wa-dialog[data-advpl="tdialog"][opened][title="Pedidos de Venda - INCLUIR"]'
PROTHEUS_SUBMIT = ORDER_DIALOG + ' >>> wa-button[caption="Salvar"]'
PROTHEUS_ORDER_NUMBER = ('deep_css', ORDER_DIALOG + ' >>> wa-text-input:is([name="M->C5_NUM" i],'
                        '[name="SC5->C5_NUM" i],[name="C5_NUM" i]) >>> input')
PROTHEUS_SAVE_REJECTION = re.compile(
    r'\b(?:PEDIDO(?: DE VENDA)?(?: (?:N(?:UMERO)?[.°º]?\s*)?(?P<number>\d{3,12}))? '
    r'NAO (?:FOI|SERA|PODE SER) (?:GRAVADO|SALVO|INCLUIDO)|'
    r'NAO FOI POSSIVEL (?:GRAVAR|SALVAR|INCLUIR) (?:O )?PEDIDO(?: DE VENDA)?'
    r'(?: (?:N(?:UMERO)?[.°º]?\s*)?(?P<following>\d{3,12}))?|'
    r'GRAVACAO (?:DO PEDIDO )?(?:FOI CANCELADA|NAO (?:FOI )?CONCLUIDA))\b'
)
PROTHEUS_PRODUCTS = ORDER_DIALOG + ' >>> wa-tgetdados[data-advpl="msbrgetdbase"] >>> '
PAYOT_REMITTANCE_MODES = ('tester','bonus')
SALES_LIST = 'wa-tab-page[data-advpl="tworkspace"][caption^="Pedidos de Venda"]'
SALES_GRID = SALES_LIST + ' >>> wa-tgrid[data-advpl="tgrid"]'
SALES_GRID_COLUMNS = r"""
    const columns = grid => {
        const headers = [...(grid.shadowRoot?.querySelectorAll('thead th') || [])];
        const label = header => header.textContent.normalize('NFD').replace(/[\u0300-\u036f]/g,'')
            .toUpperCase().replace(/[^A-Z0-9]/g,'');
        const locate = names => headers.filter(header => names.includes(label(header)));
        const numbers = locate(['NUMERO','NUMPEDIDO','NUMEROPEDIDO','NUMERODOPEDIDO','NPEDIDO','NOPEDIDO']);
        const clients = locate(['CLIENTE','CODCLIENTE','CODIGOCLIENTE','CODIGODOCLIENTE']);
        if (numbers.length!==1 || clients.length!==1) return null;
        return [numbers[0].cellIndex,clients[0].cellIndex];
    };
"""


def protheus_save(profile):
    submit = profile.get('submit')
    return (isinstance(submit, dict) and submit.get('by') == 'deep_css'
            and submit.get('selector') == PROTHEUS_SUBMIT
            and supports_customer_lookup(profile))


def supports_payot_remittance(profile, modality):
    if modality not in PAYOT_REMITTANCE_MODES:
        return False
    modalities=profile.get('modalities')
    if not isinstance(modalities,dict):
        return False
    settings=modalities.get(modality,{})
    if not isinstance(settings,dict):
        return False
    if 'payot_remittance' in settings:
        return settings['payot_remittance'] is True
    # The previous SOD CNPJ profiles already use the same Protheus order form.
    # The current executor provides the Payot steps independently of the JSON.
    item_steps=profile.get('item_steps',[])
    return (not settings and protheus_save(profile) and isinstance(item_steps,list)
            and any(isinstance(step,dict) and step.get('action')=='fill_cell'
                    and step.get('by')=='deep_css' and step.get('value')=='{{target_code}}'
                    and str(step.get('selector','')).startswith(PROTHEUS_PRODUCTS) for step in item_steps))


def profile_health(path, *, stop_before_save=False, credentials=None, access_only=False,
                   require_protheus_receipt=False):
    profile=load_profile(path)
    issues=[]
    if not access_only and profile.get('enabled') is not True: issues.append('Perfil Selenium desabilitado.')
    if not re.match(r'^https?://',str(profile.get('url',''))): issues.append('Endereço do ERP não configurado.')
    if access_only:
        if not profile.get('login_steps'): issues.append('Etapas de acesso ao ERP não configuradas.')
    else:
        if not profile.get('prepare_steps'): issues.append('Etapas do cabeçalho não configuradas.')
        if not profile.get('item_steps'): issues.append('Etapas dos produtos não configuradas.')
    native_receipt = protheus_save(profile)
    if require_protheus_receipt and not stop_before_save and not access_only and not native_receipt:
        issues.append('Importe um perfil atualizado do Protheus com consulta do pedido gravado ou desative a gravação automática para preparar a ficha.')
    required_submit_fields = ['submit'] if native_receipt or require_protheus_receipt else ['submit','success','confirmation']
    for key in ([] if stop_before_save else required_submit_fields):
        value=profile.get(key,{})
        if not isinstance(value,dict) or not value.get('selector'):
            issues.append(f'Seletor de {key} não configurado.')
    if not stop_before_save and profile.get('enabled') and profile.get('allow_submit') is not True:
        issues.append('Envio real ainda não habilitado no perfil.')
    if 'prepare_all_items' in profile and type(profile['prepare_all_items']) is not bool:
        issues.append('Informe se a preparação deve preencher todos os itens.')
    blocked_screen=profile.get('blocked_screen')
    if blocked_screen is not None and (not isinstance(blocked_screen,dict) or
        blocked_screen.get('by')!='deep_css' or not blocked_screen.get('selector') or
        not blocked_screen.get('label')):
        issues.append('Tela fora da rotina inválida no perfil.')
    if profile.get('browser','chrome') not in ('auto','chrome','edge','firefox'):
        issues.append('Navegador inválido no perfil.')
    timeout=profile.get('timeout',30)
    if not isinstance(timeout,(int,float)) or isinstance(timeout,bool) or not 1<=timeout<=300:
        issues.append('O tempo de espera precisa ficar entre 1 e 300 segundos.')
    retries=profile.get('connection_retries',1)
    if type(retries) is not int or not 0<=retries<=2:
        issues.append('Use entre 0 e 2 novas tentativas de conexão com o ERP.')
    actions=('click','fill','fill_cell','select','keys','wait','wait_hidden','wait_text','assert_value',
             'assert_text','frame','find_document','default_content','upload','lookup_customer')
    required_login = set()
    groups=('login_steps',) if access_only else ('login_steps','prepare_steps','item_steps','verify_steps')
    for group in groups:
        steps=profile.get(group,[])
        if not isinstance(steps,list):
            issues.append(f'Etapas inválidas em {group}.')
            continue
        for index,step in enumerate(steps,1):
            if not isinstance(step,dict) or step.get('action','click') not in actions:
                issues.append(f'Ação inválida em {group}, etapa {index}.')
                continue
            if step.get('action')!='default_content' and not step.get('selector'):
                issues.append(f'Campo ausente em {group}, etapa {index}.')
            if step.get('action')=='upload' and not isinstance(step.get('file'),str):
                issues.append(f'Arquivo de upload não configurado em {group}, etapa {index}.')
            if group=='login_steps' and step.get('action') in ('fill_cell','upload'):
                issues.append(f'Ação incompatível com o acesso em {group}, etapa {index}.')
            if step.get('by','css') not in ('css','deep_css','xpath','id','name'):
                issues.append(f'Tipo de seletor inválido em {group}, etapa {index}.')
            if 'field_number' in step and (
                    step.get('action') not in ('fill','assert_value') or step.get('by')!='deep_css' or
                    type(step['field_number']) is not int or type(step.get('field_count')) is not int or
                    not 1<=step['field_number']<=step['field_count']):
                issues.append(f'Posição de campo inválida em {group}, etapa {index}.')
            if 'typing' in step and (step.get('action')!='fill' or step['typing'] not in ('pointer','paced','paced_native')):
                issues.append(f'Modo de digitação inválido em {group}, etapa {index}.')
            if 'activation' in step and (step.get('action','click')!='click' or step['activation']!='dom' or
                not (group=='login_steps' or (group=='prepare_steps' and step.get('text')=='Incluir'))):
                issues.append(f'Modo de acionamento inválido em {group}, etapa {index}.')
            if 'activation_event' in step and (step.get('activation')!='dom' or
                                                step['activation_event']!='wa-left-click'):
                issues.append(f'Evento de confirmação inválido em {group}, etapa {index}.')
            if 'next_row' in step and (group!='item_steps' or step.get('action')!='fill_cell' or
                                       type(step['next_row']) is not bool):
                issues.append(f'Navegação da grade inválida em {group}, etapa {index}.')
            if 'dismiss' in step:
                dismiss=step['dismiss']
                if (group!='login_steps' or step.get('action')!='find_document' or
                    not isinstance(dismiss,dict) or
                    any(not isinstance(dismiss.get(key),str) or not dismiss[key].strip()
                        for key in ('dialog','marker','selector'))):
                    issues.append(f'Janela de cancelamento inválida em {group}, etapa {index}.')
            if step.get('action')=='lookup_customer':
                lookup=step.get('lookup')
                if (group!='prepare_steps' or step.get('by')!='deep_css' or not isinstance(lookup,dict) or
                    any(not isinstance(lookup.get(key),str) or not lookup[key].strip() for key in CLIENT_LOOKUP_FIELDS)):
                    issues.append(f'Consulta de cliente inválida em {group}, etapa {index}.')
            if group == 'login_steps':
                required_login.update(VARIABLE.findall(str(step.get('value', ''))))
    if credentials is not None and required_login:
        values = login_values(credentials)
        issues.extend(f'Informe {label} no Piloto de Pedidos.' for key, (_, label) in LOGIN_FIELDS.items()
                      if key in required_login and not values[key])
    modalities=profile.get('modalities',{})
    if not access_only and (not isinstance(modalities,dict) or not modalities):
        issues.append('Parâmetros das modalidades não configurados.')
    elif not access_only and any(key not in {'normal','bonus','tester'} or not isinstance(value,dict) for key,value in modalities.items()):
        issues.append('Parâmetros de modalidade inválidos.')
    try:
        re.compile(profile.get('confirmation',{}).get('pattern',r'\S+'))
    except (TypeError,re.error,AttributeError):
        issues.append('Expressão de confirmação inválida.')
    return {'ready':not issues,'issues':issues,'browser':profile.get('browser','chrome'),
            'lookup_customer':supports_customer_lookup(profile),
            'payot_tester':all(supports_payot_remittance(profile,mode) for mode in PAYOT_REMITTANCE_MODES)}


def web_origin(address):
    url=urlsplit(address)
    return (url.scheme,url.hostname,url.port or (443 if url.scheme=='https' else 80))

def browser_choices(configured, last_working=None):
    if configured != 'auto':
        return (configured,)
    default = None
    if os.name == 'nt':
        import winreg

        try:
            path = r'Software\Microsoft\Windows\Shell\Associations\UrlAssociations\https\UserChoice'
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as key:
                program = winreg.QueryValueEx(key, 'ProgId')[0].lower()
            default = next((browser for prefix, browser in (
                ('msedge','edge'), ('chrome','chrome'), ('firefox','firefox')) if program.startswith(prefix)), None)
        except (OSError, AttributeError):
            pass
    return tuple(dict.fromkeys(browser for browser in (last_working, default, 'edge', 'chrome', 'firefox') if browser))


def browser_data_dir(profile, root, *, window=1):
    browser=profile.get('browser','edge')
    if browser not in ('chrome','edge','firefox'):
        return None
    origin=web_origin(profile['url'])
    key=sha256(json.dumps(origin).encode('utf-8')).hexdigest()[:24]
    primary = Path(root).resolve() / browser / key
    if window == 1:
        return primary
    path = primary.with_name(f'{primary.name}-janela-{window}')
    preferences = path / 'Default' / 'Preferences'
    if browser in ('chrome','edge') and not preferences.exists():
        seed_browser_permissions(primary, preferences, origin)
    return path


def seed_browser_permissions(primary, preferences, origin):
    # Reuse only the WebAgent permissions already granted to this ERP origin.
    try:
        source = json.loads((primary / 'Default' / 'Preferences').read_text(encoding='utf-8'))
        exceptions = source.get('profile', {}).get('content_settings', {}).get('exceptions', {})
        protocols = source.get('protocol_handler', {}).get('allowed_origin_protocol_pairs', {})
    except (OSError, ValueError, AttributeError):
        return
    scheme, host, port = origin
    if ':' in host:
        host = f'[{host}]'
    agnostic = f'{scheme}://{host}:{port}'
    names = {agnostic}
    if (scheme, port) in {('https', 443), ('http', 80)}:
        names.add(f'{scheme}://{host}')
    permitted = {
        kind: {key: value for key, value in exceptions.get(kind, {}).items()
               if key.partition(',')[0] in names}
        for kind in ('local_network_access', 'local_network', 'loopback_network')
    }
    protocols = {key: value for key, value in protocols.items() if key in names}
    if not protocols and not any(permitted.values()):
        return
    preferences.parent.mkdir(parents=True, exist_ok=True)
    # Each window owns its profile directory, so the seed is written before Chrome opens it.
    preferences.write_text(json.dumps({
        'profile': {'content_settings': {'exceptions': permitted}},
        'protocol_handler': {'allowed_origin_protocol_pairs': protocols},
    }), encoding='utf-8')


def create_driver(profile, *, data_dir=None):
    from selenium.common.exceptions import SessionNotCreatedException, WebDriverException

    browser=browser_choices(profile.get('browser','edge'))[0]
    if browser not in ('chrome','edge','firefox'):
        raise ProfileError('Navegador inválido.')
    kwargs = {}
    if browser=='firefox':
        from selenium.webdriver.firefox.options import Options
        from selenium.webdriver.firefox.webdriver import WebDriver

        options=Options()
        if profile.get('headless'): options.add_argument('-headless')
        if data_dir is not None:
            from selenium.webdriver.common.utils import free_port
            from selenium.webdriver.firefox.service import Service

            data_dir.mkdir(parents=True,exist_ok=True)
            options.add_argument('-profile')
            options.add_argument(str(data_dir))
            options.set_preference('signon.rememberSignons', False)
            kwargs['service'] = Service(service_args=['--marionette-port', str(free_port())])
    else:
        if browser=='edge':
            from selenium.webdriver.edge.options import Options
            from selenium.webdriver.edge.webdriver import WebDriver
        else:
            from selenium.webdriver.chrome.options import Options
            from selenium.webdriver.chrome.webdriver import WebDriver

        options=Options()
        if profile.get('headless'): options.add_argument('--headless=new')
        options.add_argument('--window-size=1600,1000')
        for switch in ('disable-backgrounding-occluded-windows', 'disable-background-timer-throttling',
                       'disable-renderer-backgrounding'):
            options.add_argument('--'+switch)
        if data_dir is not None:
            data_dir.mkdir(parents=True,exist_ok=True)
            options.add_argument(f'--user-data-dir={data_dir}')
            options.add_experimental_option('prefs', {
                'credentials_enable_service':False,
                'profile.password_manager_enabled':False,
            })
    # The ERP loads embedded applications after the document becomes ready.
    # Each login step already waits for its own control.
    options.page_load_strategy='eager'
    options.accept_insecure_certs=profile.get('accept_insecure_certs') is True
    options.unhandled_prompt_behavior='ignore'
    try:
        driver=WebDriver(options=options, **kwargs)
    except SessionNotCreatedException as exc:
        if data_dir is not None and 'user data directory is already in use' in (exc.msg or '').lower():
            raise ProfileError('O navegador do Piloto já está em uso. Feche o teste anterior e tente novamente.') from None
        raise
    if browser in ('chrome','edge') and not profile.get('headless'):
        try:
            # Manter o documento ativo sem restaurar nem focar a janela do Windows.
            driver.execute_cdp_cmd('Emulation.setFocusEmulationEnabled', {'enabled': True})
        except WebDriverException:
            # A sessão ainda pode funcionar visível se o navegador não oferecer o comando.
            pass
    return driver


def validate_web_address(driver):
    if urlsplit(driver.current_url).scheme not in {'http','https'}:
        raise ProfileError('O navegador apresentou um erro de conexão ao ERP.')
    status=driver.execute_script(r"""
        if (/^\s*SD-\s*Error report\s*$/i.test(document.title)) {
            const reported=/\bHTTP Status:\s*([45]\d\d)\b/i.exec(document.body?.innerText || '');
            if (reported) return Number(reported[1]);
        }
        return performance.getEntriesByType('navigation')[0]?.responseStatus || 0;
    """)
    if status and status>=400:
        raise ProfileError(f'O endereço do ERP respondeu HTTP {status}. Confira o endereço com a empresa.')


class SeleniumExecutor:
    def __init__(self, profile_path, evidence_dir, driver_factory=None, credentials=None, *, window=1,
                 require_protheus_receipt=False):
        self.profile_path=Path(profile_path)
        self.evidence_dir=Path(evidence_dir)
        self.evidence_dir.mkdir(parents=True,exist_ok=True)
        self.driver_factory=driver_factory
        self.credentials=credentials or {}
        self.window = window
        self.require_protheus_receipt = require_protheus_receipt
        self.last_working_browser = None

    def check_access(self, stage, *, unattended=False):
        self._with_browser(None, stage, stop_before_save=True, unattended=unattended)

    def open_session(self, stage, *, unattended=False):
        return self._with_browser(None, stage, stop_before_save=True, unattended=unattended, keep_session=True)

    def _with_browser(self, order, stage, **options):
        configured = load_profile(self.profile_path).get('browser','edge')
        choices = browser_choices(configured,self.last_working_browser)
        if len(choices) == 1:
            return self._run(order, stage, **options)
        names = {'edge':'Microsoft Edge','chrome':'Google Chrome','firefox':'Mozilla Firefox'}
        failures = []
        for browser in choices:
            name = names[browser]
            stage(f'Testando o acesso ao Protheus pelo {name}.')
            try:
                result = self._run(order, stage, selected_browser=browser, **options)
            except BrowserUnavailable as exc:
                failures.append(f'{name}: {exc}')
            except SubmissionPaused:
                self.last_working_browser = browser
                raise
            else:
                self.last_working_browser = browser
                return result
        raise ProfileError('A tela de login do ERP não abriu nos navegadores disponíveis. ' + ' '.join(failures))

    def session_is_ready(self, driver):
        from selenium.common.exceptions import WebDriverException

        profile = load_profile(self.profile_path)
        try:
            if web_origin(driver.current_url) != web_origin(profile['url']):
                return False
            if not protheus_save(profile):
                return True
            return bool(driver.execute_script("""
                const pending = [document];
                for (let index = 0; index < pending.length; index++) {
                    const root = pending[index];
                    if ([...root.querySelectorAll(arguments[0])].some(el => el.getClientRects().length)) return true;
                    for (const node of root.querySelectorAll('*')) if (node.shadowRoot) pending.push(node.shadowRoot);
                }
                return false;
            """, SALES_LIST))
        except (WebDriverException, ValueError):
            return False

    def run_authenticated(self, order, stage, driver, *, stop_before_save, unattended):
        try:
            return self._run(order, stage, driver=driver, stop_before_save=stop_before_save,
                             unattended=unattended, authenticated=True)
        except SubmissionPaused:
            driver = None
            raise
        finally:
            if driver is not None:
                try:
                    close_erp_session(driver)
                except Exception as exc:
                    raise ErpSessionCloseError(driver, 'A sessão do Protheus não pôde ser fechada.') from exc

    def run(self,order,stage,*,driver=None,files=None,stop_before_save=False,unattended=False):
        return self._with_browser(order, stage, driver=driver, files=files, stop_before_save=stop_before_save,
                                  unattended=unattended)

    def _run(self,order,stage,*,driver=None,files=None,stop_before_save=False,unattended=False,
             keep_session=False,authenticated=False,selected_browser=None):
        access_only=order is None
        health=profile_health(self.profile_path, stop_before_save=stop_before_save, credentials=self.credentials,
                              access_only=access_only, require_protheus_receipt=self.require_protheus_receipt)
        if not health['ready']: raise ProfileError(' '.join(health['issues']))
        profile=load_profile(self.profile_path)
        profile={**profile, 'headless':unattended}
        if selected_browser:
            profile['browser'] = selected_browser
        if stop_before_save:
            profile['allow_submit']=False
        payot_remittance=False
        bonus_type=None
        modality_settings={}
        items=[]
        consolidated=0
        if order is not None:
            modality=order['modality']
            modalities=profile.get('modalities',{})
            modality_settings=modalities.get(modality,{})
            if order.get('supplier')=='PAYOT' and modality in PAYOT_REMITTANCE_MODES:
                payot_remittance=supports_payot_remittance(profile,modality)
                if not payot_remittance:
                    raise OrderDataError('O perfil ativo do Piloto não é compatível com remessas Payot.')
                if modality=='bonus':
                    try:
                        bonus_type=payot_bonus_type(order.get('bonus_type'))
                    except ValueError as exc:
                        raise OrderDataError(str(exc)) from exc
            elif modality not in modalities:
                raise OrderDataError('A modalidade deste pedido não está configurada no perfil do Piloto.')
            elif modality_settings.get('payot_remittance') is True:
                raise OrderDataError('Use o perfil de remessa correspondente à representação deste pedido.')
            items=protheus_order_items(order)
            consolidated=len(order['items'])-len(items)
        from selenium.webdriver.common.action_chains import ActionChains
        from selenium.webdriver.common.by import By
        from selenium.webdriver.common.keys import Keys
        from selenium.webdriver.support.ui import WebDriverWait, Select
        from selenium.common.exceptions import (ElementClickInterceptedException, ElementNotInteractableException,
                                                InsecureCertificateException, InvalidSessionIdException, NoSuchElementException,
                                                NoAlertPresentException, NoSuchFrameException, NoSuchWindowException, StaleElementReferenceException,
                                                TimeoutException, UnexpectedAlertPresentException, WebDriverException)
        login = login_values(self.credentials)
        context={}
        if order is not None:
            try:
                header=contexto_documento(order)
                delivery=date.fromisoformat(order['delivery_date']) if order.get('delivery_date') else None
            except (ValueError, TypeError) as exc:
                raise OrderDataError(f'Dados do cabeçalho deste pedido inválidos. {exc}') from exc
            context={**header,**order,**modality_settings,
                     'username':login['username'], 'password':login['password']}
            if delivery is not None:
                context['delivery_date_br']=delivery.strftime('%d/%m/%Y')
                context['delivery_date_digits']=delivery.strftime('%d%m%Y')
        owns_driver=driver is None
        login_started = False
        submission=False
        protecting=False
        native_receipt=False
        resolved_customer={}
        def expand(value,ctx):
            def repl(match):
                key=match.group(1)
                if key not in ctx: raise ProfileError(f'Variável de perfil desconhecida: {key}')
                return str(ctx[key])
            return VARIABLE.sub(repl,str(value))
        def locate(step,ctx):
            selector=expand(step.get('selector',''),ctx)
            if not selector: raise ProfileError('Etapa sem seletor.')
            by={'css':By.CSS_SELECTOR,'deep_css':'deep_css','xpath':By.XPATH,'id':By.ID,'name':By.NAME}.get(step.get('by','css'))
            if not by: raise ProfileError('Tipo de seletor não suportado.')
            return (by,selector)
        def elements(target):
            by,selector=target
            if by=='deep_css':
                return driver.execute_script("""
                    const parts=arguments[0].split('>>>').map(part=>part.trim());
                    function roots(scope) {
                        const result=[scope];
                        for (let i=0;i<result.length;i++) {
                            const current=result[i];
                            if (current.shadowRoot) result.push(current.shadowRoot);
                            for (const node of current.querySelectorAll('*')) {
                                if (node.shadowRoot) result.push(node.shadowRoot);
                            }
                        }
                        return result;
                    }
                    const matches=(scope,index) => roots(scope).flatMap(root =>
                        Array.from(root.querySelectorAll(parts[index])).flatMap(node =>
                            index===parts.length-1 ? [node] : matches(node,index+1)));
                    return [...new Set(matches(document,0))];
                """,selector)
            if by==By.CSS_SELECTOR and '>>>' in selector:
                return driver.execute_script("""
                    let root=document;
                    const parts=arguments[0].split('>>>').map(part=>part.trim());
                    for(const part of parts.slice(0,-1)){
                        const host=root.querySelector(part);
                        if(!host || !host.shadowRoot)return [];
                        root=host.shadowRoot;
                    }
                    return [...root.querySelectorAll(parts.at(-1))];
                """,selector)
            return driver.find_elements(*target)
        def visible(target,clickable=False,text=None,field_number=None,field_count=None):
            def label_matches(element):
                if text is None:
                    return True
                # The visible label can come from a native button, an ARIA control,
                # or an ERP component with a caption instead of visible DOM text.
                caption = unescape(re.sub(r'<[^>]+>', '', element.get_attribute('caption') or ''))
                for value in (element.text,caption,element.get_attribute('aria-label'),element.get_attribute('value')):
                    label = ' '.join((value or '').split()).lstrip('• ')
                    if (text.fullmatch(label) if isinstance(text, re.Pattern) else label == text):
                        return True
                return False

            def check(_):
                try:
                    matches=[element for element in elements(target)
                             if element.is_displayed() and (not clickable or element.is_enabled()) and
                             label_matches(element)]
                    if field_number is not None:
                        if len(matches)!=field_count:
                            return False
                        ordered=driver.execute_script("""
                            return Array.from(arguments[0]).sort((a,b)=>{
                                const first=a.getBoundingClientRect();
                                const second=b.getBoundingClientRect();
                                return first.top-second.top || first.left-second.left;
                            });
                        """,matches)
                        return ordered[field_number-1]
                    if target[0]=='deep_css' and len(matches)>1:
                        return False
                    return matches[0] if matches else False
                except StaleElementReferenceException:
                    return False
            return check
        def protect_submission():
            if protecting:
                driver.execute_script(r"""
                    if (!window.__fluxoSaveBlocked) {
                        window.__fluxoSaveBlocked = true;
                        document.addEventListener('submit', event => {
                            event.preventDefault();
                            event.stopImmediatePropagation();
                        }, true);
                        document.addEventListener('click', event => {
                            const saves=event.composedPath().some(node => node.matches?.(
                                'button,wa-button,input[type="submit"],input[type="button"],[role="button"],a') &&
                                /\b(salvar|gravar|enviar|finalizar|concluir)\b/i.test([
                                    node.textContent,node.value,node.title,node.getAttribute('aria-label'),
                                    node.getAttribute('caption')].filter(Boolean).join(' ')));
                            if (saves && event.composedPath().includes(window.__fluxoSaveTarget)) {
                                window.__fluxoSaveTarget = null;
                                window.__fluxoSaveDispatched = true;
                                return;
                            }
                            if (saves) {
                                event.preventDefault();
                                event.stopImmediatePropagation();
                            }
                        }, true);
                    }
                """)
        def focused_editor(previous,cell):
            return driver.execute_script("""
                let active=document.activeElement;
                while (active?.shadowRoot?.activeElement) active=active.shadowRoot.activeElement;
                if (!active?.matches('input, textarea') || active===arguments[0] ||
                    active.disabled || active.readOnly || active.type==='password') return null;
                const target=arguments[1];
                const editor=active.getBoundingClientRect();
                const cell=target.getBoundingClientRect();
                const grid=target.getRootNode().host;
                if (grid?.matches('wa-tgetdados[data-advpl="msbrgetdbase"]')) {
                    const field={1:'M->C6_PRODUTO',3:'M->C6_QTDVEN',4:'M->C6_XFATURA'}[target.id];
                    if (field) {
                        let control=active;
                        while (control && !control.matches('wa-text-input')) {
                            control=control.assignedSlot||control.parentElement||control.getRootNode().host;
                        }
                        const editorDialog=control?.closest('wa-dialog[data-advpl="tdialog"]');
                        const orderDialog=grid.closest('wa-dialog[data-advpl="tdialog"]');
                        // O Protheus remove a seleção visual quando abre o editor.
                        // A posição vertical pode mudar durante a rolagem.
                        const selected=grid.shadowRoot.querySelector('td.selected-cell');
                        return (!selected || selected.parentElement===target.parentElement) && control?.getAttribute('name')===field &&
                            editorDialog && orderDialog && editorDialog!==orderDialog &&
                            editorDialog.parentElement===orderDialog.parentElement ? active : null;
                    }
                }
                if (editor.left>=cell.right || editor.right<=cell.left) return null;
                const rowGap=Math.max(0, editor.top-cell.bottom, cell.top-editor.bottom);
                return rowGap <= cell.height*2 ? active : null;
            """,previous,cell)

        def active_control():
            return driver.execute_script("""
                let active=document.activeElement;
                while (active?.shadowRoot?.activeElement) active=active.shadowRoot.activeElement;
                return active;
            """)

        def in_erp_document():
            return web_origin(driver.execute_script("return self.origin"))==web_origin(profile['url'])

        blocked_screen=profile.get('blocked_screen')
        blocked_target=locate(blocked_screen,{}) if blocked_screen else None

        def has_displayed(target):
            for element in elements(target):
                try:
                    if element.is_displayed():
                        return True
                except StaleElementReferenceException:
                    continue
            return False

        def check_blocked_screen():
            if blocked_target is not None and has_displayed(blocked_target):
                error = OrderDataError if protecting else ProfileError
                raise error(f'O Protheus abriu uma tela fora da rotina de pedidos. {blocked_screen["label"]}')

        dialog_selector='[role="alertdialog"], [aria-modal="true"], dialog[open], wa-dialog[opened], wa-dialog[open]'
        news_notice=re.compile(r'^(?:NOVIDADES (?:DO PRODUTO|DA ROTINA)|TOTVS NEWS)\b')
        product_validation=re.compile(
            r'\b(?:SB1|C6_(?:PRODUTO|QTDVEN|XFATURA|PRCVEN|TES)|PRODUTO INVALIDO|CODIGO DO PRODUTO|'
            r'PRODUTO JA EXISTENTE|QUANTIDADE (?:DO PRODUTO|INVALIDA))\b')

        def dialog_title(dialog):
            return normalize_note(dialog.get_attribute('title') or dialog.get_attribute('aria-label') or
                                  dialog.get_attribute('caption') or '')

        def warning_text(dialog, title=None):
            if title is None:
                title=dialog_title(dialog)
            contents=driver.execute_script(r"""
                const [popup,surfaces]=arguments;
                const scopes=[popup];
                if(popup.shadowRoot)scopes.push(popup.shadowRoot);
                const parent=node=>node.assignedSlot||node.parentElement||node.getRootNode().host;
                const separate=node=>node!==popup && node.matches(surfaces) &&
                    (node.matches('wa-dialog') || node.getRootNode().host!==popup);
                function owned(node){
                    for(let current=node;current;current=parent(current)){
                        if(current===popup)return true;
                        if(separate(current))return false;
                    }
                    return false;
                }
                const shown=node=>node.getClientRects().length &&
                    !['hidden','collapse'].includes(getComputedStyle(node).visibility);
                const labels=[];
                let hasNestedDialog=false;
                for(let i=0;i<scopes.length;i++){
                    const scope=scopes[i];
                    for(const node of scope.querySelectorAll(surfaces))
                        hasNestedDialog ||= separate(node) && shown(node);
                    for(const label of scope.querySelectorAll('wa-text-view[caption]'))
                        if(owned(label) && shown(label))labels.push(label.getAttribute('caption').replace(/<[^>]*>/g,' '));
                    for(const node of scope.querySelectorAll('*'))
                        if(node.shadowRoot && owned(node))scopes.push(node.shadowRoot);
                }
                return {captions:labels.join(' '), nested:hasNestedDialog};
            """,dialog,dialog_selector)
            captions=contents['captions'] if contents else ''
            own_text='' if contents and contents['nested'] else dialog.text
            return title,captions,normalize_note(' '.join((title,own_text,captions)))

        def close_warning(popup, marker=None, *, allow_acknowledge=False, require_explicit_close=False):
            if not in_erp_document():
                return None if require_explicit_close else False

            def closed(_):
                try:
                    if not popup.is_displayed() or driver.execute_script("""
                        const elem=arguments[0];
                        return elem.matches('wa-dialog,dialog') && !elem.hasAttribute('opened') &&
                            !elem.hasAttribute('open');
                    """,popup):
                        return True
                    # O WebApp reutiliza a mesma janela para o editor após fechar o aviso.
                    return marker is not None and not marker.search(warning_text(popup)[2])
                except StaleElementReferenceException:
                    return True

            def warning_control(method,accessible=None):
                return driver.execute_script(r"""
                        const popup=arguments[0];
                        const surface=arguments[4];
                        const selector='wa-button,button,[role="button"],input[type="button"],a[aria-label]';
                        const parent=node=>node.assignedSlot||node.parentElement||node.getRootNode().host;
                        function owner(node) {
                            for(let current=node;current;current=parent(current)){
                                if(current===popup)return current;
                                // O dialog nativo dentro do shadow root é parte do mesmo wa-dialog.
                                if(current.matches(surface) && (current.matches('wa-dialog') ||
                                    current.getRootNode().host!==popup))return current;
                            }
                            return null;
                        }
                        function component(node) {
                            for(let current=node;current&&current!==popup;current=parent(current)){
                                if(current.matches('wa-button'))return current;
                            }
                            return node;
                        }
                        function visible(button) {
                            const style=getComputedStyle(button);
                            return button.getClientRects().length && style.visibility==='visible' &&
                                !button.matches(':disabled,[disabled],[aria-disabled="true"]');
                        }
                        function namedClose(button) {
                            const scope=button.getRootNode(), ids=button.getAttribute('aria-labelledby');
                            const name=ids?.trim().split(/\s+/).map(id=>scope.getElementById(id)?.textContent).join(' ');
                            const labels=[button.getAttribute('caption'),button.getAttribute('aria-label'),name,
                                button.innerText,button.textContent,button.value,button.title].map(label=>
                                label?.replace(/<[^>]*>/g,'').replace(/\s+/g,' ').trim().toUpperCase());
                            if(labels.some(label=>['FECHAR','FECHAR JANELA','CLOSE','CLOSE DIALOG'].includes(label)))return 2;
                            return argumentsAllowAcknowledge && (labels.includes('OK') || labels.includes('ENTENDI')) ? 1 : 0;
                        }
                        const roots=[popup];
                        if(popup.shadowRoot)roots.push(popup.shadowRoot);
                        for(let i=0;i<roots.length;i++){
                            for(const node of roots[i].querySelectorAll('*')){
                                if(node.shadowRoot && owner(node)===popup)roots.push(node.shadowRoot);
                            }
                        }
                        const buttons=[...new Set(roots.flatMap(root=>[...root.querySelectorAll(selector)]))]
                            .filter(button=>owner(button)===popup && visible(button));
                        const argumentsAllowAcknowledge=arguments[3];
                        if(arguments[1]==='notice'){
                            const formControls='input:not([type=button],[type=hidden],[type=reset],[type=submit]),select,textarea,'+
                                '[contenteditable=true],[role=textbox],[role=grid],wa-tgrid,wa-tgetdados';
                            const hasFields=roots.some(root=>[...root.querySelectorAll(formControls)].some(field=>
                                owner(field)===popup && field.getClientRects().length &&
                                getComputedStyle(field).visibility==='visible'));
                            return !hasFields && buttons.some(button=>namedClose(button)===2);
                        }
                        const ascend=(node,target)=>{
                            for(let current=node;current;current=parent(current)){
                                if(current===target)return true;
                            }
                            return false;
                        };
                        function pointerPosition(control){
                            const {left,right,top,bottom}=control.getBoundingClientRect();
                            for(const ratio of [.5,.3,.7]){
                                const x=Math.floor(left+(right-left)*ratio), y=Math.floor((top+bottom)/2);
                                let hit=document.elementFromPoint(x,y);
                                while(hit?.shadowRoot){
                                    const inner=hit.shadowRoot.elementFromPoint(x,y);
                                    if(!inner||inner===hit)break;
                                    hit=inner;
                                }
                                if(ascend(hit,control))return [x,y];
                            }
                            return null;
                        }
                        if(arguments[1]==='accessible')return buttons.filter(button=>pointerPosition(button));
                        const signed=arguments[2];
                        const priority=Math.max(0,...buttons.map(namedClose));
                        const hosts=[...new Set(buttons.filter(button=>
                            signed?button===signed:priority && namedClose(button)===priority).map(component))];
                        const candidates=hosts.flatMap(host=>{
                            if(!visible(host))return [];
                            const inner=buttons.filter(button=>button!==host && component(button)===host);
                            const named=inner.filter(namedClose);
                            const target=named.length===1?named[0]:named.length===0&&inner.length===1?inner[0]:host;
                            return [{host,target,point:pointerPosition(target)}];
                        });
                        const hit=candidates.filter(candidate=>candidate.point);
                        // O WebApp pode expor mais de um Fechar. Só o controle na
                        // frente do aviso deve receber a ação.
                        const chosen=hit.length===1?hit[0]:candidates.length===1?candidates[0]:null;
                        if(!chosen)return null;
                        const {host,target,point}=chosen;
                        if (arguments[1]==='native')return target;
                        if (arguments[1]==='pointer')return point;
                        if (arguments[1]==='browser-pointer')return self===top?point:null;
                        if (arguments[1]==='keyboard' || arguments[1]==='keyboard-enter'){
                            if(!target.matches('button,input[type="button"],[role="button"]'))return null;
                            target.focus({preventScroll:true});
                            return target.matches(':focus')?target:null;
                        }
                        if (arguments[1]==='component-event'){
                            if (!host.matches('wa-button') || !namedClose(host) && !namedClose(target) && !signed)
                                return false;
                            host.dispatchEvent(new CustomEvent('wa-left-click',{bubbles:true,composed:true}));
                            return true;
                        }
                        const control=arguments[1]==='component'?host:target;
                        if(!visible(control))return false;
                        control.click();
                        return true;
                    """,popup,method,accessible,allow_acknowledge,dialog_selector)

            def press_close(method,accessible=None):
                try:
                    if closed(driver):
                        return True
                    if not in_erp_document():
                        return False
                    close=warning_control(method,accessible)
                    if not close:
                        return False
                    if method=='native':
                        close.click()
                    elif method=='browser-pointer':
                        if getattr(driver,'capabilities',{}).get('browserName','').lower() not in ('chrome','microsoftedge'):
                            return False
                        x,y=close
                        driver.execute_cdp_cmd('Input.dispatchMouseEvent',{'type':'mouseMoved','x':x,'y':y})
                        if closed(driver):
                            return True
                        click={'x':x,'y':y,'button':'left','clickCount':1}
                        driver.execute_cdp_cmd('Input.dispatchMouseEvent',{'type':'mousePressed',**click})
                        driver.execute_cdp_cmd('Input.dispatchMouseEvent',{'type':'mouseReleased',**click})
                    elif method=='pointer':
                        pointer=ActionChains(driver,duration=75)
                        pointer.w3c_actions.pointer_action.move_to_location(*close)
                        pointer.click_and_hold().pause(0.09).release().perform()
                    elif method=='keyboard':
                        close.send_keys(Keys.SPACE)
                    elif method=='keyboard-enter':
                        close.send_keys(Keys.ENTER)
                    return True
                except (ElementClickInterceptedException, ElementNotInteractableException):
                    return False
                except StaleElementReferenceException:
                    return closed(driver)
                except (InvalidSessionIdException,NoSuchWindowException,UnexpectedAlertPresentException):
                    raise
                except WebDriverException:
                    return False

            if require_explicit_close and not warning_control('notice'):
                return None

            # Um clique aceito pelo Selenium pode não fechar o aviso no WebApp.
            # As alternativas ficam restritas ao mesmo botão, dentro do aviso.
            for method in ('native','dom','component','component-event','browser-pointer','pointer','keyboard-enter','keyboard'):
                try:
                    WebDriverWait(driver,min(1,profile.get('timeout',30)),poll_frequency=0.2).until(
                        lambda _:press_close(method))
                    WebDriverWait(driver,2,poll_frequency=0.2).until(closed)
                    return True
                except TimeoutException:
                    continue
            # Alguns componentes só anunciam o rótulo pela árvore de
            # acessibilidade. Confirme o nome antes de apontar para o botão.
            try:
                if closed(driver):
                    return True
                if not in_erp_document():
                    return False
                controls=warning_control('accessible') or []
                labelled=[control for control in controls if normalize_note(control.accessible_name)=='FECHAR']
                if not labelled and allow_acknowledge:
                    labelled=[control for control in controls if normalize_note(control.accessible_name) in ('OK','ENTENDI')]
                if len(labelled)==1:
                    for method in ('dom','component-event','browser-pointer','pointer','keyboard-enter','keyboard'):
                        if not press_close(method,labelled[0]):
                            continue
                        try:
                            return WebDriverWait(driver,2,poll_frequency=0.2).until(closed)
                        except TimeoutException:
                            continue
            except (StaleElementReferenceException,TimeoutException):
                return closed(driver)
            return closed(driver)

        def dismiss_native_alert(exc):
            detail=(exc.alert_text or '').strip()
            try:
                alert=driver.switch_to.alert
                detail=alert.text or detail
                alert.dismiss()
                result='Alerta do navegador fechado.'
            except NoAlertPresentException:
                result='O alerta do navegador já havia fechado.'
            except WebDriverException:
                result='Não foi possível fechar o alerta do navegador.'
            return f'{detail[:400]} {result}'.strip()

        def check_erp_dialog(label, *, item=False, after_save=False, order_number=None):
            target=('deep_css',dialog_selector)
            locked_record=re.compile(r'\b(?:HELP\s*:?\s*REGBLOQ|PROBLEMA\s*:\s*(?:ESTE\s+)?REGISTRO\s+ESTA\s+BLOQUEADO\s+PARA\s+USO)\b')
            help_code=re.compile(r'\bHELP\s*:?\s*(A410VZ|C6_PRODUTO)\b')
            # O aviso pode estar dentro da ficha, com o seu próprio botão Fechar.
            for dialog in reversed(elements(target) or ()):
                try:
                    if not dialog.is_displayed():
                        continue
                    title=dialog_title(dialog)
                    if title.startswith(('PEDIDOS DE VENDA - ','TOTVS MANUFATURA')):
                        continue
                    _,captions,text=warning_text(dialog,title)
                    detail=' '.join(text.split())
                    record_blocked=bool(locked_record.search(detail))
                    invalid_delivery=protecting and 'DATA DA ENTREGA TEM QUE SER MAIOR OU IGUAL A EMISSAO' in detail
                    save_rejected=after_save and PROTHEUS_SAVE_REJECTION.search(detail)
                    if (save_rejected and order_number
                            and (save_rejected['number'] or save_rejected['following']) not in (None,order_number)):
                        save_rejected=False
                    rejection=help_code.search(text)
                    resolution_notice=re.search(r'RESOLUCAO\s+MINIMA.*1024\s*[X×]\s*768.*100\s*%.*DPI', detail)
                    if resolution_notice and not after_save:
                        if close_warning(dialog) and (not protecting or has_displayed(('deep_css',ORDER_DIALOG))):
                            stage('Aviso de resolução do Protheus fechado. Continuando a preparação.')
                            continue
                        error=OrderDataError if protecting else ProfileError
                        raise error('O aviso de resolução do Protheus bloqueou a tela atual.')
                    informational=news_notice.match(detail)
                    known_warning=bool(informational or record_blocked or invalid_delivery or save_rejected or rejection
                        or dialog.get_attribute('role')=='alertdialog'
                        or re.match(r'^(?:AVISOS?|ALERTA|ATENCAO|ADVERTENCIA|ERROS?|MENSAGEM|VALIDACAO|RESOLUCAO|TAMANHO DA TELA)\b',title)
                        or re.search(r'\b(?:HELP|PROBLEMA)\s*:',captions,re.I)
                        or re.match(r'^(?:HELP|PROBLEMA)\s*:',detail)
                        or item and product_validation.search(detail))
                    # Registre a mensagem ainda aberta: depois de fechar a janela,
                    # a captura da ficha não mostra a causa da interrupção.
                    if known_warning and not informational and protecting and order is not None:
                        try:
                            capture_order_evidence(driver,self.evidence_dir/f"{order['id']}-aviso-{int(time.time())}.png")
                        except Exception:
                            pass
                    marker=(news_notice if informational else locked_record if record_blocked else
                            PROTHEUS_SAVE_REJECTION if save_rejected else help_code if rejection else None)
                    allow_acknowledge=bool(known_warning and not informational and
                                           (marker or invalid_delivery or re.search(r'\b(?:ERRO|HELP|PROBLEMA)\s*:',detail)
                                            or re.match(r'^ERROS?\b',title) or item and product_validation.search(detail)))
                    closed=close_warning(dialog,marker,allow_acknowledge=allow_acknowledge,
                                         require_explicit_close=not known_warning)
                    if closed is None:
                        continue
                    if closed and informational:
                        stage('Janela de novidades do Protheus fechada. Continuando a operação.')
                        continue
                    if closed and not known_warning and not protecting and not re.search(
                            r'\b(?:ERROS?|FALHOU|FALHA|INVALID[OA]S?|RECUSAD[OA]|EXPIRAD[OA]|BLOQUEAD[OA]|ACESSO NEGADO|NAO FOI POSSIVEL|NAO ENCONTRAD[OA])\b',detail):
                        stage('Janela do Protheus fechada. Continuando o acesso.')
                        continue
                    if not protecting and re.search(r'\b(?:RESOLUCAO|TAMANHO DA TELA|DIMENSOES DA TELA)\b',text):
                        raise ProfileError(f'O Protheus exibiu um aviso de resolução ou tamanho da tela. Etapa: {label}.')
                    close_status='Aviso do Protheus fechado.' if closed else 'O aviso não fechou. Encerrando a ficha.'
                    error=ErpOrderDialogError if protecting else ProfileError
                    if record_blocked:
                        detail='REGBLOQ: registro bloqueado para uso.'
                    elif invalid_delivery:
                        detail='Data de entrega recusada. Informe uma data igual ou posterior à data de emissão.'
                    else:
                        detail=f'O Protheus exibiu um aviso ou erro. {detail[:400]}'.strip()
                    if save_rejected:
                        raise ErpSaveRejected(f'{detail} {close_status}',warning_closed=closed)
                    message=f'{detail} Etapa: {label}. {close_status}'
                    if item and (rejection or record_blocked and not re.search(r'\bSA[12]\b',text)
                                 or product_validation.search(detail)):
                        raise ErpProductDialogError(message,warning_closed=closed)
                    raise error(message)
                except StaleElementReferenceException:
                    continue

        def find_document(target,text=None,dismiss=None):
            marker=visible(target,text=text)
            dismissed=False
            if dismiss:
                prefix=dismiss['dialog']+' >>> '
                popup=visible(('deep_css',prefix+dismiss['marker']))
                cancel=visible(('deep_css',prefix+dismiss['selector']),True,'Cancelar')

            def search(depth):
                nonlocal dismissed
                if not in_erp_document():
                    return False
                check_blocked_screen()
                if dismiss and popup(driver):
                    button=cancel(driver)
                    if button and not dismissed:
                        dismissed=dispatch_component(button,'wa-left-click')
                        if dismissed:
                            stage('Janela de moedas cancelada. Aguardando o menu de pedidos.')
                    return False
                if not protecting:
                    check_erp_dialog('acesso ao ERP')
                if marker(driver):
                    return True
                if depth==4:
                    return False
                for frame in elements(('deep_css','iframe')):
                    try:
                        if not frame.is_displayed():
                            continue
                        driver.switch_to.frame(frame)
                    except (NoSuchFrameException, StaleElementReferenceException):
                        continue
                    if search(depth+1):
                        return True
                    driver.switch_to.parent_frame()
                return False

            def check(_):
                driver.switch_to.default_content()
                try:
                    return search(0)
                except (NoSuchFrameException, StaleElementReferenceException):
                    # The WebApp can replace the document while the next screen loads.
                    return False
            return check

        def require_credential_origin(step):
            if (profile.get('same_origin_credentials') is True
                    and LOGIN_FIELDS.keys() & set(VARIABLE.findall(str(step.get('value', ''))))
                    and not in_erp_document()):
                raise ProfileError('As credenciais só podem ser preenchidas no endereço do ERP configurado.')

        def dispatch_component(button,event_name):
            try:
                return driver.execute_script("""
                        const [button, eventName] = arguments;
                        if (!eventName) {
                            button.click();
                            return true;
                        }
                        const document = button.ownerDocument;
                        let dispatched = false;
                        function acknowledge(event) {
                            dispatched ||= event.composedPath().includes(button);
                        }
                        document.addEventListener(eventName, acknowledge, true);
                        try {
                            button.click();
                        } finally {
                            document.removeEventListener(eventName, acknowledge, true);
                        }
                        return dispatched;
                    """,button,event_name)
            except StaleElementReferenceException:
                return False

        def activate_component(wait, find_button, step):
            event_name=step.get('activation_event')

            def activate(_):
                if not in_erp_document():
                    raise ProfileError('A confirmação deve ocorrer no endereço do ERP configurado.')
                check_blocked_screen()
                button=find_button(driver)
                if not button:
                    return False
                if step.get('scroll_to_menu'):
                    try:
                        driver.execute_script("arguments[0].scrollIntoView({block:'center',inline:'nearest'});",button)
                    except StaleElementReferenceException:
                        return False
                return dispatch_component(button,event_name)

            wait.until(activate)

        def click_login_button(wait, button, target, step, following, ctx):
            try:
                button.click()
                return
            except (ElementClickInterceptedException, StaleElementReferenceException):
                stage('Aguardando a transição do Protheus antes de tentar o clique novamente.')

            next_screen = find_document(locate(following,ctx),following.get('text'))
            current_screen = find_document(target,step.get('text'))
            current_button = visible(target,True,step.get('text'))

            def retry(_):
                if next_screen(driver):
                    return True
                if not current_screen(driver):
                    return False
                candidate = current_button(driver)
                if not candidate:
                    return False
                try:
                    candidate.click()
                    return True
                except (ElementClickInterceptedException, StaleElementReferenceException):
                    return False

            wait.until(retry)

        def assert_text(element,text,format):
            if format=='integer_br':
                match=re.fullmatch(r'(\d{1,3}(?:\.\d{3})+|\d+)(?:,0+)?',text)
                return bool(match) and match[1].replace('.','').lstrip('0')==element.lstrip('0')
            return element==text

        def confirm_order_value(wait, matches, find, step, ctx):
            try:
                wait.until(matches)
            except TimeoutException as exc:
                if not protecting or not find(driver):
                    raise
                label=step.get('label') or 'conferir o valor informado'
                position=f' no item {ctx["row_index"]}' if 'row_index' in ctx else ''
                error = ItemProcessingError if 'row_index' in ctx else OrderDataError
                raise error(f'O Protheus não confirmou o valor deste pedido{position}. Etapa: {label}.') from exc

        def reveal_order_control(element):
            driver.execute_script(
                "arguments[0].scrollIntoView({block:'center',inline:'nearest',behavior:'instant'});",element
            )

        def activate_grid_cell(element):
            point=driver.execute_script("""
                const cell=arguments[0], grid=cell.getRootNode().host;
                if (!grid?.matches('wa-tgetdados[data-advpl="msbrgetdbase"]')) return true;
                const viewport=cell.closest('.horizontal-scroll');
                if (!viewport) return null;
                grid.scrollIntoView({block:'nearest',inline:'start',behavior:'instant'});
                const visible=viewport.getBoundingClientRect();
                const start=cell.getBoundingClientRect();
                if (start.left<visible.left) viewport.scrollLeft+=start.left-visible.left;
                else if (start.right>visible.right) viewport.scrollLeft+=start.right-visible.right;
                const rect=cell.getBoundingClientRect();
                const left=Math.max(0,rect.left,visible.left), right=Math.min(innerWidth,rect.right,visible.right);
                const top=Math.max(0,rect.top,visible.top), bottom=Math.min(innerHeight,rect.bottom,visible.bottom);
                if (right-left<2 || bottom-top<2) return null;
                for (const fraction of [0.5,0.25,0.75]) {
                    const x=Math.floor(left+(right-left)*fraction), y=Math.floor((top+bottom)/2);
                    let hit=document.elementFromPoint(x,y);
                    while (hit?.shadowRoot) {
                        const inner=hit.shadowRoot.elementFromPoint(x,y);
                        if (!inner || inner===hit) break;
                        hit=inner;
                    }
                    if (hit===cell || cell.contains(hit)) return [x,y];
                }
                return null;
            """,element)
            if point is True:
                reveal_order_control(element)
                ActionChains(driver,duration=80).double_click(element).perform()
                return True
            if point is None:
                return False
            pointer=ActionChains(driver,duration=80)
            pointer.w3c_actions.pointer_action.move_to_location(*point)
            pointer.double_click().perform()
            return True

        def selected_grid_column(cell):
            return driver.execute_script(r"""
                const cell=arguments[0], root=cell.getRootNode(), grid=root.host;
                if (!grid?.matches('wa-tgetdados[data-advpl="msbrgetdbase"]')) return null;
                const selected=root.querySelector('tbody td.selected-cell');
                if (selected?.parentElement !== cell.parentElement || !/^\d+$/.test(selected.id)) return null;
                let active=document.activeElement;
                while (active?.shadowRoot?.activeElement) active=active.shadowRoot.activeElement;
                const gridFocused=active === grid || (active?.getRootNode() === root &&
                    !active.matches('input,textarea,button,[contenteditable="true"]'));
                return gridFocused ? Number(selected.id) : null;
            """,cell)

        def edit_selected_grid_cell(cell, reader, wait):
            column_id=cell.get_attribute('id') or ''
            if not column_id.isdecimal():
                return False
            expected=int(column_id)
            previous=selected_grid_column(cell)
            if previous is None or abs(expected-previous)>4:
                return False
            for attempt in range(5):
                if previous==expected:
                    ActionChains(driver).send_keys(Keys.ENTER).perform()
                    return True
                if attempt==4:
                    break
                direction=Keys.ARROW_RIGHT if previous<expected else Keys.ARROW_LEFT
                ActionChains(driver).send_keys(direction).perform()

                def moved(_):
                    current=reader(driver)
                    column=selected_grid_column(current) if current else None
                    if column is not None and abs(expected-column)<abs(expected-previous):
                        return (column,)
                    return False

                previous,=wait.until(moved)
            return False

        def rendered_order_control(target):
            def find(_):
                try:
                    candidates=elements(target)
                    if not candidates:
                        return False
                    return driver.execute_script("""
                        const rendered=arguments[0].filter(node=>
                            node.getClientRects().length>0 && getComputedStyle(node).visibility==='visible');
                        return rendered.length===1 ? rendered[0] : null;
                    """,candidates)
                except StaleElementReferenceException:
                    return False
            return find

        def focus_order_input(wait, reader):
            def focus(_):
                if not in_erp_document():
                    raise ProfileError('O preenchimento deve ocorrer no endereço do ERP configurado.')
                check_blocked_screen()
                field=reader(driver)
                if not field:
                    return False
                try:
                    reveal_order_control(field)
                    field.click()
                    return field if field_matches(field,None,focused=True) else False
                except (ElementClickInterceptedException,StaleElementReferenceException):
                    return False
            return wait.until(focus)

        def date_digits(value):
            return re.sub(r'\D','',value)

        def same_delivery_date(actual, expected):
            if re.fullmatch(r'\d{4}-\d{2}-\d{2}',actual):
                year,month,day=actual.split('-')
                actual=day+month+year
            return date_digits(actual)==date_digits(expected)

        def confirm_delivery_date(reader, expected):
            def confirmed(_):
                check_erp_dialog('conferir a data de entrega')
                field=reader(driver)
                return field and same_delivery_date(field.get_property('value') or '',expected)

            try:
                WebDriverWait(driver,12,ignored_exceptions=(StaleElementReferenceException,)).until(confirmed)
            except TimeoutException as exc:
                field=reader(driver)
                actual=(field.get_property('value') or '').strip() if field else ''
                actual=actual if len(date_digits(actual))==8 else 'sem data'
                raise OrderDataError(
                    f'O Protheus não confirmou a data de entrega de {expected}. Campo após a tentativa: {actual}.'
                ) from exc

        def fill_delivery_date(wait, reader, delivery):
            field=wait.until(reader)
            expected=delivery.strftime('%d/%m/%Y')
            emission_target=('deep_css',ORDER_DIALOG+' >>> wa-text-input[name="M->C5_EMISSAO"] >>> input')
            emission_field=rendered_order_control(emission_target)(driver)
            if emission_field:
                raw_emission=(emission_field.get_property('value') or '').strip()
                try:
                    emitted=(datetime.strptime(raw_emission,'%d/%m/%Y').date()
                             if '/' in raw_emission else date.fromisoformat(raw_emission))
                except ValueError:
                    emitted=None
                if emitted and delivery<emitted:
                    raise OrderDataError(
                        f'A data de entrega {expected} é anterior à emissão {emitted:%d/%m/%Y} no Protheus. '
                        'Corrija a data de entrega do pedido antes de colocá-lo na fila.'
                    )
            if same_delivery_date(field.get_property('value') or '',expected):
                return
            is_protheus_date, calendar_button=driver.execute_script("""
                const host=arguments[0].getRootNode().host;
                const isDate=host?.matches('wa-text-input[type="date"]') || false;
                return [isDate, isDate ? host.querySelector('button.button-image') : null];
            """,field)
            if not is_protheus_date:
                focus_order_input(wait,reader)
                ActionChains(driver).send_keys(Keys.HOME).key_down(Keys.SHIFT).send_keys(
                    Keys.END).key_up(Keys.SHIFT).send_keys(delivery.strftime('%d%m%Y'),Keys.TAB).perform()
                confirm_delivery_date(reader,expected)
                return
            if not calendar_button or not calendar_button.is_enabled():
                raise ProfileError('O botão do calendário de entrega não está disponível no Protheus.')

            picker_target=('deep_css','wa-datepicker')
            calendar_wait=WebDriverWait(driver,12,ignored_exceptions=(StaleElementReferenceException,))
            def picker(_):
                candidates=elements(picker_target)
                return driver.execute_script("""
                    const open=arguments[0].filter(node=>node.getBoundingClientRect().width > 0 &&
                        node.getBoundingClientRect().height > 0 && getComputedStyle(node).visibility === 'visible');
                    return open.length === 1 ? open[0] : null;
                """,candidates)
            if picker(driver):
                raise ProfileError('Já existe um calendário aberto no Protheus. Não foi possível identificar o campo de entrega.')
            if not in_erp_document():
                raise ProfileError('O calendário deve ser operado no endereço do ERP configurado.')
            reveal_order_control(calendar_button)
            calendar_button.click()
            try:
                calendar=WebDriverWait(driver,2).until(picker)
            except TimeoutException:
                # Some WebApp builds stop the synthetic pointer sequence at the host.
                if not picker(driver):
                    driver.execute_script("arguments[0].click();",calendar_button)
                try:
                    calendar=calendar_wait.until(picker)
                except TimeoutException as exc:
                    raise ProfileError('O calendário de entrega do Protheus não abriu.') from exc
            if int(calendar.get_dom_attribute('year'))!=delivery.year:
                year=calendar_wait.until(visible(('deep_css','wa-datepicker >>> wa-datepicker-year >>> select'),True))
                try:
                    Select(year).select_by_visible_text(str(delivery.year))
                except NoSuchElementException as exc:
                    raise OrderDataError(f'O ano de {expected} não está disponível no calendário do Protheus.') from exc
                calendar=calendar_wait.until(
                    lambda _: (current:=picker(driver)) and int(current.get_dom_attribute('year'))==delivery.year and current
                )
            if int(calendar.get_dom_attribute('month'))!=delivery.month:
                month=calendar_wait.until(visible(('deep_css','wa-datepicker >>> wa-datepicker-month >>> select'),True))
                months=Select(month)
                if len(months.options)!=12:
                    raise ProfileError('O calendário de entrega do Protheus não apresentou os doze meses.')
                months.select_by_index(delivery.month-1)
            day_selector=(f'wa-datepicker >>> wa-datepicker-day[year="{delivery.year}"]'
                          f'[month="{delivery.month}"][day="{delivery.day}"]:not([notinmonth])')
            try:
                day=calendar_wait.until(visible(('deep_css',day_selector),True))
            except TimeoutException as exc:
                raise OrderDataError(f'O dia {expected} não ficou disponível no calendário do Protheus.') from exc
            day.click()
            calendar_wait.until(lambda _:not picker(driver))
            confirm_delivery_date(reader,expected)

        def normalize_note(value):
            normalized=unicodedata.normalize('NFKD',value)
            return ''.join(character for character in normalized if not unicodedata.combining(character)).strip().upper()

        def select_order_text(editor):
            return driver.execute_script("""
                const field=arguments[0];
                if (field.selectionStart === null) return false;
                field.setSelectionRange(0,field.value.length);
                return true;
            """,editor)

        def payot_combo(label):
            dialog=visible(('deep_css',ORDER_DIALOG))(driver)
            if not dialog:
                return False
            return driver.execute_script(r"""
                const [dialog, label] = arguments;
                const normalize = text => text.normalize('NFD').replace(/\p{M}/gu, '')
                    .toUpperCase().replace(/[^A-Z0-9]/g, '');
                const labelOf = node => normalize(node.getAttribute('caption') || node.getAttribute('aria-label') ||
                    (node.children.length === 0 || node.matches('label,wa-label') ? node.textContent : ''));
                const shown = node => node.getClientRects().length &&
                    !['hidden','collapse'].includes(getComputedStyle(node).visibility);
                const scopes = [dialog];
                for (let i = 0; i < scopes.length; i++) {
                    const scope = scopes[i];
                    if (scope.shadowRoot) scopes.push(scope.shadowRoot);
                    for (const node of scope.querySelectorAll('*')) if (node.shadowRoot) scopes.push(node.shadowRoot);
                }
                const host = 'wa-combobox,wa-combo-box,wa-select,[role="combobox"],[data-advpl="tcombobox"]';
                const wrappers = scopes.flatMap(scope => [...scope.querySelectorAll(host+',select')])
                    .filter(node => shown(node) && !node.parentElement?.closest(host) && !node.getRootNode().host?.matches(host));
                const labels = scopes.flatMap(scope => [...scope.querySelectorAll('[caption],label,span,div,wa-label')])
                    .filter(node => shown(node) && labelOf(node) === normalize(label))
                    .sort((a,b) => a.getBoundingClientRect().top - b.getBoundingClientRect().top);
                const exact = wrappers.filter(node => labelOf(node) === normalize(label) ||
                    labels.some(mark => mark.htmlFor && mark.htmlFor === node.id));
                const candidates = exact.length ? exact : labels.flatMap(mark => {
                    const rect = mark.getBoundingClientRect();
                    return wrappers.filter(field => {
                        const box = field.getBoundingClientRect();
                        return Math.abs(box.left - rect.left) < 20 && box.top >= rect.top &&
                            box.top <= rect.bottom + 28;
                    });
                });
                const fields = [...new Set(candidates)].sort((a,b) =>
                    a.getBoundingClientRect().top - b.getBoundingClientRect().top);
                if (!fields.length || fields.length > (label === 'Tipo Pedido' ? 2 : 1)) return null;
                const field = fields.at(-1);
                return field.shadowRoot?.querySelector('select') || field.querySelector('select') || field;
            """,dialog,label)

        def option_name(text):
            return re.sub(r'[^A-Z0-9]', '', normalize_note(text))

        def combo_matches(field, expected):
            values=driver.execute_script("""
                const node = arguments[0];
                return [node.selectedOptions?.[0]?.textContent, node.getAttribute('aria-valuetext'),
                    node.value, node.getAttribute('value'), node.innerText,
                    ...[...(node.shadowRoot?.querySelectorAll('input,[aria-selected="true"]') || [])]
                        .map(input => input.value || input.textContent)].filter(Boolean);
            """,field)
            expected_name=option_name(expected)
            expected_code=option_name(expected.split('-',1)[0])
            return any(option_name(text) in (expected_name,expected_code) for text in values)

        def choose_payot_combo(wait, label, option):
            field=wait.until(lambda _: payot_combo(label))
            if combo_matches(field,option):
                return
            if field.tag_name == 'select':
                select=Select(field)
                options=[choice.text for choice in select.options if choice.is_enabled()]
                text=next((name for name in options if option_name(name)==option_name(option)),None)
                if not text:
                    raise ProfileError(f'O Protheus não disponibilizou {option} no campo {label}.')
                reveal_order_control(field)
                driver.execute_script("arguments[0].focus();",field)
                if label=='Tipo Pedido' and active_control()==field:
                    # O WebAgent só confirma a seleção quando o combo recebe uma
                    # interação antes da mudança. Shift arma a confirmação sem trocar a opção.
                    ActionChains(driver).key_down(Keys.SHIFT).key_up(Keys.SHIFT).perform()
                select.select_by_visible_text(text)
                if label!='Tipo Pedido' and active_control()==field:
                    ActionChains(driver).send_keys(Keys.TAB).perform()
                return
            button=driver.execute_script("""
                const field = arguments[0];
                return field.shadowRoot?.querySelector('button,[role="button"]') || field;
            """,field)
            button.click()
            choices=('deep_css','[role="option"], wa-listbox-item, wa-combobox-item, li, [caption], span, div')
            wait.until(option_reader(choices,option)).click()

        def enter_payot_type(wait, chooser, expected):
            field=wait.until(lambda _:payot_combo('Tipo Pedido'))
            if field.tag_name!='select' or not combo_matches(field,expected):
                return
            if not chooser(driver):
                driver.execute_script("arguments[0].focus();",field)
                if active_control()==field and not chooser(driver):
                    field.send_keys(Keys.ENTER)

        def option_reader(target, option, *, by_bonus_code=False):
            bonus_label=re.compile(rf'{re.escape(option)}(?:[ \t]*[-–—][ \t]*[^\r\n]+)?', re.I) if by_bonus_code else None
            extra_bonus_label=re.compile(r'\bB(?:10|[1-9])[ \t]*[-–—]', re.I)

            def matches_option(value):
                if not by_bonus_code:
                    return option_name(value or '') == option_name(option)
                if not value:
                    return False
                text=value.strip()
                return bool(bonus_label.fullmatch(text) and not extra_bonus_label.search(text[len(option):]))

            def find(_):
                matches=elements(target) or []
                preferred=[]
                fallback=[]
                for element in matches:
                    try:
                        tag=element.tag_name.lower()
                        role=(element.get_attribute('role') or '').lower()
                        if tag in ('wa-combobox-item','wa-listbox-item','wa-listbox-option','li','option') or role in ('option','radio','listitem'):
                            preferred.append(element)
                        else:
                            fallback.append(element)
                    except StaleElementReferenceException:
                        continue
                for element in preferred + fallback:
                    try:
                        if element.is_displayed() and element.is_enabled() and any(matches_option(value) for value in
                                (element.get_attribute('caption'),element.text,element.get_attribute('aria-label'),
                                 element.get_attribute('value'))):
                            return element
                    except StaleElementReferenceException:
                        continue
                return False
            return find

        def confirm_payot_bonus(wait, chooser):
            def activate(_):
                if not in_erp_document():
                    raise ProfileError('A bonificação só pode ser confirmada no endereço do Protheus.')
                check_blocked_screen()
                dialog=chooser(driver)
                if not dialog:
                    return False
                result=driver.execute_script(r"""
                    const dialog = arguments[0];
                    const dialogSelector = 'wa-dialog, dialog, [role="dialog"], [role="alertdialog"]';
                    const componentSelector = 'wa-button, wa-tbutton, [data-advpl="tbutton"]:not(button,input)';
                    const buttonSelector = componentSelector + ',button,[role="button"],input[type="button"],input[type="submit"]';
                    const normalize = text => String(text ?? '').normalize('NFD').toLowerCase().replace(/[^a-z]/g, '');
                    const title = [dialog.title, dialog.getAttribute('caption'), dialog.getAttribute('aria-label')];
                    if (!title.some(text => normalize(text).startsWith('escolhatipobonifica'))) return false;
                    const parent = node => node.assignedSlot || node.parentElement || node.getRootNode().host;
                    function owner(node) {
                        for (let current = parent(node); current; current = parent(current)) {
                            if (!current.matches(dialogSelector)) continue;
                            const innerWrapper = current.localName !== 'dialog' && current.localName !== 'wa-dialog' &&
                                current.getAttribute('role') === 'dialog' && current.getRootNode().host === dialog &&
                                !current.title && !current.hasAttribute('aria-label');
                            if (current === dialog || !innerWrapper) return current;
                        }
                        return null;
                    }
                    const shown = node => node.isConnected && node.getClientRects().length &&
                        getComputedStyle(node).visibility === 'visible' &&
                        !node.matches(':disabled,[disabled],[aria-disabled="true"]');
                    const roots = [dialog];
                    if (dialog.shadowRoot) roots.push(dialog.shadowRoot);
                    for (const root of roots) {
                        for (const node of root.querySelectorAll('*')) {
                            if (node.shadowRoot && owner(node) === dialog) roots.push(node.shadowRoot);
                        }
                    }
                    const buttons = roots.flatMap(root => [...root.querySelectorAll(buttonSelector)]);
                    function control(node) {
                        for (let current = node; current && current !== dialog; current = parent(current)) {
                            if (current.matches(componentSelector)) return current;
                        }
                        return node;
                    }
                    const isConfirmation = node =>
                        [node.getAttribute('caption'), node.getAttribute('aria-label'), node.title, node.value, node.textContent]
                            .some(value => ['confirma','confirmar'].includes(normalize(value)));
                    const points = new Map();
                    for (const root of roots) {
                        for (const node of root.querySelectorAll('*')) {
                            if (owner(node)!==dialog || !shown(node) || !isConfirmation(node)) continue;
                            const rect=node.getBoundingClientRect();
                            const x=Math.floor((rect.left+rect.right)/2), y=Math.floor((rect.top+rect.bottom)/2);
                            let hit=document.elementFromPoint(x,y);
                            while(hit?.shadowRoot) {
                                const child=hit.shadowRoot.elementFromPoint(x,y);
                                if(!child || child===hit) break;
                                hit=child;
                            }
                            if (!hit || owner(hit)!==dialog) continue;
                            for(let current=hit;current && current!==dialog;current=parent(current)) {
                                if (isConfirmation(current) && shown(current)) {
                                    points.set(control(current),[x,y]);
                                    break;
                                }
                            }
                        }
                    }
                    if (points.size===1) return [...points.values()][0];
                    if (points.size>1) return false;
                    const candidates = new Set(buttons.filter(node => owner(node) === dialog && shown(node) &&
                        isConfirmation(node)).map(control));
                    if (candidates.size !== 1) return false;
                    const [button] = candidates;
                    if (!button.isConnected || button.matches(':disabled,[disabled],[aria-disabled="true"]')) return false;
                    if (button.matches(componentSelector)) {
                        button.dispatchEvent(new CustomEvent('wa-left-click', {bubbles:true, composed:true}));
                    } else {
                        button.click();
                    }
                    return true;
                """,dialog)
                if isinstance(result,list):
                    pointer=ActionChains(driver,duration=80)
                    pointer.w3c_actions.pointer_action.move_to_location(*result)
                    pointer.click().perform()
                    return True
                return result

            wait.until(activate)

        def configure_payot_remittance(confirm):
            if not in_erp_document():
                raise ProfileError('A natureza e o tipo de pedido devem ser conferidos no endereço do Protheus.')
            tester=order['modality']=='tester'
            expected='P - Provador' if tester else 'B - Bonificado'
            title='Escolha Tipo Provador' if tester else 'Escolha Tipo Bonifica'
            modal=(f'wa-dialog:is([opened],[open]):is([title*="{title}" i],[caption*="{title}" i]), '
                   f'dialog[open]:is([title*="{title}" i],[aria-label*="{title}" i]), '
                   f'[role="dialog"]:is([title*="{title}" i],[aria-label*="{title}" i])')
            modal_target=('deep_css',modal)
            wait=WebDriverWait(driver,15,ignored_exceptions=(StaleElementReferenceException,))
            def selected(label, option):
                return lambda _: (field := payot_combo(label)) and combo_matches(field,option)
            step='conferir Natureza e Tipo Pedido'
            try:
                if confirm:
                    step=f'selecionar Tipo Pedido {expected}'
                    stage(step)
                    choose_payot_combo(wait,'Tipo Pedido',expected)
                    option='P1-Provador' if tester else bonus_type
                    step=f'selecionar e confirmar {option}'
                    stage(step)
                    chooser=visible(modal_target)
                    try:
                        WebDriverWait(driver,2).until(chooser)
                    except TimeoutException:
                        enter_payot_type(wait,chooser,expected)
                    wait.until(chooser)
                    choose=('deep_css',modal+' >>> wa-combobox-item, wa-listbox-item, wa-listbox-option, '
                            '[role="option"], [role="listitem"], [role="radio"], li, option, label, td, [caption], span, div')
                    wait.until(option_reader(choose,option,by_bonus_code=not tester)).click()
                    if tester:
                        confirm_button=('deep_css',modal+' >>> wa-button, button, [role="button"], input[type="button"]')
                        wait.until(option_reader(confirm_button,'Confirma')).click()
                    else:
                        step=f'acionar Confirma da bonificação {option}'
                        stage(step)
                        confirm_payot_bonus(wait,chooser)
                    wait.until(lambda _: not has_displayed(modal_target))
                    check_erp_dialog(step)
                    if not tester:
                        stage(f'Tipo de bonificação {option} confirmado no Protheus.')
                    step='conferir Natureza 2 - Remessa'
                    stage(step)
                    nature=wait.until(lambda _:payot_combo('Natureza'))
                    if not combo_matches(nature,'2 - Remessa') and nature.is_enabled():
                        choose_payot_combo(wait,'Natureza','2 - Remessa')
                    wait.until(selected('Natureza','2 - Remessa'))
                step='conferir Natureza e Tipo Pedido'
                if has_displayed(modal_target):
                    raise OrderDataError('O tipo da remessa Payot ainda está aguardando confirmação no Protheus.')
                wait.until(selected('Natureza','2 - Remessa'))
                wait.until(selected('Tipo Pedido',expected))
            except TimeoutException as exc:
                check_erp_dialog(step)
                raise OrderDataError(f'O Protheus não concluiu a etapa: {step}. Confira a ficha Payot.') from exc

        def grid_cell_reader(step,ctx,target):
            selector=step.get('selector','')
            viewport_row='tr[id="{{zero_index}}"]'
            if 'wa-tgetdados' not in selector or viewport_row not in selector:
                return visible(target,True)
            candidates_target=locate({**step,'selector':selector.replace(viewport_row,'tr[id]')},ctx)

            def find(_):
                try:
                    candidates=elements(candidates_target)
                    if not candidates:
                        return False
                    return driver.execute_script(r"""
                        const [cells, item]=arguments;
                        const matches=cells.filter(cell=>{
                            const label=cell.closest('tr')?.querySelector('td[id="0"]')?.textContent.trim();
                            return /^\d+$/.test(label || '') && Number(label) === item &&
                                cell.getClientRects().length > 0 && getComputedStyle(cell).visibility === 'visible';
                        });
                        return matches.length===1 ? matches[0] : null;
                    """,candidates,ctx['row_index'])
                except StaleElementReferenceException:
                    return False
            return find

        def field_matches(element,value,*,focused=False,masked=False):
            return driver.execute_script("""
                const [field, value, focused, masked] = arguments;
                const displayed=field.value.trim();
                if (value !== null && field.value !== value && displayed !== value &&
                    !(masked && /^[●•]+$/.test(displayed) && displayed.length===value.length)) return false;
                if (!focused) return true;
                let active=document.activeElement;
                while (active?.shadowRoot?.activeElement) active=active.shadowRoot.activeElement;
                return active === field || field.matches(':focus');
            """,element,value,focused,masked)

        def lookup_customer(open_button, step, ctx):
            options=step['lookup']
            cnpj=re.sub(r'\D','',str(ctx.get('cnpj','')))
            code=str(ctx.get('client_code') or '').strip().upper()
            requested_shop=str(ctx.get('client_shop') or '').strip()
            if cnpj and not valid_cnpj(cnpj):
                raise OrderDataError('Informe um CNPJ válido ou deixe o campo em branco para usar o código do cliente.')
            if (code and not re.fullmatch(r'[a-zA-Z0-9._ /-]{1,60}',code)) or not (cnpj or code):
                raise OrderDataError('Informe o CNPJ ou um código de cliente válido para consultar no Protheus.')
            if not in_erp_document():
                raise ProfileError('A consulta de cliente deve ocorrer no endereço do ERP configurado.')
            stage('Procurando o cliente pelo CNPJ no Protheus.' if cnpj else
                  'Procurando o cliente pelo código no Protheus.')
            wait=WebDriverWait(driver,step.get('timeout',40),ignored_exceptions=(StaleElementReferenceException,))
            modal=options['dialog']+' >>> '

            def find(name, *, within=True, clickable=False, text=None):
                selector=(modal if within else '')+options[name]
                return visible(('deep_css',selector),clickable,text)

            def require_ready(condition, detail, delay=wait):
                try:
                    return delay.until(condition)
                except TimeoutException as exc:
                    raise ProfileError(f'Consulta de cliente interrompida ao {detail}.') from exc

            heading=find('heading',text='Consulta Padrão - Cliente')
            open_control=rendered_order_control(locate(step,ctx))
            def click_lookup(control):
                reveal_order_control(control)
                try:
                    control.click()
                except ElementClickInterceptedException:
                    driver.execute_script("arguments[0].click();",control)
            def open_lookup(button=None):
                click_lookup(button if button is not None else wait.until(open_control))
                try:
                    WebDriverWait(driver,15).until(heading)
                except TimeoutException:
                    if not heading(driver):
                        click_lookup(wait.until(open_control))
                    require_ready(heading,'abrir a consulta de clientes')
            def is_code_label(value):
                return bool(re.fullmatch(r'(?:CODIGO|COD\.?)(?:(?:\s+(?:DO\s+)?CLIENTE)|(?:\s*\+\s*LOJA))?',value))

            def index_is(kind):
                match = (lambda label: label == 'CNPJ/CPF') if kind=='cnpj' else is_code_label
                return any(
                    field.is_displayed() and (
                        match(normalize_note(field.get_attribute('placeholder') or '')) or
                        match(normalize_note(' '.join((field.get_property('textContent') or '').split())))
                    ) for field in elements(('deep_css',modal+options['index_active']))
                )

            search=find('search_field',clickable=True)

            def code_index_option(_):
                # Os identificadores dos índices podem mudar entre versões do Protheus.
                choices=[label for label in elements(('deep_css','label, [role="menuitemradio"], [role="option"]'))
                         if label.is_displayed() and is_code_label(normalize_note(' '.join(label.text.split())))]
                return choices[0] if len(choices)==1 else False

            def search_for(kind,value):
                filter_name='CNPJ/CPF' if kind=='cnpj' else 'Código do cliente'
                if not index_is(kind):
                    activate_component(wait,find('index_button',clickable=True),{'activation_event':'wa-left-click'})
                    locator=(find('index_option',within=False,clickable=True,text='CNPJ/CPF')
                             if kind=='cnpj' else code_index_option)
                    try:
                        option=WebDriverWait(driver,8).until(locator)
                    except TimeoutException as exc:
                        raise OrderDataError(f'O filtro {filter_name} não apareceu na consulta do Protheus.') from exc
                    dispatch_component(option,None)
                    require_ready(lambda _:index_is(kind),f'aguardar a seleção do filtro {filter_name}')
                field=require_ready(search,'localizar o campo de pesquisa')
                driver.execute_script("arguments[0].focus(); arguments[0].select();",field)
                for character in value:
                    field.send_keys(character)
                    time.sleep(0.12)
                require_ready(lambda _: (current:=search(driver)) and
                              (current.get_property('value') or '').strip().upper()==value,
                              f'conferir o valor pesquisado por {filter_name}')
                button=require_ready(find('search_button',clickable=True),'localizar a lupa de pesquisa')
                try:
                    button.click()
                except ElementClickInterceptedException:
                    dispatch_component(button,None)
                stage(f'Pesquisa por {filter_name} acionada. Aguardando os cadastros do ERP.')

            def matching_rows(kind):
                first_cells=elements(('deep_css',modal+options['results']))
                return driver.execute_script(r"""
                    return arguments[0].flatMap(first=>{
                        const row=first.closest('tr');
                        if (!row || !first.getClientRects().length) return [];
                        const title=th=>(th.textContent||th.getAttribute('title')||'').normalize('NFD')
                            .replace(/[\u0300-\u036f]/g,'').trim().toUpperCase().replace(/\s+/g,' ');
                        const headers=[...(row.closest('table')?.querySelectorAll('thead th')||[])];
                        const columns=headers.length?headers:[...first.getRootNode().querySelectorAll('thead th')];
                        const lookup=(pattern,fallback)=> {
                            const column=columns.findIndex(th=>pattern.test(title(th)));
                            return (column<0 ? fallback : row.cells[column])?.textContent.trim() || '';
                        };
                        return [{
                            cell:first,
                            document:lookup(/^(?:CNPJ(?:\s*\/\s*CPF)?|CPF\s*\/\s*CNPJ)$/,arguments[1]==='cnpj'?first:null),
                            code:lookup(/^(?:CODIGO|COD\.?)(?:(?: (?:DO )?CLIENTE)|(?:\s*\+\s*LOJA))?$/,arguments[1]==='code'?first:null),
                            shop:lookup(/^(?:LOJA|LOJA CADASTRAL)$/),
                            name:lookup(/^(?:NOME|NOME DO CLIENTE|RAZAO SOCIAL)$/)
                        }];
                    });
                """,first_cells,kind)

            def filtered_rows(kind):
                rows=matching_rows(kind)
                if kind=='cnpj':
                    return [row for row in rows if re.sub(r'\D','',row['document'])==cnpj]
                return [row for row in rows if row['code'].strip().upper()==code]

            def row_identity(row):
                return tuple(row[key] for key in ('document','code','shop','name'))

            def result(kind,delay):
                snapshot=None
                stable_since=0

                def settled(_):
                    nonlocal snapshot,stable_since
                    rows=filtered_rows(kind)
                    signature=[row_identity(row) for row in rows]
                    if signature!=snapshot:
                        snapshot=signature
                        stable_since=time.monotonic()
                    return rows if rows and time.monotonic()-stable_since>=0.35 else False
                try:
                    return delay.until(settled)
                except TimeoutException:
                    return []

            def resolved(_):
                values={}
                for field_name in ('client_code','client_shop','client_name'):
                    field=rendered_order_control(('deep_css',options[field_name]))(driver)
                    if not field:
                        return False
                    values[field_name]=(field.get_attribute('value') or '').strip()
                return values if all(values.values()) else False

            def select_row(kind,rows,position):
                expected=[row_identity(row) for row in rows]
                try:
                    click_lookup(rows[position]['cell'])
                except StaleElementReferenceException as exc:
                    raise OrderDataError('A lista de clientes mudou antes de selecionar o cadastro.') from exc

                def row_selected(_):
                    current=filtered_rows(kind)
                    return [row_identity(row) for row in current]==expected and driver.execute_script("""
                        return arguments[0].closest('tr')?.matches(
                            '[aria-selected="true"], .selected, .selected-row, .lost-selected-row, [selected]');
                    """,current[position]['cell'])

                try:
                    WebDriverWait(driver,10,ignored_exceptions=(StaleElementReferenceException,)).until(row_selected)
                except TimeoutException as exc:
                    raise OrderDataError('O Protheus não confirmou a seleção do cadastro do cliente.') from exc
                if kind=='code':
                    current=filtered_rows(kind)
                    if [row_identity(row) for row in current]!=expected:
                        raise OrderDataError('A consulta por código mudou antes da confirmação.')
                    ActionChains(driver).double_click(current[position]['cell']).perform()
                    try:
                        WebDriverWait(driver,4).until(lambda _:not heading(driver))
                    except TimeoutException:
                        buttons=('deep_css',modal+'wa-button, button')
                        def choice(labels):
                            return next((button for button in elements(buttons) if button.is_displayed()
                                         and button.is_enabled() and normalize_note(
                                             re.sub(r'<[^>]+>','',button.get_attribute('caption') or button.text))
                                         in labels),None)
                        confirm=choice({'OK','SELECIONAR','CONFIRMAR'})
                        if confirm:
                            click_lookup(driver.execute_script(
                                "return arguments[0].shadowRoot?.querySelector('button') || arguments[0]",confirm))
                        else:
                            cancel=choice({'CANCELAR','FECHAR','SAIR'})
                            if not cancel or not rows[position]['shop']:
                                raise OrderDataError('O Protheus não mostrou como confirmar este cadastro pelo código.')
                            click_lookup(driver.execute_script(
                                "return arguments[0].shadowRoot?.querySelector('button') || arguments[0]",cancel))
                            require_ready(lambda _:not heading(driver),'fechar a consulta de clientes')
                            for name,value in [('client_code',rows[position]['code']),('client_shop',rows[position]['shop'])]:
                                reader=rendered_order_control(('deep_css',options[name]))
                                field=focus_order_input(wait,reader)
                                if field_matches(field,value):
                                    continue
                                if not select_order_text(field):
                                    raise OrderDataError('O Protheus não permitiu inserir o cadastro localizado.')
                                for character in value:
                                    ActionChains(driver).send_keys(character).perform()
                                    time.sleep(0.12)
                                ActionChains(driver).send_keys(Keys.TAB).perform()
                    require_ready(lambda _:not heading(driver),'confirmar o cadastro pelo código')
                else:
                    activate_component(wait,find('confirm',clickable=True,text='OK'),{'activation_event':'wa-left-click'})
                    wait.until(lambda _: not heading(driver))
                return require_ready(resolved,'conferir o cliente e a loja na ficha do pedido')

            open_lookup(open_button)
            if not cnpj:
                search_for('code',code)
                rows=result('code',wait)
                if not rows:
                    raise OrderDataError('O código do cliente não apareceu na consulta de clientes do Protheus.')
                positions=list(range(len(rows)))
                if requested_shop and any(row['shop'] for row in rows):
                    positions=[index for index,row in enumerate(rows) if row['shop']==requested_shop]
                if len(positions)!=1:
                    raise OrderDataError('O código não identifica uma única loja. Informe o CNPJ ou confira a loja cadastral na planilha.')
                position=positions[0]
                expected_shop=requested_shop or rows[position]['shop']
                values=select_row('code',rows,position)
                if values['client_code'].upper()!=code or (expected_shop and values['client_shop']!=expected_shop):
                    raise OrderDataError('O cliente ou a loja preenchidos pelo Protheus não correspondem ao cadastro selecionado.')
                resolved_customer.update(values)
                ctx.update(resolved_customer)
                stage('Cliente e loja confirmados pelo código no Protheus.')
                return
            search_for('cnpj',cnpj)
            retry_payot_tester=payot_remittance and order['modality']=='tester' and not code
            short_wait=WebDriverWait(driver,12,ignored_exceptions=(StaleElementReferenceException,))
            rows=result('cnpj',short_wait if code or retry_payot_tester else wait)
            if not rows and retry_payot_tester:
                stage('Repetindo a consulta do mesmo CNPJ para o pedido de provador Payot.')
                search_for('cnpj',cnpj)
                rows=result('cnpj',wait)
            positions=[index for index,row in enumerate(rows) if row['code'].upper()==code] if code else list(range(len(rows)))
            if not code and not positions:
                raise OrderDataError('O CNPJ do pedido não apareceu na consulta de clientes do Protheus.')
            if len(positions)>1:
                raise OrderDataError('O código e o CNPJ retornaram mais de uma loja no Protheus.' if code else
                                     'Há mais de um cadastro com este CNPJ. Informe o código do cliente no pedido e envie novamente.')

            shop=''
            if positions or (code and len(rows)==1 and not rows[0]['code']):
                position=positions[0] if positions else 0
                shop=rows[position]['shop']
                values=select_row('cnpj',rows,position)
            else:
                search_for('code',code)
                coded_rows=result('code',wait)
                with_document=[row for row in coded_rows if re.sub(r'\D','',row['document'])==cnpj]
                if with_document:
                    coded_rows=with_document
                if len(coded_rows)!=1:
                    raise OrderDataError('O código do cliente não retornou um único cadastro no Protheus.')
                found=coded_rows[0]
                shop=found['shop']
                if found['document']:
                    if re.sub(r'\D','',found['document'])!=cnpj:
                        raise OrderDataError('O Protheus não confirmou o código do cliente para o CNPJ informado.')
                    current=filtered_rows('code')
                    positions=[index for index,row in enumerate(current) if row_identity(row)==row_identity(found)]
                    if len(positions)!=1:
                        raise OrderDataError('A consulta por código mudou antes da confirmação.')
                    values=select_row('code',current,positions[0])
                else:
                    # Neste índice o ERP pode omitir o CNPJ. Confirma o vínculo na consulta por documento.
                    stage('Confirmando o CNPJ novamente após localizar o código.')
                    search_for('cnpj',cnpj)
                    rows=result('cnpj',wait)
                    candidate_name=normalize_note(found['name'])
                    def candidates(rows):
                        return [(index, row_identity(row)) for index, row in enumerate(rows)
                                if candidate_name and normalize_note(row['name'])==candidate_name
                                and (not shop or not row['shop'] or row['shop']==shop)]
                    values=None
                    current=rows
                    for position, identity in candidates(rows):
                        if values is not None:
                            open_lookup()
                            search_for('cnpj',cnpj)
                            current=result('cnpj',wait)
                            matches=[index for index, candidate in candidates(current) if candidate==identity]
                            if len(matches)!=1:
                                raise OrderDataError('O cadastro associado ao CNPJ mudou durante a consulta por código.')
                            position=matches[0]
                        values=select_row('cnpj',current,position)
                        if values['client_code'].upper()==code and (not shop or values['client_shop']==shop):
                            break
                    if values is None:
                        raise OrderDataError('O Protheus não confirmou o código do cliente para o CNPJ informado.')
            if ((code and values['client_code'].upper()!=code) or (shop and values['client_shop']!=shop)):
                raise OrderDataError('O cliente ou a loja preenchidos pelo Protheus não correspondem ao cadastro selecionado.')
            resolved_customer.update(values)
            ctx.update(resolved_customer)
            stage('Cliente e loja confirmados pelo CNPJ e código no Protheus.' if code else
                  'Cliente e loja confirmados pelo CNPJ no Protheus.')

        def fill_paced_field(element,value,step,find_field):
            masked=step.get('format')=='masked_password'
            max_length=driver.execute_script("return arguments[0].maxLength",element)
            units=len(value.encode('utf-16-le','surrogatepass'))//2
            if type(max_length) is int and max_length>=0 and units>max_length:
                raise ProfileError(
                    f'O campo aceita até {max_length} caracteres e o valor informado excede esse limite. '
                    f'Confira o acesso antes de continuar. Etapa: {step["label"]}.'
                )
            settle=WebDriverWait(driver,min(step.get('timeout',profile.get('timeout',30)),8),poll_frequency=0.1)
            def current_field(expected=None, *, focus=False):
                candidate=find_field(driver)
                if not candidate:
                    return False
                try:
                    if focus and not field_matches(candidate,None,focused=True):
                        driver.execute_script("arguments[0].focus();",candidate)
                    return candidate if field_matches(candidate,expected,masked=masked) else False
                except StaleElementReferenceException:
                    return False

            def select_input(_):
                require_credential_origin(step)
                candidate=find_field(driver)
                if not candidate:
                    return False
                try:
                    driver.execute_script("""
                        const field=arguments[0];
                        field.scrollIntoView({block:'center',inline:'nearest'});
                        field.focus({preventScroll:true});
                        field.select();
                    """,candidate)
                    return field_matches(candidate,None,focused=True)
                except StaleElementReferenceException:
                    return False

            settle.until(select_input)
            native=step['typing']=='paced_native'
            for position,key in enumerate(value,1):
                require_credential_origin(step)
                try:
                    expected_prefix=value[:position-1] if position>1 else None
                    element=settle.until(lambda _:current_field(expected_prefix,focus=True))
                    require_credential_origin(step)
                    if native:
                        if position > 1:
                            driver.execute_script("""
                                const field=arguments[0];
                                if (field.selectionEnd !== null) {
                                    field.setSelectionRange(field.value.length, field.value.length);
                                }
                            """,element)
                        element.send_keys(key)
                        time.sleep(0.65)
                    else:
                        ActionChains(driver).key_down(key).pause(0.10).key_up(key).pause(0.55).perform()
                except StaleElementReferenceException:
                    # Input may already have reached a replacement field. Check
                    # that value before taking any further action.
                    pass
                except TimeoutException as exc:
                    raise ProfileError(
                        f'O campo mudou antes da tecla {position}. Confira e tente novamente. Etapa: {step["label"]}.'
                    ) from exc
                try:
                    settle.until(lambda _:current_field(value[:position]))
                except TimeoutException as exc:
                    candidate=current_field()
                    observed=''
                    if candidate:
                        try:
                            length=driver.execute_script("return arguments[0].value.length",candidate)
                            observed=f' O campo mostra {length} caractere(s).'
                        except WebDriverException:
                            pass
                    raise ProfileError(
                        f'O ERP não confirmou a tecla {position}. Etapa: {step["label"]}.{observed} '
                        'Confira o acesso informado e o campo do Protheus.'
                    ) from exc

        def fill_positioned_field(element,value,step):
            # Protheus controls process keystrokes individually and can change focus.
            # A shortcut like Ctrl+A can be interpreted as text by these controls.
            settle=WebDriverWait(driver,min(step.get('timeout',profile.get('timeout',30)),5),
                                 poll_frequency=0.10)
            element.click()
            def focus_field():
                driver.execute_script("""
                    const field=arguments[0];
                    field.focus();
                    if (field.selectionEnd !== null) {
                        const end=field.value.trimEnd().length;
                        field.setSelectionRange(end,end);
                    }
                """,element)
                settle.until(lambda _:field_matches(element,None,focused=True))

            masked=step.get('format')=='masked_password'
            phase='confirmar o foco inicial'
            try:
                focus_field()
                if not field_matches(element,''):
                    phase='limpar o campo'
                    ActionChains(driver).send_keys(Keys.HOME).key_down(Keys.SHIFT).send_keys(
                        Keys.END).key_up(Keys.SHIFT).send_keys(Keys.BACKSPACE).perform()
                    settle.until(lambda _:field_matches(element,''))
                prefix=''
                for position,key in enumerate(value,1):
                    phase=f'posicionar o cursor antes da tecla {position}'
                    focus_field()
                    if not field_matches(element,prefix,masked=masked):
                        raise ProfileError('O Protheus alterou o conteúdo do campo. A identificação foi interrompida.')
                    phase=f'conferir a tecla {position}'
                    element.send_keys(key)
                    prefix+=key
                    settle.until(lambda _:field_matches(element,prefix,masked=masked))
                if step.get('blur',True) and field_matches(element,None,focused=True):
                    ActionChains(driver).send_keys(Keys.TAB).perform()
            except (TimeoutException,StaleElementReferenceException) as exc:
                label=step.get('label','campo do vendedor')
                raise ProfileError(f'O Protheus não manteve o foco ou o valor digitado ao {phase}. Etapa: {label}.') from exc

        def execute_step(step,ctx,inspecting,following=None):
            action=step.get('action','click')
            payot_candidate=ctx.get('_payot_candidate',False) and step.get('value')=='{{target_code}}'
            item='row_index' in ctx
            if inspecting and action not in (
                    'wait','wait_hidden','wait_text','assert_value','assert_text','frame','find_document','default_content'):
                raise ProfileError('As etapas de conferência devem apenas ler os campos.')
            require_credential_origin(step)
            check_blocked_screen()
            if protecting or action!='find_document':
                check_erp_dialog(step.get('label','preparar o pedido' if protecting else 'acesso ao ERP'),item=item)
            wait=WebDriverWait(driver,int(step.get('timeout',profile.get('timeout',30))))
            if action=='default_content':
                driver.switch_to.default_content();protect_submission();return
            target=locate(step,ctx)
            if action=='wait_hidden':
                wait.until(lambda _:not has_displayed(target));return
            if action=='frame':
                driver.switch_to.frame(wait.until(visible(target)));protect_submission();return
            if action=='find_document':
                wait.until(find_document(target,step.get('text'),step.get('dismiss')));protect_submission();return
            if action=='wait':
                if inspecting and stop_before_save and target==('deep_css',PROTHEUS_SUBMIT):
                    wait.until(visible(('deep_css',ORDER_DIALOG)))
                else:
                    wait.until(visible(target))
                return
            if action=='upload':
                path=(files or {}).get(step['file'])
                if path is None or not path.is_file():
                    raise ProfileError('Arquivo de upload indisponível para esta tarefa.')
                field=wait.until(lambda _:next((e for e in elements(target)
                    if e.tag_name=='input' and e.get_attribute('type')=='file' and e.is_enabled()),False))
                field.send_keys(str(path.resolve()))
                wait.until(lambda _: (field.get_attribute('value') or '').split('\\')[-1]==path.name)
                return
            value=expand(step.get('value',''),ctx)
            number,count=step.get('field_number'),step.get('field_count')
            if action in ('assert_value','wait_text','assert_text'):
                find=(rendered_order_control(target) if protecting and action=='assert_value' and
                      target[0]=='deep_css' and number is None else
                      visible(target,field_number=number,field_count=count))
                def matches(driver):
                    field=find(driver)
                    if not field:
                        return False
                    try:
                        if action=='assert_value':
                            if step.get('value')=='{{delivery_date_br}}':
                                return same_delivery_date(field.get_attribute('value') or '',value)
                            if number is not None or step.get('format') in ('masked_password','trimmed'):
                                return field_matches(field,value,masked=step.get('format')=='masked_password')
                            return field.get_attribute('value')==value
                        if action=='wait_text':
                            return value in field.text
                        return assert_text(value,field.text.strip(),step.get('format'))
                    except StaleElementReferenceException:
                        return False
                if action=='assert_value' and inspecting:
                    confirm_order_value(wait,matches,find,step,ctx)
                else:
                    wait.until(matches)
                return
            cell_reader=grid_cell_reader(step,ctx,target) if action=='fill_cell' else None
            if cell_reader:
                try:
                    element=WebDriverWait(driver,15).until(cell_reader)
                except TimeoutException as exc:
                    if protecting:
                        check_erp_dialog(step.get('label','preparar o pedido'),item=item)
                    raise ItemProcessingError(f'O Protheus não mostrou a linha {ctx["row_index"]} na grade de produtos.') from exc
            elif action=='lookup_customer' or (protecting and target[0]=='deep_css' and action=='fill' and
                    (step.get('typing')=='pointer' or step.get('value')=='{{delivery_date_digits}}')):
                element=wait.until(rendered_order_control(target))
            else:
                element=wait.until(visible(target,True,step.get('text'),number,count))
            if action in ('click','keys','fill','fill_cell','select','lookup_customer'):
                submit=profile.get('submit') or {}
                if submit.get('selector') and element in elements(locate(submit,ctx)):
                    raise ProfileError('A interação com Salvar está bloqueada.')
                label=' '.join(filter(None,[element.text,element.get_attribute('title'),
                    element.get_attribute('aria-label'),element.get_attribute('caption')]))
                if action in ('click','keys','lookup_customer') and re.search(r'\b(salvar|gravar|enviar|finalizar|concluir)\b',label,re.I):
                    raise ProfileError('O perfil tentou uma ação de gravação bloqueada.')
            if action=='lookup_customer':
                if payot_remittance:
                    nature=wait.until(lambda _:payot_combo('Natureza'))
                    if nature.is_enabled() and not combo_matches(nature,'2 - Remessa'):
                        stage('Selecionando Natureza 2 - Remessa antes da consulta do cliente')
                        choose_payot_combo(wait,'Natureza','2 - Remessa')
                lookup_customer(element,step,ctx)
            elif action=='click':
                if step.get('activation')=='dom':
                    activate_component(wait,visible(target,True,step.get('text')),step)
                elif following:
                    click_login_button(wait,element,target,step,following,ctx)
                else:
                    element.click()
            elif action=='fill':
                if protecting and step.get('value')=='{{delivery_date_digits}}':
                    fill_delivery_date(wait,rendered_order_control(target) if target[0]=='deep_css' else visible(target,True),delivery)
                elif step.get('typing') in ('paced','paced_native'):
                    fill_paced_field(element,value,step,visible(target,True,step.get('text'),number,count))
                elif step.get('typing')=='pointer':
                    reader=rendered_order_control(target) if protecting and target[0]=='deep_css' else visible(target,True)
                    if protecting:
                        element=focus_order_input(wait,reader)
                    is_order_note=protecting and step.get('value')=='{{note}}'
                    if is_order_note:
                        value=normalize_note(value)
                        if normalize_note(element.get_property('value') or '')==value:
                            return
                        if not select_order_text(element):
                            raise ProfileError('O campo de observação do Protheus não permite selecionar o conteúdo.')
                    keyboard=ActionChains(driver)
                    if not protecting:
                        keyboard.click(element)
                    if not is_order_note and not field_matches(element,''):
                        keyboard.send_keys(Keys.HOME).key_down(Keys.SHIFT).send_keys(
                            Keys.END).key_up(Keys.SHIFT).send_keys(Keys.BACKSPACE)
                    for key in value:
                        keyboard.send_keys(key).pause(0.18)
                    if is_order_note and not value:
                        keyboard.send_keys(Keys.BACKSPACE)
                    keyboard.perform()
                    def confirmed(_):
                        if is_order_note:
                            check_erp_dialog(step.get('label','preencher a observação da nota'))
                        field=reader(driver)
                        if not field:
                            return False
                        if is_order_note:
                            return normalize_note(field.get_property('value') or '')==value
                        return field_matches(field,value,masked=step.get('format')=='masked_password')
                    confirmation_wait=WebDriverWait(driver,12) if is_order_note else wait
                    confirm_order_value(confirmation_wait,confirmed,reader,step,ctx)
                    if step.get('blur',True):
                        field=reader(driver)
                        if field and field_matches(field,None,focused=True):
                            ActionChains(driver).send_keys(Keys.TAB).perform()
                        if is_order_note:
                            confirm_order_value(confirmation_wait,confirmed,reader,step,ctx)
                elif number is not None:
                    fill_positioned_field(element,value,step)
                else:
                    element.click();element.send_keys(Keys.CONTROL,'a');element.send_keys(value or Keys.BACKSPACE)
                    if step.get('blur',True): element.send_keys(Keys.TAB)
            elif action=='fill_cell':
                if element.tag_name!='td' or element.get_attribute('id') is None:
                    raise ProfileError('A edição deve apontar para uma célula identificada na grade.')
                label=step.get('label','preencher a célula')
                edit_wait=WebDriverWait(driver,12,poll_frequency=0.18,ignored_exceptions=(StaleElementReferenceException,))
                activation_wait=WebDriverWait(driver,5,poll_frequency=0.18,ignored_exceptions=(StaleElementReferenceException,))
                replacing=ctx.get('_replace_rejected') and step.get('value')=='{{target_code}}'
                product_editor=step.get('value')=='{{target_code}}' and step.get('selector','').startswith(PROTHEUS_PRODUCTS)
                attempts=3 if replacing else 2
                for attempt in range(attempts):
                    previous=active_control()
                    try:
                        editor=focused_editor(None,element) if replacing else None
                        if editor:
                            previous=None
                        else:
                            def activate(_):
                                cell=cell_reader(driver)
                                return cell and ((attempt and edit_selected_grid_cell(cell,cell_reader,activation_wait))
                                                 or activate_grid_cell(cell)) and cell
                            element=activation_wait.until(activate)
                            editor=activation_wait.until(lambda _:focused_editor(previous,element))
                        if not select_order_text(editor):
                            raise ProfileError('O editor da grade do Protheus não permite selecionar o conteúdo da célula.')
                        if replacing and (editor.get_property('value') or '').strip():
                            ActionChains(driver).send_keys(Keys.BACKSPACE).perform()
                            def cleared(_):
                                if protecting:
                                    check_erp_dialog(label,item=item)
                                return (focused_editor(previous,element)==editor
                                        and not (editor.get_property('value') or '').strip())
                            activation_wait.until(cleared)
                        break
                    except (StaleElementReferenceException,TimeoutException) as exc:
                        if protecting:
                            check_erp_dialog(label,item=item)
                        active=active_control()
                        if attempt+1==attempts or (not replacing and active is not None and active!=previous
                                                   and active.tag_name in ('input','textarea')):
                            error = ProductEditorUnavailable if product_editor else ItemProcessingError
                            raise error(f'O Protheus não abriu a célula para edição no item {ctx["row_index"]}. Etapa: {label}.') from exc
                if replacing and protecting:
                    check_erp_dialog(label,item=item)
                if focused_editor(previous,element)!=editor:
                    raise ItemProcessingError(f'O Protheus mudou o foco durante a digitação do item {ctx["row_index"]}. Etapa: {label}.')
                if step.get('value')=='{{target_code}}':
                    ctx['_product_entered']=True
                keyboard=ActionChains(driver)
                for character in value:
                    keyboard.send_keys(character).pause(0.05)
                keyboard.perform()
                if focused_editor(previous,element)!=editor:
                    raise ItemProcessingError(f'O Protheus fechou o editor antes de confirmar o item {ctx["row_index"]}. Etapa: {label}.')
                if step.get('value')=='{{target_code}}' and (editor.get_property('value') or '').strip().upper()!=value.upper():
                    raise ItemProcessingError(f'O código digitado no item {ctx["row_index"]} divergiu da planilha. Etapa: {label}.')
                ActionChains(driver).send_keys(Keys.ENTER).perform()
                check=cell_reader
                def cell_committed(driver):
                    if protecting:
                        check_erp_dialog(label,item=item)
                    cell=check(driver)
                    try:
                        return cell and assert_text(value,cell.text.strip(),step.get('format'))
                    except StaleElementReferenceException:
                        return False
                confirm_order_value(edit_wait,cell_committed,check,step,ctx)
                check_tester_description=payot_candidate or (
                    payot_remittance and order['modality']=='tester' and step.get('value')=='{{target_code}}'
                    and step.get('selector','').startswith(PROTHEUS_PRODUCTS))
                if check_tester_description:
                    def read_description(_):
                        check_erp_dialog(label,item=item)
                        return (cell := check(driver)) and driver.execute_script("""
                            return arguments[0].closest('tr')?.querySelector('td[id="2"]')?.textContent.trim();
                        """,cell)
                    description=edit_wait.until(read_description)
                    if not normalize_note(description).startswith('PV'):
                        raise NotPayotTester('O produto localizado não é um provador Payot.')
                if step.get('next_row') and ctx['has_next_item']:
                    ActionChains(driver).send_keys(Keys.ARROW_DOWN).perform()
                    if 'wa-tgetdados' in step.get('selector',''):
                        next_ctx={**ctx,'row_index':ctx['row_index']+1,'zero_index':ctx['zero_index']+1}
                        read_next=grid_cell_reader(step,next_ctx,locate(step,next_ctx))
                        def row_added(_):
                            check_erp_dialog(label,item=item)
                            return read_next(driver)
                        try:
                            edit_wait.until(row_added)
                        except TimeoutException as exc:
                            raise OrderDataError(f'O Protheus não abriu a próxima linha após o item {ctx["row_index"]}.') from exc
            elif action=='select': Select(element).select_by_value(value)
            elif action=='keys':
                if protecting and any(re.fullmatch(r'F\d+',key,re.I) for key in value.split('+')):
                    raise ProfileError('Atalhos de gravação estão bloqueados.')
                for key in value.split('+'):
                    element.send_keys(getattr(Keys,key.upper(),key))
            else: raise ProfileError(f'Ação não suportada: {action}')

        def execute(steps,ctx,*,inspecting=False,login_flow=False):
            nonlocal login_started
            for index,step in enumerate(steps):
                if access_only and step.get('label'):
                    label=step['label']
                    stage(label[:1].upper()+label[1:])
                try:
                    if login_flow and step.get('action') == 'fill' and step.get('value') in (
                            '{{username}}','{{password}}','{{seller_username}}','{{seller_password}}'):
                        login_started = True
                    following = steps[index+1] if login_flow and index+1<len(steps) else None
                    execute_step(step,ctx,inspecting,following if following and following.get('action')=='find_document' else None)
                except TimeoutException as exc:
                    if protecting:
                        check_erp_dialog(step.get('label','preparar o pedido'),item='row_index' in ctx)
                    if protecting and 'row_index' in ctx and step.get('action')=='fill_cell':
                        raise ItemProcessingError(f'Tempo excedido na grade. Etapa: {step.get("label","preencher o produto")}.') from exc
                    if step.get('label'):
                        diagnostic=''
                        if step.get('action')=='click' and step.get('text'):
                            try:
                                target=locate(step,ctx)
                                candidate_count=sum(element.is_displayed() for element in elements(target))
                                diagnostic=f' Controles visíveis no seletor: {candidate_count}. Botão esperado: {step["text"]}.'
                            except (WebDriverException,ProfileError):
                                pass
                        raise ProfileError(f'Tempo de espera excedido. Etapa: {step["label"]}.{diagnostic}') from exc
                    raise
                except UnexpectedAlertPresentException as exc:
                    error=OrderDataError if protecting else ProfileError
                    detail=dismiss_native_alert(exc)
                    if (protecting and 'row_index' in ctx and product_validation.search(normalize_note(detail))
                            and not detail.endswith('Não foi possível fechar o alerta do navegador.')):
                        raise ErpProductDialogError(detail,warning_closed=True) from exc
                    raise error(f'Alerta na etapa “{step.get("label","acesso ao ERP")}”. {detail}') from exc
                except (InvalidSessionIdException,NoSuchWindowException):
                    raise
                except WebDriverException as exc:
                    if protecting:
                        check_erp_dialog(step.get('label','preparar o pedido'),item='row_index' in ctx)
                    if (protecting and 'row_index' in ctx and step.get('action')=='fill_cell'
                            and isinstance(exc,(ElementClickInterceptedException,ElementNotInteractableException,
                                                NoSuchElementException,StaleElementReferenceException))):
                        raise ItemProcessingError(f'A célula ficou indisponível. Etapa: {step.get("label","preencher o produto")}.') from exc
                    if protecting and isinstance(exc,ElementClickInterceptedException):
                        raise OrderDataError(f'Uma janela bloqueou o preenchimento. Etapa: {step.get("label","preparar o pedido")}.') from exc
                    if step.get('label'):
                        raise ProfileError(
                            f'O navegador interrompeu a etapa “{step["label"]}” ({type(exc).__name__}).'
                        ) from exc
                    raise
                except Exception as exc:
                    if not login_flow or isinstance(exc, ProfileError):
                        raise
                    label = step.get('label') or 'acesso ao ERP'
                    raise ProfileError(f'Falha na etapa “{label}” ({type(exc).__name__}).') from exc

        def open_erp():
            retryable={
                'ERR_CONNECTION_ABORTED','ERR_CONNECTION_CLOSED','ERR_CONNECTION_REFUSED','ERR_CONNECTION_RESET',
                'ERR_CONNECTION_TIMED_OUT','ERR_TIMED_OUT','ERR_NETWORK_CHANGED','ERR_INTERNET_DISCONNECTED',
                'ERR_ADDRESS_UNREACHABLE','ERR_NAME_NOT_RESOLVED',
            }
            attempts=1+profile.get('connection_retries',1)
            for attempt in range(1,attempts+1):
                try:
                    driver.get(profile['url'])
                    validate_web_address(driver)
                    return
                except InsecureCertificateException as exc:
                    raise ProfileError('O navegador não confia no certificado apresentado pelo ERP.') from exc
                except TimeoutException as exc:
                    failure='Tempo de espera excedido ao abrir o endereço do ERP.'
                    can_retry=True
                    cause=exc
                except WebDriverException as exc:
                    match=re.search(r'net::(ERR_[A-Z0-9_]+)',exc.msg or '')
                    code=match[1] if match else ''
                    failure='O navegador não conseguiu carregar o endereço do ERP.'
                    if code:
                        failure+=f' Código do navegador: {code}.'
                    can_retry=code in retryable
                    cause=exc
                if not can_retry or attempt==attempts:
                    raise ProfileError(failure) from cause
                stage(f'Falha antes do login. Tentando abrir o ERP novamente ({attempt+1}/{attempts}).')
                time.sleep(3*attempt)
        def sales_grid(_):
            candidates=elements(('deep_css',SALES_GRID))
            if not candidates:
                return False
            return driver.execute_script(SALES_GRID_COLUMNS + """
                const grids=arguments[0].filter(grid => grid.getClientRects().length &&
                    getComputedStyle(grid).visibility==='visible' && columns(grid));
                return grids.length===1 ? grids[0] : null;
            """,candidates)

        def sales_grid_rows(*, searched_number=''):
            grid=sales_grid(driver)
            if not grid:
                return None
            return driver.execute_script(SALES_GRID_COLUMNS + """
                const grid=arguments[0];
                const indexes=columns(grid), body=grid.shadowRoot?.querySelector('tbody');
                if (!indexes || !body) return null;
                const visibleRows=[...body.rows].filter(row => row.getClientRects().length);
                const cells=row=>indexes.map(col=>row.cells[col]?.textContent.trim() || '');
                if (arguments[1]) {
                    const search=window.__sodSaleSearch;
                    if (!search?.started || grid.getAttribute('aria-busy')==='true'
                        || body.closest('[aria-busy="true"]')) return null;
                    if (search.body!==body) {
                        search.watch(body);
                        search.changedAt=performance.now();
                    }
                    if (search.changedAt===null || performance.now()-search.changedAt<450) return null;
                    if (visibleRows.some(row => cells(row)[0]===arguments[1]
                            && search.previousMatches.has(row))) return null;
                }
                return visibleRows.map(cells);
            """,grid,searched_number)

        def search_saved_sale(number):
            wait=WebDriverWait(driver,12,ignored_exceptions=(StaleElementReferenceException,))
            field_target=('deep_css',SALES_LIST+' >>> wa-text-input#COMP6032 >>> input')
            find_field=visible(field_target,True)

            def number_field(_):
                field=find_field(driver)
                return field if field and normalize_note(field.get_attribute('placeholder') or '') == 'NUMERO' else False

            if not number_field(driver):
                index=('deep_css',SALES_LIST+' >>> wa-button#COMP6031 >>> button')
                wait.until(visible(index,True)).click()
                options=('deep_css','wa-radio#COMP6057[data-advpl="tradmenu"] >>> label')

                def number_option(_):
                    matches=[label for label in elements(options) if label.is_displayed()
                             and normalize_note(label.text) == 'NUMERO']
                    return matches[0] if len(matches)==1 else False

                wait.until(number_option).click()
            field=wait.until(number_field)
            driver.execute_script("arguments[0].focus(); arguments[0].select();",field)
            for character in number:
                wait.until(number_field).send_keys(character)
                time.sleep(0.16)
            wait.until(lambda _: (field:=number_field(driver)) and
                       (field.get_property('value') or '').strip() == number)
            search=('deep_css',SALES_LIST+' >>> wa-button#COMP6033 >>> button')
            search_button=wait.until(visible(search,True))
            grid=wait.until(sales_grid)
            observer_ready=driver.execute_script(SALES_GRID_COLUMNS + """
                const previous=window.__sodSaleSearch;
                previous?.observer.disconnect();
                if (previous) previous.button.removeEventListener('click',previous.begin,true);
                const body=arguments[0].shadowRoot?.querySelector('tbody');
                if (!body) return false;
                const button=arguments[1], number=arguments[2];
                const search={
                    body:null, button, changedAt:null, started:false, previousMatches:new Set(),
                    observer:new MutationObserver(() => {search.changedAt=performance.now();}),
                    watch(body) {
                        this.observer.disconnect();
                        this.body=body;
                        this.observer.observe(body,{childList:true,subtree:true,characterData:true});
                    }
                };
                search.begin=() => {
                    const current=arguments[0].shadowRoot?.querySelector('tbody');
                    const indexes=columns(arguments[0]);
                    if (!current || !indexes) return;
                    search.previousMatches=new Set([...current.rows]
                        .filter(row => row.cells[indexes[0]]?.textContent.trim()===number));
                    search.started=true;
                    search.watch(current);
                };
                button.addEventListener('click',search.begin,{once:true,capture:true});
                window.__sodSaleSearch=search;
                return true;
            """,grid,search_button,number)
            if not observer_ready:
                raise TimeoutException('A lista do Protheus não está pronta para uma nova pesquisa.')
            search_button.click()

        def protheus_receipt(wait, previous_rows, find_number):
            def draft_number(d):
                field=find_number(d)
                number=(field.get_property('value') or '').strip() if field else ''
                return number if re.fullmatch(r'[0-9]{3,12}',number) else False

            try:
                number=wait.until(draft_number)
            except TimeoutException as exc:
                raise OrderDataError('O número do pedido não ficou disponível na ficha do Protheus antes de Salvar.') from exc
            client=resolved_customer.get('client_code','').strip()
            if not client or not resolved_customer.get('client_shop','').strip():
                raise OrderDataError('O cliente e a loja precisam estar identificados antes de Salvar no Protheus.')
            if any(existing_number == number for existing_number, _ in previous_rows):
                raise OrderDataError(f'O número {number} já aparece na lista do Protheus. Revise o pedido antes de gravar.')

            def eligible_rows(*, searched_number=''):
                if not in_erp_document() or has_displayed(('deep_css',ORDER_DIALOG)):
                    return None
                return sales_grid_rows(searched_number=searched_number)

            return number,protheus_receipt_reader(
                number,client,eligible_rows,search_saved_sale,lambda: eligible_rows(searched_number=number))

        try:
            if not authenticated:
                stage('Abrindo o navegador para o ERP')
            if owns_driver:
                if self.driver_factory:
                    driver=self.driver_factory(profile)
                else:
                    data_dir=browser_data_dir(profile,self.evidence_dir.parent/'navegadores-erp',window=self.window)
                    if data_dir is not None and not data_dir.exists() and access_only:
                        stage('Na primeira conexão, autorize o WebAgent no navegador. Use Sempre permitir e Abrir Web Agent.')
                    driver=create_driver(profile,data_dir=data_dir)
            elif not authenticated:
                driver.switch_to.default_content()
            driver.set_page_load_timeout(int(profile.get('timeout',30)))
            if not authenticated:
                open_erp()
                stage('Autenticando e selecionando o ambiente')
                login_steps = list(protheus_login_steps(profile.get('login_steps',[])))
                execute(login_steps,{**context, **login},login_flow=True)
            if access_only:
                if keep_session:
                    if not self.session_is_ready(driver):
                        raise ProfileError('O ambiente do Protheus abriu sem confirmar a lista de pedidos.')
                    owns_driver = False
                    return driver
                return
            native_receipt=not stop_before_save and protheus_save(profile)
            if native_receipt:
                stage('Conferindo a lista de Pedidos de Venda para verificar a gravação no Protheus')
                try:
                    previous_rows,=WebDriverWait(driver,int(profile.get('timeout',30)),
                                                  ignored_exceptions=(StaleElementReferenceException,)).until(
                        lambda _: (rows,) if (rows := sales_grid_rows()) is not None else False)
                except TimeoutException as exc:
                    raise ProfileError('A lista de Pedidos de Venda do Protheus não mostrou as colunas Número e Cliente.') from exc
            protecting=True
            protect_submission()
            stage('Preenchendo cliente e cabeçalho')
            execute(profile['prepare_steps'],context)
            if payot_remittance:
                configure_payot_remittance(confirm=True)
            # Perfis antigos podiam limitar a conferência ao primeiro item. Uma
            # ficha de pedido deve percorrer todos os itens também nesse modo.
            if consolidated:
                stage(f'{len(order["items"])} linhas da planilha agrupadas em {len(items)} produtos para o Protheus.')
            item_steps=with_invoice_quantity(profile['item_steps'])
            product_step=next((step for step in item_steps if step.get('action')=='fill_cell'
                               and step.get('value')=='{{target_code}}'),None)
            native_grid=bool(product_step and product_step.get('selector','').startswith(PROTHEUS_PRODUCTS))
            row_index=1
            skipped,excluded_payot,omitted=[],[],[]
            confirmed=[]
            last_rejected_context=None

            def dismiss_row_editor(ctx):
                for step in item_steps:
                    if step.get('action')!='fill_cell':
                        continue
                    cell=grid_cell_reader(step,ctx,locate(step,ctx))(driver)
                    if cell and focused_editor(None,cell):
                        ActionChains(driver).send_keys(Keys.ESCAPE).perform()
                        return

            def write_item(ctx):
                for attempt in range(3):
                    try:
                        execute(item_steps,ctx)
                        check_erp_dialog('conferir a linha preenchida',item=True)
                        return
                    except ErpProductDialogError as warning:
                        if ctx['_product_entered'] or not warning.warning_closed:
                            raise
                        # O aviso ainda pertence ao código anterior, antes de confirmar o próximo.
                        if attempt==2:
                            raise ItemProcessingError(str(warning)) from warning

            def reopen_draft(*, next_item):
                if not in_erp_document() or not has_displayed(('deep_css',ORDER_DIALOG)):
                    raise OrderDataError('A ficha de venda do Protheus ficou indisponível durante a recuperação.')
                stage('Reabrindo a ficha para recuperar a grade sem gravar o pedido.')
                cancel={'action':'click','by':'deep_css','selector':ORDER_DIALOG+' >>> wa-button[caption="Cancelar"]',
                        'label':'cancelar a ficha sem gravar'}
                execute([cancel],context)
                WebDriverWait(driver,8).until(lambda _: not has_displayed(('deep_css',ORDER_DIALOG))
                                             and has_displayed(('deep_css',SALES_LIST)))
                execute(profile['prepare_steps'],context)
                if payot_remittance:
                    configure_payot_remittance(confirm=True)
                for position,saved in enumerate(confirmed,1):
                    write_item({**saved,'_replace_rejected':False,'_product_entered':True,
                                'has_next_item':position<len(confirmed) or next_item})

            def draft_details(reference=''):
                return {'reference':reference,'item_count':len(confirmed),
                        **({'consolidated_count':consolidated} if consolidated else {}),
                        'units':sum(int(item['qty']) for item in confirmed),'omitted':omitted}

            def pause_order():
                evidence=self.evidence_dir/f"{order['id']}-antes-de-salvar-{int(time.time())}.png"
                try:
                    if not capture_order_evidence(driver,evidence):
                        evidence=None
                except Exception:
                    evidence=None
                reference=''
                if protheus_save(profile):
                    try:
                        field=rendered_order_control(PROTHEUS_ORDER_NUMBER)(driver)
                        number=(field.get_property('value') or '').strip() if field else ''
                        if re.fullmatch(r'[0-9]{3,12}',number):
                            reference=number
                    except WebDriverException:
                        pass
                stage('Preenchimento concluído. Parado antes de Salvar.')
                raise SubmissionPaused(driver,evidence,item_count=row_index-1,skipped=skipped,payot_skipped=excluded_payot,
                                       customer={key:value[:300] for key,value in resolved_customer.items()},
                                       draft=draft_details(reference))

            for index,(source_position,item) in enumerate(items,1):
                if last_rejected_context:
                    stage(f'Tentando produto {index} de {len(items)} na mesma linha {row_index}.')
                else:
                    stage(f'Preenchendo produto {index} de {len(items)}')
                candidate=generated_payot_tester(order,item)
                item_context={**context,**contexto_item(item),**item,'row_index':row_index,
                              'zero_index':row_index-1,'has_next_item':index<len(items),
                              '_replace_rejected':bool(last_rejected_context),'_payot_candidate':candidate,
                              '_product_entered':not product_step}
                item_label=f'Produto {index} de {len(items)} (código {item["target_code"]})'
                try:
                    if native_grid and last_rejected_context:
                        try:
                            dismiss_row_editor(item_context)
                            write_item(item_context)
                        except ItemProcessingError:
                            if item_context['_product_entered']:
                                raise
                            # Não descarte o novo produto quando foi a linha anterior que bloqueou a edição.
                            try:
                                reopen_draft(next_item=True)
                            except (NotPayotTester,ErpProductDialogError,ItemProcessingError) as exc:
                                raise OrderDataError(f'Não foi possível recuperar a grade: {exc}') from exc
                            item_context.update(_replace_rejected=False,_product_entered=True)
                            write_item(item_context)
                    else:
                        try:
                            write_item(item_context)
                        except ProductEditorUnavailable:
                            if not payot_remittance or item_context['_product_entered']:
                                raise
                            stage(f'{item_label}. Tentando novamente abrir a mesma célula.')
                            dismiss_row_editor(item_context)
                            write_item(item_context)
                except (NotPayotTester,ErpProductDialogError,ItemProcessingError) as exc:
                    if payot_remittance and isinstance(exc,ProductEditorUnavailable):
                        raise OrderDataError(f'{item_label}. {exc} A ficha foi interrompida antes de Salvar.') from exc
                    if isinstance(exc,ErpProductDialogError) and not exc.warning_closed:
                        raise ErpOrderDialogError(f'{item_label}: {exc}') from exc
                    rejected=(excluded_payot if isinstance(exc,NotPayotTester)
                              or candidate and isinstance(exc,ErpProductDialogError) else skipped)
                    rejected.append(item['target_code'])
                    omitted.append({'position':source_position,'code':item['target_code'],
                                    'reason':'tester' if rejected is excluded_payot else 'rejected'})
                    continuation=('Seguindo para o próximo produto na mesma ficha.' if index<len(items)
                                  else 'Conferindo a última linha antes de encerrar o preenchimento.')
                    stage(f'{item_label}. {exc} {continuation}')
                    last_rejected_context=item_context
                    continue
                except ErpOrderDialogError as exc:
                    raise ErpOrderDialogError(f'{item_label}: {exc}') from exc
                except (InvalidSessionIdException,NoSuchWindowException):
                    raise
                except UnexpectedAlertPresentException as exc:
                    raise ItemProcessingError(f'{item_label}. {dismiss_native_alert(exc)}') from exc
                except (ProfileError,TimeoutException,WebDriverException) as exc:
                    if not isinstance(exc.__cause__,UnexpectedAlertPresentException):
                        try:
                            check_erp_dialog('conferir o item interrompido')
                        except ErpOrderDialogError as warning:
                            raise ErpOrderDialogError(f'{item_label}: {warning}') from warning
                    raise ItemProcessingError(f'{item_label}: {exc}') from exc
                confirmed.append(item_context)
                row_index+=1
                last_rejected_context=None
            if excluded_payot:
                stage(f'{len(excluded_payot)} código(s) de provador descartado(s) na consulta ao Protheus.')
            if skipped:
                stage(f'{len(skipped)} produto(s) pulado(s) durante o preenchimento no Protheus: {", ".join(skipped[:8])}.')
            if row_index==1:
                raise OrderDataError('Nenhum produto pôde ser preenchido no Protheus.')
            if last_rejected_context:
                if product_step:
                    read=grid_cell_reader(product_step,last_rejected_context,locate(product_step,last_rejected_context))
                    quantity_readers=[grid_cell_reader(step,last_rejected_context,locate(step,last_rejected_context))
                                      for step in item_steps if native_grid and step.get('action')=='fill_cell'
                                      and step.get('value')=='{{qty}}']
                    previous_row=None
                    grid_editor=None
                    if row_index>1 and 'wa-tgetdados' in product_step.get('selector',''):
                        previous_ctx={**last_rejected_context,'row_index':row_index-1,'zero_index':row_index-2}
                        previous_row=grid_cell_reader(product_step,previous_ctx,locate(product_step,previous_ctx))
                        grid_editor=('deep_css','wa-dialog[data-advpl="tdialog"][opened] >>> '
                                     'wa-text-input:is([name="M->C6_PRODUTO"],[name="M->C6_QTDVEN"],[name="M->C6_XFATURA"]) >>> input')

                    def rejected_tail_cleared(_):
                        if grid_editor and has_displayed(grid_editor):
                            return False
                        cell=read(driver)
                        if cell:
                            return (not cell.text.strip() and not focused_editor(None,cell)
                                    and all((quantity:=reader(driver)) and (not quantity.text.strip()
                                            or assert_text('0',quantity.text.strip(),'integer_br'))
                                            for reader in quantity_readers))
                        # Escape também pode remover a linha vazia da grade.
                        # Confirme que a ficha continua disponível com a linha anterior.
                        if previous_row is None or not previous_row(driver):
                            return False
                        active=active_control()
                        return active is None or active.tag_name not in ('input','textarea')

                    try:
                        dismiss_row_editor(last_rejected_context)
                        WebDriverWait(driver,4).until(rejected_tail_cleared)
                    except (InvalidSessionIdException,NoSuchWindowException):
                        raise
                    except WebDriverException:
                        check_erp_dialog('limpar a última linha de produto')
                        if not native_grid:
                            raise ItemProcessingError('O Protheus manteve a última linha de produto inválida.')
                        reopen_draft(next_item=False)
                else:
                    raise OrderDataError('A última linha recusada não pôde ser conferida.')
            stage('Conferindo a ficha antes de Salvar' if stop_before_save else 'Conferindo campos antes do envio')
            execute(profile.get('verify_steps',[]),context,inspecting=True)
            if payot_remittance:
                configure_payot_remittance(confirm=False)
            check_erp_dialog('conferir o pedido')
            if stop_before_save:
                pause_order()
            wait=WebDriverWait(driver,int(profile.get('timeout',30)),ignored_exceptions=(StaleElementReferenceException,))
            submit_target=locate(profile['submit'],context)
            find_save=visible(submit_target,True)
            if native_receipt:
                if not in_erp_document():
                    raise ProfileError('Salvar só pode ser acionado no endereço do Protheus configurado.')
                stage('Conferindo número, cliente e loja da ficha antes de Salvar')
                find_draft=visible(('deep_css',ORDER_DIALOG))
                find_number=rendered_order_control(PROTHEUS_ORDER_NUMBER)
                expected_number,receipt_reader=protheus_receipt(wait,previous_rows,find_number)
                draft=find_draft(driver)
                if not draft:
                    raise OrderDataError('A ficha do pedido fechou antes de Salvar.')
                lookup=next(step['lookup'] for step in profile['prepare_steps'] if step.get('action')=='lookup_customer')
                draft_customer=[
                    (rendered_order_control(('deep_css',lookup[key])),resolved_customer[key].strip())
                    for key in ('client_code','client_shop')
                ]
            else:
                save_button=wait.until(find_save)
                success_target=locate(profile['success'],context)
                if has_displayed(success_target):
                    raise ProfileError('O sinal de sucesso já estava visível antes de salvar. Configure uma confirmação específica do novo envio.')
                confirmation=profile['confirmation']
                target=locate(confirmation,context)

                def receipt_reader(_):
                    if not has_displayed(success_target):
                        return False
                    element=visible(target)(driver)
                    if not element:
                        return False
                    text=(element.get_attribute(confirmation['attribute']) if confirmation.get('attribute') else element.text) or ''
                    match=re.search(confirmation.get('pattern',r'\S+'),text)
                    return (match.group(1) if match.lastindex else match.group(0)) if match else False

            def same_draft_save(_):
                if native_receipt:
                    if not in_erp_document() or find_draft(driver)!=draft:
                        return False
                    current=find_number(driver)
                    if not current or (current.get_property('value') or '').strip()!=expected_number:
                        return False
                    if not all((field:=read(driver)) and (field.get_property('value') or '').strip()==value
                               for read,value in draft_customer):
                        return False
                    return find_save(driver)
                return save_button if find_save(driver)==save_button and not has_displayed(success_target) else False

            if native_receipt:
                try:
                    save_button=wait.until(same_draft_save)
                except TimeoutException as exc:
                    check_erp_dialog('conferir a ficha antes de Salvar')
                    raise OrderDataError('Confira o número, o cliente e a loja da ficha. O botão Salvar não ficou disponível para este pedido.') from exc

            error=profile.get('error') or {}
            error_target=locate(error,context) if error.get('selector') else None
            receipt_wait=WebDriverWait(driver,max(45,int(profile.get('timeout',30)))) if native_receipt else wait
            retry_reason=''
            last_warning=''
            max_attempts=3

            def confirmed(d):
                nonlocal last_warning
                try:
                    check_erp_dialog('confirmar a gravação',after_save=True,
                                     order_number=expected_number if native_receipt else None)
                except ErpOrderDialogError as exc:
                    if not native_receipt:
                        reference=receipt_reader(d)
                        if reference:
                            return reference
                        raise ExecutionUncertain(f'{exc} Envio sem confirmação no Protheus.') from exc
                    last_warning=str(exc)
                reference=receipt_reader(d)
                if not reference and error_target and has_displayed(error_target):
                    last_warning='O ERP mostrou um erro ao salvar.'
                    if not native_receipt:
                        raise ExecutionUncertain(f'{last_warning} Envio sem confirmação no Protheus.')
                return reference

            for attempt in range(1,max_attempts+1):
                if attempt>1:
                    try:
                        check_erp_dialog('conferir a ficha antes da nova tentativa')
                        save_button=wait.until(same_draft_save)
                    except (ErpOrderDialogError,TimeoutException) as exc:
                        if native_receipt:
                            reference=receipt_reader(driver)
                            if reference:
                                return str(reference)
                            raise ExecutionUncertain(
                                f'A ficha do pedido {expected_number} mudou antes da nova tentativa. Confira a gravação no ERP.'
                            ) from exc
                        raise ErpSaveRejected('A ficha original ficou indisponível para tentar Salvar novamente.') from exc
                stage('Gravando pedido no ERP' if attempt==1 else
                      f'Tentativa {attempt} de {max_attempts}. {retry_reason}',submission=True,
                      **({'draft':draft_details(expected_number)} if native_receipt else {}))
                submission=True
                last_warning=''
                if native_receipt:
                    save_button=same_draft_save(driver)
                    if not save_button:
                        raise ExecutionUncertain(f'A ficha do pedido {expected_number} mudou antes do clique em Salvar.')
                try:
                    driver.execute_script("""
                        window.__fluxoSaveDispatched = false;
                        window.__fluxoSaveTarget = arguments[0];
                    """,save_button)
                    if native_receipt:
                        inner=driver.execute_script("return arguments[0].shadowRoot?.querySelector('button') || arguments[0]",save_button)
                        inner.click()
                    else:
                        save_button.click()
                except (ElementClickInterceptedException,ElementNotInteractableException,StaleElementReferenceException):
                    # O evento de clique só autoriza a repetição quando o navegador
                    # confirma que o botão nunca o recebeu.
                    intercepted=driver.execute_script("return window.__fluxoSaveBlocked === true && window.__fluxoSaveDispatched === false")
                    if intercepted:
                        if attempt==max_attempts:
                            raise ErpSaveRejected('O botão Salvar não recebeu o clique após três tentativas.')
                        retry_reason='O clique anterior não chegou ao botão Salvar.'
                        time.sleep(0.4)
                        continue
                except WebDriverException:
                    # A resposta do navegador pode se perder depois do clique. Nesse
                    # caso só a lista ou uma recusa explícita determina o resultado.
                    pass
                finally:
                    try:
                        driver.execute_script('window.__fluxoSaveTarget = null;')
                    except WebDriverException:
                        pass

                try:
                    return str(receipt_wait.until(confirmed))
                except ErpSaveRejected as rejected:
                    if not native_receipt:
                        raise
                    try:
                        reference=read_protheus_rejection(receipt_wait,rejected,receipt_reader,same_draft_save)
                    except TimeoutException as exc:
                        raise ExecutionUncertain(
                            f'{rejected} Pedido {expected_number} sem confirmação. A ficha original não está disponível para repetir Salvar.'
                        ) from exc
                    if reference:
                        return str(reference)
                    if attempt==max_attempts:
                        raise ErpSaveRejected(f'{rejected} Gravação recusada após {max_attempts} tentativas.') from rejected
                    retry_reason=f'O Protheus informou que o pedido {expected_number} não foi gravado.'
                except TimeoutException as exc:
                    if native_receipt:
                        detail=f' {last_warning}' if last_warning else ''
                        raise ExecutionUncertain(
                            f'Gravação do pedido {expected_number} sem confirmação na lista do Protheus.{detail}'
                        ) from exc
                    raise
        except SubmissionPaused:
            owns_driver=False
            raise
        except BaseException as exc:
            if driver and isinstance(exc,UnexpectedAlertPresentException):
                detail=dismiss_native_alert(exc)
                if submission:
                    raise ExecutionUncertain(f'{detail} Envio sem confirmação no Protheus.') from exc
                if protecting:
                    raise OrderDataError(detail) from exc
            if driver and protecting:
                try: capture_order_evidence(driver,self.evidence_dir/f"{order['id']}-{int(time.time())}.png")
                except Exception: pass
            if submission:
                if isinstance(exc,(ExecutionUncertain,ErpSaveRejected)):
                    raise
                raise ExecutionUncertain('Envio iniciado, mas sem confirmação inequívoca. Confira o pedido no ERP antes de qualquer nova tentativa.') from exc
            if selected_browser and owns_driver and not protecting and not login_started and (
                    isinstance(exc, (WebDriverException, OSError)) or
                    isinstance(exc, ProfileError) and isinstance(exc.__cause__, WebDriverException)):
                detail = str(exc) if isinstance(exc, ProfileError) else type(exc).__name__
                raise BrowserUnavailable(detail) from exc
            if isinstance(exc,(ProfileError,ExecutionUncertain)): raise
            if native_receipt and isinstance(exc,(InvalidSessionIdException,NoSuchWindowException)):
                raise ProfileError('A janela do Protheus foi desconectada antes de Salvar.') from exc
            if not protecting:
                raise RuntimeError('Falha ao abrir ou autenticar no ERP. Confira o endereço e as etapas de acesso no Piloto.') from exc
            if native_receipt and isinstance(exc,WebDriverException):
                raise ProfileError(f'O navegador interrompeu a ficha antes de Salvar ({type(exc).__name__}).') from exc
            raise RuntimeError('Falha no navegador antes de salvar. Confira o perfil e a evidência local.') from exc
        finally:
            if owns_driver and driver:
                try:
                    close_erp_session(driver)
                except Exception as exc:
                    raise ErpSessionCloseError(driver, 'A ficha ou sessão do Protheus não pôde ser fechada.') from exc


class Worker:
    def __init__(self,store,profile_path,delay=0.55):
        self.store=store
        self.profile_path=Path(profile_path)
        self.delay=delay
        self.stop=threading.Event()
        self.order_attempted=threading.Event()
        self.held_driver=None
        self.thread=threading.Thread(target=self.loop,daemon=True,name='nexo-executor')

    def start(self): self.thread.start()

    def process(self,order):
        id_=order['id']
        try:
            if order['execution_mode']=='simulation':
                for message in ['Validando os dados do pedido','Simulando seleção de cliente','Simulando preenchimento do cabeçalho',f"Simulando {len(order['items'])} produtos",'Conferindo o resultado da simulação']:
                    self.store.stage(id_,message)
                    if self.stop.wait(self.delay):
                        self.store.finish(id_,'failed','Simulação interrompida antes da conclusão.');return
                self.store.finish(id_,'simulated','Simulação concluída. Nenhum pedido foi enviado ao ERP.',f"SIM-{order['seq']:05d}")
            elif order['execution_mode']=='selenium':
                if self.order_attempted.is_set():
                    return
                self.order_attempted.set()
                runner=SeleniumExecutor(self.profile_path,self.store.root/'evidencias')
                runner.run(order,lambda message,submission=False:self.store.stage(id_,message,submission),stop_before_save=True)
                raise RuntimeError('O executor encerrou sem confirmar a pausa antes de Salvar.')
            else:
                raise ValueError('Modo de execução desconhecido.')
        except SubmissionPaused as paused:
            self.held_driver=paused.driver
            self.store.finish(id_,'review',paused.reason or 'Preenchimento concluído. Aguardando conferência antes de Salvar.',
                              draft=paused.draft)
        except ExecutionUncertain as exc:
            self.store.finish(id_,'review',str(exc))
        except OrderDataError as exc:
            self.store.finish(id_,'failed',str(exc))
            self.order_attempted.clear()
        except Exception as exc:
            self.store.finish(id_,'failed',str(exc))

    def loop(self):
        try:
            while not self.stop.is_set():
                if self.order_attempted.is_set():
                    self.stop.wait(0.6)
                    continue
                try:
                    order=self.store.claim()
                    if order:self.process(order)
                    else:self.stop.wait(0.6)
                except Exception:
                    self.stop.wait(1)
        finally:
            if self.held_driver:
                try:self.held_driver.quit()
                except Exception:pass
