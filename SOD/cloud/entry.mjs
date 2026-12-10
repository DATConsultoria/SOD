import {initializeApp} from 'firebase/app';
import {browserLocalPersistence, browserSessionPersistence, createUserWithEmailAndPassword, EmailAuthProvider, getAuth,
  onAuthStateChanged, reauthenticateWithCredential, sendEmailVerification, sendPasswordResetEmail, setPersistence,
  signInWithEmailAndPassword, signOut, verifyBeforeUpdateEmail} from 'firebase/auth';
import {doc, getDocFromServer, getFirestore, onSnapshot, runTransaction} from 'firebase/firestore';
import {CloudApi} from './api.mjs';
import {organizationName} from './business.mjs';
import {assertOrganizationNameAvailable, organizationRef, readEmailCorrection, readPendingOrganization,
  resolveOrganization, saveEmailCorrection, saveOrganizationRecord, savePendingOrganization, validOrganizationCode} from './organizacao.mjs';
import {SupabaseStore} from './supabase-store.mjs';
import {readAccessRequest, requestCompanyAccess} from './solicitacoes.mjs';
import config from './firebase-config.json';

const app = initializeApp(config);
const auth = getAuth(app);
auth.languageCode = 'pt-BR';
const supabase = FLUXO_SUPABASE_CONFIG;
const db = supabase ? null : getFirestore(app);
let adapter;
let generation = 0;
let changingCredentials = false;
let selectedUid;
let rememberOnAccess;
const correctionKey = 'fluxo.cadastro.correcao-email';
const lastCompanyKey = 'fluxo.acesso.empresa';
const rememberedLoginKey = 'fluxo.acesso.lembrado';
const accessRequestKey = 'sod.acesso.solicitacao';
const minimumPasswordLength = 15;
let correctionSession;
try { correctionSession = JSON.parse(sessionStorage.getItem(correctionKey)); } catch {}
let renderWorkspace;
let leaveWorkspace;
let updateWorkspace;
const formRoot = () => document.getElementById('app');
const escapeText = value => String(value || '').replace(/[&<>"']/g, char => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[char]));
const companyCode = () => new URL(location.href).searchParams.get('empresa') || '';
const accessModes = {
  signin:['Entrar','Acesse o painel de pedidos da sua empresa.','Entrar'],
  company:['Cadastrar empresa','Use um e-mail ao qual você tem acesso para criar a conta administradora.','Cadastrar empresa'],
  invite:['Criar conta com convite','Use o código da empresa e o mesmo e-mail que o administrador autorizou.','Criar conta'],
  request:['Solicitar acesso','Crie sua conta com o código da empresa. O acesso depende da aprovação da equipe.','Criar conta e solicitar acesso'],
  'request-signin':['Solicitar acesso','Entre com sua conta e informe o código da empresa.','Entrar e solicitar acesso'],
  signup:['Crie sua conta','Confirme seu e-mail para acessar o salesorderdesk.','Criar conta'],
  reset:['Redefina sua senha','Enviaremos um link de recuperação para a sua caixa de entrada.','Enviar link'],
  recover:['Recuperar código','Entre com seu e-mail e senha para continuar o cadastro ou consultar o código da sua empresa.','Recuperar código'],
};

function setCompany(value) {
  const url = new URL(location.href);
  if (value) url.searchParams.set('empresa', value);
  else url.searchParams.delete('empresa');
  history.replaceState(null, '', url);
}

function accessError(message) {
  const error = Error(message);
  error.code = 'company-access';
  return error;
}

async function selectWorkspace(user) {
  if (supabase) return {empresa:user.uid, perfil:'administrador'};
  const code = companyCode();
  if (!validOrganizationCode(code)) throw accessError('Informe o código de 10 dígitos da empresa.');
  let empresa;
  try { empresa = await resolveOrganization(db, code); }
  catch (error) {
    if (error.code !== 'permission-denied') throw error;
  }
  if (!empresa) throw accessError('Confira o código e confirme com o administrador se seu e-mail foi autorizado.');
  if (empresa === user.uid) return {empresa, perfil:'administrador'};
  const membership = doc(db, 'users', empresa, 'acessos', user.email.toLowerCase());
  const check = snapshot => {
    const access = snapshot.data();
    if (!access || (access.usuario_id && access.usuario_id !== user.uid)) {
      throw accessError('O acesso desta conta à empresa não foi autorizado. Confira com o administrador.');
    }
    if (access.perfil === 'piloto') throw accessError('Use esta conta na janela do Piloto de Pedidos no computador da empresa.');
    if (!['administrador','operador','consulta'].includes(access.perfil)) throw accessError('O perfil de acesso à empresa é inválido.');
    return access;
  };
  const access = check(await getDocFromServer(membership));
  const perfil = access.usuario_id ? access.perfil : await runTransaction(db, async transaction => {
    const current = check(await transaction.get(membership));
    if (!current.usuario_id) transaction.update(membership, {usuario_id:user.uid});
    return current.perfil;
  });
  return {empresa, perfil, membership};
}

const errors = {
  'auth/invalid-credential':'E-mail ou senha inválidos.', 'auth/user-disabled':'Este acesso está desativado.',
  'auth/weak-password':`Escolha uma senha com pelo menos ${minimumPasswordLength} caracteres.`,
  'auth/password-does-not-meet-requirements':`Escolha uma senha com pelo menos ${minimumPasswordLength} caracteres.`,
  'auth/email-already-in-use':'Já existe uma conta para este e-mail. Use “Recuperar código” para continuar um cadastro ou entre com o código da empresa.',
  'auth/invalid-email':'Confira o endereço de e-mail.', 'auth/network-request-failed':'Confira a conexão e tente novamente.',
  'auth/wrong-password':'Confira a senha que você usou no cadastro.',
  'auth/too-many-requests':'Muitas tentativas. Aguarde um pouco e tente novamente.',
  'auth/operation-not-allowed':'O login por e-mail precisa estar ativo no Firebase.'
};

function authMessage(error, fallback) {
  return errors[error.code] || (error.code?.startsWith('company-') ? error.message : fallback);
}

function rememberCorrection(value) {
  correctionSession = value;
  try {
    if (value) sessionStorage.setItem(correctionKey, JSON.stringify(value));
    else sessionStorage.removeItem(correctionKey);
  } catch {}
}

function correctedEmail(user) {
  return correctionSession?.uid === user.uid ? correctionSession.email : '';
}

function rememberedLogin() {
  try {
    const saved = JSON.parse(localStorage.getItem(rememberedLoginKey));
    if (typeof saved?.email === 'string' && saved.email) return saved;
  } catch {}
  return null;
}

function rememberWorkspace(user, code) {
  try {
    const empresa = db && validOrganizationCode(code) ? code : '';
    if (empresa) localStorage.setItem(lastCompanyKey, JSON.stringify({uid:user.uid, code:empresa}));
    if (rememberOnAccess === true || (rememberOnAccess === undefined && rememberedLogin()?.uid === user.uid)) {
      localStorage.setItem(rememberedLoginKey, JSON.stringify({uid:user.uid, email:user.email, code:empresa}));
    } else if (rememberOnAccess === false) {
      localStorage.removeItem(rememberedLoginKey);
    }
  } catch {}
}

function rememberedCompany(user) {
  try {
    const last = JSON.parse(localStorage.getItem(lastCompanyKey));
    if (last?.uid === user.uid && validOrganizationCode(last.code)) return last.code;
  } catch {}
  return '';
}

function selectAccount(user) {
  if (auth.currentUser?.uid !== user.uid) return false;
  selectedUid = user.uid;
  if (correctionSession?.uid && correctionSession.uid !== user.uid) rememberCorrection(undefined);
  return true;
}

async function useAccount(user, refresh = false) {
  if (selectAccount(user)) await resumeAccess(user, ++generation, refresh);
}

function rememberAccessRequest(user, code) {
  try {
    if (code) sessionStorage.setItem(accessRequestKey, JSON.stringify({uid:user.uid,code}));
    else sessionStorage.removeItem(accessRequestKey);
  } catch {}
}

function pendingAccessRequest(user, code) {
  try {
    const saved = JSON.parse(sessionStorage.getItem(accessRequestKey));
    return saved?.uid === user.uid && saved.code === code;
  } catch { return false; }
}

async function signIn(email, password, remember, askAccess = false) {
  changingCredentials = true;
  try {
    await setPersistence(auth, remember ? browserLocalPersistence : browserSessionPersistence);
    const {user} = await signInWithEmailAndPassword(auth, email, password);
    if (askAccess) rememberAccessRequest(user, companyCode());
    rememberOnAccess = remember;
    await useAccount(user);
  } finally { changingCredentials = false; }
}

const accessBrand = '<div class="brand"><img src="/assets/sod-mark.png" class="brand-mark" width="32" height="32" alt=""><span title="SALESORDERDESK">SOD</span></div>';

function authPage(title, description, fields, button, links = '', {verification = false, headerAction = ''} = {}) {
  formRoot().innerHTML = `
    <div class="access-layout">
      <header class="access-masthead"><div class="access-masthead-inner">${accessBrand}</div></header>
      <main class="access-main${verification?' access-main--verification':''}" aria-labelledby="access-title">
        <div class="access-card${verification?' access-card--verification':''}">
          <div class="access-body">
            <div class="access-title-row"><h1 id="access-title" tabindex="-1">${title}</h1>${headerAction}</div>
            <p class="access-description">${description}</p>
            <form id="access-form">${fields}<button class="btn btn-primary" type="submit">${button}</button></form>
            <div id="access-result" role="status" aria-live="polite"></div>
          </div>
          ${links}
        </div>
      </main>
    </div>`;
}

function message(text, error = false) {
  const result = document.getElementById('access-result');
  if (!result) return;
  result.textContent = text;
  result.classList.toggle('error', error);
}

function codeField(code='', required = true, withRecovery = false) {
  return `<div class="field"><div class="access-field-heading"><label for="access-company">Código da empresa</label>${withRecovery?'<button type="button" class="access-help" id="access-recover">Recuperar código</button>':''}</div>
    <input id="access-company" name="empresa" value="${escapeText(validOrganizationCode(code)?code:'')}" type="text" inputmode="numeric"
      pattern="[1-9][0-9]{9}" maxlength="10" autocomplete="off" aria-describedby="company-entry-hint" ${required?'required':''}>
    <small id="company-entry-hint">Informe os 10 dígitos fornecidos pela empresa.</small></div>`;
}

function codeReceipt(code) {
  return `<div class="field"><label for="registered-company-code">Código da empresa</label>
    <div class="company-code-receipt"><input id="registered-company-code" value="${escapeText(code)}" type="text" readonly>
      <button class="btn" id="copy-company-code" type="button">Copiar</button></div>
    <small>Guarde este código para acessar a operação no salesorderdesk.</small></div>`;
}

function bindCodeCopy(code) {
  document.getElementById('copy-company-code')?.addEventListener('click', async () => {
    try {
      await navigator.clipboard.writeText(code);
      message('Código da empresa copiado.');
    } catch {
      const field = document.getElementById('registered-company-code');
      field.focus();
      field.select();
      message('Código selecionado. Use Ctrl+C para copiar.');
    }
  });
}

function emailField(id, address, label = 'E-mail', create = false, autocomplete = 'email') {
  return `<div class="field"><label for="${id}">${label}</label><input id="${id}" name="email" type="email" autocomplete="${autocomplete}" value="${escapeText(address)}" placeholder="voce@empresa.com.br" maxlength="254" ${create?'pattern="[^@\\s]+@[^@\\s]+\\.[^@\\s]+" title="Use um endereço como voce@empresa.com.br."':''} required></div>`;
}

function showEntry() {
  const user = auth.currentUser;
  if (!user) return showLogin('signin', correctionSession?.email || undefined);
  const givenCode = companyCode();
  const code = validOrganizationCode(givenCode) ? givenCode : rememberedCompany(user);
  const fields = `<div class="access-account"><span>E-mail da conta</span><strong id="saved-account-email">${escapeText(user.email)}</strong></div>
    ${supabase?'':codeField(code, false)}`;
  const [title, description, label] = accessModes.signin;
  authPage(title, description, fields, label,
    '<div class="access-links"><button type="button" id="switch-account">Usar outra conta</button><button type="button" id="reset-saved-account">Esqueci minha senha</button>'
      + (supabase ? '' : '<button type="button" id="request-saved-account">Solicitar acesso</button>') + '</div>');

  function switchForm(mode, address = '') {
    showLogin(mode, address);
    document.getElementById('access-email').focus();
  }
  document.getElementById('switch-account').addEventListener('click', () => switchForm('signin'));
  document.getElementById('reset-saved-account').addEventListener('click', () => switchForm('reset', user.email));
  document.getElementById('request-saved-account')?.addEventListener('click', () => {
    const enteredCode = new FormData(document.getElementById('access-form')).get('empresa');
    if (!validOrganizationCode(enteredCode)) {
      document.getElementById('access-company')?.focus();
      return message('Informe o código de 10 dígitos da empresa.', true);
    }
    setCompany(enteredCode);
    rememberAccessRequest(user, enteredCode);
    return withAccessControls(document.querySelector('.access-card'), () => useAccount(user, true));
  });
  const form = document.getElementById('access-form');
  form.addEventListener('submit', event => {
    event.preventDefault();
    if (event.submitter?.disabled) return;
    const enteredCode = new FormData(form).get('empresa');
    if (!supabase) setCompany(enteredCode || rememberedCompany(user) || givenCode);
    withAccessControls(form.closest('.access-card'), () => useAccount(user, true));
  });
}

function showLogin(mode = 'signin', address = undefined) {
  const createCompany = mode === 'company';
  const joinCompany = mode === 'invite';
  const askAccess = mode === 'request' || mode === 'request-signin';
  const create = createCompany || joinCompany || mode === 'request' || mode === 'signup';
  const reset = mode === 'reset';
  const usesCode = !supabase && (mode === 'signin' || joinCompany || askAccess);
  const saved = mode === 'signin' && !auth.currentUser ? rememberedLogin() : null;
  const savedAccount = saved && (address === undefined || address.trim().toLowerCase() === saved.email.toLowerCase());
  const code = companyCode() || (savedAccount ? saved.code : '');
  const fields = `
    ${createCompany?'<div class="field"><label for="access-organization">Nome da empresa</label><input id="access-organization" name="nome" type="text" autocomplete="organization" placeholder="Ex.: Distribuidora Aurora" minlength="2" maxlength="100" aria-describedby="company-code-hint" required><small id="company-code-hint">O código de 10 dígitos é gerado após a confirmação do e-mail.</small></div>':''}
    ${emailField('access-email', address ?? saved?.email, 'E-mail', create, reset?'email':'username')}
    ${reset?'':`<div class="field"><div class="access-field-heading"><label for="access-password">Senha</label>${mode==='signin'?'<button type="button" class="access-help" id="access-reset">Esqueci minha senha</button>':''}</div><div class="password-control">
      <input id="access-password" name="password" type="password" autocomplete="${create?'new-password':'current-password'}" ${create?`minlength="${minimumPasswordLength}" aria-describedby="password-hint"`:''} required>
      <button type="button" id="toggle-password" aria-controls="access-password">Mostrar</button>
    </div>${create?`<small id="password-hint">Use uma senha única com pelo menos ${minimumPasswordLength} caracteres.</small>`:''}</div>`}
    ${usesCode?codeField(code,true,mode==='signin'):''}
    ${mode==='signin'?`<label class="access-remember"><input id="access-remember" type="checkbox" name="remember"${savedAccount?' checked':''}>Lembrar de mim</label>`:''}`;
  const links = mode === 'signin'
    ? (!auth.currentUser && correctionSession?.email ? '<div class="access-links"><button type="button" id="resume-correction">Continuar cadastro</button></div>' : '') + (supabase
      ? '<div class="access-links"><button type="button" id="access-signup">Criar conta</button></div>'
      : '<section class="access-register" aria-labelledby="first-access-title"><h2 id="first-access-title">Primeiro acesso</h2><div><button type="button" class="btn" id="access-request-company">Solicitar acesso</button><button type="button" class="btn" id="access-register-company">Cadastrar empresa</button><button type="button" class="btn" id="access-join-company">Criar conta com convite</button></div></section>')
    : '<div class="access-links"><button type="button" id="access-login">'
      + (joinCompany ? 'Já tenho conta' : 'Voltar para entrar') + '</button>'
      + (mode === 'request' ? '<button type="button" id="request-signin">Já tenho conta</button>' : '')
      + (createCompany ? '<button type="button" id="access-recover">Já comecei o cadastro</button>' : '') + '</div>';
  const [title, description, label] = accessModes[mode];
  authPage(title, description, fields, label, links);
  const selectMode = (button, nextMode) => {
    document.getElementById(button)?.addEventListener('click', () => {
      if (document.querySelector('#access-form [type="submit"]').disabled) return;
      const code = document.getElementById('access-company')?.value;
      if (['signin','invite','request','request-signin'].includes(nextMode) && validOrganizationCode(code)) setCompany(code);
      showLogin(nextMode, document.getElementById('access-email').value);
      document.querySelector('.access-card h1').focus();
    });
  };
  selectMode('access-login', 'signin');
  selectMode('access-reset', 'reset');
  selectMode('access-signup', 'signup');
  selectMode('access-register-company', 'company');
  selectMode('access-join-company', 'invite');
  selectMode('access-request-company', 'request');
  selectMode('request-signin', 'request-signin');
  selectMode('access-recover', 'recover');
  document.getElementById('resume-correction')?.addEventListener('click', () => {
    if (document.querySelector('#access-form [type="submit"]').disabled) return;
    resumeEmailConfirmation(correctionSession);
  });
  if (usesCode && companyCode() && !validOrganizationCode(companyCode())) {
    message('Este link usa o código anterior. Peça à empresa o código numérico ou recupere o código se você for o administrador.', true);
  }
  document.getElementById('toggle-password')?.addEventListener('click', event => {
    const password = document.getElementById('access-password');
    const show = password.type === 'password';
    password.type = show ? 'text' : 'password';
    event.currentTarget.textContent = show ? 'Ocultar' : 'Mostrar';
  });
  document.getElementById('access-form').addEventListener('submit', async event => {
    event.preventDefault();
    const button = event.submitter;
    const data = new FormData(event.currentTarget);
    const email = String(data.get('email')).trim();
    const password = String(data.get('password') || '');
    const label = button.textContent;
    button.disabled = true;
    button.textContent = 'Aguarde…';
    message('');
    try {
      if (usesCode) {
        const empresa = String(data.get('empresa') || '').trim();
        if (!validOrganizationCode(empresa)) throw accessError('Informe o código de 10 dígitos da empresa.');
        setCompany(empresa);
      }
      if (create) {
        if (password.length < minimumPasswordLength) throw accessError(errors['auth/weak-password']);
        let nome = '';
        if (createCompany) {
          try { nome = organizationName(data.get('nome')); }
          catch (error) { throw accessError(error.message); }
          await assertOrganizationNameAvailable(db, nome);
          setCompany('');
        }
        changingCredentials = true;
        await setPersistence(auth, browserSessionPersistence);
        const {user} = await createUserWithEmailAndPassword(auth, email, password);
        if (!selectAccount(user)) return;
        if (askAccess) rememberAccessRequest(user, companyCode());
        let saved = true;
        if (createCompany) {
          try { await savePendingOrganization(db, user.uid, nome); }
          catch { saved = false; }
        }
        let sent = false;
        try { await sendEmailVerification(user); sent = true; } catch {}
        const info = sent ? 'Link de confirmação solicitado.'
          : 'Não foi possível solicitar o link agora. Use “Reenviar link” para tentar novamente.';
        showVerification(user, {info, infoError:!sent, pendingName:saved ? undefined : nome});
        document.getElementById('access-title').focus({preventScroll:true});
      } else if (reset) {
        await sendPasswordResetEmail(auth, email);
        message('Se houver uma conta para este e-mail, você receberá um link de recuperação.');
      } else {
        if (mode === 'recover') setCompany('');
        await signIn(email, password, mode === 'signin' ? data.has('remember') : undefined, askAccess);
      }
    } catch (error) {
      if (mode === 'request' && error.code === 'auth/email-already-in-use') {
        showLogin('request-signin', email);
        message('Use a senha da sua conta para enviar a solicitação.');
        document.getElementById('access-password').focus();
        return;
      }
      if (joinCompany && error.code === 'auth/email-already-in-use') {
        showLogin('signin', email);
        message('Este e-mail já tem uma conta. Entre com a senha cadastrada para acessar a empresa.');
        document.getElementById('access-password').focus();
        return;
      }
      message(authMessage(error, 'Não foi possível concluir o acesso. Tente novamente.'), true);
    } finally {
      changingCredentials = false;
      button.disabled = false;
      button.textContent = label;
    }
  });
}

async function withAccessControls(card, action) {
  const buttons = card.querySelectorAll('button');
  buttons.forEach(button => { button.disabled = true; });
  try { await action(); }
  finally { buttons.forEach(button => { button.disabled = false; }); }
}

function requestVerification(user, email) {
  return email.toLowerCase() === user.email.toLowerCase() ? sendEmailVerification(user) : verifyBeforeUpdateEmail(user, email);
}

async function activeCorrection(user) {
  const email = db ? await readEmailCorrection(db, user.uid) : correctedEmail(user);
  if (auth.currentUser?.uid !== user.uid) return '';
  if (email) rememberCorrection({uid:user.uid, email});
  else if (correctedEmail(user)) rememberCorrection(undefined);
  return email;
}

async function completeVerification(user, email, pendingName) {
  if (auth.currentUser?.uid !== user.uid || !user.emailVerified || (email && user.email.toLowerCase() !== email)) return false;
  if (email) rememberCorrection(undefined);
  await enterVerifiedSession(user, pendingName);
  return true;
}

function showVerification(user, {info = '', infoError = false, pendingName, correction = correctedEmail(user)} = {}) {
  const address = correction || user.email;
  authPage('Confirme seu e-mail', 'Abra o link na caixa de entrada e volte aqui para continuar o cadastro.',
    `<div class="verification-address"><span class="verification-mail-icon" aria-hidden="true"></span>
      <div><span>E-mail do cadastro</span><strong>${escapeText(address)}</strong></div></div>`,
    'Já confirmei meu e-mail',
    `<div class="verification-actions">
      <button class="btn" type="button" id="send-verification">Reenviar link</button>
      <button class="btn" type="button" id="change-verification-email">Corrigir e-mail</button>
    </div>`,
    {verification:true, headerAction:'<button class="btn verification-exit" type="button" id="leave-verification">Sair</button>'});
  if (info) message(info, infoError);
  const form = document.getElementById('access-form');
  const card = form.closest('.access-card');
  form.addEventListener('submit', event => {
    event.preventDefault();
    withAccessControls(card, async () => {
      message('Verificando a confirmação…');
      try {
        await user.reload();
        await user.getIdToken(true);
        const email = await activeCorrection(user);
        if (await completeVerification(user, email, pendingName)) return;
        const text = 'O e-mail ainda não foi confirmado. Confira o endereço e a pasta de spam.';
        if ((email || user.email) !== address) showVerification(user, {pendingName, correction:email});
        message(text, true);
      } catch (error) {
        if (card.isConnected) message(authMessage(error, 'Não foi possível verificar a confirmação. Tente novamente.'), true);
      }
    });
  });
  document.getElementById('send-verification').addEventListener('click', () => {
    withAccessControls(card, async () => {
      message('Solicitando um novo link…');
      let email = correction;
      try {
        email = await activeCorrection(user);
        await requestVerification(user, email || user.email);
        if (card.isConnected) {
          showVerification(user, {pendingName, correction:email, info:'Novo link solicitado. Confira também a pasta de spam.'});
          document.getElementById('send-verification').focus({preventScroll:true});
        }
      } catch (error) {
        if (!card.isConnected) return;
        if (error.code === 'auth/requires-recent-login') showEmailCorrection(user, pendingName, email || user.email, true);
        else message(authMessage(error, 'Não foi possível solicitar o link agora.'), true);
      }
    });
  });
  document.getElementById('change-verification-email').addEventListener('click', () => showEmailCorrection(user, pendingName, address));
  document.getElementById('leave-verification').addEventListener('click', () => {
    rememberCorrection(undefined);
    signOut(auth);
  });
}

function showEmailCorrection(user, pendingName, address, reauthenticate = false) {
  authPage('Confirme seu e-mail', 'Informe o endereço correto para solicitar um novo link.',
    emailField('corrected-email', address, 'Novo e-mail', true)
      + (reauthenticate ? '<div class="field"><label for="correction-password">Senha do cadastro</label><input id="correction-password" name="password" type="password" autocomplete="current-password" required></div>' : ''),
    'Solicitar confirmação', '<div class="verification-actions verification-actions--single"><button class="btn" type="button" id="cancel-email-correction">Voltar à confirmação</button></div>',
    {verification:true});
  const form = document.getElementById('access-form');
  const field = document.getElementById(reauthenticate ? 'correction-password' : 'corrected-email');
  field.focus();
  if (!reauthenticate) field.select();
  document.getElementById('cancel-email-correction').addEventListener('click', () => {
    showVerification(user, {pendingName});
    document.getElementById('change-verification-email').focus();
  });
  form.addEventListener('submit', event => {
    event.preventDefault();
    const data = new FormData(form);
    const email = String(data.get('email')).trim().toLowerCase();
    const card = form.closest('.access-card');
    withAccessControls(card, async () => {
      message('');
      try {
        if (reauthenticate) await reauthenticateWithCredential(user, EmailAuthProvider.credential(user.email, String(data.get('password'))));
        if (pendingName && db) await savePendingOrganization(db, user.uid, pendingName);
        const correction = email !== user.email.toLowerCase() || correctedEmail(user) ? email : '';
        if (correction) {
          if (db) await saveEmailCorrection(db, user.uid, correction);
          rememberCorrection({uid:user.uid, email:correction});
        }
        await requestVerification(user, email);
        if (!card.isConnected) return;
        showVerification(user, {pendingName, correction, info:'Link solicitado para o endereço informado.'});
        document.querySelector('.access-card h1').focus();
      } catch (error) {
        if (!card.isConnected) return;
        if (error.code === 'auth/requires-recent-login' && !reauthenticate) showEmailCorrection(user, pendingName, email, true);
        else if (error.code === 'auth/email-already-in-use') message('Este endereço já está em uso. Informe outro e-mail.', true);
        else message(authMessage(error, 'Não foi possível solicitar o link. Tente novamente.'), true);
      }
    });
  });
}

function resumeEmailConfirmation(correction) {
  authPage('Continuar cadastro', 'Se você já abriu o link de confirmação, use seu novo e-mail e a senha do cadastro para continuar.',
    emailField('access-email', correction.email, 'E-mail', false, 'username')
      + '<div class="field"><label for="resume-password">Senha do cadastro</label><input id="resume-password" name="password" type="password" autocomplete="current-password" required></div>',
    'Continuar cadastro', '<div class="access-links"><button type="button" id="return-to-login">Voltar para entrar</button></div>');
  const form = document.getElementById('access-form');
  document.getElementById('return-to-login').addEventListener('click', () => {
    rememberCorrection(undefined);
    showLogin();
  });
  form.addEventListener('submit', event => {
    event.preventDefault();
    const data = new FormData(form);
    withAccessControls(form.closest('.access-card'), async () => {
      try { await signIn(String(data.get('email')).trim(), String(data.get('password'))); }
      catch (error) {
        if (form.isConnected) message(authMessage(error, 'Não foi possível retomar o cadastro. Confira a confirmação e tente novamente.'), true);
      }
    });
  });
}

const accessExit = '<div class="access-links"><button type="button" id="leave-workspace">Sair da conta</button></div>';
const bindAccessExit = () => document.getElementById('leave-workspace').addEventListener('click', () => signOut(auth));

function showRecoveredCode(user, organization) {
  authPage('Código da empresa', 'Use este código para acessar a sua operação.', codeReceipt(organization.codigo), 'Entrar na empresa', accessExit);
  bindCodeCopy(organization.codigo);
  bindAccessExit();
  document.getElementById('access-form').addEventListener('submit', event => {
    event.preventDefault();
    setCompany(organization.codigo);
    openWorkspace(user);
  });
}

async function recoverCompanyCode(user, pendingName) {
  const revision = ++generation;
  formRoot().innerHTML = '<div class="boot" role="status">Buscando o código da empresa…</div>';
  try {
    const nome = pendingName || await readPendingOrganization(db, user.uid);
    if (revision !== generation) return;
    let organization;
    let nameIssue;
    try { organization = await saveOrganizationRecord(db, user.uid, nome); }
    catch (error) {
      if (!['company-name-taken', 'company-name-invalid'].includes(error.code)) throw error;
      nameIssue = error.message;
    }
    if (revision !== generation) return;
    if (organization) {
      setCompany(organization.codigo);
      return showRecoveredCode(user, organization);
    }
    authPage('Concluir cadastro da empresa', 'Informe o nome da empresa que você administra. Se você recebeu um convite, use o código informado pelo administrador.',
      `<div class="field"><label for="recover-company-name">Nome da empresa</label><input name="nome" id="recover-company-name" value="${escapeText(nome)}" type="text" autocomplete="organization" minlength="2" maxlength="100" required></div>`,
      'Gerar código', '<div class="access-links"><button type="button" id="use-invitation">Usar código de convite</button><button type="button" id="leave-workspace">Sair da conta</button></div>');
    bindAccessExit();
    document.getElementById('use-invitation').addEventListener('click', () => {
      if (document.querySelector('#access-form [type="submit"]').disabled) return;
      showCompanyCodeEntry(user, 'Informe o código que o administrador compartilhou com você.');
      document.getElementById('access-company').focus();
    });
    if (nameIssue) message(nameIssue, true);
    document.getElementById('access-form').addEventListener('submit', async event => {
      event.preventDefault();
      const button = event.submitter;
      button.disabled = true;
      try {
        let nome;
        try { nome = organizationName(new FormData(event.currentTarget).get('nome')); }
        catch (error) { throw accessError(error.message); }
        const result = await saveOrganizationRecord(db, user.uid, nome);
        if (revision === generation) {
          setCompany(result.codigo);
          showRecoveredCode(user, result);
        }
      } catch (error) {
        if (revision === generation) message(authMessage(error, 'Não foi possível gerar o código. Tente novamente.'),true);
      } finally { button.disabled = false; }
    });
  } catch {
    if (revision !== generation) return;
    authPage('Recuperar código', 'Confira sua conexão e tente novamente.', '', 'Tentar novamente', accessExit);
    bindAccessExit();
    document.getElementById('access-form').addEventListener('submit', event => {
      event.preventDefault();
      recoverCompanyCode(user, pendingName);
    });
  }
}

function showCompanyCodeEntry(user, description) {
  authPage('Código da empresa', escapeText(description), codeField(companyCode()), 'Entrar na empresa',
    '<div class="access-links"><button type="button" id="recover-own-code">Recuperar meu código</button><button type="button" id="leave-workspace">Sair da conta</button></div>');
  bindAccessExit();
  document.getElementById('recover-own-code').addEventListener('click', () => recoverCompanyCode(user));
  document.getElementById('access-form').addEventListener('submit', event => {
    event.preventDefault();
    const code = String(new FormData(event.currentTarget).get('empresa'));
    if (!validOrganizationCode(code)) return message('Informe o código de 10 dígitos da empresa.', true);
    setCompany(code);
    openWorkspace(user);
  });
}

function enterVerifiedSession(user, pendingName) {
  const code = companyCode();
  if (supabase || validOrganizationCode(code)) return openWorkspace(user);
  if (!code || code === user.uid) return recoverCompanyCode(user, pendingName);
  showCompanyCodeEntry(user, 'Este link usa o código anterior. Peça à empresa o novo código de 10 dígitos.');
}

function showRequestStatus(user, status, retry = false) {
  const pending = status === 'pendente';
  const code = companyCode();
  const title = retry ? 'Solicitar acesso' : pending ? 'Solicitação enviada' : 'Solicitação recusada';
  const description = retry ? 'Confira o código da empresa e tente novamente.'
    : pending ? 'A equipe da empresa precisa aprovar sua solicitação.' : 'Fale com o administrador da empresa se ainda precisar de acesso.';
  authPage(title, description, codeField(code), retry ? 'Enviar solicitação' : 'Verificar acesso', accessExit);
  bindAccessExit();
  document.getElementById('access-form').addEventListener('submit', event => {
    event.preventDefault();
    const chosen = new FormData(event.currentTarget).get('empresa');
    if (!validOrganizationCode(chosen)) return message('Informe o código de 10 dígitos da empresa.', true);
    setCompany(chosen);
    if (retry || chosen !== code) rememberAccessRequest(user, chosen);
    return openWorkspace(user);
  });
}

async function openWorkspace(user) {
  const revision = ++generation;
  const code = companyCode();
  adapter?.close();
  adapter = undefined;
  let connection;
  formRoot().innerHTML = '<div class="boot" role="status">Abrindo sua central de pedidos…</div>';
  let timeout;
  try {
    const deadline = new Promise((_, reject) => {
      timeout = setTimeout(() => reject(Error('A conexão demorou para responder.')), 15000);
    });
    const scope = await Promise.race([selectWorkspace(user), deadline]);
    if (revision !== generation) return;
    if (pendingAccessRequest(user,code)) rememberAccessRequest(user,'');
    connection = new CloudApi(db, scope.empresa, supabase ? new SupabaseStore(supabase, user) : null,
      scope.perfil, user.uid);
    adapter = connection;
    if (scope.membership) {
      const reset = () => {
        if (revision !== generation) return;
        leaveWorkspace();
        openWorkspace(user);
      };
      connection.unsubscribers.push(onSnapshot(scope.membership, {includeMetadataChanges:true}, snapshot => {
        if (snapshot.metadata.fromCache) return;
        const access = snapshot.data();
        if (access?.usuario_id !== user.uid || access?.perfil !== scope.perfil) reset();
      }, reset));
    }
    await Promise.race([connection.start(() => {
      if (revision === generation) updateWorkspace();
    }), deadline]);
    if (revision === generation) {
      await renderWorkspace();
      if (revision === generation) rememberWorkspace(user, code);
    }
  } catch (error) {
    if (revision === generation) {
      connection?.close();
      adapter = undefined;
      if (error.code === 'company-access') {
        const requested = pendingAccessRequest(user,code);
        if (validOrganizationCode(code)) {
          try {
            const status = requested ? await requestCompanyAccess(db,code,user)
              : (await readAccessRequest(db,code,user.uid))?.status;
            if (revision !== generation) return;
            if (requested) rememberAccessRequest(user,'');
            if (['pendente','recusada'].includes(status)) return showRequestStatus(user,status);
          } catch {
            if (revision !== generation) return;
            if (requested) return showRequestStatus(user,'',true);
          }
        }
        const own = await getDocFromServer(organizationRef(db, user.uid)).then(snapshot => snapshot.data()).catch(() => null);
        if (revision !== generation) return;
        if (own && !own.nome_chave && own.codigo === companyCode()) {
          setCompany('');
          return recoverCompanyCode(user);
        }
        showCompanyCodeEntry(user, error.message);
        return;
      }
      const description = error.code === 'permission-denied' ? 'Confira se seu e-mail está confirmado e se tem acesso à empresa.' : 'Confira a conexão e tente novamente.';
      const links = '<div class="access-links"><button type="button" id="leave-workspace">Sair da conta</button>' + (companyCode() ? '<button type="button" id="own-workspace">Recuperar meu código</button>' : '') + '</div>';
      authPage('Falha ao abrir o painel', description, '', 'Tentar novamente', links);
      document.getElementById('access-form').addEventListener('submit', event => {
        event.preventDefault();
        enterVerifiedSession(user);
      });
      document.getElementById('leave-workspace').addEventListener('click', () => signOut(auth));
      document.getElementById('own-workspace')?.addEventListener('click', () => {
        setCompany('');
        recoverCompanyCode(user);
      });
    }
  } finally { clearTimeout(timeout); }
}

async function resumeAccess(user, revision, refresh = false) {
  formRoot().innerHTML = '<div class="boot" role="status">Verificando cadastro…</div>';
  try {
    if (refresh) {
      await user.reload();
      if (user.emailVerified) await user.getIdToken(true);
    }
    const email = await activeCorrection(user);
    if (generation !== revision) return;
    if (refresh && db && user.emailVerified && !companyCode()) {
      const own = (await getDocFromServer(organizationRef(db, user.uid))).data();
      if (generation !== revision) return;
      if (own?.nome_chave && validOrganizationCode(own.codigo)) setCompany(own.codigo);
    }
    if (!await completeVerification(user, email) && generation === revision) showVerification(user, {correction:email});
  } catch (error) {
    if (generation !== revision) return;
    authPage('Verificar cadastro', 'Confira a conexão e tente novamente.', '', 'Tentar novamente', accessExit);
    bindAccessExit();
    document.getElementById('access-form').addEventListener('submit', event => {
      event.preventDefault();
      resumeAccess(user, revision, refresh);
    });
    message(authMessage(error, 'Não foi possível consultar o cadastro agora.'), true);
  }
}

function resetAccess() {
  generation++;
  selectedUid = undefined;
  rememberOnAccess = undefined;
  adapter?.close();
  adapter = undefined;
  leaveWorkspace();
}

window.nexoCloud = {
  start(render, leave, update) {
    renderWorkspace = render;
    leaveWorkspace = leave;
    updateWorkspace = update;
    onAuthStateChanged(auth, user => {
      if (user && (changingCredentials || user.uid === selectedUid)) return;
      const resumeCorrection = !user && selectedUid && correctionSession?.uid === selectedUid;
      resetAccess();
      if (resumeCorrection) resumeEmailConfirmation(correctionSession);
      else showEntry();
    });
    window.addEventListener('pageshow', event => {
      if (!event.persisted) return;
      resetAccess();
      showEntry();
    });
  },
  api(path, method, data) {
    if (!adapter || !auth.currentUser?.emailVerified) throw Error('Entre para acessar o painel.');
    return adapter.dispatch(path, method, data);
  },
  observeOrder(id, onChange, onError) {
    return adapter?.observeOrder(id, onChange, onError) ?? (() => {});
  },
  exportHistory() { adapter?.exportHistory(); },
  signOut() { return signOut(auth); }
};
