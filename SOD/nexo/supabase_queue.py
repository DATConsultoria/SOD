"""Use the Firebase sign-in token to access the authorized company queue."""
import json
import re

from .firebase_queue import FirebaseError, FirestoreQueue, request


def read_supabase_config(path):
    config = json.loads(path.read_text(encoding='utf-8-sig'))
    if not (
        isinstance(config, dict)
        and re.fullmatch(r'https://[a-z0-9]+\.supabase\.co', str(config.get('url', '')))
        and re.fullmatch(r'sb_publishable_[a-zA-Z0-9_-]+', str(config.get('publishableKey', '')))
    ):
        raise ValueError('Use a URL do projeto e a chave publicável do Supabase.')
    return {key: config[key] for key in ('url', 'publishableKey')}


class SupabaseQueue(FirestoreQueue):
    def __init__(self, config, email, password):
        super().__init__(config, email, password)
        supabase = config['supabase']
        self.rpc_url = supabase['url'] + '/rest/v1/rpc/'
        self.headers = {'apikey': supabase['publishableKey']}

    def rpc(self, name, arguments):
        try:
            return request(self.rpc_url + name, arguments, 'POST', self.get_token(), extra_headers=self.headers)
        except FirebaseError as error:
            if error.label == '40001':
                raise FirebaseError(409, 'FAILED_PRECONDITION') from None
            raise

    def get(self, collection, identifier):
        document = self.rpc('fluxo_get', {'document_group': collection, 'document_id': identifier})
        if document is None:
            return None
        return {**document['data'], 'id': identifier}, document['revision']

    def patch(self, collection, identifier, data, previous=None):
        ref = {'group': collection, 'id': identifier}
        revision = self.rpc('fluxo_commit', {
            'read_checks': [{**ref, 'revision': previous[1] if previous else None}],
            'writes': [{**ref, 'op': 'set', 'data': data}],
        })
        return {**data, 'id': identifier}, revision

    def orders(self, status, limit):
        documents = self.rpc('fluxo_queue', {'order_status': status, 'max_results': limit})
        return [(document['data'], document['revision']) for document in documents]
