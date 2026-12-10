import argparse
import base64
import csv
import io
import json
import mimetypes
import os
import re
import sys
import threading
import traceback
import urllib.parse
import webbrowser
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from nexo.store import Store, Conflict
from nexo.importer import read_spreadsheet
from nexo.empresas import listar_empresas, selecionar_empresa, vincular_empresa
from nexo.empresas import salvar_empresa
from nexo.executor import Worker, profile_health
from nexo.demo import seed_demo

ROOT=Path(__file__).resolve().parent


class Application:
    def __init__(self,data_dir=None,start_worker=True):
        self.store=Store(data_dir or ROOT/'dados')
        self.profile=ROOT/'config'/'selenium.json'
        self.worker=Worker(self.store,self.profile)
        if start_worker:self.worker.start()

    def dispatch(self,method,path,payload):
        store=self.store
        if method=='GET' and path=='/api/state':
            return {**store.snapshot(),'empresas':listar_empresas(store.settings()),'connector':profile_health(self.profile,stop_before_save=True),'local_date':date.today().isoformat()}
        if method=='POST' and path=='/api/empresas':return store.save_reading_company(payload)
        if method=='POST' and path=='/api/empresas/configurar':
            from nexo.leitura_automatica import ler_tabelas,detectar_leitura
            try:raw=base64.b64decode(payload.get('content',''),validate=True)
            except (ValueError,TypeError):raise ValueError('Arquivo inválido.')
            company=selecionar_empresa(store.settings(),payload.get('empresa_id')) if payload.get('empresa_id') else salvar_empresa(store.settings(),{'nome':payload.get('nome')})[0]
            detected=detectar_leitura(ler_tabelas(payload.get('filename',''),raw,company),company,payload.get('filename',''))
            saved=store.save_reading_company({**company,**detected,'id':payload.get('empresa_id','')})
            return {'empresa':saved,'diagnostico':detected['diagnostico']}
        if method=='POST' and path=='/api/preview':
            if not payload.get('empresa_id'):raise ValueError('Selecione a representação antes de escolher a planilha.')
            try:raw=base64.b64decode(payload.get('content',''),validate=True)
            except (ValueError,TypeError):raise ValueError('Arquivo inválido.')
            company=selecionar_empresa(store.settings(),payload.get('empresa_id'))
            parsed=vincular_empresa(read_spreadsheet(payload.get('filename',''),raw,payload.get('mapping'),company),company)
            from nexo.importer import import_metadata
            return {**parsed, 'metadata':import_metadata(parsed, store.clients(), payload.get('filename',''))}
        if method=='POST' and path=='/api/import':
            if not payload.get('empresa_id'):raise ValueError('Selecione a representação antes de escolher a planilha.')
            raw=base64.b64decode(payload.get('content',''),validate=True)
            company=selecionar_empresa(store.settings(),payload.get('empresa_id'))
            parsed=vincular_empresa(read_spreadsheet(payload.get('filename',''),raw,payload.get('mapping'),company),company)
            if company and payload.get('metadata',{}).get('supplier',company['fornecedor'])!=company['fornecedor']:raise ValueError('O fornecedor do pedido deve corresponder à representação selecionada.')
            return store.import_orders(parsed,payload.get('metadata',{}),Path(payload.get('filename','pedido')).name)
        if method=='POST' and path=='/api/products':return store.save_product(payload)
        if method=='POST' and path=='/api/clients':return store.save_client(payload)
        if method=='POST' and path=='/api/settings':
            if payload.get('mode')=='selenium' and not profile_health(self.profile,stop_before_save=True)['ready']:
                raise ValueError('O perfil Selenium precisa estar configurado e habilitado antes de mudar o modo.')
            return store.save_settings(payload)
        if method=='POST' and path=='/api/enqueue':
            mode=store.settings()['mode']
            if payload.get('expected_mode',mode)!=mode:
                raise Conflict('O modo de execução mudou. Confira o modo antes de processar os pedidos.')
            return {'ids':store.enqueue(payload.get('ids',[]),mode,profile_health(self.profile,stop_before_save=True)['ready'])}
        if method=='POST' and path=='/api/revalidate':
            store.revalidate_all();return {'ok':True}
        if method=='POST' and path=='/api/demo':return {'created':seed_demo(store)}
        parts=path.strip('/').split('/')
        if len(parts)>=3 and parts[:2]==['api','orders']:
            id_=parts[2]
            if method=='GET' and len(parts)==3:
                order=store.order(id_)
                if order['status']=='cancelled':raise LookupError('Pedido não encontrado.')
                return order
            if method=='PATCH' and len(parts)==3:return store.update_order(id_,payload)
            if method=='PATCH' and len(parts)==5 and parts[3]=='items':return store.update_item(id_,parts[4],payload)
            if method=='POST' and len(parts)==4 and parts[3]=='cancel':store.cancel(id_);return {'ok':True}
            if method=='POST' and len(parts)==4 and parts[3]=='reconcile':
                store.reconcile(id_,payload.get('cnpj'),payload.get('external_ref'))
                return {'ok':True}
        raise LookupError('Recurso não encontrado.')


