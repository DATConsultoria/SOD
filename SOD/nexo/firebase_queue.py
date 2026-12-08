"""Firestore authenticated with the Nexo operator's Firebase account."""
import json
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone


def timestamp():
    return datetime.now(timezone.utc).isoformat(timespec='milliseconds').replace('+00:00', 'Z')


def age(value):
    try:
        return (datetime.now(timezone.utc) - datetime.fromisoformat(value.replace('Z', '+00:00'))).total_seconds()
    except (AttributeError, ValueError):
        return float('inf')


class FirebaseError(RuntimeError):
    def __init__(self, code, label):
        super().__init__(label)
        self.code = code
        self.label = label


class FirebaseLoginError(FirebaseError):
    """Firebase rejected the desktop sign-in request."""


def request(url, payload=None, method='GET', token=None, form=False, extra_headers=None):
    headers = {'Accept': 'application/json', **(extra_headers or {})}
    data = None
    if payload is not None:
        headers['Content-Type'] = 'application/x-www-form-urlencoded' if form else 'application/json'
        data = (urllib.parse.urlencode(payload) if form else json.dumps(payload)).encode('utf-8')
    if token:
        headers['Authorization'] = f'Bearer {token}'
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=20) as response:
            return json.load(response)
    except urllib.error.HTTPError as exc:
        try:
            body = json.load(exc)
            details = body.get('error', {})
            reason = re.match(r'([A-Z][A-Z0-9_]+)(?:\s*:|$)', str(details.get('message', '')))
            label = body.get('code') or (reason[1] if reason else details.get('status')) or ''
        except (ValueError, AttributeError):
            label = ''
        raise FirebaseError(exc.code, label or f'Firebase retornou HTTP {exc.code}.') from None


def encode(value):
    if value is None:
        return {'nullValue': None}
    if isinstance(value, bool):
        return {'booleanValue': value}
    if isinstance(value, int):
        return {'integerValue': str(value)}
    if isinstance(value, str):
        return {'stringValue': value}
    if isinstance(value, float):
        return {'doubleValue': value}
    if isinstance(value, list):
        return {'arrayValue': {'values': [encode(item) for item in value]}}
    if isinstance(value, dict):
        return {'mapValue': {'fields': {key: encode(item) for key, item in value.items()}}}
    raise TypeError(f'Tipo inválido para o Firestore: {type(value).__name__}')


def decode(value):
    key, data = next(iter(value.items()))
    if key == 'mapValue':
        return {name: decode(item) for name, item in data.get('fields', {}).items()}
    if key == 'arrayValue':
        return [decode(item) for item in data.get('values', [])]
    return int(data) if key == 'integerValue' else data


