import hashlib
import json
import re
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from .importer import (PAYOT_TESTER_RATIO, clean, digits, generated_payot_tester, import_metadata,
                       is_tester, payot_bonus_type, payot_tester_code, product_name, quantity, valid_cnpj)
from .empresas import listar_empresas, salvar_empresa


def now():
    return datetime.now().astimezone().isoformat(timespec='seconds')


DEFAULT_SETTINGS = {
    'mode':'simulation', 'paused':False,
    'tester_enabled':False, 'tester_ratio':6, 'tester_rounding':'review',
    'bonus_enabled':False, 'supplier':'PAYOT', 'empresas_leitura':[],
}
TERMINAL = {'simulated','confirmed','cancelled'}
EDITABLE = {'ready','pending','failed'}


class Conflict(ValueError):
    pass


class Store:
    def __init__(self, root):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.path = self.root/'nexo.sqlite3'
        self.lock = threading.RLock()
        with self.db() as db:
            db.executescript('''
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS clients (id TEXT PRIMARY KEY, name TEXT NOT NULL, cnpj TEXT UNIQUE NOT NULL, code TEXT NOT NULL, shop TEXT NOT NULL, destination TEXT NOT NULL DEFAULT '');
                CREATE TABLE IF NOT EXISTS products (id TEXT PRIMARY KEY, supplier TEXT NOT NULL, ean TEXT NOT NULL DEFAULT '', source_code TEXT NOT NULL DEFAULT '', description TEXT NOT NULL, normal_code TEXT NOT NULL, tester_code TEXT NOT NULL DEFAULT '', updated_at TEXT NOT NULL);
                CREATE UNIQUE INDEX IF NOT EXISTS unique_ean ON products(supplier,ean) WHERE ean != '';
                CREATE UNIQUE INDEX IF NOT EXISTS unique_source ON products(supplier,source_code) WHERE source_code != '';
                CREATE TABLE IF NOT EXISTS batches (id TEXT PRIMARY KEY, fingerprint TEXT UNIQUE NOT NULL, reference TEXT NOT NULL, filename TEXT NOT NULL, created_at TEXT NOT NULL, is_demo INTEGER NOT NULL DEFAULT 0);
                CREATE TABLE IF NOT EXISTS orders (id TEXT PRIMARY KEY, seq INTEGER UNIQUE NOT NULL, batch_id TEXT NOT NULL REFERENCES batches(id), reference TEXT NOT NULL, filename TEXT NOT NULL, supplier TEXT NOT NULL, client_name TEXT NOT NULL, cnpj TEXT NOT NULL, client_code TEXT NOT NULL, client_shop TEXT NOT NULL, destination TEXT NOT NULL, delivery_date TEXT NOT NULL, note TEXT NOT NULL, modality TEXT NOT NULL, status TEXT NOT NULL, items TEXT NOT NULL, issues TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL, external_ref TEXT NOT NULL DEFAULT '', execution_mode TEXT NOT NULL DEFAULT '', attempts INTEGER NOT NULL DEFAULT 0, stage TEXT NOT NULL DEFAULT '', submission_started INTEGER NOT NULL DEFAULT 0, is_demo INTEGER NOT NULL DEFAULT 0);
                CREATE TABLE IF NOT EXISTS events (id INTEGER PRIMARY KEY AUTOINCREMENT, order_id TEXT NOT NULL, level TEXT NOT NULL, message TEXT NOT NULL, created_at TEXT NOT NULL);
            ''')
            db.execute('BEGIN IMMEDIATE')
            columns = {column['name'] for column in db.execute('PRAGMA table_info(orders)')}
            if 'bonus_type' not in columns:
                db.execute("ALTER TABLE orders ADD COLUMN bonus_type TEXT NOT NULL DEFAULT ''")
            if 'erp_draft' not in columns:
                db.execute("ALTER TABLE orders ADD COLUMN erp_draft TEXT NOT NULL DEFAULT 'null'")
            for key,value in DEFAULT_SETTINGS.items():
                db.execute('INSERT OR IGNORE INTO settings VALUES (?,?)',(key,json.dumps(value)))
            interrupted = db.execute("SELECT id,execution_mode FROM orders WHERE status='running'").fetchall()
            for row in interrupted:
                real=row['execution_mode']=='selenium'
                message='Execução interrompida. Confira o destino antes de retomar.' if real else 'Simulação interrompida. Revalide para tentar novamente.'
                db.execute('UPDATE orders SET status=?,stage=?,updated_at=? WHERE id=?',('review' if real else 'failed',message,now(),row['id']))
                self.event(db,row['id'],'warning',message)

    @contextmanager
    def db(self):
        connection = sqlite3.connect(self.path, timeout=20)
        connection.row_factory = sqlite3.Row
        connection.execute('PRAGMA foreign_keys=ON')
        try:
            yield connection
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
        finally:
            connection.close()

    def settings(self):
        with self.db() as db:
            return {r['key']:json.loads(r['value']) for r in db.execute('SELECT * FROM settings')}

    def save_reading_company(self,data):
        with self.lock,self.db() as db:
            settings=self.settings()
            company,overrides=salvar_empresa(settings,data)
            db.execute('UPDATE settings SET value=? WHERE key=?',(json.dumps(overrides,ensure_ascii=False),'empresas_leitura'))
        return company

    def save_settings(self, data):
        allowed = set(DEFAULT_SETTINGS)-{'empresas_leitura'}
        unknown = set(data)-allowed
        if unknown:
            raise ValueError('Configuração desconhecida.')
        current = self.settings()
        current.update(data)
        if current['mode'] not in ['simulation','selenium']:
            raise ValueError('Modo de execução inválido.')
        for key in ['paused','tester_enabled','bonus_enabled']:
            if not isinstance(current[key],bool):
                raise ValueError('Configuração booleana inválida.')
        current['tester_ratio'] = quantity(current['tester_ratio'])
        if not 1 <= current['tester_ratio'] <= 1000 or current['tester_rounding'] not in ['review','floor']:
            raise ValueError('Regra de provador inválida.')
        with self.lock, self.db() as db:
            for key,value in current.items():
                db.execute('UPDATE settings SET value=? WHERE key=?',(json.dumps(value),key))
        self.revalidate_all()
        return current

    def event(self,db,order_id,level,message):
        db.execute('INSERT INTO events(order_id,level,message,created_at) VALUES (?,?,?,?)',(order_id,level,message,now()))

    def clients(self):
        with self.db() as db:
            return [dict(r) for r in db.execute('SELECT * FROM clients ORDER BY name')]

    def save_client(self,data):
        cnpj = digits(data.get('cnpj'))
        if not valid_cnpj(cnpj):
            raise ValueError('CNPJ inválido. Confira os 14 dígitos e os verificadores.')
        name = clean(data.get('name'))
        if not name:
            raise ValueError('Informe o nome do cliente.')
        with self.lock,self.db() as db:
            old = db.execute('SELECT id,code,shop FROM clients WHERE cnpj=?',(cnpj,)).fetchone()
            id_ = old['id'] if old else uuid.uuid4().hex
            code = clean(data['code']) if 'code' in data else old['code'] if old else ''
            if 'code' in data and code and not re.fullmatch(r'[a-zA-Z0-9._ /-]{1,60}',code):
                raise ValueError('Informe um código de cliente válido, com até 60 caracteres.')
            shop = clean(data['shop']) if 'shop' in data else old['shop'] if old else ''
            db.execute('''INSERT INTO clients (id,name,cnpj,code,shop,destination) VALUES (?,?,?,?,?,?)
                          ON CONFLICT(id) DO UPDATE SET name=excluded.name,code=excluded.code,
                          shop=excluded.shop,destination=excluded.destination''',
                       (id_,name,cnpj,code,shop,clean(data.get('destination'))))
        return self.clients()

    def products(self):
        with self.db() as db:
            return [dict(r) for r in db.execute('SELECT * FROM products ORDER BY description')]

    def save_product(self,data):
        values = {key:clean(data.get(key)) for key in ['supplier','ean','source_code','description','normal_code','tester_code']}
        values['supplier'] = values['supplier'].upper() or 'PAYOT'
        if not values['description'] or not values['normal_code'] or not (values['ean'] or values['source_code']):
            raise ValueError('Informe descrição, código ERP e EAN ou código de origem.')
        if any(v.startswith('=') or v.upper() in ['#N/D','#N/A'] for v in [values['normal_code'],values['tester_code']] if v):
            raise ValueError('Use um código válido, sem fórmulas ou erros de Excel.')
        with self.lock,self.db() as db:
            old = db.execute("SELECT id FROM products WHERE supplier=? AND ((ean=? AND ean!='') OR (source_code=? AND source_code!=''))",(values['supplier'],values['ean'],values['source_code'])).fetchall()
            if len({r['id'] for r in old}) > 1:
                raise Conflict('EAN e código de origem pertencem a registros diferentes. Corrija o cadastro.')
            id_ = old[0]['id'] if old else uuid.uuid4().hex
            db.execute('INSERT INTO products VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET supplier=excluded.supplier,ean=excluded.ean,source_code=excluded.source_code,description=excluded.description,normal_code=excluded.normal_code,tester_code=excluded.tester_code,updated_at=excluded.updated_at',(id_,*[values[k] for k in ['supplier','ean','source_code','description','normal_code','tester_code']],now()))
        self.revalidate_all()
        return self.products()

    def decode_order(self,row):
        result = dict(row)
        result['items'] = json.loads(result['items'])
        result['issues'] = json.loads(result['issues'])
        result['erp_draft'] = json.loads(result['erp_draft'])
        result['number'] = f"NX-{result['seq']:05d}"
        result['item_count'] = len(result['items'])
        result['units'] = sum(i['qty'] for i in result['items'])
        result['is_demo'] = bool(result['is_demo'])
        return result

    def orders(self):
        with self.db() as db:
            return [self.decode_order(r) for r in db.execute("SELECT * FROM orders WHERE status != 'cancelled' ORDER BY seq DESC")]

    def order(self,id_):
        with self.db() as db:
            row = db.execute('SELECT * FROM orders WHERE id=?',(id_,)).fetchone()
            if not row:
                raise ValueError('Pedido não encontrado.')
            result = self.decode_order(row)
            result['events'] = [dict(r) for r in db.execute('SELECT * FROM events WHERE order_id=? ORDER BY id DESC',(id_,))]
            return result

    def validate(self,order,settings=None,products=None):
        settings = settings or self.settings()
        products = self.products() if products is None else products
        issues = []
        if not valid_cnpj(order['cnpj']): issues.append('CNPJ do cliente inválido.')
        if not order['client_code'] or not order['client_shop']: issues.append('Informe código ERP e loja cadastral do cliente.')
        if not order['destination']: issues.append('Informe a loja física de destino.')
        try:
            datetime.strptime(order['delivery_date'],'%Y-%m-%d')
        except (ValueError,TypeError):
            issues.append('Data de entrega inválida.')
        mode = order['modality']
        if mode == 'bonus' and not settings['bonus_enabled']:
            issues.append('Regras de bonificação ainda não foram confirmadas em Configurações.')
        if mode == 'tester' and not settings['tester_enabled'] and any(
                not is_tester(item) and not generated_payot_tester(order, item) for item in order['items']):
            issues.append('Regras de provador ainda não foram confirmadas em Configurações.')
        for item in order['items']:
            errors = list(item.get('input_errors',[]))
            explicit_tester = is_tester(item)
            payot = generated_payot_tester(order, item)
            if explicit_tester and mode != 'tester':
                errors.append('Produto identificado como provador. Reimporte a planilha para separar as modalidades.')
            if mode == 'tester' and not explicit_tester and not payot and 'permite_provador' in item and item['permite_provador'] is not True:
                errors.append('A lista da planilha precisa confirmar que este produto permite provador.')
            matches = [p for p in products if p['supplier'] == order['supplier'] and ((item.get('ean') and p['ean']==item['ean']) or (item.get('source_code') and p['source_code']==item['source_code']))]
            if not matches and item.get('description'):
                matches = [p for p in products if p['supplier'] == order['supplier'] and
                           product_name(p['description']) == product_name(item['description'])]
            provided = clean(item.get('supplied_target'))
            if len({p['id'] for p in matches}) > 1 and not (payot and provided):
                errors.append('Mais de um produto corresponde aos identificadores ou à descrição. Confira o cadastro.')
                item['target_code']=''
            elif payot:
                item['codigo_venda_provador'] = provided or (matches[0]['normal_code'] if matches else '')
                item['target_code'] = payot_tester_code(item['codigo_venda_provador'])
            elif matches:
                item['target_code'] = matches[0]['tester_code' if mode=='tester' else 'normal_code']
                if mode=='tester' and explicit_tester and not item['target_code']:
                    item['target_code'] = item.get('supplied_target','')
            else:
                item['target_code'] = item.get('supplied_target','') if mode!='tester' or explicit_tester else ''
            if not item['target_code']:
                errors.append('Informe ou cadastre um código de venda válido para calcular o provador.' if payot
                              else 'Código de provador não cadastrado.' if mode=='tester' else 'Produto sem correspondência de código.')
            if not item.get('description'): errors.append('Produto sem descrição.')
            if payot:
                item['qty'] = item['source_qty'] // PAYOT_TESTER_RATIO
            elif mode=='tester' and not explicit_tester:
                base = item['source_qty']
                ratio = settings['tester_ratio']
                item['qty'] = base//ratio
                if base%ratio and settings['tester_rounding']=='review':
                    errors.append(f'Quantidade {base} não é múltipla de {ratio}. Confira a regra de provador.')
            else:
                item['qty'] = item['source_qty']
            if item['qty']<=0: errors.append('Quantidade deve ser maior que zero.')
            item['issues']=errors
            for error in errors:
                issues.append(f"Linha {item['row']}: {error}")
        if not order['items']: issues.append('Pedido sem produtos.')
        order['issues']=issues
        order['status']='pending' if issues else 'ready'
        return order

    def import_orders(self,parsed,metadata,filename,is_demo=False,_db=None):
        if _db is None:
            with self.lock, self.db() as db:
                db.execute('BEGIN IMMEDIATE')
                result = self.import_orders(parsed,metadata,filename,is_demo,_db=db)
                supplier = clean(metadata.get('supplier') or parsed.get('metadata',{}).get('supplier') or 'PAYOT').upper()
                if supplier == 'PAYOT' and 'bonus' in metadata.get('modalities', []):
                    ids = result['ids']
                    slots = ','.join('?' for _ in ids)
                    if not db.execute(f"SELECT 1 FROM orders WHERE modality='bonus' AND id IN ({slots}) LIMIT 1", ids).fetchone():
                        raise ValueError('Nenhum pedido de bonificação foi gerado. Confira as quantidades da planilha.')
                return result
        groups = parsed.get('order_groups') or []
        if groups:
            if clean(metadata.get('supplier') or parsed.get('metadata',{}).get('supplier') or 'PAYOT').upper() != 'PAYOT':
                raise ValueError('A separação de pedidos por cliente está disponível para Payot.')
            if len(groups) > 100:
                raise ValueError('Limite de 100 pedidos por importação. Divida a planilha em arquivos menores.')
            ids, inserted, duplicates = [], 0, 0
            customer_fields = ('cnpj','reference','client_name','client_code','client_shop','destination')
            common = {k:v for k,v in metadata.items() if k not in (*customer_fields,'order_customers')}
            recipients = metadata.get('order_customers') or {}
            for group in groups:
                rows = set(group['rows'])
                entered = recipients.get(str(group['rows'][0])) or (metadata if len(groups) == 1 else {})
                single = {**parsed, 'order_groups':[], 'items':[item for item in parsed['items'] if item['row'] in rows],
                          'metadata':{**parsed.get('metadata',{}),'reference':group['reference'],
                                      'client_name':group['client_name'],'destination':group['destination'],
                                      'delivery_date':group.get('delivery_date',''),
                                      'client_code':'','client_shop':''}}
                customer = {key:entered[key] for key in customer_fields if entered.get(key)}
                result = self.import_orders(single,{**common,**customer},filename,is_demo,_db=_db)
                ids.extend(result['ids'])
                if len(ids) > 100:
                    raise ValueError('Limite de 100 pedidos por importação. Divida a planilha em arquivos menores.')
                duplicates += int(result['duplicate'])
                inserted += 0 if result['duplicate'] else result.get('reimported', len(result['ids']))
            return {'ids':ids,'duplicate':duplicates==len(groups),'inserted':inserted}
        metadata = {**import_metadata(parsed, self.clients(), filename, metadata.get('cnpj')), **{key: value for key, value in metadata.items()
                    if value is not None and value != ''}}
        reference = clean(metadata.get('reference'))
        if not reference:
            raise ValueError('Informe a referência do pedido de origem.')
        modalities = metadata.get('modalities',['normal'])
        if not isinstance(modalities,list) or any(mode not in ('normal','bonus','tester') for mode in modalities):
            raise ValueError('Selecione ao menos uma modalidade válida.')
        modalities = list(dict.fromkeys(modalities))
        explicit_testers = any(is_tester(row) for row in parsed['items'])
        supplier = clean(metadata.get('supplier','PAYOT')).upper()
        bonus_only = supplier == 'PAYOT' and modalities == ['bonus']
        use_order_qty_for_bonus = (bonus_only and 'bonus_qty' not in parsed.get('mapping', {})
                                   and not any(row['bonus_qty'] > 0 for row in parsed['items']))
        bonus_type = payot_bonus_type(metadata.get('bonus_type')) if supplier == 'PAYOT' and 'bonus' in modalities else ''
        generate_payot = not bonus_only and supplier == 'PAYOT' and metadata.get('gerar_provadores_payot') is True and not explicit_testers
        if not bonus_only and (explicit_testers or generate_payot) and 'tester' not in modalities:
            modalities = [*modalities, 'tester']
        if not modalities:
            raise ValueError('Selecione ao menos uma modalidade válida.')
        source = [{k:i.get(k) for k in ['ean','source_code','description','sale_qty','bonus_qty','target_code','input_errors','permite_provador']} for i in parsed['items']]
        fingerprint_data = {'reference':reference,'cnpj':digits(metadata.get('cnpj')),'supplier':supplier,
                            'modalities':sorted(modalities),'items':source}
        if generate_payot:
            fingerprint_data['gerar_provadores_payot'] = True
        fingerprint=hashlib.sha256(json.dumps(fingerprint_data,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
        settings=self.settings(); products=self.products()
        batch_id=uuid.uuid4().hex
        prepared=[]
        for mode in modalities:
            items=[]
            for row in parsed['items']:
                detected = is_tester(row)
                if (not bonus_only and mode != 'tester' and detected) or (mode == 'tester' and explicit_testers and not detected):
                    continue
                payot = mode == 'tester' and generate_payot
                if mode == 'tester' and not detected and not payot and row.get('permite_provador') is False:
                    continue
                if mode == 'bonus' and not use_order_qty_for_bonus:
                    source_qty = row['bonus_qty']
                elif mode == 'tester' and detected:
                    source_qty = row['sale_qty'] or row['bonus_qty']
                else:
                    source_qty = row['sale_qty']
                if payot and source_qty < PAYOT_TESTER_RATIO:
                    continue
                if source_qty==0 and not row.get('input_errors'): continue
                item = {'id':uuid.uuid4().hex,'row':row['row'],'description':row['description'],'ean':row['ean'],'source_code':row['source_code'],'supplied_target':row.get('target_code',''),'target_code':'','qty':source_qty,'source_qty':source_qty,'input_errors':row.get('input_errors',[]),'issues':[]}
                if payot:
                    item['provador_payot'] = True
                if 'permite_provador' in row:
                    item['permite_provador'] = row['permite_provador']
                if row.get('dados_origem'):
                    item['dados_origem'] = dict(row['dados_origem'])
                items.append(item)
            if not items: continue
            if parsed.get('leitura'):
                items[0]['dados_origem'] = {**items[0].get('dados_origem', {}), 'documento':parsed['leitura']}
            order={'id':uuid.uuid4().hex,'batch_id':batch_id,'reference':reference,'filename':filename,'supplier':clean(metadata.get('supplier','PAYOT')).upper(), 'client_name':clean(metadata.get('client_name')), 'cnpj':digits(metadata.get('cnpj')), 'client_code':clean(metadata.get('client_code')), 'client_shop':clean(metadata.get('client_shop')), 'destination':clean(metadata.get('destination')), 'delivery_date':clean(metadata.get('delivery_date')), 'note':clean(metadata.get('note')), 'modality':mode,'items':items,'is_demo':int(is_demo)}
            if mode == 'bonus' and bonus_type:
                order['bonus_type'] = bonus_type
            self.validate(order,settings,products)
            prepared.append(order)
        if not prepared:
            raise ValueError('Não há quantidades para as modalidades selecionadas.')
        db = _db
        existing=db.execute('SELECT id FROM batches WHERE fingerprint=?',(fingerprint,)).fetchone()
        if existing:
            records=db.execute("SELECT id,modality,bonus_type FROM orders WHERE batch_id=? AND status != 'cancelled'",(existing['id'],)).fetchall()
            if any(order.get('bonus_type') for order in prepared) and any(
                    row['modality'] == 'bonus' and payot_bonus_type(row['bonus_type']) != bonus_type
                    for row in records):
                raise Conflict('Já existe um pedido com esta referência e outro tipo de bonificação.')
            current={row['modality']:row['id'] for row in records}
            replacements=[{**order,'batch_id':existing['id']} for order in prepared if order['modality'] not in current]
            if not replacements:
                return {'duplicate':True,'ids':list(current.values())}
            result=self._insert_prepared(db,replacements,'Planilha reimportada após cancelamento.')
            return {**result,'ids':[*current.values(),*result['ids']],'reimported':len(replacements)}
        db.execute('INSERT INTO batches VALUES (?,?,?,?,?,?)',(batch_id,fingerprint,reference,filename,now(),int(is_demo)))
        return self._insert_prepared(db,prepared)

    def _insert_prepared(self,db,prepared,message='Pedido importado e validado.'):
        seq=db.execute('SELECT COALESCE(MAX(seq),0) FROM orders').fetchone()[0]
        ids=[]
        for order in prepared:
            seq+=1
            order.update(seq=seq,created_at=now(),updated_at=now())
            values={**order,'items':json.dumps(order['items'],ensure_ascii=False),'issues':json.dumps(order['issues'],ensure_ascii=False)}
            fields=list(values)
            db.execute(f"INSERT INTO orders ({','.join(fields)}) VALUES ({','.join('?' for _ in fields)})",[values[f] for f in fields])
            self.event(db,order['id'],'info','Pedido importado. Dados de exemplo.' if order['is_demo'] else message)
            ids.append(order['id'])
        return {'duplicate':False,'ids':ids}

    def revalidate_all(self):
        settings=self.settings(); products=self.products()
        with self.lock,self.db() as db:
            rows=db.execute("SELECT * FROM orders WHERE status IN ('ready','pending','failed')").fetchall()
            for row in rows:
                order=self.validate(self.decode_order(row),settings,products)
                db.execute('UPDATE orders SET status=?,items=?,issues=?,updated_at=? WHERE id=?',(order['status'],json.dumps(order['items'],ensure_ascii=False),json.dumps(order['issues'],ensure_ascii=False),now(),order['id']))

    def update_order(self,id_,data):
        with self.lock:
            order=self.order(id_)
            if order['status'] not in EDITABLE:
                raise Conflict('Este pedido não pode ser alterado no estado atual.')
            for key in ['client_name','client_code','client_shop','destination','delivery_date','note','cnpj']:
                if key in data: order[key]=clean(data[key])
            order['cnpj']=digits(order['cnpj'])
            self.validate(order)
            with self.db() as db:
                db.execute('UPDATE orders SET client_name=?,cnpj=?,client_code=?,client_shop=?,destination=?,delivery_date=?,note=?,status=?,items=?,issues=?,updated_at=? WHERE id=?',(*[order[k] for k in ['client_name','cnpj','client_code','client_shop','destination','delivery_date','note','status']],json.dumps(order['items'],ensure_ascii=False),json.dumps(order['issues'],ensure_ascii=False),now(),id_))
                self.event(db,id_,'info','Dados do pedido atualizados e revalidados.')
        return self.order(id_)

    def enqueue(self,ids,mode,profile_ready=False):
        if mode not in ['simulation','selenium']: raise ValueError('Modo inválido.')
        if mode=='selenium' and not profile_ready: raise ValueError('Configure o perfil Selenium antes de enviar ao ERP.')
        with self.lock,self.db() as db:
            selected=[]
            for id_ in dict.fromkeys(ids):
                row=db.execute('SELECT * FROM orders WHERE id=?',(id_,)).fetchone()
                if not row or row['status']!='ready': raise Conflict('Selecione apenas pedidos prontos para envio.')
                if mode=='selenium' and row['is_demo']: raise Conflict('Dados de exemplo só podem ser simulados.')
                selected.append(id_)
            if not selected: raise ValueError('Selecione ao menos um pedido pronto.')
            for id_ in selected:
                db.execute("UPDATE orders SET status='queued',execution_mode=?,stage='Aguardando execução',updated_at=? WHERE id=?",(mode,now(),id_))
                self.event(db,id_,'info','Adicionado à fila de simulação.' if mode=='simulation' else 'Adicionado à fila Selenium.')
        return selected

    def update_item(self,id_,item_id,data):
        with self.lock:
            order=self.order(id_)
            if order['status'] not in EDITABLE:
                raise Conflict('Os itens só podem ser alterados antes da execução.')
            item=next((i for i in order['items'] if i['id']==item_id),None)
            if item is None:raise ValueError('Produto não encontrado no pedido.')
            amount=quantity(data.get('quantity'))
            if amount<=0:raise ValueError('Informe uma quantidade maior que zero.')
            item['source_qty']=amount
            item['qty']=amount
            item['input_errors']=[]
            self.validate(order)
            with self.db() as db:
                db.execute('UPDATE orders SET status=?,items=?,issues=?,updated_at=? WHERE id=?',(order['status'],json.dumps(order['items'],ensure_ascii=False),json.dumps(order['issues'],ensure_ascii=False),now(),id_))
                self.event(db,id_,'info',f"Quantidade da linha {item['row']} corrigida para {amount}. Alteração exclusiva deste pedido.")
        return self.order(id_)

    def claim(self):
        if self.settings()['paused']: return None
        with self.lock,self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            row=db.execute("SELECT id FROM orders WHERE status='queued' ORDER BY updated_at, seq LIMIT 1").fetchone()
            if not row: return None
            db.execute("UPDATE orders SET status='running',attempts=attempts+1,submission_started=0,erp_draft='null',stage='Iniciando',updated_at=? WHERE id=?",(now(),row['id']))
            id_=row['id']
        return self.order(id_)

    def stage(self,id_,message,submission=False):
        with self.db() as db:
            db.execute('UPDATE orders SET stage=?,submission_started=MAX(submission_started,?),updated_at=? WHERE id=?',(message,int(submission),now(),id_))
            self.event(db,id_,'info',message)

    def finish(self,id_,status,message,external_ref='', *, draft=None):
        with self.db() as db:
            row=db.execute('SELECT execution_mode FROM orders WHERE id=?',(id_,)).fetchone()
            if status=='confirmed' and (not external_ref or row['execution_mode']!='selenium'):
                raise ValueError('Conclusão real exige referência do ERP e execução Selenium.')
            db.execute('UPDATE orders SET status=?,stage=?,external_ref=?,erp_draft=?,updated_at=? WHERE id=?',
                       (status,message,external_ref,json.dumps(draft,ensure_ascii=False),now(),id_))
            self.event(db,id_,'success' if status in ['simulated','confirmed'] else 'warning',message)

    def cancel(self,id_):
        with self.lock,self.db() as db:
            result=db.execute("""UPDATE orders SET status='cancelled',stage='Cancelado antes do envio',updated_at=?
                WHERE id=? AND status IN ('ready','pending','queued','failed')""",(now(),id_))
            if not result.rowcount:
                row=db.execute('SELECT status FROM orders WHERE id=?',(id_,)).fetchone()
                if row and row['status']=='cancelled': return
                raise Conflict('Somente pedidos ainda não enviados podem ser cancelados.')
            self.event(db,id_,'info','Cancelado antes do envio.')

    def reconcile(self,id_,cnpj,external_ref=None):
        with self.lock,self.db() as db:
            row=db.execute('SELECT * FROM orders WHERE id=?',(id_,)).fetchone()
            if not row or row['status']!='review' or row['execution_mode']!='selenium':
                raise Conflict('A conferência manual só se aplica a envios reais inconclusivos.')
            if not valid_cnpj(row['cnpj']) or digits(cnpj) != digits(row['cnpj']):
                raise ValueError('O CNPJ da conferência deve corresponder ao CNPJ válido deste pedido.')
            reference=clean(external_ref)
            pattern=r'[A-Za-z0-9][A-Za-z0-9._/-]{0,39}' if row['external_ref'] else r'[0-9]{3,12}'
            if not re.fullmatch(pattern,reference):
                raise ValueError('Informe o número do pedido localizado no Protheus.')
            draft=json.loads(row['erp_draft']) or {}
            expected=row['external_ref'] or draft.get('reference')
            if expected and reference!=expected:
                raise ValueError('O número informado é diferente do número registrado para este pedido.')
            message=('Envio parcial conferido manualmente no Protheus.' if draft.get('omitted')
                     else 'Envio conferido manualmente no Protheus.')
            db.execute("UPDATE orders SET status='confirmed',stage=?,external_ref=?,updated_at=? WHERE id=?",(message,reference,now(),id_))
            self.event(db,id_,'success',f'{message} Pedido {reference}.')

    def snapshot(self):
        orders=self.orders()
        with self.db() as db:
            events=[dict(r) for r in db.execute("""SELECT e.*,o.seq,o.client_name FROM events e JOIN orders o ON o.id=e.order_id
                WHERE o.status != 'cancelled' ORDER BY e.id DESC LIMIT 12""")]
        return {'orders':orders,'settings':self.settings(),'products':self.products(),'clients':self.clients(),'events':events}
