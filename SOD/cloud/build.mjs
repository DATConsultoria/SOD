import {build} from 'esbuild';
import {copyFile, cp, mkdir, readFile, writeFile} from 'node:fs/promises';
import {createHash} from 'node:crypto';
import {fileURLToPath} from 'node:url';
import {join, resolve} from 'node:path';

const base = fileURLToPath(new URL('../', import.meta.url));
const customDist = process.argv[2];
const dist = customDist ? resolve(customDist) : join(base, 'firebase-dist');
const pdfAssets = customDist ? dist : join(base, 'web');
const supabase = await readFile(join(base, 'cloud', 'supabase-config.json'), 'utf8').then(text => JSON.parse(text.replace(/^\uFEFF/, '')), error => {
  if (error.code === 'ENOENT') return null;
  throw error;
});
if (supabase && (!/^https:\/\/[a-z0-9]+\.supabase\.co$/.test(supabase.url) ||
    !/^sb_publishable_[a-zA-Z0-9_-]+$/.test(supabase.publishableKey))) {
  throw Error('Use a URL do projeto e a chave publicável do Supabase.');
}
await mkdir(dist, {recursive:true});
await build({entryPoints:[join(base,'cloud','transformar.mjs')], outfile:join(pdfAssets,'transformar.js'), bundle:true, minify:true,
  format:'iife', platform:'browser', target:'es2022', legalComments:'eof'});
await copyFile(join(base,'cloud','node_modules','pdfjs-dist','build','pdf.worker.min.mjs'),join(pdfAssets,'pdf.worker.min.mjs'));
if (!customDist) {
  await copyFile(join(pdfAssets,'transformar.js'),join(dist,'transformar.js'));
  await copyFile(join(pdfAssets,'pdf.worker.min.mjs'),join(dist,'pdf.worker.min.mjs'));
}
for (const filename of ['app.js','styles.css','responsive.css','administration.css']) {
  await copyFile(join(base,'web',filename),join(dist,filename));
}
await copyFile(join(base,'cloud','access.css'), join(dist,'access.css'));
await cp(join(base,'web','assets'), join(dist,'assets'), {recursive:true});
const model = await readFile(join(base,'exemplos','modelo-pedido.csv'), 'utf8');
const itemHeaders = model.split(/\r?\n/, 1)[0].replace('CODIGO TOTVS', 'CODIGO ERP');
const orderHeaders = 'REFERENCIA DO PEDIDO;LOJA FISICA DE DESTINO;DATA DE ENTREGA;FORNECEDOR;OBSERVACAO';
await writeFile(join(dist,'modelo.csv'), `${itemHeaders};${orderHeaders}\r\n`);
await build({entryPoints:[join(base,'cloud','entry.mjs')], outfile:join(dist,'cloud.js'), bundle:true, minify:true,
  define:{FLUXO_SUPABASE_CONFIG:JSON.stringify(supabase && {url:supabase.url,publishableKey:supabase.publishableKey})},
  format:'iife', platform:'browser', target:'es2022', legalComments:'eof'});
let index = (await readFile(join(base,'web','index.html'),'utf8')).replace('<script src="/app.js" defer></script>',
  '<link rel="stylesheet" href="/access.css">\n  <script src="/cloud.js" defer></script>\n  <script src="/app.js" defer></script>');
for(const filename of ['styles.css','transformar.js','cloud.js','app.js']) {
  const version=createHash('sha256').update(await readFile(join(dist,filename))).digest('hex').slice(0,12);
  index=index.replace(`"/${filename}"`,`"/${filename}?v=${version}"`);
}
await writeFile(join(dist,'index.html'),index);