class FirestoreQueue:
    def __init__(self, config, email, password):
        self.api_key = urllib.parse.quote(config['apiKey'], safe='')
        self.project = config['projectId']
        try:
            auth = request(f'https://identitytoolkit.googleapis.com/v1/accounts:signInWithPassword?key={self.api_key}',
                           {'email': email, 'password': password, 'returnSecureToken': True}, 'POST')
        except FirebaseError as error:
            raise FirebaseLoginError(error.code, error.label) from None
        self.uid = auth['localId']
        self.email = auth['email'].lower()
        self.id_token = auth['idToken']
        self.refresh_token = auth['refreshToken']
        self.expires = time.monotonic() + int(auth['expiresIn']) - 90
        self.lock = threading.Lock()
        self.database = f'https://firestore.googleapis.com/v1/projects/{self.project}/databases/(default)/documents'
        self.owner_url = f'{self.database}/users/{urllib.parse.quote(self.uid, safe="")}'

    def select_company(self, company_id):
        if re.fullmatch(r'[1-9][0-9]{9}', company_id or ''):
            try:
                document = request(f'{self.database}/codigos_empresa/{company_id}', token=self.get_token())
            except FirebaseError as error:
                if error.code in (403, 404):
                    raise ValueError('Confira o código da empresa e a autorização do perfil Piloto ou Administrador.') from None
                raise
            company_id = self.unpack(document)[0]['empresa']
        if not company_id or company_id == self.uid:
            return
        if not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', company_id):
            raise ValueError('Confira o código da empresa.')
        company = f'{self.database}/users/{company_id}'
        membership = f'{company}/acessos/{urllib.parse.quote(self.email, safe="")}'

        def access():
            try:
                document = request(membership, token=self.get_token())
            except FirebaseError as error:
                if error.code in (403, 404):
                    raise ValueError('A empresa precisa autorizar esta conta como Piloto ou Administrador e o e-mail deve estar verificado.') from None
                raise
            data, version = self.unpack(document)
            if data.get('perfil') not in ('piloto', 'administrador') or data.get('usuario_id') not in ('', self.uid):
                raise ValueError('Esta conta precisa do perfil Piloto ou Administrador na empresa informada.')
            return data['usuario_id'], version, document['name']

        user_id, version, document_name = access()
        if not user_id:
            fields = {'usuario_id': encode(self.uid)}
            writes = [{'update': {'name': document_name, 'fields': fields},
                       'updateMask': {'fieldPaths': ['usuario_id']},
                       'currentDocument': {'updateTime': version}}]
            try:
                request(f'{self.database}:commit', {'writes': writes}, 'POST', self.get_token())
            except FirebaseError as error:
                if error.code not in (403, 409, 412) or access()[0] != self.uid:
                    raise
        self.owner_url = company

    def get_token(self):
        with self.lock:
            if time.monotonic() >= self.expires:
                auth = request(f'https://securetoken.googleapis.com/v1/token?key={self.api_key}',
                               {'grant_type':'refresh_token', 'refresh_token':self.refresh_token}, 'POST', form=True)
                self.id_token = auth['id_token']
                self.refresh_token = auth['refresh_token']
                self.expires = time.monotonic() + int(auth['expires_in']) - 90
            return self.id_token

    def get(self, collection, identifier):
        try:
            return self.unpack(request(f'{self.owner_url}/{collection}/{identifier}', token=self.get_token()))
        except FirebaseError as exc:
            if exc.code == 404:
                return None
            raise

    def patch(self, collection, identifier, data, previous=None):
        document = f'{self.owner_url}/{collection}/{identifier}'
        name = document.split('/v1/', 1)[1]
        condition = {'updateTime': previous[1]} if previous else {'exists': False}
        options = {}
        if collection == 'orders' and previous:
            old_data, _ = previous
            if old_data['status'] == 'queued' and data['status'] == 'running' and getattr(self, 'priority_revision', None):
                data = {**data, 'revisao_prioridade': self.priority_revision}
            fields = {key: encode(value) for key, value in data.items() if key not in old_data or value != old_data[key]}
            options['updateMask'] = {'fieldPaths': list(fields)}
        else:
            fields = encode(data)['mapValue']['fields']
        write = {'update': {'name': name, 'fields': fields}, 'currentDocument': condition, **options}
        committed = request(f'{self.database}:commit', {'writes': [write]}, 'POST', self.get_token())
        return {**data, 'id': identifier}, committed['writeResults'][0]['updateTime']

    @staticmethod
    def order_query(status, limit, priority=False):
        filters = [{'field': {'fieldPath': 'status'}, 'op': 'EQUAL', 'value': encode(status)}]
        if priority:
            filters.append({'field': {'fieldPath': 'prioridade_fila'}, 'op': 'EQUAL', 'value': encode(True)})
        where = ({'compositeFilter': {'op': 'AND', 'filters': [{'fieldFilter': field} for field in filters]}}
                 if priority else {'fieldFilter': filters[0]})
        query = {'structuredQuery': {'from': [{'collectionId':'orders'}], 'limit':limit,
                 'where': where}}
        if status == 'queued':
            query['structuredQuery']['orderBy'] = [
                {'field': {'fieldPath': field}, 'direction': 'ASCENDING'} for field in ('entrada_fila', 'seq')
            ]
        return query

    def orders(self, status, limit):
        if status != 'queued':
            return self.read_orders(status, limit)
        marker = self.get('config', 'prioridade_fila')
        self.priority_revision = marker[0]['revisao'] if marker else None
        if not marker:
            return self.read_orders(status, limit)
        priority = self.read_orders(status, limit, priority=True)
        if len(priority) == limit:
            return priority
        regular = [record for record in self.read_orders(status, limit) if record[0].get('prioridade_fila') is not True]
        return (priority + regular)[:limit]

    def read_orders(self, status, limit, priority=False):
        results = request(f'{self.owner_url}:runQuery', self.order_query(status, limit, priority), 'POST', self.get_token())
        return [self.unpack(result['document']) for result in results if 'document' in result]

    @staticmethod
    def unpack(document):
        values = decode({'mapValue': {'fields': document.get('fields', {})}})
        values['id'] = document['name'].rsplit('/', 1)[-1]
        return values, document['updateTime']


class BrBrandQueue(FirestoreQueue):
    """Keep Mobagile claims invisible to Protheus workers, including installed older versions."""

    states = {'queued': 'brbrand_queued', 'running': 'brbrand_running'}

    @staticmethod
    def agent_document(collection, identifier):
        return 'agent_brbrand' if collection == 'config' and identifier == 'agent' else identifier

    @classmethod
    def normalized(cls, record):
        if not record:
            return record
        data, version = record
        state = next((key for key, value in cls.states.items() if value == data.get('status')), None)
        return ({**data, 'status': state}, version) if state else record

    @classmethod
    def stored(cls, data):
        return {**data, 'status': cls.states[data['status']]} if data.get('status') in cls.states else data

    def get(self, collection, identifier):
        record = super().get(collection, self.agent_document(collection, identifier))
        if collection != 'orders':
            return record
        return self.normalized(record) if record and record[0].get('execution_mode') == 'brbrand' else None

    def patch(self, collection, identifier, data, previous=None):
        if collection != 'orders':
            return super().patch(collection, self.agent_document(collection, identifier), data, previous)
        if not previous or previous[0].get('execution_mode') != 'brbrand':
            raise ValueError('O robô Br Brand só pode processar pedidos da sua representação.')
        if previous[0]['status'] == 'queued' and data['status'] == 'running' and getattr(self, 'priority_revision', None):
            data = {**data, 'revisao_prioridade': self.priority_revision}
        result = super().patch(collection, identifier, self.stored(data), (self.stored(previous[0]), previous[1]))
        return self.normalized(result)

    @classmethod
    def order_query(cls, status, limit, priority=False):
        query = super().order_query(status, limit, priority)
        where = query['structuredQuery']['where']
        by_status = where['compositeFilter']['filters'][0] if priority else where
        by_status['fieldFilter']['value'] = encode(cls.states[status])
        return query

    def read_orders(self, status, limit, priority=False):
        return [self.normalized(row) for row in super().read_orders(status, limit, priority)
                if row[0].get('execution_mode') == 'brbrand']
