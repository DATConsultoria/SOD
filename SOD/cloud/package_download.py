"""Create a source archive from an explicit list of release files."""

import argparse
import io
import json
import sys
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parents[1]
if __package__ is None:
    sys.path.insert(0, str(ROOT))
from nexo.supabase_queue import read_supabase_config

HOSTED_FILES = (
    'access.css', 'administration.css', 'app.js', 'cloud.js', 'index.html', 'modelo.csv',
    'responsive.css', 'styles.css', 'transformar.js', 'pdf.worker.min.mjs',
)
ASSETS = ('geist.woff2', 'geist-mono.woff2', 'geist-license.txt', 'fluxo-mark.png', 'sod-mark.png')
SOURCE_FILES = (
    '.firebaserc', '.gitignore', 'FIREBASE.md', 'README.md', 'VALIDACAO.md', 'app.py', 'firebase.json',
    'iniciar-robo-firebase.cmd', 'iniciar.cmd', 'iniciar.ps1', 'requirements.txt', 'robo_firebase.py',
    'cloud/access.css', 'cloud/api.mjs', 'cloud/build.mjs', 'cloud/business.mjs', 'cloud/entry.mjs',
    'cloud/firestore.indexes.json', 'cloud/firestore.rules', 'cloud/package.json', 'cloud/package_download.py',
    'cloud/pnpm-lock.yaml', 'cloud/pnpm-workspace.yaml', 'cloud/prepare-supabase-copy.mjs',
    'cloud/solicitacoes.mjs', 'cloud/spreadsheet.mjs', 'cloud/documento.mjs', 'cloud/empresas.mjs', 'cloud/leitura-automatica.mjs', 'cloud/organizacao.mjs', 'cloud/supabase-store.mjs',
    'cloud/pdf-converter.mjs', 'cloud/pdf-spreadsheet.mjs', 'cloud/transformar.mjs', 'cloud/payot-catalog.mjs',
    'cloud/brbrand.mjs',
    'config/GUIA-SELENIUM.md', 'config/leitura-colunas.json',
    'desktop/NexoPedidos.cs', 'desktop/PilotProgram.cs', 'desktop/RobotWindow.cs', 'desktop/PilotStartup.cs', 'desktop/PilotAccess.cs',
    'desktop/build.ps1', 'desktop/sod.ico', 'desktop/nexo.ico', 'desktop/fluxo.ico', 'desktop/selenium-modelo.json', 'desktop/setup.nsi',
    'exemplos/modelo-pedido.csv', 'exemplos/modelo-pedido.xlsx', 'nexo/__init__.py', 'nexo/demo.py',
    'nexo/executor.py', 'nexo/firebase_queue.py', 'nexo/firebase_watch.py', 'nexo/importer.py', 'nexo/documento.py', 'nexo/empresas.py', 'nexo/leitura_automatica.py', 'nexo/store.py', 'nexo/supabase_queue.py',
    'nexo/brbrand.py',
    'supabase/migrations/20261116000100_fluxo_pedidos.sql',
    'supabase/migrations/20261117000100_nomes_em_portugues.sql',
    'supabase/migrations/20261127000100_cadastro_simples_de_clientes.sql',
    'supabase/migrations/20261201000100_identificacao_cliente_br_brand.sql', 'supabase/import-firestore.sql',
    'tests/test_selenium_contract.py', 'tests/test_robot_runtime.py', 'tests/test_workflow.py', 'tests/test_import_detection.py', 'tests/test_lote.py', 'tests/test_ordem_fila.py',
    'cloud/tests/firestore-acl.test.mjs', 'cloud/tests/importacao.test.mjs', 'cloud/tests/empresas.test.mjs', 'cloud/tests/leitura-automatica.test.mjs',
    'cloud/tests/brbrand.test.mjs', 'cloud/tests/lote.test.mjs', 'cloud/tests/pdf.test.mjs', 'tests/test_brbrand.py', 'tests/test_empresas.py', 'tests/test_leitura_automatica.py', 'web/app.js', 'web/index.html', 'web/transformar.js', 'web/pdf.worker.min.mjs',
    'web/administration.css', 'web/responsive.css', 'web/styles.css',
)


def public_config():
    source = json.loads((ROOT / 'cloud/firebase-config.json').read_text(encoding='utf-8-sig'))
    fields = ('apiKey', 'appId', 'authDomain', 'projectId', 'messagingSenderId')
    config = {key: source[key] for key in fields}
    optional = ROOT / 'cloud' / 'supabase-config.json'
    if optional.is_file():
        config['supabase'] = read_supabase_config(optional)
    return config


def default_profile():
    return json.loads((ROOT / 'desktop/selenium-modelo.json').read_text(encoding='utf-8'))


def build_archive():
    buffer = io.BytesIO()
    with ZipFile(buffer, 'w', ZIP_DEFLATED, compresslevel=9) as archive:
        for relative in (*SOURCE_FILES, *(f'firebase-dist/{name}' for name in HOSTED_FILES)):
            archive.write(ROOT / relative, f'nexo-pedidos/{relative}')
        for name in ASSETS:
            for directory in ('web', 'firebase-dist'):
                relative = f'{directory}/assets/{name}'
                archive.write(ROOT / relative, f'nexo-pedidos/{relative}')
        config = public_config()
        supabase = config.pop('supabase', None)
        archive.writestr('nexo-pedidos/cloud/firebase-config.json', json.dumps(config, indent=2))
        if supabase:
            archive.writestr('nexo-pedidos/cloud/supabase-config.json', json.dumps(supabase, indent=2))
        archive.writestr('nexo-pedidos/config/selenium.json', json.dumps(default_profile(), indent=2))
    return buffer.getvalue()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--copy-to', type=Path, default=ROOT.parent / 'nexo-pedidos.zip')
    args = parser.parse_args()
    archive = build_archive()
    destination = args.copy_to
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_bytes(archive)
    print(f'{destination.name}: {len(archive)} bytes')
