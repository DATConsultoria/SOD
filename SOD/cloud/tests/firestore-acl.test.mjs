import assert from 'node:assert/strict';
import {randomBytes} from 'node:crypto';
import {after, test} from 'node:test';
import {deleteApp, initializeApp} from 'firebase/app';
import {collection, connectFirestoreEmulator, doc, getDoc, getDocs,
  getFirestore, query, serverTimestamp, setDoc, setLogLevel, updateDoc, where, writeBatch} from 'firebase/firestore/lite';

const address = process.env.SOD_ACL_FIRESTORE;
const project = 'demo-sod-acl';
const apps = [];
setLogLevel('silent');
const suffix = randomBytes(4).toString('hex');
const tenant = `empresa-${suffix}`;
const outsider = `outra-${suffix}`;
const workspace = (group, id, company = tenant) => `users/${company}/${group}/${id}`;
const account = (role, emailVerified = true) => ({
  sub:role === 'titular' ? tenant : `${role}-${suffix}`, email:`${role}-${suffix}@example.test`,
  email_verified:emailVerified
});

function database(identity) {
  const match = /^127\.0\.0\.1:(\d{1,5})$/.exec(address);
  assert.ok(match && Number(match[1]) > 0 && Number(match[1]) <= 65535,
    'Use somente um emulador local em SOD_ACL_FIRESTORE=127.0.0.1:porta.');
  const app = initializeApp({projectId:project}, `acl-${suffix}-${apps.length}`);
  apps.push(app);
  const db = getFirestore(app);
  connectFirestoreEmulator(db, '127.0.0.1', Number(match[1]), identity ? {mockUserToken:identity} : {});
  return db;
}

const deny = action => assert.rejects(action, {code:'permission-denied'});
after(async () => Promise.all(apps.map(deleteApp)));

