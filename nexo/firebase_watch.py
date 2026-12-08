"""Wake the local Piloto when the next order or company settings change."""
import json
import threading

import grpc
from google.cloud.firestore_v1.services.firestore.transports import FirestoreGrpcTransport
from google.cloud.firestore_v1.types import ListenRequest, StructuredQuery, Target, TargetChange


class QueueWatch:
    def __init__(self, queue, changed, endpoint='firestore.googleapis.com:443', credentials=None):
        self.queue = queue
        self.changed = changed
        self.closed = threading.Event()
        self.ready = threading.Event()
        self.channel = (grpc.insecure_channel(endpoint) if credentials is False
                        else grpc.secure_channel(endpoint, credentials or grpc.ssl_channel_credentials()))
        self.transport = FirestoreGrpcTransport(channel=self.channel)
        self.thread = threading.Thread(target=self.listen, name='firestore-fila', daemon=True)
        self.thread.start()

    def requests(self, finished):
        parent = self.queue.owner_url.split('/v1/', 1)[1]
        database = parent.split('/documents/', 1)[0]
        for target_id, priority in enumerate((False, True), 1):
            next_order = StructuredQuery.from_json(json.dumps(self.queue.order_query('queued', 1, priority)['structuredQuery']))
            yield ListenRequest(database=database, add_target=Target(target_id=target_id, query={
                'parent': parent, 'structured_query': next_order,
            }))
        yield ListenRequest(database=database, add_target=Target(target_id=3, documents={
            'documents': [f'{parent}/config/settings', f'{parent}/config/prioridade_fila'],
        }))
        finished.wait()

    def listen(self):
        delay = 3
        while not self.closed.is_set():
            finished = threading.Event()
            current = set()
            try:
                prefix = self.queue.database.split('/v1/', 1)[1].removesuffix('/documents')
                updates = self.transport.listen(self.requests(finished), timeout=1800, metadata=(
                    ('authorization', 'Bearer ' + self.queue.get_token()), ('google-cloud-resource-prefix', prefix),
                ))
                for update in updates:
                    action = type(update).pb(update).WhichOneof('response_type')
                    if action == 'target_change':
                        change = update.target_change
                        if change.target_change_type == TargetChange.TargetChangeType.REMOVE:
                            break
                        if change.target_change_type == TargetChange.TargetChangeType.CURRENT:
                            current.update(change.target_ids)
                        if change.target_change_type == TargetChange.TargetChangeType.RESET:
                            current.difference_update(change.target_ids or current.copy())
                            self.ready.clear()
                        if current == {1, 2, 3} and not self.ready.is_set():
                            self.ready.set()
                            self.changed.set()
                            delay = 3
                    elif action in {'document_change', 'document_delete', 'document_remove'}:
                        self.changed.set()
            except (grpc.RpcError, RuntimeError, OSError):
                pass
            finally:
                finished.set()
                self.ready.clear()
            if self.closed.wait(delay):
                break
            delay = min(delay * 2, 30)

    def close(self):
        self.closed.set()
        self.channel.close()
        self.thread.join(timeout=2)
