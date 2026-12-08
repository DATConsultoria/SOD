import {doc, getDocFromServer, runTransaction, setDoc} from 'firebase/firestore';
import {organizationName} from './business.mjs';

export const validOrganizationCode = value => /^[1-9][0-9]{9}$/.test(value);
export const organizationRef = (db, uid) => doc(db, 'users', uid, 'empresa', 'cadastro');
const codeRef = (db, code) => doc(db, 'codigos_empresa', code);
const nameRef = (db, key) => doc(db, 'nomes_empresa', key);
const pendingRef = (db, uid) => doc(db, 'users', uid, 'empresa', 'solicitacao');
const correctionRef = (db, uid) => doc(db, 'users', uid, 'empresa', 'correcao_email');
const NAME_TAKEN = 'Esse nome de empresa já está cadastrado. Use outro nome ou peça um convite ao administrador.';

// Keep the same spelling rules in firestore.rules.
export function organizationKey(name) {
  return name.toLowerCase().replace(/\p{M}+/gu, '')
    .replace(/[àáâãäå]/g, 'a').replace(/[èéêë]/g, 'e')
    .replace(/[ìíîï]/g, 'i').replace(/[òóôõö]/g, 'o')
    .replace(/[ùúûü]/g, 'u').replace(/ç/g, 'c').replace(/ñ/g, 'n').replace(/[ýÿ]/g, 'y')
    .replace(/[^\p{L}\p{N}]+/gu, ' ').trim();
}

function companyError(code, message) {
  return Object.assign(Error(message), {code});
}

export async function assertOrganizationNameAvailable(db, name) {
  const key = organizationKey(name);
  if (!key) throw companyError('company-name-invalid', 'Informe um nome de empresa com letras ou números.');
  try {
    await getDocFromServer(nameRef(db, key));
  } catch (error) {
    // Rules expose only availability, with no read access to an occupied name.
    if (error.code === 'permission-denied') throw companyError('company-name-taken', NAME_TAKEN);
    throw error;
  }
}

export async function savePendingOrganization(db, uid, nome) {
  await setDoc(pendingRef(db, uid), {nome});
}

export async function readPendingOrganization(db, uid) {
  const [draft, previous] = await Promise.all([getDocFromServer(pendingRef(db, uid)), getDocFromServer(organizationRef(db, uid))]);
  return previous.data()?.nome_chave ? undefined : draft.data()?.nome ?? previous.data()?.nome;
}

export async function readEmailCorrection(db, uid) {
  return (await getDocFromServer(correctionRef(db, uid))).data()?.email || '';
}

export function saveEmailCorrection(db, uid, email) {
  return setDoc(correctionRef(db, uid), {email});
}

function generateCode() {
  const [first, remaining] = crypto.getRandomValues(new Uint32Array(2));
  return String(1 + first % 9) + String(remaining % 1000000000).padStart(9, '0');
}

export async function resolveOrganization(db, code) {
  if (!validOrganizationCode(code)) return null;
  const snapshot = await getDocFromServer(codeRef(db, code));
  return snapshot.data()?.empresa || null;
}

export async function saveOrganizationRecord(db, uid, inputName) {
  const nome = inputName === undefined ? undefined : organizationName(inputName);
  const record = organizationRef(db, uid);
  for (let attempt = 0; attempt < 5; attempt++) {
    let claimedKey;
    try {
      return await runTransaction(db, async transaction => {
        claimedKey = undefined;
        const previous = (await transaction.get(record)).data();
        const active = previous?.nome_chave && validOrganizationCode(previous.codigo);
        if (active && (nome === undefined || nome === previous.nome)) return previous;
        const savedName = nome ?? previous?.nome;
        if (!savedName) return null;
        const key = organizationKey(savedName);
        if (!key) throw companyError('company-name-invalid', 'Informe um nome de empresa com letras ou números.');
        const codigo = active ? previous.codigo : generateCode();
        const organization = {nome:savedName, codigo, nome_chave:key};
        if (key !== previous?.nome_chave) {
          claimedKey = key;
          transaction.set(nameRef(db, key), {empresa:uid});
          if (previous?.nome_chave) transaction.delete(nameRef(db, previous.nome_chave));
        }
        if (!active) {
          transaction.set(codeRef(db, codigo), {empresa:uid});
          transaction.delete(pendingRef(db, uid));
        }
        transaction.set(record, organization);
        return organization;
      });
    } catch (error) {
      if (error.code !== 'permission-denied') throw error;
      if (claimedKey) {
        const current = (await getDocFromServer(record)).data();
        if (current?.nome_chave !== claimedKey) await assertOrganizationNameAvailable(db, claimedKey);
      }
      if (attempt === 4) throw error;
    }
  }
}