class Handler(BaseHTTPRequestHandler):
    server_version='NexoLocal/1.0'
    def log_message(self,format,*args):
        # Não registrar corpos de requisição ou credenciais.
        if args and str(args[0]).startswith('POST'):return

    def send(self,code,body,content_type='application/json; charset=utf-8',extra=None):
        if isinstance(body,(dict,list)):body=json.dumps(body,ensure_ascii=False).encode()
        elif isinstance(body,str):body=body.encode()
        self.send_response(code)
        self.send_header('Content-Type',content_type)
        self.send_header('Content-Length',str(len(body)))
        self.send_header('Cache-Control','no-store')
        self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('Referrer-Policy','no-referrer')
        self.send_header('Content-Security-Policy',"default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; font-src 'self'; frame-ancestors 'self'")
        for key,value in (extra or {}).items():self.send_header(key,value)
        self.end_headers();self.wfile.write(body)

    def handle_request(self):
        path=urllib.parse.urlparse(self.path).path
        host=self.headers.get('Host','')
        if host not in {f'127.0.0.1:{self.server.server_port}',f'localhost:{self.server.server_port}'}:
            return self.send(403,{'error':'Acesso permitido somente pelo endereço local.'})
        if self.command in ['POST','PATCH']:
            origin=self.headers.get('Origin')
            if origin and origin not in {f'http://127.0.0.1:{self.server.server_port}',f'http://localhost:{self.server.server_port}'}:
                return self.send(403,{'error':'Origem não permitida.'})
            if self.headers.get('X-Nexo-Local')!='1':
                return self.send(403,{'error':'Cabeçalho local ausente.'})
        try:
            if path.startswith('/api/'):
                if path=='/api/export' and self.command=='GET':
                    buffer=io.StringIO(newline='');writer=csv.writer(buffer,delimiter=';',quoting=csv.QUOTE_ALL)
                    writer.writerow(['Pedido','Referencia','Cliente','CNPJ','Destino','Modalidade','Status','Numero destino','Modo','Atualizado'])
                    def safe(v):
                        v=str(v)
                        return "'"+v if re.match(r'^[\t\r\n]|^[\s\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff]*[=+@\-＝＋－＠]',v) else v
                    for order in self.server.application.store.orders():
                        writer.writerow([safe(order[k]) for k in ['number','reference','client_name','cnpj','destination','modality','status','external_ref','execution_mode','updated_at']])
                    return self.send(200,('\ufeff'+buffer.getvalue()).encode('utf-8'),'text/csv; charset=utf-8',{'Content-Disposition':'attachment; filename="historico-sod.csv"'})
                length=int(self.headers.get('Content-Length','0'))
                if length>18*1024*1024:return self.send(413,{'error':'Arquivo muito grande.'})
                body=json.loads(self.rfile.read(length)) if length else {}
                return self.send(200,self.server.application.dispatch(self.command,path,body))
            if self.command!='GET':raise LookupError()
            if path=='/modelo.csv':
                return self.send(200,(ROOT/'exemplos'/'modelo-pedido.csv').read_bytes(),'text/csv; charset=utf-8',{'Content-Disposition':'attachment; filename="modelo-pedido.csv"'})
            relative=path.lstrip('/') or 'index.html'
            target=(ROOT/'web'/relative).resolve()
            if not target.is_relative_to((ROOT/'web').resolve()) or not target.is_file():raise LookupError()
            mime=mimetypes.guess_type(target.name)[0] or 'application/octet-stream'
            if target.suffix in ('.js','.mjs'):mime='text/javascript'
            return self.send(200,target.read_bytes(),mime+('; charset=utf-8' if mime.startswith(('text/','application/json')) else ''))
        except Conflict as exc:return self.send(409,{'error':str(exc)})
        except (ValueError,TypeError,KeyError) as exc:
            details=exc.args[1] if len(exc.args)>1 and isinstance(exc.args[1],dict) else None
            return self.send(400,{'error':str(exc.args[0]) if exc.args else 'Dados inválidos.','details':details})
        except LookupError:return self.send(404,{'error':'Recurso não encontrado.'})
        except Exception:
            traceback.print_exc()
            return self.send(500,{'error':'Ocorreu um erro local. Consulte o terminal do aplicativo.'})

    do_GET=handle_request
    do_POST=handle_request
    do_PATCH=handle_request


def main():
    parser=argparse.ArgumentParser(description='salesorderdesk — aplicativo local')
    parser.add_argument('--port',type=int,default=8765)
    parser.add_argument('--data-dir')
    parser.add_argument('--no-browser',action='store_true')
    args=parser.parse_args()
    application=Application(args.data_dir)
    try:server=ThreadingHTTPServer(('127.0.0.1',args.port),Handler)
    except OSError:
        print(f'A porta {args.port} já está em uso. Abra http://127.0.0.1:{args.port} ou escolha --port 8766.')
        return 1
    server.application=application
    url=f'http://127.0.0.1:{args.port}'
    print(f'salesorderdesk disponível em {url}',flush=True)
    print('Modo inicial: simulação. Dados salvos apenas nesta máquina. Ctrl+C para encerrar.',flush=True)
    if not args.no_browser:threading.Timer(0.7,lambda:webbrowser.open(url)).start()
    try:server.serve_forever()
    except KeyboardInterrupt:pass
    finally:application.worker.stop.set();server.server_close()
    return 0


if __name__=='__main__':sys.exit(main())
