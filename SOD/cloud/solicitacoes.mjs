import {collection, doc, getDocFromServer, runTransaction, serverTimestamp} from 'firebase/firestore';
import {validOrganizationCode} from './organizacao.mjs';

export const ACCESS_LIMIT = 5;
export const ACCESS_LIMIT_MESSAGE = 'Sua empresa atingiu o limite de 5 acessos. Revogue um acesso para liberar uma vaga.';
export const requestProfiles = ['operador', 'consulta', 'piloto'];
export const accessRequests = (db, code) => collection(db, 'codigos_empresa', code, 'solicitacoes');
const accessRequest = (db, code, uid) => doc(accessRequests(db, code), uid);

export async function readAccessRequest(db, code, uid) {
  if (!validOrganizationCode(code)) return null;
  return (await getDocFromServer(accessRequest(db, code, uid))).data() ?? null;
}

export function requestCompanyAccess(db, code, user) {
  if (!validOrganizationCode(code)) throw Error('Informe o código de 10 dígitos da empresa.');
  const request = accessRequest(db, code, user.uid);
  return runTransaction(db, async tx => {
    const existing = (await tx.get(request)).data();
    if (existing) return existing.status;
    tx.set(request, {email:user.email.toLowerCase(),status:'pendente',criada_em:serverTimestamp()});
    return 'pendente';
  });
}

export async function decideAccessRequest(db, code, uid, actor, role, ref) {
  if (!validOrganizationCode(code) || typeof uid !== 'string' || !/^[^/]{1,128}$/.test(uid) || !actor
      || (role !== null && !requestProfiles.includes(role))) throw Error('Confira a solicitação e o perfil de acesso.');
  return runTransaction(db, async tx => {
    const request = accessRequest(db,code,uid);
    const entry = (await tx.get(request)).data();
    if (entry?.status !== 'pendente') throw Error('Esta solicitação já foi analisada.');
    if (role !== null) {
      const membership = ref('acessos',entry.email);
      const quota = ref('config','convites');
      const [access,count] = await Promise.all([tx.get(membership),tx.get(quota)]);
      if (access.exists()) throw Error('Já existe acesso para este e-mail. Confira a lista da equipe.');
      const total = count.data()?.total ?? 0;
      if (total >= ACCESS_LIMIT) throw Error(ACCESS_LIMIT_MESSAGE);
      tx.set(membership,{perfil:role,usuario_id:uid});
      tx.set(quota,{total:total+1,email:entry.email,acao:'adicionar'});
    }
    tx.update(request,{status:role === null ? 'recusada' : 'aprovada',decidida_em:serverTimestamp(),decidida_por:actor});
  });
}