test('ACL do SOD no Firestore Emulator', {skip:!address, timeout:180000}, async t => {
  const fixtures = database('owner');
  const owner = database(account('titular'));
  const other = database({...account('outra'), sub:outsider});
  const delegate = database(account('delegado'));
  const operator = database(account('operador'));
  const reader = database(account('consulta'));
  const unverified = database(account('operador', false));
  const invitation = database(account('convidado'));
  const applicantIdentity = account('solicitante');
  const applicant = database(applicantIdentity);
  const rejectedIdentity = account('recusado');
  const rejected = database(rejectedIdentity);
  const pilot = database(account('piloto'));

  const settings = workspace('config','settings');
  const quota = workspace('config','convites');
  const membership = role => workspace('acessos', account(role).email);
  const send = (db, path, data) => setDoc(doc(db, path), data);
  const edit = (db, path, data) => updateDoc(doc(db, path), data);
  const get = (db, path) => getDoc(doc(db,path));

  const seed = writeBatch(fixtures);
  for (const company of [tenant, outsider]) {
    seed.set(doc(fixtures, workspace('empresa','cadastro',company)), {nome_chave:company, nome:company, codigo:'1000000001'});
    if (company === tenant) seed.set(doc(fixtures, 'codigos_empresa/1000000001'), {empresa:company});
  }
  seed.set(doc(fixtures, settings), {paused:false});
  for (const [role, profile] of [
    ['delegado','administrador'], ['operador','operador'], ['consulta','consulta'],
    ['piloto','piloto'], ['piloto2','piloto']
  ]) seed.set(doc(fixtures, membership(role)), {perfil:profile, usuario_id:account(role).sub});
  seed.set(doc(fixtures, quota), {total:5, email:account('piloto2').email, acao:'adicionar'});
  seed.set(doc(fixtures, workspace('clients','existente')), {name:'Cliente de teste'});
  seed.set(doc(fixtures, workspace('clients','outra',outsider)), {name:'Cliente separado'});
  await seed.commit();

  await t.test('isolamento da empresa, verificação do e-mail e limites por perfil', async () => {
    await get(other, workspace('clients','outra',outsider));
    await deny(() => get(other, workspace('clients','existente')));
    await deny(() => get(operator, workspace('clients','outra',outsider)));
    await deny(() => get(unverified, workspace('clients','existente')));
    await deny(() => get(other, 'codigos_empresa/1000000001'));
    await get(reader, 'codigos_empresa/1000000001');
    await get(reader, workspace('clients','existente'));
    await deny(() => send(reader, workspace('clients','novo'), {name:'Cliente de teste'}));
    await deny(() => edit(operator, settings, {paused:true}));
    await deny(() => getDocs(collection(operator, `users/${tenant}/config`)));
    await deny(() => get(pilot, workspace('clients','existente')));
    await deny(() => get(operator, membership('consulta')));
  });

  await t.test('titular administra os administradores e convite permanece atômico', async () => {
    const revoke = (db, role, total) => {
      const batch = writeBatch(db);
      batch.delete(doc(db, membership(role)));
      batch.set(doc(db, quota), {total, email:account(role).email, acao:'revogar'});
      return batch.commit();
    };
    const grant = (db, role, profile, total) => {
      const batch = writeBatch(db);
      batch.set(doc(db, membership(role)), {perfil:profile, usuario_id:''});
      batch.set(doc(db, quota), {total, email:account(role).email, acao:'adicionar'});
      return batch.commit();
    };
    await deny(() => grant(owner,'convidado','consulta',6));
    await deny(() => revoke(delegate,'delegado',4));
    await deny(() => edit(delegate,membership('consulta'),{perfil:'administrador'}));
    await revoke(delegate,'consulta',4);
    await deny(() => get(reader, workspace('clients','existente')));
    await deny(() => send(owner,membership('convidado'),{perfil:'operador',usuario_id:''}));
    await deny(() => grant(delegate,'convidado','administrador',5));
    await grant(owner,'convidado','administrador',5);
    await deny(() => edit(operator,membership('convidado'),{usuario_id:account('operador').sub}));
    await edit(invitation,membership('convidado'),{usuario_id:account('convidado').sub});
    await get(invitation,workspace('clients','existente'));
    await revoke(owner,'convidado',4);
    await deny(() => get(invitation,workspace('clients','existente')));
  });

  await t.test('solicitação por código fica pendente até aprovação com vaga', async () => {
    const directory = 'codigos_empresa/1000000001/solicitacoes';
    const path = `${directory}/${applicantIdentity.sub}`;
    const otherPath = `${directory}/${rejectedIdentity.sub}`;
    const quotaRecord = email => ({total:5,email,acao:'adicionar'});
    const initial = {email:applicantIdentity.email,status:'pendente',criada_em:serverTimestamp()};
    await deny(() => get(applicant, 'codigos_empresa/1000000001'));
    await deny(() => send(unverified, `${directory}/${account('operador').sub}`,
      {...initial,email:account('operador').email}));
    await deny(() => send(applicant,path,{...initial,email:account('operador').email}));
    await deny(() => send(applicant,path.replace('1000000001','1000000002'),initial));
    await send(applicant,path,initial);
    assert.equal((await get(applicant,path)).data().status,'pendente');
    await deny(() => send(applicant,path,initial));
    await deny(() => get(applicant,workspace('clients','existente')));
    await deny(() => get(operator,path));
    await deny(() => getDocs(collection(applicant,directory)));
    const visible = await getDocs(query(collection(delegate,directory),where('status','==','pendente')));
    assert.deepEqual(visible.docs.map(record=>record.id),[applicantIdentity.sub]);
    await deny(() => edit(applicant,path,{status:'aprovada'}));
    await deny(() => edit(owner,path,{status:'aprovada',decidida_em:serverTimestamp(),decidida_por:tenant}));

    const approve = (db, actor, role, total) => {
      const batch = writeBatch(db);
      batch.set(doc(db,membership('solicitante')),{perfil:role,usuario_id:applicantIdentity.sub});
      batch.set(doc(db,quota),{...quotaRecord(applicantIdentity.email),total});
      batch.update(doc(db,path),{status:'aprovada',decidida_em:serverTimestamp(),decidida_por:actor.sub});
      return batch.commit();
    };
    await deny(() => approve(operator,account('operador'),'consulta',5));
    await deny(() => approve(owner,account('titular'),'administrador',5));
    await deny(() => approve(delegate,account('delegado'),'consulta',6));
    await approve(delegate,account('delegado'),'consulta',5);
    await get(applicant, 'codigos_empresa/1000000001');
    await get(applicant,workspace('clients','existente'));
    await deny(() => approve(delegate,account('delegado'),'operador',5));

    await send(rejected,otherPath,{...initial,email:rejectedIdentity.email});
    await edit(owner,otherPath,{status:'recusada',decidida_por:tenant,decidida_em:serverTimestamp()});
    assert.equal((await get(rejected,otherPath)).data().status,'recusada');
    await deny(() => send(rejected,otherPath,{...initial,email:rejectedIdentity.email}));
    await deny(() => get(rejected,workspace('clients','existente')));
    assert.equal((await get(owner,quota)).data().total,5);
  });
});
