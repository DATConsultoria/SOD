export class SupabaseStore {
  constructor(config, user) {
    this.config = config;
    this.user = user;
    this.revision = null;
    this.abort = new AbortController();
  }

  async rpc(name, args = {}) {
    const token = await this.user.getIdToken();
    const response = await fetch(this.config.url + '/rest/v1/rpc/' + name, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        apikey: this.config.publishableKey,
        Authorization: 'Bearer ' + token,
      },
      body: JSON.stringify(args),
      signal: this.abort.signal,
    });
    const body = await response.json();
    if (!response.ok) {
      const error = Error(body.message || 'Não foi possível acessar o banco do Fluxo.');
      error.code = body.code === '42501' ? 'permission-denied' : body.code;
      throw error;
    }
    return body;
  }

  async start(accept, fail) {
    this.accept = accept;
    this.fail = fail;
    await this.rpc('fluxo_workspace');
    await this.refresh();
    const poll = async () => {
      try {
        await this.refresh();
      } catch (error) {
        if (!this.abort.signal.aborted) this.fail(error);
      } finally {
        if (!this.abort.signal.aborted) this.timer = setTimeout(poll, 3500);
      }
    };
    if (!this.abort.signal.aborted) this.timer = setTimeout(poll, 3500);
  }

  close() {
    clearTimeout(this.timer);
    this.abort.abort();
  }

  refresh() {
    if (this.inFlight) return this.inFlight;
    this.inFlight = this.rpc('fluxo_snapshot', {since_revision: this.revision}).then(snapshot => {
      this.revision = snapshot.revision;
      this.accept(snapshot);
    }).finally(() => { this.inFlight = null; });
    return this.inFlight;
  }

  async transaction(task) {
    for (let attempt = 0; attempt < 5; attempt++) {
      const reads = new Map();
      const writes = [];
      const transaction = {
        get: async (ref) => {
          const key = JSON.stringify(ref);
          if (!reads.has(key)) {
            const promise = this.rpc('fluxo_get', {document_group:ref.group, document_id:ref.id})
              .then(record => ({...ref, revision:record?.revision ?? null, data:record?.data}));
            reads.set(key, promise);
          }
          const result = await reads.get(key);
          return {exists: () => result.revision !== null, data: () => result.data};
        },
        set: (ref, data) => { writes.push({...ref, op:'set', data}); },
        delete: (ref) => { writes.push({...ref, op:'delete'}); },
      };
      const result = await task(transaction);
      if (!writes.length) return result;
      const readChecks = (await Promise.all(reads.values())).map(({group, id, revision}) => ({group, id, revision}));
      try {
        await this.rpc('fluxo_commit', {read_checks:readChecks, writes});
      } catch (error) {
        if (error.code === '40001' && attempt < 4) continue;
        throw error;
      }
      if (this.inFlight) await this.inFlight.catch(() => {});
      try { await this.refresh(); }
      catch (error) { if (!this.abort.signal.aborted) this.fail(error); }
      return result;
    }
  }
}
