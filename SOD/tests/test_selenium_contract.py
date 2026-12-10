"""Contrato do executor com WebDriver simulado, sem acessar ERP externo."""
import json
import re
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from selenium.common.exceptions import (ElementClickInterceptedException, InsecureCertificateException, NoSuchWindowException,
                                       TimeoutException, UnexpectedAlertPresentException)
from selenium.webdriver.common.keys import Keys

from nexo.executor import (SeleniumExecutor, ErpSaveRejected, ExecutionUncertain, SubmissionPaused, OrderDataError, ProfileError,
                           ORDER_DIALOG, PROTHEUS_PRODUCTS, PROTHEUS_SUBMIT, SALES_LIST, browser_data_dir, create_driver, profile_health,
                           protheus_login_steps, protheus_order_items, protheus_receipt_reader,
                           read_protheus_rejection, with_invoice_quantity)


class Element:
    def __init__(self,driver,name):
        self.driver=driver;self.name=name;self.value='';self.tag_name='input'
    def is_displayed(self):return self.name!='success' or self.driver.submitted
    def is_enabled(self):return True
    def click(self):
        if self.name=='save':
            assert self.driver.intent_recorded,'A intenção deve ser persistida antes de salvar.'
            self.driver.submitted=True
    def send_keys(self,*keys):
        if len(keys)==2:self.value=''
        elif keys[0]=='\ue004':pass
        else:self.value+=str(keys[0])
    def get_attribute(self,key):return self.value if key=='value' else None
    @property
    def text(self):return 'Pedido 123456' if self.name=='reference' else ''


class Driver:
    def __init__(self):
        self.submitted=False;self.intent_recorded=False;self.closed=False
        self.elements={n:Element(self,n) for n in ['client','product-1','quantity-1','save','success','reference']}
    def get(self,url):self.current_url=url
    def set_page_load_timeout(self,value):pass
    def execute_script(self,script,*args):pass
    def find_element(self,by,name):
        if name not in self.elements:raise ValueError('Campo ausente.')
        return self.elements[name]
    def find_elements(self,by,name):
        element=self.elements.get(name)
        return [element] if element and element.is_displayed() else []
    def save_screenshot(self,path):return True
    def quit(self):self.closed=True


def screen_dialog(title, message):
    return SimpleNamespace(is_displayed=lambda:True, text=message,
                           get_attribute=lambda name:title if name=='title' else None)


class SeleniumContractTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name)
        self.profile={
            'enabled':True,'allow_submit':True,'url':'http://127.0.0.1/test-only','timeout':1,
            'prepare_steps':[{'action':'fill','by':'id','selector':'client','value':'{{client_code}}'}],
            'item_steps':[{'action':'fill','by':'id','selector':'product-{{row_index}}','value':'{{target_code}}'}, {'action':'fill','by':'id','selector':'quantity-{{row_index}}','value':'{{qty}}'}],
            'verify_steps':[{'action':'assert_value','by':'id','selector':'client','value':'{{client_code}}'}],
            'submit':{'by':'id','selector':'save'},
            'success':{'by':'id','selector':'success'},
            'confirmation':{'by':'id','selector':'reference','pattern':r'Pedido (\d+)'},
            'modalities':{'normal':{}}
        }
        self.path=self.root/'profile.json';self.path.write_text(json.dumps(self.profile))
        self.order={'id':'test','client_code':'000001','modality':'normal','items':[{'target_code':'48603','qty':6}]}
        self.driver=Driver()
    def tearDown(self):self.temp.cleanup()
    def stage(self,message,submission=False):
        if submission:self.driver.intent_recorded=True

    def test_automatic_browser_uses_another_browser_before_login(self):
        self.profile.update(browser='auto',login_steps=[{'action':'wait','by':'id','selector':'client'}])
        self.path.write_text(json.dumps(self.profile))
        opened = []

        def launch(profile):
            opened.append(profile['browser'])
            if profile['browser'] == 'edge':
                raise NoSuchWindowException('Janela de teste indisponível')
            return self.driver

        executor=SeleniumExecutor(self.path,self.root/'evidence',launch)
        with patch('nexo.executor.browser_choices', side_effect=lambda mode, preferred: tuple(
                dict.fromkeys(browser for browser in (preferred,'edge','firefox','chrome') if browser))):
            for _ in range(2):
                prepared=executor.open_session(self.stage,unattended=True)
                self.assertIs(prepared,self.driver)
            self.assertEqual(opened,['edge','firefox','firefox'])
            self.assertEqual(executor.last_working_browser,'firefox')
        self.assertFalse(self.driver.submitted)

    def test_automatic_browser_keeps_authentication_failure_in_the_selected_browser(self):
        self.profile.update(browser='auto',login_steps=[{'action':'fill','by':'id','selector':'client','value':'{{username}}'}])
        self.path.write_text(json.dumps(self.profile))
        opened = []
        def launch(profile):
            opened.append(profile['browser'])
            return self.driver
        executor=SeleniumExecutor(self.path,self.root/'evidence',launch,credentials={'username':'teste'})
        with patch('nexo.executor.browser_choices', return_value=('edge','chrome','firefox')), \
             patch.object(self.driver.elements['client'],'send_keys',side_effect=NoSuchWindowException('Falha durante o login')):
            with self.assertRaises(RuntimeError):
                executor.open_session(self.stage,unattended=True)
        self.assertEqual(opened,['edge'])

    def test_firefox_uses_a_stable_separate_profile_per_window(self):
        profile={'url':'https://erp.example.test/','browser':'firefox'}
        first=browser_data_dir(profile,self.root,window=1)
        second=browser_data_dir(profile,self.root,window=2)
        self.assertNotEqual(first,second)
        self.assertEqual(second,browser_data_dir(profile,self.root,window=2))
        with patch('selenium.webdriver.firefox.webdriver.WebDriver') as browser:
            create_driver(profile,data_dir=second)
        options=browser.call_args.kwargs['options']
        self.assertIn(str(second),options.arguments)
        self.assertFalse(options.preferences['signon.rememberSignons'])

    def test_complete_flow_requires_intent_and_post_submit_success(self):
        self.assertTrue(profile_health(self.path)['ready'])
        executor=SeleniumExecutor(self.path,self.root/'evidence',lambda p:self.driver)
        result=executor.run(self.order,self.stage)
        self.assertEqual(result,'123456')
        self.assertEqual(self.driver.elements['client'].value,'000001')
        self.assertEqual(self.driver.elements['quantity-1'].value,'6')
        self.assertTrue(self.driver.closed)
    def test_missing_reference_after_submit_is_uncertain(self):
        self.profile['confirmation']['pattern']='IMPOSSIBLE'
        self.path.write_text(json.dumps(self.profile))
        saved=self.driver.elements['save']
        with patch.object(saved,'click',wraps=saved.click) as click, self.assertRaises(ExecutionUncertain):
            SeleniumExecutor(self.path,self.root/'evidence',lambda p:self.driver).run(self.order,self.stage)
        click.assert_called_once()
        self.assertTrue(self.driver.submitted)

    def test_save_retries_when_the_click_did_not_reach_the_same_draft(self):
        driver=self.driver
        saved=driver.elements['save']
        original_click=saved.click
        driver.execute_script=lambda script,*_: True if 'return window.__fluxoSaveBlocked' in script else None
        with patch.object(saved,'click') as click:
            def click_after_overlay():
                if click.call_count==1:
                    raise ElementClickInterceptedException()
                original_click()
            click.side_effect=click_after_overlay
            result=SeleniumExecutor(self.path,self.root/'evidence',lambda _:driver).run(self.order,self.stage)
        self.assertEqual(result,'123456')
        self.assertEqual(click.call_count,2)

    def test_browser_error_after_click_confirms_receipt_without_another_click(self):
        saved=self.driver.elements['save']
        original_click=saved.click
        def click_then_connection_error():
            original_click()
            raise TimeoutException()
        with patch.object(saved,'click',side_effect=click_then_connection_error) as click:
            result=SeleniumExecutor(self.path,self.root/'evidence',lambda _:self.driver).run(self.order,self.stage)
        self.assertEqual(result,'123456')
        click.assert_called_once()

    def simulate_save_warning(self, message):
        show_warning=False
        closed=[]

        def dismiss():
            nonlocal show_warning
            show_warning=False
            closed.append(True)

        def reject():
            nonlocal show_warning
            self.assertTrue(self.driver.intent_recorded)
            self.assertFalse(show_warning)
            show_warning=True

        popup=SimpleNamespace(is_displayed=lambda:show_warning,text=message,
                              get_attribute=lambda key:'Atenção' if key=='title' else None)

        def execute_script(script,*args):
            if script=='return self.origin':
                return 'http://127.0.0.1'
            if args and isinstance(args[0],str) and 'wa-dialog[opened]' in args[0]:
                return [popup] if show_warning else []
            if args and args[0] is popup and 'const buttons=' in script and args[1]=='native':
                return SimpleNamespace(click=dismiss)

        self.driver.execute_script=execute_script
        return reject,closed

    def test_explicit_save_rejection_closes_the_warning_and_ends_the_order(self):
        reject,closed=self.simulate_save_warning('O pedido não foi gravado. Tente novamente.')
        saved=self.driver.elements['save']
        with patch.object(saved,'click',side_effect=reject) as click, \
                self.assertRaises(ErpSaveRejected):
            SeleniumExecutor(self.path,self.root/'evidence',lambda _:self.driver).run(self.order,self.stage)
        click.assert_called_once()
        self.assertEqual(len(closed),1)
        self.assertTrue(self.driver.closed)
        self.assertFalse(self.driver.submitted)

    def test_an_unknown_save_warning_does_not_authorize_a_duplicate_click(self):
        reject,closed=self.simulate_save_warning('Sem resposta do servidor. Tente novamente.')
        with patch.object(self.driver.elements['save'],'click',side_effect=reject) as click, \
                self.assertRaises(ExecutionUncertain):
            SeleniumExecutor(self.path,self.root/'evidence',lambda _:self.driver).run(self.order,self.stage)
        click.assert_called_once()
        self.assertEqual(len(closed),1)

    def test_protheus_repeats_the_number_lookup_until_the_correct_order_appears(self):
        records=iter([None, [], [], []])
        searches=[]
        moment=iter([10,10,12,17,17])

        def search(number):
            searches.append(number)
            if len(searches)==1:
                raise TimeoutException()

        receipt=protheus_receipt_reader('012345','000001',lambda:next(records),search,
                                        lambda:[('012345','000001')])
        with patch('nexo.executor.time.monotonic',side_effect=moment):
            self.assertEqual([receipt(None) for _ in range(5)],[False,False,False,False,'012345'])
        self.assertEqual(searches,['012345','012345'])

    def test_protheus_requires_the_same_customer_for_a_receipt(self):
        rows=lambda:[('012345','000002')]
        receipt=protheus_receipt_reader('012345','000001',rows,lambda _:None,rows)
        self.assertFalse(receipt(None))
        with self.assertRaisesRegex(ExecutionUncertain,'outro cadastro'):
            receipt(None)

    def test_protheus_requires_a_lookup_even_when_the_number_is_already_visible(self):
        search=Mock(side_effect=[TimeoutException(),None])
        rows=lambda:[('012345','000001')]
        fresh=Mock(side_effect=[None,rows()])
        receipt=protheus_receipt_reader('012345','000001',rows,search,fresh)
        with patch('nexo.executor.time.monotonic',side_effect=[0,0,6,6,7]):
            self.assertFalse(receipt(None))
            self.assertFalse(receipt(None))
            self.assertFalse(receipt(None))
            self.assertEqual(receipt(None),'012345')
        self.assertEqual(search.call_count,2)

    def test_missing_sales_columns_names_the_failed_check_before_any_save(self):
        self.profile['modalities']['bonus']={'payot_remittance':True}
        self.path.write_text(json.dumps(self.profile))
        order={**self.order,'supplier':'PAYOT','modality':'bonus','bonus_type':'B2'}
        messages=[]
        save=Mock()
        self.driver.elements['save'].click=save
        with patch('nexo.executor.protheus_save',return_value=True), \
                self.assertRaisesRegex(ProfileError,'colunas Número e Cliente'):
            SeleniumExecutor(self.path,self.root/'evidence',lambda _:self.driver).run(
                order,lambda message,**_:messages.append(message))
        self.assertTrue(any('Conferindo a lista de Pedidos de Venda' in message for message in messages))
        self.assertEqual(self.driver.elements['product-1'].value,'')
        save.assert_not_called()

    def test_pilot_blocks_legacy_profile_before_opening_browser_for_save(self):
        launch=Mock(return_value=self.driver)
        executor=SeleniumExecutor(self.path,self.root/'evidence',launch,require_protheus_receipt=True)
        with self.assertRaisesRegex(ProfileError,'consulta do pedido gravado'):
            executor.run(self.order,self.stage)
        launch.assert_not_called()
        with self.assertRaises(SubmissionPaused):
            executor.run(self.order,self.stage,stop_before_save=True)
        launch.assert_called_once()
        self.assertFalse(self.driver.submitted)

    def test_protheus_rejection_checks_the_receipt_before_allowing_another_save(self):
        driver=object()
        def wait_once(check):
            result=check(driver)
            if not result:
                raise TimeoutException()
            return result
        wait=SimpleNamespace(until=wait_once)
        rejection=ErpSaveRejected('O pedido não foi gravado.',warning_closed=True)
        same_draft=Mock(return_value=True)
        self.assertEqual(read_protheus_rejection(wait,rejection,lambda _: '012345',same_draft),'012345')
        same_draft.assert_not_called()
        self.assertIsNone(read_protheus_rejection(wait,rejection,lambda _: False,same_draft))
        same_draft.assert_called_once_with(driver)
        with self.assertRaises(TimeoutException):
            read_protheus_rejection(wait,rejection,lambda _: False,lambda _: False)
        with self.assertRaises(TimeoutException):
            read_protheus_rejection(wait,ErpSaveRejected('Aviso aberto.'),lambda _: False,same_draft)

    def test_failed_intent_prevents_the_automatic_save_click(self):
        def unavailable(message, submission=False):
            if submission:
                raise OSError('O banco não confirmou a intenção.')

        executor=SeleniumExecutor(self.path,self.root/'evidence',lambda p:self.driver)
        with self.assertRaises(RuntimeError):
            executor.run(self.order,unavailable)
        self.assertFalse(self.driver.submitted)
        self.assertTrue(self.driver.closed)

    def test_automatic_mode_still_blocks_save_embedded_in_preparation(self):
        self.profile['prepare_steps'].append({'action':'click','by':'id','selector':'save'})
        self.path.write_text(json.dumps(self.profile))
        executor=SeleniumExecutor(self.path,self.root/'evidence',lambda p:self.driver)
        with self.assertRaisesRegex(ProfileError, 'Salvar está bloqueada'):
            executor.run(self.order,self.stage)
        self.assertFalse(self.driver.submitted)
        self.assertFalse(self.driver.intent_recorded)
    def test_failure_before_submit_does_not_claim_uncertain_send(self):
        self.profile['prepare_steps'][0]['selector']='missing'
        self.path.write_text(json.dumps(self.profile))
        with self.assertRaises(RuntimeError):
            SeleniumExecutor(self.path,self.root/'evidence',lambda p:self.driver).run(self.order,self.stage)
        self.assertFalse(self.driver.submitted)

    def test_unconfigured_modality_fails_only_the_order_without_opening_the_erp(self):
        with patch.object(self.driver, 'get') as navigate, self.assertRaisesRegex(OrderDataError, 'modalidade'):
            SeleniumExecutor(self.path,self.root/'evidence',lambda p:self.driver).run(
                {**self.order,'modality':'tester'},self.stage,stop_before_save=True)
        navigate.assert_not_called()

    def test_order_value_rejected_after_the_form_opens_closes_without_saving(self):
        self.profile['verify_steps'][0].update(value='OUTRO-VALOR', label='conferir o cliente')
        self.path.write_text(json.dumps(self.profile))
        with self.assertRaisesRegex(OrderDataError, 'conferir o cliente'):
            SeleniumExecutor(self.path,self.root/'evidence',lambda p:self.driver).run(
                self.order,self.stage,stop_before_save=True)
        self.assertTrue(self.driver.closed)
        self.assertFalse(self.driver.submitted)

    def test_failure_closing_order_form_becomes_a_technical_failure(self):
        self.profile['verify_steps'][0].update(value='OUTRO-VALOR', label='conferir o cliente')
        self.path.write_text(json.dumps(self.profile))
        with patch.object(self.driver,'quit',side_effect=OSError), self.assertRaisesRegex(ProfileError, 'não pôde ser fechada') as exc:
            SeleniumExecutor(self.path,self.root/'evidence',lambda p:self.driver).run(
                self.order,self.stage,stop_before_save=True)
        self.assertNotIsInstance(exc.exception, OrderDataError)
        self.assertFalse(self.driver.submitted)

    def test_browser_waits_for_erp_document_instead_of_all_resources(self):
        with patch('selenium.webdriver.chrome.webdriver.WebDriver') as webdriver:
            create_driver({'browser':'chrome'})
        options = webdriver.call_args.kwargs['options']
        self.assertEqual(options.page_load_strategy, 'eager')
        self.assertFalse(options.accept_insecure_certs)
        self.assertEqual(options.unhandled_prompt_behavior, 'ignore')

    def test_chromium_keeps_the_order_page_active_in_a_minimized_window(self):
        for name in ('chrome', 'edge'):
            for headless in (False, True):
                with self.subTest(browser=name, headless=headless), patch(
                        f'selenium.webdriver.{name}.webdriver.WebDriver') as webdriver:
                    driver = create_driver({'browser': name, 'headless': headless})
                    args = webdriver.call_args.kwargs['options'].arguments
                    self.assertIn('--disable-backgrounding-occluded-windows', args)
                    self.assertIn('--disable-background-timer-throttling', args)
                    self.assertIn('--disable-renderer-backgrounding', args)
                    if headless:
                        driver.execute_cdp_cmd.assert_not_called()
                    else:
                        driver.execute_cdp_cmd.assert_called_once_with(
                            'Emulation.setFocusEmulationEnabled', {'enabled': True})

    def test_dialog_without_close_control_rejects_the_order_and_closes_the_session(self):
        dialog = screen_dialog('Atenção', 'Código do produto indisponível.')
        self.driver.execute_script=lambda script,*args: [dialog] if args and isinstance(args[0],str) and '[role="alertdialog"]' in args[0] else None
        with self.assertRaisesRegex(OrderDataError, 'CODIGO DO PRODUTO INDISPONIVEL'):
            SeleniumExecutor(self.path,self.root/'evidence',lambda _:self.driver).run(
                self.order,self.stage,stop_before_save=True)
        self.assertTrue(self.driver.closed)
        self.assertFalse(self.driver.submitted)

    def test_closes_item_warnings_and_distinguishes_other_order_errors(self):
        for warning, title, expected, responds_to, product_error in [
                ('Help: REGBLOQ Problema: Este registro está bloqueado para uso.', '',
                 'REGBLOQ','dom',True),
                ('Help: OUTRO Problema: validação comercial inesperada.', '',
                 'OUTRO','component',False),
                ('Help: REGBLOQ Problema: Este registro está bloqueado para uso.', '',
                 'REGBLOQ','component-event',True),
                ('Help: C6_PRODUTO Problema: Informe o código identificador do produto.', '',
                 'C6_PRODUTO','native',True),
                ('Produto já Existente! O produto já foi informado anteriormente.', 'Erro',
                 'PRODUTO JA EXISTENTE','native',True),
                ('Validação comercial inesperada.', 'Erro',
                 'VALIDACAO COMERCIAL INESPERADA','native',False)]:
            with self.subTest(warning=warning):
                driver=Driver()
                popup_visible=False
                actions=[]
                attempts=[]
                product=driver.elements['product-1']
                original_send=product.send_keys

                def fill_product(*keys):
                    nonlocal popup_visible
                    original_send(*keys)
                    if product.value=='48603':
                        popup_visible=True

                def close_popup():
                    nonlocal popup_visible
                    actions.append('Fechar aviso')
                    popup_visible=False

                popup=SimpleNamespace(is_displayed=lambda:popup_visible,text=warning,
                                      get_attribute=lambda key:title if key=='title' else None)
                shell=screen_dialog('TOTVS Manufatura (TOTVS) 02.9.0005',warning)

                def script_result(script,*args):
                    if script=='return self.origin':
                        return 'http://127.0.0.1'
                    if args and isinstance(args[0],str) and 'wa-dialog[opened]' in args[0]:
                        return [popup,shell] if popup_visible else [shell]
                    if args and args[0] is shell and 'const buttons=' in script:
                        self.fail('A janela principal não é a dona do botão Fechar.')
                    if args and args[0] is popup and 'const buttons=' in script:
                        method=args[1]
                        attempts.append(method)
                        if method=='native':
                            return SimpleNamespace(click=close_popup if method==responds_to else lambda:None)
                        if method=='pointer':
                            return None
                        if method==responds_to:
                            close_popup()
                        return True

                product.send_keys=fill_product
                driver.execute_script=script_result
                driver.quit=lambda:actions.append('Encerrar ficha')
                order={**self.order,'items':[*self.order['items'],{'target_code':'48202','qty':12}]}
                executor=SeleniumExecutor(self.path,self.root/'evidence',lambda _:driver)
                if product_error:
                    with self.assertRaises(SubmissionPaused) as paused:
                        executor.run(order,self.stage,stop_before_save=True)
                    self.assertEqual(paused.exception.skipped,('48603',))
                    self.assertEqual(paused.exception.item_count,1)
                    self.assertEqual(actions,['Fechar aviso'])
                    self.assertEqual(product.value,'48202')
                else:
                    with self.assertRaisesRegex(OrderDataError,expected):
                        executor.run(order,self.stage,stop_before_save=True)
                    self.assertEqual(actions,['Fechar aviso','Encerrar ficha'])
                    self.assertEqual(product.value,'48603')
                methods=['native','dom','component','component-event']
                self.assertEqual(list(dict.fromkeys(attempts)),methods[:methods.index(responds_to)+1])
                self.assertFalse(driver.submitted)

    def test_item_warning_without_a_close_button_ends_the_failed_order(self):
        popup=screen_dialog('Atenção','Help: REGBLOQ')
        product=self.driver.elements['product-1']
        def script_result(script,*args):
            if script=='return self.origin':
                return 'http://127.0.0.1'
            if args and isinstance(args[0],str) and 'wa-dialog[opened]' in args[0]:
                return [popup] if product.value else []
        self.driver.execute_script=script_result
        with self.assertRaisesRegex(OrderDataError,'REGBLOQ.*Encerrando a ficha'):
            SeleniumExecutor(self.path,self.root/'evidence',lambda _:self.driver).run(self.order,self.stage,stop_before_save=True)
        self.assertTrue(self.driver.closed)
        self.assertFalse(self.driver.submitted)

    def test_resolution_dialog_is_an_erp_failure_instead_of_a_product_error(self):
        dialog = screen_dialog('Aviso', 'Tamanho da tela abaixo do mínimo.')
        self.driver.execute_script=lambda script,*args: [dialog] if args and isinstance(args[0],str) and '[role="alertdialog"]' in args[0] else None
        with self.assertRaisesRegex(OrderDataError, 'TAMANHO DA TELA'):
            SeleniumExecutor(self.path,self.root/'evidence',lambda _:self.driver).run(
                self.order,self.stage,stop_before_save=True)
        self.assertTrue(self.driver.closed)

    def test_native_alert_is_dismissed_and_the_failed_session_is_closed(self):
        alert=SimpleNamespace(text='Código inválido.',dismiss=Mock(),accept=Mock())
        self.driver.switch_to=SimpleNamespace(alert=alert)
        with patch.object(self.driver.elements['client'], 'click',
                          side_effect=UnexpectedAlertPresentException('Ação de teste')), \
             self.assertRaisesRegex(OrderDataError, 'Código inválido'):
            SeleniumExecutor(self.path,self.root/'evidence',lambda _:self.driver).run(
                self.order,self.stage,stop_before_save=True)
        self.assertTrue(self.driver.closed)
        self.assertFalse(self.driver.submitted)
        alert.dismiss.assert_called_once_with()
        alert.accept.assert_not_called()

    def test_quantity_and_nf_use_the_same_value_and_only_advance_after_nf(self):
        grid='wa-dialog[opened] >>> wa-tgetdados[data-advpl="msbrgetdbase"]'
        normal={'action':'fill_cell','by':'deep_css','selector':grid+' >>> tbody tr[id="{{zero_index}}"] td[id="3"]',
                'value':'{{qty}}','format':'integer_br','next_row':True}
        regular,nf_header,nf=with_invoice_quantity([normal])
        self.assertEqual(nf_header['selector'],grid+' >>> thead th[id="4"]')
        self.assertEqual(nf_header['value'],'Qtde Ped/NF')
        self.assertEqual(nf['selector'],normal['selector'].removesuffix('td[id="3"]')+'td[id="4"]')
        self.assertEqual((regular['value'],nf['value']),('{{qty}}','{{qty}}'))
        self.assertFalse(regular['next_row'])
        self.assertTrue(nf['next_row'])
        self.assertTrue(normal['next_row'])

    def test_product_help_appearing_after_quantity_keeps_the_current_order(self):
        self.profile['prepare_all_items']=True
        self.path.write_text(json.dumps(self.profile))
        order={**self.order,'items':[{'target_code':'48506','qty':30},{'target_code':'48202','qty':24}]}
        popup_open=False
        popup=SimpleNamespace(is_displayed=lambda:True,text='',get_attribute=lambda _:None)

        def close_popup():
            nonlocal popup_open
            popup_open=False

        button=SimpleNamespace(click=close_popup)
        quantity=self.driver.elements['quantity-1']
        original_send=quantity.send_keys

        def fill_quantity(*keys):
            nonlocal popup_open
            original_send(*keys)
            if keys==('30',):
                popup_open=True

        def script_result(script,*args):
            if args and isinstance(args[0],str) and 'wa-dialog[opened]' in args[0]:
                return [popup] if popup_open else []
            if args and args[0] is popup:
                if 'querySelectorAll(\'wa-text-view' in script:
                    return {'captions':'Help: A410VZ Problema: campos em branco.' if popup_open else '', 'nested':False}
                if 'const buttons=' in script:
                    return button
            if script=='return self.origin':
                return 'http://127.0.0.1'

        quantity.send_keys=fill_quantity
        self.driver.execute_script=script_result
        with self.assertRaises(SubmissionPaused) as paused:
            SeleniumExecutor(self.path,self.root/'evidence',lambda _:self.driver).run(
                order,self.stage,stop_before_save=True)
        self.assertEqual(paused.exception.skipped,('48506',))
        self.assertEqual(self.driver.elements['product-1'].value,'48202')
        self.assertEqual(quantity.value,'24')
        self.assertFalse(popup_open)
        self.assertFalse(self.driver.closed)
        self.assertFalse(self.driver.submitted)

    def test_consecutive_product_warnings_skip_items_in_both_save_modes(self):
        for submit in (False, True):
            with self.subTest(submit=submit):
                self.profile['prepare_all_items']=True
                self.path.write_text(json.dumps(self.profile))
                driver=Driver()
                self.driver=driver
                rejected={'11111':'C6_PRODUTO', '22222':'A410VZ'}
                items=[{'target_code':code, 'qty':quantity} for code, quantity in (
                    ('11111',1), ('22222',2), ('33333',3), ('44444',4))]
                order={**self.order,'items':items}
                warnings=[]
                popup=SimpleNamespace(is_displayed=lambda:bool(warnings),text='',get_attribute=lambda _:None)
                button=SimpleNamespace(click=warnings.clear)
                driver.elements['product-2']=Element(driver,'product-2')
                driver.elements['quantity-2']=Element(driver,'quantity-2')
                field=driver.elements['product-1']
                original_send=field.send_keys

                def fill_product(*keys):
                    original_send(*keys)
                    if len(keys)==1 and keys[0] in rejected:
                        warnings.append(rejected[keys[0]])

                def script_result(script,*args):
                    if args and isinstance(args[0],str) and 'wa-dialog[opened]' in args[0]:
                        return [popup] if warnings else []
                    if args and args[0] is popup:
                        if "querySelectorAll('wa-text-view" in script:
                            return {'captions':f'Help {warnings[0]}' if warnings else '', 'nested':False}
                        if 'const buttons=' in script:
                            return button
                    if script=='return self.origin':
                        return 'http://127.0.0.1'

                field.send_keys=fill_product
                driver.execute_script=script_result
                executor=SeleniumExecutor(self.path,self.root/'evidence',lambda _:driver)
                if submit:
                    self.assertEqual(executor.run(order,self.stage),'123456')
                else:
                    with self.assertRaises(SubmissionPaused) as paused:
                        executor.run(order,self.stage,stop_before_save=True)
                    self.assertEqual(paused.exception.skipped,('11111','22222'))
                    self.assertEqual(paused.exception.draft['item_count'],2)
                    self.assertEqual(paused.exception.draft['omitted'],[
                        {'position':1,'code':'11111','reason':'rejected'},
                        {'position':2,'code':'22222','reason':'rejected'}
                    ])
                self.assertFalse(warnings)
                self.assertEqual(field.value,'33333')
                self.assertEqual(driver.elements['product-2'].value,'44444')
                self.assertEqual(driver.submitted,submit)
                self.assertEqual(driver.closed,submit)

    def test_rejected_final_product_abandons_the_order_before_saving(self):
        self.profile['prepare_all_items']=True
        self.path.write_text(json.dumps(self.profile))
        order={**self.order,'items':[{'target_code':'33333','qty':3},{'target_code':'44444','qty':4}]}
        first=Driver()
        first.elements['product-2']=Element(first,'product-2')
        first.elements['quantity-2']=Element(first,'quantity-2')
        warning=screen_dialog('Atenção','Help: A410VZ')
        open_warning=False
        warning.is_displayed=lambda:open_warning
        original_send=first.elements['product-2'].send_keys

        def send_keys(*keys):
            nonlocal open_warning
            original_send(*keys)
            if keys==('44444',):
                open_warning=True

        def close():
            nonlocal open_warning
            open_warning=False

        def script_result(script,*args):
            if args and isinstance(args[0],str) and 'wa-dialog[opened]' in args[0]:
                return [warning] if open_warning else []
            if args and args[0] is warning and 'const buttons=' in script:
                return SimpleNamespace(click=close)
            if script=='return self.origin':
                return 'http://127.0.0.1'

        first.elements['product-2'].send_keys=send_keys
        first.execute_script=script_result
        launches=[]
        def launch(_):
            launches.append(first)
            return first
        executor=SeleniumExecutor(self.path,self.root/'evidence',launch)
        with self.assertRaisesRegex(OrderDataError,'última linha recusada'):
            executor.run(order,self.stage)
        self.assertEqual(first.elements['product-1'].value,'33333')
        self.assertEqual(first.elements['quantity-1'].value,'3')
        self.assertEqual(launches,[first])
        self.assertFalse(open_warning)
        self.assertTrue(first.closed)
        self.assertFalse(first.submitted)

    def test_protheus_cell_timeout_skips_only_the_failed_spreadsheet_item(self):
        product_path=PROTHEUS_PRODUCTS+'tbody tr[id="{{zero_index}}"] td[id="1"]'
        product_step={'action':'fill_cell','by':'deep_css','selector':product_path,
                      'value':'{{target_code}}','label':'preencher e conferir o código do produto'}
        quantity_step={**product_step,'selector':product_path.replace('td[id="1"]','td[id="3"]'),
                       'value':'{{qty}}','format':'integer_br','next_row':True}
        self.profile['prepare_steps'].insert(0,{'action':'click','by':'id','selector':'include'})
        self.profile['item_steps']=[product_step,quantity_step]
        self.path.write_text(json.dumps(self.profile))
        items=[{'target_code':str(771196+number),'qty':number} for number in range(1,25)]
        order={**self.order,'items':items}

        class FastWait:
            def __init__(self,driver,*args,**kwargs):
                self.driver=driver

            def until(self,condition):
                for _ in range(2):
                    if result:=condition(self.driver):
                        return result
                raise TimeoutException()

        for blocked_row,needs_reopen in ((6,False),(6,True),(24,True)):
            with self.subTest(row=blocked_row,reopen=needs_reopen):
                driver=Driver()
                editor=Element(driver,'product-editor')
                editor.get_property=lambda name:editor.value if name=='value' else None
                sheet=Element(driver,'draft')
                sales_list=Element(driver,'sales-list')
                nf_header=SimpleNamespace(is_displayed=lambda:True,text='Qtde Ped/NF')
                include=Element(driver,'include')
                cancel=Element(driver,'cancel')
                driver.elements['include']=include
                values={}
                row_count=0
                openings=0
                blocked_attempts=0
                current=None
                stages=[]

                def open_draft():
                    nonlocal row_count, openings
                    row_count=1
                    openings+=1

                def cancel_draft():
                    nonlocal row_count, current
                    row_count=0
                    current=None
                    values.clear()

                include.click=open_draft
                cancel.click=cancel_draft

                class Cell(Element):
                    def __init__(self,row,column):
                        super().__init__(driver,'cell')
                        self.tag_name='td'
                        self.row,self.column=row,column

                    @property
                    def text(self):
                        return values.get((self.row,self.column),'')

                    def get_attribute(self,key):
                        return str(self.column) if key=='id' else None

                cells={(row,column):Cell(row,column) for row in range(1,26) for column in (1,3,4)}

                def scripts(script,*args):
                    if script=='return self.origin':
                        return 'http://127.0.0.1'
                    if ".split('>>>')" in script:
                        selector=args[0]
                        if selector==ORDER_DIALOG:
                            return [sheet] if row_count else []
                        if selector==SALES_LIST:
                            return [sales_list] if not row_count else []
                        if 'caption="Cancelar"' in selector:
                            return [cancel]
                        if 'thead th' in selector:
                            return [nf_header]
                        if selector.startswith(PROTHEUS_PRODUCTS):
                            column=int(re.search(r'td\[id="(\d+)"\]$',selector)[1])
                            return [cells[row,column] for row in range(1,row_count+1)]
                        return []
                    if 'const [cells, item]' in script:
                        return next((cell for cell in args[0] if cell.row==args[1]),None)
                    if 'const cell=arguments[0], grid=' in script:
                        return True
                    if 'const target=arguments[1]' in script:
                        return editor if current is args[1] and args[0] is not editor else None
                    if 'let active=document.activeElement' in script:
                        return editor if current else None
                    if 'setSelectionRange' in script:
                        editor.value=''
                        return True
                    return None

                driver.execute_script=scripts

                class GridKeys:
                    def __init__(self,*args,**kwargs):
                        pass

                    def double_click(self,cell):
                        nonlocal current,blocked_attempts
                        if cell.row==blocked_row and cell.column==1 and openings==1:
                            blocked_attempts+=1
                            if blocked_row==len(items):
                                values[cell.row,3]='12'
                            if needs_reopen or blocked_attempts<=4:
                                return self
                        current=cell
                        editor.value=cell.text
                        return self

                    def send_keys(self,key):
                        nonlocal row_count,current
                        if key==Keys.ENTER:
                            values[current.row,current.column]=editor.value
                            current=None
                        elif key==Keys.ARROW_DOWN:
                            row_count+=1
                        elif key==Keys.ESCAPE:
                            current=None
                        elif key==Keys.BACKSPACE:
                            editor.value=''
                        else:
                            editor.value+=key
                        return self

                    def pause(self,_):
                        return self

                    def perform(self):
                        pass

                with patch('selenium.webdriver.common.action_chains.ActionChains',GridKeys), \
                     patch('selenium.webdriver.support.ui.WebDriverWait',FastWait):
                    with self.assertRaises(SubmissionPaused) as result:
                        SeleniumExecutor(self.path,self.root/'evidence',lambda _:driver).run(
                            order,lambda message:stages.append(message),stop_before_save=True)
                accepted=items[:blocked_row-1]+items[blocked_row:]
                self.assertEqual(result.exception.skipped,(items[blocked_row-1]['target_code'],))
                self.assertEqual(result.exception.item_count,23)
                self.assertEqual(openings,2 if needs_reopen else 1)
                if blocked_row<len(items):
                    self.assertTrue(any('próximo produto na mesma ficha' in message for message in stages))
                else:
                    self.assertEqual(row_count,23)
                    self.assertNotIn((24,3),values)
                for row,item in enumerate(accepted,1):
                    self.assertEqual(values[row,1],item['target_code'])
                    self.assertEqual(values[row,3],str(item['qty']))
                    self.assertEqual(values[row,4],str(item['qty']))
                self.assertFalse(driver.submitted)
                self.assertFalse(driver.closed)

    def test_payot_bonus_selects_the_exact_code_and_stops_before_save(self):
        self.profile['modalities']['bonus']={'payot_remittance':True}
        self.path.write_text(json.dumps(self.profile))

        for metadata, expected in (({}, 'B2'), ({'bonus_type':'B1'}, 'B1'), ({'bonus_type':'B10'}, 'B10')):
            with self.subTest(expected=expected):
                driver=Driver()
                actions=[]
                combo_open=False
                chooser_open=False

                def element(text='', click=None, *, tag='div', title=''):
                    return SimpleNamespace(text=text, tag_name=tag, value='', click=click,
                                           is_displayed=lambda:True, is_enabled=lambda:True,
                                           get_attribute=lambda name:title if name=='title' else None)

                def open_combo():
                    nonlocal combo_open
                    combo_open=True

                def open_chooser():
                    nonlocal combo_open, chooser_open
                    kind.value='B - Bonificado'
                    combo_open=False
                    chooser_open=True

                def confirm():
                    nonlocal chooser_open
                    actions.append('Confirma')
                    chooser_open=False
                    nature.value='2 - Remessa'

                kind=element(click=open_combo)
                nature=element()
                sheet=element(title='Pedidos de Venda - INCLUIR')
                chooser=element(title='Escolha Tipo Bonificacao')
                options=[element(label,lambda code=label.split('-',1)[0]:actions.append(code),tag='li')
                         for label in ('B10-Reembolso ST','B1-Inauguração','B2-Catálogos e Tabloides')]
                def script_result(script,*args):
                    if script=='return self.origin':
                        return 'http://127.0.0.1'
                    if 'escolhatipobonifica' in script:
                        self.assertIs(args[0],chooser)
                        self.assertTrue(chooser_open)
                        if expected=='B2':
                            return [955,690]
                        confirm()
                        return True
                    if ".split('>>>')" in script:
                        target=args[0]
                        if 'Escolha Tipo Bonifica' in target:
                            if not chooser_open:
                                return []
                            return options if '>>>' in target else [chooser]
                        if 'Pedidos de Venda - INCLUIR' in target:
                            return [sheet]
                        if combo_open and target.startswith('[role="option"]'):
                            return [element('B - Bonificado',open_chooser,tag='li')]
                        return []
                    if 'const [dialog, label]' in script:
                        return nature if args[1]=='Natureza' else kind
                    if 'selectedOptions' in script:
                        return [args[0].value]
                    if 'const field = arguments[0]' in script:
                        return args[0]

                driver.execute_script=script_result
                driver.elements['product-2']=Element(driver,'product-2')
                driver.elements['quantity-2']=Element(driver,'quantity-2')
                order={**self.order,'supplier':'PAYOT','modality':'bonus','items':[
                    {'target_code':'49802','qty':6},
                    {'target_code':'48603','qty':2},
                    {'target_code':'49802','qty':9},
                ],**metadata}
                mouse=Mock()
                mouse.click.return_value.perform.side_effect=confirm
                with patch('selenium.webdriver.common.action_chains.ActionChains',return_value=mouse), \
                        self.assertRaises(SubmissionPaused) as result:
                    SeleniumExecutor(self.path,self.root/'evidence',lambda _:driver).run(
                        order,self.stage,stop_before_save=True)
                self.assertEqual(actions,[expected,'Confirma'])
                if expected=='B2':
                    mouse.w3c_actions.pointer_action.move_to_location.assert_called_once_with(955,690)
                self.assertEqual(driver.elements['product-1'].value,'49802')
                self.assertEqual(driver.elements['quantity-1'].value,'15')
                self.assertEqual(driver.elements['product-2'].value,'48603')
                self.assertEqual(driver.elements['quantity-2'].value,'2')
                self.assertEqual(result.exception.draft['consolidated_count'],1)
                self.assertEqual(result.exception.draft['units'],17)
                self.assertEqual(order['items'][0]['qty'],6)
                self.assertFalse(driver.submitted)

    def test_protheus_keeps_first_position_and_the_original_codes_when_grouping(self):
        order={'supplier':'PAYOT','modality':'bonus','items':[
            {'target_code':'00123','qty':2},
            {'target_code':'ABC-1','qty':6},
            {'target_code':'123','qty':4},
            {'target_code':'abc-1','qty':9},
            {'target_code':'00999','qty':5},
        ]}
        rows=protheus_order_items(order)
        self.assertEqual([(i,row['target_code'],row['qty']) for i,row in rows],
                         [(1,'00123',2),(2,'ABC-1',15),(3,'123',4),(5,'00999',5)])
        self.assertEqual(protheus_order_items({**order,'modality':'normal'}),list(enumerate(order['items'],1)))

    def test_payot_remittance_confirms_p1_and_reuses_the_row_for_a_matching_tester(self):
        self.profile['modalities']['tester']={'payot_remittance':True}
        self.profile['prepare_all_items']=True
        self.profile['item_steps'][0]['action']='fill_cell'
        self.path.write_text(json.dumps(self.profile))
        order={**self.order,'supplier':'PAYOT','modality':'tester','items':[
            {'provador_payot':True,'description':'Sabonete','target_code':'6906','qty':1},
            {'provador_payot':True,'description':'Base','target_code':'59102','qty':3},
        ]}
        driver=self.driver
        product_code=''
        dialog_open=False
        active=None
        options=[]
        actions=[]
        editor=Element(driver,'product-editor')
        editor.get_property=lambda name:editor.value if name=='value' else None

        def element(name,text='',click=None):
            return SimpleNamespace(text=text,tag_name='div',value='',click=click,
                                   is_displayed=lambda:True,is_enabled=lambda:True,
                                   get_attribute=lambda key: name if key=='title' else None)

        def select_type():
            nonlocal dialog_open
            kind.value='P - Provador'
            actions.append('Provador')
            options.clear()
            dialog_open=True

        def confirm_p1():
            nonlocal dialog_open
            actions.append('Confirma')
            dialog_open=False
            nature.value='2 - Remessa'

        nature=element('Natureza')
        nature.value='1 - Vendas'
        nature.is_enabled=lambda:False
        kind=element('Tipo Pedido',click=lambda:options.append(element('','P - Provador',select_type)))
        modal=element('Escolha Tipo Provador')
        p1=element('','P1-Provador',lambda:actions.append('P1'))
        confirm=element('','Confirma',confirm_p1)
        sheet=element('Pedidos de Venda - INCLUIR')

        def script_result(script,*args):
            nonlocal active
            if script=='return self.origin':
                return 'http://127.0.0.1'
            if '.split(\'>>>\')' in script:
                target=args[0]
                if 'alertdialog' in target:
                    return []
                if 'Escolha Tipo Provador' in target:
                    return ([confirm] if 'wa-button' in target else [p1] if '>>>' in target else [modal]) if dialog_open else []
                if 'Pedidos de Venda - INCLUIR' in target:
                    return [sheet]
                return options
            if 'const [dialog, label]' in script:
                return nature if args[1]=='Natureza' else kind
            if 'selectedOptions' in script:
                return [args[0].value]
            if 'const field = arguments[0]' in script:
                return args[0]
            if 'const cell=arguments[0], grid=' in script:
                active=editor
                return True
            if 'let active=document.activeElement' in script:
                return active
            if 'setSelectionRange' in script:
                editor.value=''
                return True
            if "td[id=\"2\"]" in script:
                return 'SABONETE' if product_code=='6906' else 'PV BASE RETINOL'

        class GridKeys:
            def __init__(self,_,duration=250):
                pass

            def send_keys(self,key):
                nonlocal active, product_code
                if key=='\ue003':
                    editor.value=''
                elif key=='\ue007':
                    product_code=editor.value
                    active=None
                elif key=='\ue004':
                    active=None
                else:
                    editor.value+=key
                return self

            def perform(self):
                pass

            def pause(self,_):
                return self

            def double_click(self,_):
                return self

        class ProductCell(Element):
            tag_name='td'

            @property
            def text(self):
                return product_code

            def get_attribute(self,key):
                return '1' if key=='id' else None

        product=ProductCell(driver,'product-1')
        product.tag_name='td'
        driver.elements['product-1']=product
        driver.execute_script=script_result
        with patch('selenium.webdriver.common.action_chains.ActionChains',GridKeys), patch('nexo.executor.time.sleep'):
            with self.assertRaises(SubmissionPaused) as result:
                SeleniumExecutor(self.path,self.root/'evidence',lambda _:driver).run(
                    order,self.stage,stop_before_save=True)
        self.assertEqual(actions,['Provador','P1','Confirma'])
        self.assertEqual(result.exception.payot_skipped,('6906',))
        self.assertEqual(result.exception.item_count,1)
        self.assertEqual(product_code,'59102')
        self.assertEqual(driver.elements['quantity-1'].value,'3')
        self.assertFalse(driver.submitted)

    def test_login_waits_for_interception_to_clear_or_for_the_expected_screen(self):
        self.profile['login_steps']=[
            {'action':'click','by':'id','selector':'billing','label':'entrar no Faturamento'},
            {'action':'find_document','by':'id','selector':'seller','label':'localizar o vendedor'},
        ]
        self.path.write_text(json.dumps(self.profile))
        for already_advanced in (False,True):
            with self.subTest(already_advanced=already_advanced):
                driver=Driver()
                driver.elements['billing']=Element(driver,'billing')
                driver.elements['seller']=Element(driver,'seller')
                driver.switch_to=SimpleNamespace(default_content=lambda:None)
                driver.execute_script=lambda script,*args: 'http://127.0.0.1' if script=='return self.origin' else [] if args else 200
                seller=driver.elements['seller']
                clicks=[]
                show_seller=False

                def click():
                    nonlocal show_seller
                    clicks.append(True)
                    if len(clicks)==1:
                        show_seller=already_advanced
                        raise ElementClickInterceptedException('Overlay transitório.')
                    show_seller=True

                driver.elements['billing'].click=click
                seller.is_displayed=lambda:show_seller
                stages=[]
                executor=SeleniumExecutor(self.path,self.root/'evidence',lambda profile:driver)
                executor.check_access(stages.append)
                self.assertEqual(len(clicks),1 if already_advanced else 2)
                self.assertTrue(any('Aguardando a transição' in stage for stage in stages))
                self.assertTrue(driver.closed)
                self.assertFalse(driver.submitted)

    def test_navigation_timeout_reports_opening_stage_and_closes_browser(self):
        with patch('nexo.executor.time.sleep'), patch.object(self.driver, 'get', side_effect=TimeoutException), \
             self.assertRaisesRegex(ProfileError, 'ao abrir o endereço do ERP'):
            SeleniumExecutor(self.path,self.root/'evidence',lambda p:self.driver).run(
                self.order,self.stage,stop_before_save=True)
        self.assertTrue(self.driver.closed)
        self.assertFalse(self.driver.submitted)

    def test_transient_navigation_failure_retries_before_any_erp_action(self):
        navigation = self.driver.get
        def recover(url):
            if browser_get.call_count == 1:
                raise TimeoutException('Temporary connection failure')
            navigation(url)
        with patch('nexo.executor.time.sleep') as delay, patch.object(self.driver, 'get', side_effect=recover) as browser_get:
            with self.assertRaises(SubmissionPaused):
                SeleniumExecutor(self.path,self.root/'evidence',lambda p:self.driver).run(
                    self.order,self.stage,stop_before_save=True)
        self.assertEqual(browser_get.call_count, 2)
        delay.assert_called_once_with(3)
        self.assertFalse(self.driver.submitted)

    def test_invalid_certificate_stops_without_retries_or_submission(self):
        with patch('nexo.executor.time.sleep') as delay, \
             patch.object(self.driver, 'get', side_effect=InsecureCertificateException) as browser_get, \
             self.assertRaisesRegex(ProfileError, 'não confia no certificado'):
            SeleniumExecutor(self.path,self.root/'evidence',lambda p:self.driver).run(
                self.order,self.stage,stop_before_save=True)
        browser_get.assert_called_once()
        delay.assert_not_called()
        self.assertFalse(self.driver.submitted)

    def test_legacy_protheus_menu_uses_labels_instead_of_dynamic_ids(self):
        old_steps = [
            {'action':'find_document','by':'deep_css','selector':'#COMP3069','dismiss':{'marker':'Moedas'}},
            {'action':'click','by':'deep_css','selector':'wa-menu-item#COMP3069','activation':'dom'},
            {'action':'click','by':'deep_css','selector':'wa-text-view#COMP3085','activation':'dom'},
        ]
        find_updates, click_updates, click_orders = protheus_login_steps(old_steps)
        self.assertEqual(find_updates['dismiss'], old_steps[0]['dismiss'])
        self.assertEqual(click_updates['selector'],'wa-menu-item[caption]')
        self.assertTrue(click_updates['text'].fullmatch('Atualizações (1)'))
        self.assertFalse(click_updates['text'].fullmatch('TOTVS News'))
        self.assertEqual(click_orders['selector'],'wa-text-view')
        self.assertTrue(click_orders['text'].fullmatch('Pedidos de Venda'))
        self.assertTrue(click_orders['scroll_to_menu'])

    def test_paced_login_rejects_field_limit_without_exposing_value(self):
        self.profile['login_steps'] = [{
            'action':'fill', 'by':'id', 'selector':'client', 'typing':'paced',
            'label':'preencher senha do Protheus', 'value':'{{password}}',
        }]
        self.path.write_text(json.dumps(self.profile))
        secret = 'only-test-password'
        with patch.object(self.driver, 'execute_script', side_effect=lambda script,*args:9 if 'maxLength' in script else 0):
            with self.assertRaisesRegex(ProfileError, 'aceita até 9 caracteres') as error:
                SeleniumExecutor(self.path,self.root/'evidence',lambda p:self.driver,
                                 credentials={'password':secret}).check_access(self.stage)
        self.assertNotIn(secret, str(error.exception))
        self.assertEqual(self.driver.elements['client'].value, '')

    def test_unexpected_browser_failure_reports_erp_login_step_without_field_value(self):
        self.profile['login_steps'] = [{
            'action':'fill', 'by':'id', 'selector':'client', 'typing':'paced_native',
            'label':'preencher usuário do Protheus', 'value':'{{username}}',
        }]
        self.path.write_text(json.dumps(self.profile))
        secret = 'test-only-username'

        def execute_script(script, *args):
            if 'maxLength' in script:
                raise ValueError(secret)
            return 0

        with patch.object(self.driver, 'execute_script', side_effect=execute_script):
            with self.assertRaisesRegex(ProfileError, 'preencher usuário do Protheus.*ValueError') as error:
                SeleniumExecutor(self.path, self.root/'evidence', lambda _:self.driver,
                                 credentials={'username':secret}).check_access(self.stage)
        self.assertNotIn(secret, str(error.exception))

    def test_preview_fills_all_products_even_with_legacy_profile(self):
        self.profile['allow_submit']=False
        self.profile.pop('success')
        self.profile.pop('confirmation')
        self.order['items'].append({'target_code':'SECOND','qty':12})
        for flag in (None, False, True):
            with self.subTest(prepare_all_items=flag):
                if flag is None:
                    self.profile.pop('prepare_all_items', None)
                else:
                    self.profile['prepare_all_items']=flag
                self.path.write_text(json.dumps(self.profile))
                self.driver=Driver()
                for name in ('product-2','quantity-2'):
                    self.driver.elements[name]=Element(self.driver,name)
                with self.assertRaises(SubmissionPaused) as result:
                    SeleniumExecutor(self.path,self.root/'evidence',lambda p:self.driver).run(self.order,self.stage,stop_before_save=True)
                self.assertIs(result.exception.driver,self.driver)
                self.assertEqual(result.exception.item_count,2)
                self.assertEqual(self.driver.elements['product-1'].value,'48603')
                self.assertEqual(self.driver.elements['quantity-1'].value,'6')
                self.assertEqual(self.driver.elements['product-2'].value,'SECOND')
                self.assertEqual(self.driver.elements['quantity-2'].value,'12')
                self.assertFalse(self.driver.submitted)
                self.assertFalse(self.driver.intent_recorded)
                self.assertFalse(self.driver.closed)
                self.assertTrue(profile_health(self.path,stop_before_save=True)['ready'])

    def test_all_items_profile_prepares_23_items_and_pauses_before_save(self):
        self.profile.update(allow_submit=False,prepare_all_items=True)
        self.profile['verify_steps'].append({'action':'wait','by':'deep_css','selector':PROTHEUS_SUBMIT})
        self.path.write_text(json.dumps(self.profile))
        dialog=Element(self.driver,'draft')
        self.driver.execute_script=lambda script,*args: (
            [dialog] if args and args[0]==ORDER_DIALOG else []
        ) if ".split('>>>')" in script else None
        self.order['items']=[{'target_code':f'P{index:03}', 'qty':index+1} for index in range(1,24)]
        for index in range(2,24):
            for name in ('product','quantity'):
                selector=f'{name}-{index}'
                self.driver.elements[selector]=Element(self.driver,selector)

        executor=SeleniumExecutor(self.path,self.root/'evidence',lambda _:self.driver)
        with self.assertRaises(SubmissionPaused) as result:
            executor.run(self.order,self.stage,stop_before_save=True)

        self.assertEqual(result.exception.item_count,23)
        for index,item in enumerate(self.order['items'],1):
            self.assertEqual(self.driver.elements[f'product-{index}'].value,item['target_code'])
            self.assertEqual(self.driver.elements[f'quantity-{index}'].value,str(item['qty']))
        self.assertFalse(self.driver.submitted)
        self.assertFalse(self.driver.intent_recorded)
        self.assertFalse(self.driver.closed)

    def test_automatic_start_uses_headless_browser_and_keeps_save_blocked(self):
        self.order['items'].append({'target_code':'SECOND','qty':12})
        for name in ('product-2','quantity-2'):
            self.driver.elements[name]=Element(self.driver,name)

        def browser(profile):
            self.assertTrue(profile['headless'])
            self.assertFalse(profile['allow_submit'])
            return self.driver

        executor = SeleniumExecutor(self.path, self.root/'evidence', browser)
        with self.assertRaises(SubmissionPaused) as result:
            executor.run(self.order, self.stage, stop_before_save=True, unattended=True)
        self.assertIs(result.exception.driver, self.driver)
        self.assertIsNotNone(result.exception.evidence)
        self.assertEqual(self.driver.elements['product-1'].value, '48603')
        self.assertEqual(self.driver.elements['product-2'].value, 'SECOND')
        self.assertEqual(result.exception.item_count, 2)
        self.assertFalse(self.driver.submitted)
        self.assertFalse(self.driver.intent_recorded)

    def test_profile_with_seller_login_requires_its_own_credentials(self):
        self.profile['login_steps'] = [
            {'action': 'fill', 'by': 'id', 'selector': 'seller-username', 'value': '{{seller_username}}'},
            {'action': 'fill', 'by': 'id', 'selector': 'seller-password', 'value': '{{seller_password}}'},
        ]
        self.path.write_text(json.dumps(self.profile))
        missing = {'username': 'usuario-teste', 'password': 'senha-da-primeira-etapa',
                   'seller_username': '', 'seller_password': ''}
        health = profile_health(self.path, stop_before_save=True, credentials=missing)
        self.assertFalse(health['ready'])
        self.assertIn('Informe a senha do vendedor no Piloto de Pedidos.', health['issues'])
        executor = SeleniumExecutor(self.path, self.root/'evidence', credentials=missing,
                                    driver_factory=lambda _: self.fail('O navegador não deve abrir sem a segunda senha.'))
        with self.assertRaisesRegex(ProfileError, 'senha do vendedor'):
            executor.run(self.order, self.stage, stop_before_save=True)

    def test_robo_recebe_dados_do_cabecalho_e_linha_sem_gravar(self):
        self.order['items'][0]['dados_origem'] = {'documento':{'campos':[
            {'campo':'Telefone','valor':'081999999999'}, {'campo':'Prazo de pagamento','valor':'45/60/75 dd'}]},
            'campos':[{'campo':'NCM','valor':'3304.99.90'}]}
        self.profile['prepare_steps'][0]['value'] = '{{client_code}} | {{telefone_cliente}} | {{prazo_pagamento}}'
        self.profile['item_steps'][0]['value'] = '{{target_code}} | {{planilha_ncm}}'
        self.profile['verify_steps'] = []
        self.path.write_text(json.dumps(self.profile))
        with self.assertRaises(SubmissionPaused):
            SeleniumExecutor(self.path,self.root/'evidence',lambda p:self.driver).run(self.order,self.stage,stop_before_save=True)
        self.assertEqual(self.driver.elements['client'].value,'000001 | 081999999999 | 45/60/75 dd')
        self.assertEqual(self.driver.elements['product-1'].value,'48603 | 3304.99.90')
        self.assertFalse(self.driver.submitted)
        self.assertFalse(self.driver.intent_recorded)
        self.assertFalse(self.driver.closed)
        self.assertTrue(profile_health(self.path,stop_before_save=True)['ready'])

    def test_preview_blocks_save_even_if_profile_puts_it_in_preparation(self):
        self.profile['prepare_steps']=[{'action':'click','by':'id','selector':'save'}]
        self.path.write_text(json.dumps(self.profile))
        with self.assertRaises(ProfileError):
            SeleniumExecutor(self.path,self.root/'evidence',lambda p:self.driver).run(self.order,self.stage,stop_before_save=True)
        self.assertFalse(self.driver.submitted)
        self.assertTrue(self.driver.closed)

    def test_preview_blocks_enter_and_non_reading_verification_steps(self):
        for key,steps in [
            ('prepare_steps',[{'action':'keys','by':'id','selector':'save','value':'ENTER'}]),
            ('verify_steps',[{'action':'click','by':'id','selector':'save'}]),
        ]:
            with self.subTest(group=key):
                original=self.profile[key]
                self.profile[key]=steps
                self.path.write_text(json.dumps(self.profile))
                with self.assertRaises(ProfileError):
                    SeleniumExecutor(self.path,self.root/'evidence',lambda p:self.driver).run(self.order,self.stage,stop_before_save=True)
                self.assertFalse(self.driver.submitted)
                self.profile[key]=original

    def test_enter_can_confirm_product_fields_without_clicking_save(self):
        self.profile['item_steps'].append({'action':'keys','by':'id','selector':'product-1','value':'ENTER'})
        self.path.write_text(json.dumps(self.profile))
        with self.assertRaises(SubmissionPaused):
            SeleniumExecutor(self.path,self.root/'evidence',lambda p:self.driver).run(self.order,self.stage,stop_before_save=True)
        self.assertFalse(self.driver.submitted)


if __name__=='__main__':unittest.main()
