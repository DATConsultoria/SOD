import { createRequire } from 'node:module';
import { readFile, writeFile } from 'node:fs/promises';
import { basename, resolve } from 'node:path';

const [cliLib, outputPath] = process.argv.slice(2);
if (!cliLib || !outputPath) {
  throw Error('Informe a pasta lib da CLI do Firebase e um arquivo SQL novo para a cópia privada.');
}

const require = createRequire(import.meta.url);
const { setActiveAccount, getGlobalDefaultAccount } = require(resolve(cliLib, 'auth.js'));
const { requireAuth } = require(resolve(cliLib, 'requireAuth.js'));
const { Client } = require(resolve(cliLib, 'apiv2.js'));
const config = JSON.parse((await readFile(new URL('firebase-config.json', import.meta.url), 'utf8')).replace(/^\uFEFF/, ''));
const options = {project:config.projectId, nonInteractive:true};
setActiveAccount(options, getGlobalDefaultAccount());
await requireAuth(options);
const firestore = new Client({urlPrefix:'https://firestore.googleapis.com', auth:true});
const documentsRoot = '/v1/projects/' + config.projectId + '/databases/(default)/documents';
const groups = ['orders','clients','products','product_keys','config'];
const counts = Object.fromEntries(groups.map(group => [group, 0]));
const accounts = [];

async function* pages(path, query = {}) {
  let pageToken;
  do {
    const {body} = await firestore.get(documentsRoot + path, {
      queryParams:{pageSize:100, ...query, ...(pageToken ? {pageToken} : {})}, skipLog:{resBody:true},
    });
    yield* body.documents || [];
    pageToken = body.nextPageToken;
  } while (pageToken);
}

function field(value) {
  const [[name, data]] = Object.entries(value);
  switch (name) {
    case 'nullValue': return null;
    case 'booleanValue':
    case 'stringValue':
    case 'timestampValue': return data;
    case 'integerValue': {
      const integer = Number(data);
      if (Number.isSafeInteger(integer)) return integer;
      break;
    }
    case 'doubleValue': if (Number.isFinite(data)) return data; break;
    case 'mapValue': return unpack(data.fields);
    case 'arrayValue': return (data.values || []).map(field);
  }
  throw Error('O Firestore contém um tipo de dado que precisa ser migrado explicitamente.');
}

function unpack(fields = {}) {
  return Object.fromEntries(Object.entries(fields).map(([name, value]) => [name, field(value)]));
}

for await (const owner of pages('/users', {showMissing:true})) {
  const uid = owner.name.split('/').at(-1);
  const documents = [];
  for (const group of groups) {
    for await (const source of pages('/users/' + encodeURIComponent(uid) + '/' + group)) {
      const id = source.name.split('/').at(-1);
      const data = unpack(source.fields);
      if (group === 'config' && id === 'agent') {
        if (Date.now() - Date.parse(data.last_seen) < 125000) {
          throw Error('Há um robô conectado ao Firestore. Desconecte-o antes da cópia final.');
        }
        continue;
      }
      if (group === 'orders' && ['queued','running'].includes(data.status)) {
        throw Error('Há pedidos ativos na fila do Firestore. Resolva a fila antes da cópia final.');
      }
      documents.push({group,id,data});
      counts[group]++;
    }
  }
  if (documents.length) accounts.push({uid,documents});
}

const importSql = await readFile(new URL('../supabase/import-firestore.sql', import.meta.url), 'utf8');
const payload = Buffer.from(JSON.stringify(accounts)).toString('base64');
await writeFile(outputPath,
  "begin;\ncreate temp table fluxo_import (data jsonb not null) on commit drop;\n" +
  "insert into fluxo_import (data) values (convert_from(decode('" + payload + "','base64'),'UTF8')::jsonb);\n" +
  importSql + '\ncommit;\n',
  {flag:'wx'});
console.log(JSON.stringify({file:basename(outputPath), companies:accounts.length, documents:counts}));
