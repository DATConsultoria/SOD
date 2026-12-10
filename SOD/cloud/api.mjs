import {collection, doc, getDocFromServer, getDocsFromServer, limit, onSnapshot, orderBy, query, runTransaction, serverTimestamp, startAfter, where} from 'firebase/firestore';
import {addEvent, barcodeDigits, clean, csvReport, defaultPayotBonusType, digest, digits, editable, generatedPayotTester, headFields, identifyBarcodeTesters, importMetadata, now, orderErpDraft, prepareOrders, quantity, settingsDefaults, today, validCnpj, validCode, validate} from './business.mjs';
import {parseFile,analyzeCompanyFile} from './spreadsheet.mjs';
import {listCompanies,saveCompany,selectedCompany,bindCompany} from './empresas.mjs';
import {organizationRef, saveOrganizationRecord} from './organizacao.mjs';
import {ACCESS_LIMIT, ACCESS_LIMIT_MESSAGE, accessRequests, decideAccessRequest} from './solicitacoes.mjs';
import {readPayotCatalog} from './payot-catalog.mjs';
import {brBrandFields,displayStatus,isBrBrand,prepareBrBrandOrders,runningBrBrand,validateBrBrandOrder,waitingBrBrand} from './brbrand.mjs';

const operationalOrder = order => !order.is_demo && order.status !== 'simulated';
const visibleOrder = (order, includeLegacyRemoved = false) => operationalOrder(order)
  && order.status !== 'cancelled' && (!order.removido_em || (includeLegacyRemoved && order.status === 'confirmed'));
const activeOrder = order => operationalOrder(order) && ['queued','running'].includes(displayStatus(order.status));
const operationalProduct = product => !product.is_demo;
const productionSettings = settings => ({...settingsDefaults, ...settings, mode:'selenium'});
const QUEUE_STAGE = 'Aguardando o Piloto de Pedidos.';
const customerLookupSupported = agent => (agent?.versao_fila || 0) >= 3;
const resolvesCustomerName = agent => (agent?.versao_fila || 0) >= 4;
const PILOT_CODE_REQUIRED = 'Atualize o Piloto para a versão 1.7.39 ou superior para processar pedidos com apenas o código do cliente.';
const PILOT_LOOKUP_REQUIRED = 'Importe no Piloto o perfil de busca por CNPJ, reconecte e tente enviar o pedido novamente.';
const pilotOnline = agent => Date.now() - Date.parse(agent?.last_seen) < 125000;
const pilotIssues = agent => Array.isArray(agent?.issues)
  ? agent.issues.filter(issue => typeof issue === 'string' && issue.trim()).slice(0, 8) : [];
const legacyCustomerIssues = new Set(['Informe o nome do cliente.', 'Informe código ERP e loja cadastral do cliente.', 'CNPJ do cliente inválido.']);
const hasLegacyCustomerIssue = order => order?.status === 'pending'
  && order.issues?.some(issue => legacyCustomerIssues.has(issue));
const needsPayotRemittance = order => order.supplier === 'PAYOT' && ['tester','bonus'].includes(order.modality);
const needsPayotBonusSelection = order => order.supplier === 'PAYOT' && order.modality === 'bonus';
const canQueueOrder = (order, agent) =>
  (!needsPayotRemittance(order) || agent?.versao_fila >= (needsPayotBonusSelection(order) ? 7 : 6)) && (order.cnpj
  ? (order.client_name || resolvesCustomerName(agent))
    && ((order.client_code && order.client_shop) || customerLookupSupported(agent))
  : validCode(order.client_code) && (agent?.versao_fila || 0) >= 5);

function pilotQueueIssue(order, agent) {
  const payot = needsPayotRemittance(order);
  const requirement = payot ? 'remessas Payot' : order.cnpj ? 'busca por CNPJ' : 'busca pelo código do cliente';
  if (!pilotOnline(agent)) {
    return `Conecte o Piloto desta empresa no computador que acessa o Protheus com o perfil de ${requirement}. Depois, envie o pedido novamente.`;
  }
  if (agent.ready === false) {
    const reason = pilotIssues(agent)[0]?.trim();
    if (payot) return reason ? `O Piloto está conectado, mas a remessa Payot aguarda a preparação do Protheus. ${reason}`
      : 'O Piloto está conectado e ainda está preparando o Protheus para as remessas Payot.';
    return [reason ? `O Piloto está conectado, mas o perfil precisa de configuração. ${reason}`
      : 'O Piloto está conectado e o perfil precisa de configuração.',
    `Importe o perfil de ${requirement} no computador do robô, reconecte e envie o pedido novamente.`].join(' ');
  }
  if (payot && !(agent?.versao_fila >= 6)) {
    return 'O Piloto conectado ainda não informou suporte a remessas Payot. Atualize o Piloto no computador que acessa o Protheus.';
  }
  if (needsPayotBonusSelection(order) && !(agent?.versao_fila >= 7)) {
    return 'Atualize o Piloto para selecionar o tipo de bonificação da Payot no Protheus e tente enviar novamente.';
  }
  return order.cnpj ? PILOT_LOOKUP_REQUIRED : PILOT_CODE_REQUIRED;
}
const importHeader = ['client_name','client_code','client_shop','destination','delivery_date','note'];

function validateImportCustomer(cnpj,code,prefix='') {
  if (cnpj && !validCnpj(cnpj)) throw Error(prefix+'Informe um CNPJ válido ou limpe o campo para usar somente o código do cliente.');
  if (!cnpj && !code) throw Error(prefix+'Informe o CNPJ ou o código do cliente para enviar à fila.');
  if (code && !validCode(code)) throw Error(prefix+'Informe um código do cliente válido.');
}

function importContent(order) {
  const header = importHeader.map(field => order[field] || '');
  const items = (order.items || []).map(item => [
    item.ean || '', item.source_code || '', item.description || '',
    item.supplied_target || '', item.source_qty ?? item.qty, item.input_errors || [],
    item.permite_provador ?? null,
    ...(generatedPayotTester(order,item) ? [true] : []),
    ...(item.pendencia_catalogo_payot ? [item.pendencia_catalogo_payot] : []),
  ]);
  return JSON.stringify(isBrBrand(order.supplier)
    ? [header, items, brBrandFields(order), (order.items||[]).map(item=>[item.brbrand_discount ?? null,item.brbrand_search_tester === true])]
    : [header, items, ...(needsPayotBonusSelection(order) && order.bonus_type && order.bonus_type !== defaultPayotBonusType
      ? [order.bonus_type] : [])]);
}

function queueOrder(order, arrival) {
  if (isBrBrand(order.supplier)) {
    const stage = 'Aguardando o robô Br Brand.';
    return addEvent({...order,status:waitingBrBrand,execution_mode:'brbrand',external_ref:'',stage,entrada_fila:arrival},stage);
  }
  return addEvent({...order, status:'queued', execution_mode:'selenium', external_ref:'', stage:QUEUE_STAGE, entrada_fila:arrival}, QUEUE_STAGE);
}

function queueTime(order) {
  if (typeof order.entrada_fila?.toMillis === 'function') return order.entrada_fila.toMillis();
  const waiting = order.events?.find(event => event.message === QUEUE_STAGE);
  return Date.parse(order.entrada_fila || waiting?.created_at || order.updated_at || order.created_at) || 0;
}

export class CloudApi {
  constructor(db, uid, storage = null, perfil = 'administrador', actor = '') {
    this.db = db;
    this.uid = uid;
    this.storage = storage;
    this.perfil = perfil;
    this.actor = actor;
    this.titular = !storage && actor === uid;
    this.acessos = [];
    this.solicitacoes = [];
    this.accessRequestsError = false;
    this.orders = [];
    this.queue = null;
    this.organization = null;
    this.clients = [];
    this.products = [];
    this.settings = {...settingsDefaults};
    this.agent = {};
    this.agentBrBrand = {};
    this.priorityEnabled = false;
    this.unsubscribers = [];
    this.cachedSources = new Set();
  }

  ref(group, id) { return this.storage ? {group, id} : doc(this.db, 'users', this.uid, group, id); }
  list(group) { return collection(this.db, 'users', this.uid, group); }

  transaction(task) { return this.storage ? this.storage.transaction(task) : runTransaction(this.db, task); }
  validateOrder(order, settings = this.settings) {
    if (isBrBrand(order.supplier)) return validateBrBrandOrder(order);
    return validate(order, settings, this.products, {
      lookupCustomer:true, resolvesCustomerName:true,
      earliestDelivery:order.supplier === 'PAYOT' && !order.is_demo ? today() : '',
    });
  }
  canDisplayOrder(order) {
    return visibleOrder(order, this.perfil === 'administrador');
  }

  displayOrder(order) {
    if (isBrBrand(order.supplier)) return {...order,status:displayStatus(order.status)};
    if (hasLegacyCustomerIssue(order)) order = this.validateOrder(order);
    const draft = orderErpDraft(order);
    return draft ? {...order,erp_draft:draft} : order;
  }

  start(onChange = () => {}) {
    let scheduled = false;
    const notify = () => {
      if (scheduled || this.closed) return;
      scheduled = true;
      queueMicrotask(() => {
        scheduled = false;
        if (!this.closed) onChange();
      });
    };
    if (this.storage) {
      this.unsubscribers.push(() => this.storage.close());
      return this.storage.start(snapshot => {
        this.syncError = null;
        this.agent = snapshot.agent;
        if (snapshot.orders) {
          this.orders = snapshot.orders.filter(order => this.canDisplayOrder(order));
          this.clients = snapshot.clients;
          this.products = snapshot.products.filter(operationalProduct);
          this.settings = productionSettings(snapshot.settings);
        }
        notify();
      }, error => { this.syncError = error; notify(); });
    }

    const listen = (ref, accept, onError = error => { this.syncError = error; }) => new Promise((resolve, reject) => {
      let initialized = false;
      this.unsubscribers.push(onSnapshot(ref, {includeMetadataChanges:true}, snapshot => {
        if (snapshot.metadata.fromCache) {
          this.cachedSources.add(ref);
        } else {
          this.cachedSources.delete(ref);
          initialized = true;
        }
        if (initialized && (!snapshot.metadata.fromCache || snapshot.metadata.hasPendingWrites)) {
          accept(snapshot);
          resolve();
        }
        notify();
      }, error => { onError(error); reject(error); notify(); }));
    });
    const loadList = (group, source = this.list(group), isVisible, onError) => listen(source, snapshot => {
      const entries = snapshot.docs.map(entry => ({...entry.data({serverTimestamps:'estimate'}), id:entry.id}));
      this[group] = isVisible ? entries.filter(isVisible) : entries;
    }, onError);
    const loads = [
      listen(organizationRef(this.db, this.uid), snap => { this.organization = snap.data() || null; }),
      loadList('orders', query(this.list('orders'), orderBy('seq', 'desc'), limit(500)), order => this.canDisplayOrder(order)),
      loadList('queue', query(this.list('orders'), where('status', 'in', ['queued','running',waitingBrBrand,runningBrBrand])), activeOrder),
      loadList('clients'), loadList('products', this.list('products'), operationalProduct),
      listen(this.ref('config','settings'), snap => { this.settings = productionSettings(snap.data()); }),
      listen(this.ref('config','agent'), snap => { this.agent = snap.data() || {}; }),
      listen(this.ref('config','agent_brbrand'), snap => { this.agentBrBrand = snap.data() || {}; }),
      listen(this.ref('config','prioridade_fila'), snap => { this.priorityEnabled = snap.exists(); })
    ];
    if (this.perfil === 'administrador') {
      loads.push(loadList('acessos'));
      loads[0].then(() => {
        if (this.closed || !this.organization?.codigo) return;
        const requests = query(accessRequests(this.db, this.organization.codigo), where('status', '==', 'pendente'));
        return loadList('solicitacoes', requests, undefined, () => { this.accessRequestsError = true; });
      }).catch(() => {});
    }
    return Promise.all(loads);
  }

  close() {
    this.closed = true;
    this.unsubscribers.forEach(unsubscribe => unsubscribe());
  }

  observeOrder(id, onChange, onError) {
    if (this.storage) return () => {};
    return onSnapshot(this.ref('orders', id), snapshot => {
      if (snapshot.metadata.fromCache && !snapshot.metadata.hasPendingWrites) return;
      const order = snapshot.data();
      onChange(order && this.canDisplayOrder(order) ? this.displayOrder({...order, id:snapshot.id}) : null);
    }, onError);
  }

  connector(agent = this.agent) {
    const online = pilotOnline(agent);
    const minVersion = this.priorityEnabled ? 2 : 1;
    const outdated = !this.storage && online && !(agent.versao_fila >= minVersion);
    const issues = pilotIssues(agent);
    return {
      ready: Boolean(online && agent.ready && !outdated), online, update_required:outdated, last_seen:agent.last_seen || '',
      customer_lookup:customerLookupSupported(agent),
      issues: outdated ? ['Atualize o Piloto de Pedidos para a versão 1.7.3 para processar a fila.']
        : online ? (agent.ready ? [] : issues.length ? issues : ['O perfil do Protheus precisa ser configurado no Piloto de Pedidos.'])
        : issues.length ? ['Piloto desconectado. Último aviso: ' + issues[0]]
        : ['Abra Piloto de Pedidos no menu Iniciar e conecte à empresa desta fila.']
    };
  }

  snapshot() {
    if (this.syncError) throw Error('A conexão com o banco foi interrompida. Confira a conexão.');
    const events = this.orders.flatMap(order => (order.events || []).map(event => ({...event, seq:order.seq, client_name:order.client_name})));
    events.sort((a, b) => b.created_at.localeCompare(a.created_at));
    const queue = [...(this.queue ?? this.orders.filter(activeOrder))].sort((a,b)=>
      Number(b.prioridade_fila === true)-Number(a.prioridade_fila === true) || queueTime(a)-queueTime(b) || a.seq-b.seq || a.id.localeCompare(b.id));
    return {orders:this.orders.map(order=>this.displayOrder(order)), queue:queue.map(order=>this.displayOrder(order)), priority_supported:!this.storage, synchronized:this.cachedSources.size === 0,
      clients:this.clients, products:this.products, settings:this.settings, empresas:listCompanies(this.settings), empresa:this.organization,
      connector:this.connector(), brbrand_connector:{
        ready:pilotOnline(this.agentBrBrand)&&this.agentBrBrand.ready === true,
        online:pilotOnline(this.agentBrBrand), last_seen:this.agentBrBrand.last_seen || ''
      }, events:events.slice(0, 12), local_date:today(),
      acl:{perfil:this.perfil, titular:this.titular, empresa:!this.storage ? this.uid : '',
        acessos:this.acessos, solicitacoes:this.solicitacoes, erro_solicitacoes:this.accessRequestsError, limite_convites:ACCESS_LIMIT}};
  }

  async saveOrganization(data) {
    const empresa = await saveOrganizationRecord(this.db, this.uid, data.nome ?? '');
    this.organization = empresa;
    return empresa;
  }

  async saveReadingCompany(data) {
    const ref=this.ref('config','settings');
    const result=await this.transaction(async transaction=>{
      const current=productionSettings((await transaction.get(ref)).data());
      const {company,overrides}=saveCompany(current,data);
      const settings={...current,empresas_leitura:overrides};
      transaction.set(ref,settings);
      return {company,settings};
    });
    this.settings=result.settings;
    return result.company;
  }

  async updateAccess(data, method) {
    const email = clean(data.email, 254).toLowerCase();
    if (!/^[^\s/@]+@[^\s/@]+\.[^\s/@]+$/.test(email)) throw Error('Informe um e-mail válido.');
    if (method !== 'DELETE' && !['administrador','operador','consulta','piloto'].includes(data.perfil)) {
      throw Error('Selecione um perfil de acesso.');
    }
    const ref = this.ref('acessos', email);
    const quota = this.ref('config','convites');
    let totalRead, saved;
    for (let attempt = 0; attempt < 3; attempt++) {
      try {
        saved = await this.transaction(async transaction => {
          totalRead = undefined;
          const current = (await transaction.get(ref)).data();
          if (!this.titular && (current?.perfil === 'administrador' || (method !== 'DELETE' && data.perfil === 'administrador'))) {
            throw Error('Somente o titular da empresa pode conceder, alterar ou revogar acessos de administrador.');
          }
          if (method === 'DELETE' && !current) return null;
          if (data.modo === 'novo' && current) throw Error('Este e-mail já tem acesso. Use Editar para mudar o perfil.');
          if (data.modo === 'editar' && !current) throw Error('Esse acesso foi revogado. Confira a lista da equipe.');
          if (!current || method === 'DELETE') {
            const count = (await transaction.get(quota)).data()?.total;
            if (count === undefined && (current || this.acessos.length)) {
              throw Error('A contagem de acessos ainda está sendo sincronizada. Atualize o painel.');
            }
            totalRead = count ?? 0;
            if (method !== 'DELETE' && totalRead >= ACCESS_LIMIT) throw Error(ACCESS_LIMIT_MESSAGE);
            const delta = method === 'DELETE' ? -1 : 1;
            transaction.set(quota,{total:totalRead+delta,email,acao:delta===1?'adicionar':'revogar'});
          }
          if (method === 'DELETE') {
            transaction.delete(ref);
            return null;
          }
          const access = {perfil:data.perfil, usuario_id:current?.usuario_id || ''};
          transaction.set(ref, access);
          return access;
        });
        break;
      } catch (error) {
        if (error.code !== 'permission-denied' || totalRead === undefined) throw error;
        // Rules may reject a competing change before the transaction gets an automatic retry.
        const currentTotal = (await getDocFromServer(quota)).data()?.total ?? 0;
        if (method !== 'DELETE' && currentTotal >= ACCESS_LIMIT) throw Error(ACCESS_LIMIT_MESSAGE);
        if (currentTotal === totalRead || attempt === 2) throw error;
      }
    }
    this.acessos = this.acessos.filter(access => access.id !== email);
    if (saved) this.acessos.push({...saved,id:email});
    return saved;
  }

  async import(parsed, metadata, filename, companyId, send = false) {
    const supplier = clean(metadata?.supplier || parsed.metadata?.supplier || 'PAYOT',40).toUpperCase();
    const brBrand = isBrBrand(supplier);
    if (brBrand && this.storage) throw Error('A fila Br Brand requer a operação no Firestore.');
    const identified = brBrand ? parsed : identifyBarcodeTesters(parsed,this.products,supplier);
    const groups = parsed.order_groups || [];
    if (groups.length && supplier !== 'PAYOT') throw Error('A separação de pedidos por cliente está disponível para Payot.');
    const {cnpj,reference,client_name,client_code,client_shop,destination,order_customers,...common} = metadata || {};
    const orders = groups.length ? groups.flatMap(group => {
      const entered = order_customers?.[group.rows[0]] || (groups.length === 1 ? {cnpj,reference,client_name,client_code,client_shop,destination} : {});
      const manualCnpj = digits(entered.cnpj);
      const manualCode = clean(entered.client_code);
      if (send) validateImportCustomer(manualCnpj,manualCode,`Pedido ${group.reference}. `);
      const rows = new Set(group.rows);
      const single = {...identified, items:identified.items.filter(item=>rows.has(item.row)),
        metadata:{...identified.metadata, reference:clean(entered.reference)||group.reference, client_name:clean(entered.client_name),
          destination:clean(entered.destination)||group.destination, order_date:group.order_date, delivery_date:group.delivery_date || '', client_code:'',client_shop:''}};
      const customer = importMetadata(single,this.clients.filter(client=>client.representacao_id===companyId),filename,manualCnpj,'',
        {useSavedClientCodes:false});
      return prepareOrders(single,{...customer,...common,cnpj:manualCnpj,client_code:manualCode,client_shop:clean(entered.client_shop),
        client_name:customer.client_name || group.client_name},filename);
    }) : brBrand ? prepareBrBrandOrders(parsed, metadata, filename) : prepareOrders(identified, metadata, filename);
    if (supplier === 'PAYOT' && common.modalities?.includes('bonus') && !orders.some(needsPayotBonusSelection)) {
      throw Error('Nenhum pedido de bonificação foi gerado. Confira as quantidades da planilha.');
    }
    if (!orders.length) throw Error('Não há quantidades para as modalidades selecionadas.');
    if (orders.length > 100) throw Error('Limite de 100 pedidos por importação. Divida a planilha em arquivos menores.');
    const keys = await Promise.all(orders.map(order => digest(JSON.stringify([
      order.is_demo, order.supplier, order.cnpj || (order.client_code ? 'codigo:' + order.client_code.toUpperCase() : ''),
      order.reference.toLowerCase(), order.modality
    ]))));
    const contentHashes = await Promise.all(orders.map(order => digest(importContent(order))));
    if (new Set(keys).size !== keys.length) throw Error('A planilha contém pedidos repetidos para o mesmo cliente e modalidade.');
    return this.transaction(async transaction => {
      const counter = this.ref('config', 'counter');
      const slots = keys.map(async key => {
        let id = key;
        while (true) {
          const ref = this.ref('orders', id);
          const previous = (await transaction.get(ref)).data();
          if (previous?.status !== 'cancelled') return {id, ref, previous, reimport: id !== key};
          // Keep the cancelled record and let concurrent imports compete for the same replacement.
          id = await digest(`reimport:${id}`);
        }
      });
      const [counterSnapshot, settingsRecord, agentRecord, ...targets] = await Promise.all([
        transaction.get(counter), transaction.get(this.ref('config','settings')),
        transaction.get(this.ref('config','agent')), ...slots
      ]);
      const settings = productionSettings(settingsRecord.data());
      selectedCompany(settings, companyId);
      const arrival = this.storage ? now() : serverTimestamp();
      for (const [index, {previous}] of targets.entries()) {
        if (!previous) continue;
        if (previous.removido_em) {
          throw Error('Esta referência foi removida da lista. Um administrador pode excluí-la definitivamente em Pedidos → Concluídos para reimportar a planilha.');
        }
        if (!operationalOrder(previous)) {
          throw Error('Esta referência já foi usada em um registro arquivado. Confira a referência de origem do pedido.');
        }
        const savedHash = previous.import_content_hash || await digest(importContent(previous));
        if (savedHash !== contentHashes[index]) {
          throw Error(`O pedido ${previous.number || orders[index].reference} já usa esta referência com dados diferentes. Abra o pedido existente para corrigir os dados ou use outra referência se for um novo pedido.`);
        }
      }
      let seq = Number(counterSnapshot.data()?.seq || 0);
      let inserted = 0;
      let queued = 0;
      let pending = 0;
      let pilotMessage;
      let reimported = 0;
      const ids = [];
      // Não deixe pedidos posteriores ultrapassarem um pedido pendente ou
      // previamente importado que ainda não foi confirmado.
      const batchBlocked = groups.length && send && orders.some((source,index) => {
        const previous = targets[index].previous;
        if (previous) return previous.status !== 'confirmed';
        const checked = this.validateOrder(source,settings);
        return checked.status !== 'ready' || !canQueueOrder(checked,agentRecord.data());
      });
      if (batchBlocked) pilotMessage = 'O lote foi criado para revisão. Confira todos os pedidos e coloque-os na fila juntos, em ordem.';
      for (let index = 0; index < orders.length; index++) {
        const {id, ref, previous, reimport} = targets[index];
        ids.push(id);
        if (previous) continue;
        seq++;
        const order = this.validateOrder({...orders[index], id, seq, number:`NX-${String(seq).padStart(5, '0')}`, import_content_hash:contentHashes[index]}, settings);
        const imported = addEvent(order, reimport ? 'Planilha reimportada após cancelamento.' : 'Planilha importada.');
        const sendRequested = send && !batchBlocked && order.status === 'ready';
        const compatible = sendRequested && (brBrand || canQueueOrder(order, agentRecord.data()));
        const entry = compatible ? queueOrder(imported, arrival) : imported;
        if (sendRequested && !compatible && !pilotMessage) pilotMessage = pilotQueueIssue(order, agentRecord.data());
        if (new TextEncoder().encode(JSON.stringify(entry)).length > 750000) {
          throw Error('O pedido é grande demais para salvar. Divida a planilha em pedidos menores.');
        }
        transaction.set(ref, entry);
        inserted++;
        if (reimport) reimported++;
        if (displayStatus(entry.status) === 'queued') queued++;
        if (entry.status === 'pending') pending++;
      }
      if (inserted) transaction.set(counter, {seq});
      return {ids, duplicate:inserted === 0, inserted, queued, pending, reimported,
        ...(pilotMessage ? {pilot_message:pilotMessage} : {})};
    });
  }

  async changeOrder(id, transform) {
    return this.transaction(async transaction => {
      const ref = this.ref('orders', id);
      const snapshot = await transaction.get(ref);
      const current = snapshot.data();
      if (!current || !operationalOrder(current)) throw Error('Pedido não encontrado.');
      const updated = transform(current);
      if (updated) transaction.set(ref, updated);
      return updated || current;
    });
  }

  async cancelOrder(id) {
    const cancelled = await this.changeOrder(id, order => {
      if (order.status === 'cancelled') return null;
      if (!editable.has(order.status) && displayStatus(order.status) !== 'queued') throw Error('O pedido já está em execução ou foi concluído.');
      return addEvent({...order, status:'cancelled', stage:'Cancelado antes do envio.'}, 'Cancelado antes do envio.');
    });
    this.orders = this.orders.filter(order => order.id !== id);
    if (this.queue) this.queue = this.queue.filter(order => order.id !== id);
    return cancelled;
  }

  async deleteSentOrder(id, seq) {
    if (this.perfil !== 'administrador') throw Error('Esta operação exige acesso de administrador.');
    if (!Number.isSafeInteger(seq) || seq < 1) throw Error('Abra o pedido novamente para confirmar a exclusão.');
    await this.transaction(async transaction => {
      const ref = this.ref('orders', id);
      const order = (await transaction.get(ref)).data();
      if (!order) return;
      if (order.seq !== seq) throw Error('O pedido foi substituído por uma nova importação. Atualize a lista.');
      if (!operationalOrder(order) || order.status !== 'confirmed') {
        throw Error('Somente pedidos enviados podem ser excluídos.');
      }
      transaction.delete(ref);
    });
    this.orders = this.orders.filter(order => order.id !== id || order.seq !== seq);
    return {ok:true};
  }

  async revalidate() {
    for (const order of this.orders.filter(order => editable.has(order.status))) {
      await this.changeOrder(order.id, current => editable.has(current.status) ? this.validateOrder(current) : null);
    }
    return {ok:true};
  }

  async saveProduct(data) {
    const editId = clean(data.id, 128);
    const product = Object.fromEntries(['ean','source_code','description','normal_code','tester_code'].map(key => [key, clean(data[key])]));
    product.supplier = clean(data.supplier, 40).toUpperCase();
    if (product.ean) {
      product.ean = barcodeDigits(product.ean);
      if (!product.ean || product.ean.length > 20) throw Error('Informe um código de barras numérico válido.');
    }
    if (!product.description || !validCode(product.normal_code) || (!product.ean && !product.source_code) || (product.tester_code && !validCode(product.tester_code))) {
      throw Error('Informe uma descrição, um código ERP válido e EAN ou código de origem.');
    }
    const identifiers = [['ean',product.ean], ['source_code',product.source_code]].filter(([,key]) => key);
    const identifierIds = await Promise.all(identifiers.map(pair => digest(JSON.stringify([product.supplier, ...pair]))));
    const updated = await this.transaction(async transaction => {
      const settings = productionSettings((await transaction.get(this.ref('config', 'settings'))).data());
      if (!listCompanies(settings).some(company => company.fornecedor === product.supplier)) {
        throw Error('Selecione uma representação cadastrada nesta empresa.');
      }
      const refs = identifierIds.map(id => this.ref('product_keys', id));
      const keys = await Promise.all(refs.map(ref => transaction.get(ref)));
      const owners = new Set(keys.flatMap(key => key.exists() ? [key.data().product] : []));
      if (owners.size > 1) throw Error('EAN e código de origem pertencem a produtos diferentes.');
      const owner = [...owners][0];
      if (editId && owner && owner !== editId) throw Error('Este EAN ou código de origem já pertence a outra correspondência.');
      const id = editId || owner || crypto.randomUUID();
      const ref = this.ref('products', id);
      const previous = (await transaction.get(ref)).data();
      if (editId && !previous) throw Error('Correspondência não encontrada. Atualize o cadastro e tente novamente.');
      const removed = [['ean',previous?.ean],['source_code',previous?.source_code]].filter(([name,value]) =>
        value && (previous.supplier !== product.supplier || value !== product[name]));
      const obsolete = await Promise.all(removed.map(pair => digest(JSON.stringify([previous.supplier, ...pair]))));
      const oldKeys = await Promise.all(obsolete.map(key => transaction.get(this.ref('product_keys', key))));
      oldKeys.forEach((key,index) => {
        if (key.data()?.product === id) transaction.delete(this.ref('product_keys', obsolete[index]));
      });
      for (const lookup of refs) transaction.set(lookup, {product:id});
      const entry = {...product, id, updated_at:now()};
      transaction.set(ref, entry);
      return entry;
    });
    this.products = [...this.products.filter(value => value.id !== updated.id), updated];
    await this.revalidate();
    return this.products;
  }

  async importPayotCatalog(data) {
    const result = await readPayotCatalog(data);
    if (data.preview === true) return result;
    if (!result.products.length) throw Error('Nenhuma correspondência válida para cadastrar.');

    const candidates = await Promise.all(result.products.map(async product => ({
      product,
      key: this.ref('product_keys', await digest(JSON.stringify(['PAYOT','ean',product.ean]))),
      id: crypto.randomUUID()
    })));
    const imported = await this.transaction(async transaction => {
      const settingsRef = this.ref('config','settings');
      const settings = productionSettings((await transaction.get(settingsRef)).data());
      const createCompany = !listCompanies(settings).some(company => company.fornecedor === 'PAYOT');
      const indexed = await Promise.all(candidates.map(async candidate => {
        const owner = (await transaction.get(candidate.key)).data()?.product;
        const existing = owner ? (await transaction.get(this.ref('products',owner))).data() : null;
        return {...candidate, owner, existing};
      }));
      const added = [], conflicts = [];
      let unchanged = 0;
      for (const {product, key, id, owner, existing} of indexed) {
        if (owner) {
          if (existing?.supplier === 'PAYOT' && barcodeDigits(existing.ean) === product.ean
              && existing.normal_code === product.normal_code) unchanged++;
          else conflicts.push({...product, reason:'EAN com outra correspondência no cadastro do SOD'});
          continue;
        }
        const entry = {id, supplier:'PAYOT', ean:product.ean, source_code:'', description:product.description,
          normal_code:product.normal_code, tester_code:'', payot_catalog_ean:true, updated_at:now()};
        transaction.set(key,{product:id});
        transaction.set(this.ref('products',id),entry);
        added.push(entry);
      }
      if (createCompany && added.length) {
        const {overrides} = saveCompany(settings,{nome:'Payot'});
        transaction.set(settingsRef,{...settings, empresas_leitura:overrides});
      }
      return {added, unchanged, conflicts, companyCreated:createCompany && added.length > 0};
    });
    // The subscription may already have received the new rows while the transaction finished.
    const entries = new Map(this.products.map(product => [product.id,product]));
    for (const entry of imported.added) entries.set(entry.id,entry);
    this.products = [...entries.values()];
    let revalidationFailed = 0;
    for (const order of this.orders.filter(order => order.supplier === 'PAYOT' && editable.has(order.status))) {
      try {
        await this.changeOrder(order.id, current => current.supplier === 'PAYOT' && editable.has(current.status)
          ? this.validateOrder(current) : null);
      } catch {
        revalidationFailed++;
      }
    }
    return {added:imported.added.length, unchanged:imported.unchanged, companyCreated:imported.companyCreated,
      revalidationFailed, issues:[...result.issues,...imported.conflicts]};
  }

  async saveClient(data) {
    const cnpj = digits(data.cnpj), name = clean(data.name), code = clean(data.code);
    if (!name || (clean(data.cnpj) && !validCnpj(cnpj))) throw Error('Informe um CNPJ válido e o nome do cliente.');
    if (code && !validCode(code)) throw Error('Informe um código de cliente válido, com até 60 caracteres.');
    const representacao = listCompanies(this.settings).find(company => company.id === data.representacao_id);
    if (!representacao) throw Error('Selecione a representação do cliente.');
    const brBrand = isBrBrand(representacao.fornecedor);
    if (!cnpj && !brBrand) throw Error('Informe um CNPJ válido e o nome do cliente.');
    if (!cnpj && !code) throw Error('Informe o código do cliente no Mobagile ou o CNPJ de faturamento.');
    const id = `${representacao.id}:${cnpj || 'codigo:' + await digest(code.toUpperCase())}`;
    const originalId = data.cliente_id || '';
    if (originalId && (typeof originalId !== 'string' ||
        !/^(?:\d{14}|[a-z0-9-]+:(?:\d{14}|codigo:[a-f0-9]{64}))$/.test(originalId))) {
      throw Error('Abra o cadastro do cliente novamente.');
    }
    const ref = this.ref('clients', id);
    const client = await this.transaction(async transaction => {
      const target = (await transaction.get(ref)).data();
      if (target && originalId !== id) {
        throw Error(`Já existe um cliente com ${cnpj ? 'este CNPJ' : 'este código no Mobagile'} nesta representação.`);
      }
      const moving = originalId && originalId !== id;
      const originalRef = moving ? this.ref('clients', originalId) : ref;
      const original = moving ? (await transaction.get(originalRef)).data() : target;
      if (originalId && !original) {
        throw Error('Cadastro atualizado em outro computador. Abra o cliente novamente.');
      }
      const existing = original || {};
      if (!brBrand && existing.cnpj && digits(existing.cnpj) !== cnpj) {
        throw Error('O CNPJ do cadastro não pode ser alterado.');
      }
      const saved = {...existing, cnpj, name, representacao_id:representacao.id, destination:clean(data.destination)};
      for (const key of ['code','shop']) {
        if (Object.hasOwn(data,key)) saved[key] = clean(data[key]);
      }
      if (Object.hasOwn(data,'code') && saved.code !== existing.code && !Object.hasOwn(data,'shop') && existing.shop) {
        saved.shop = '';
      }
      transaction.set(ref, saved);
      if (moving) transaction.delete(originalRef);
      return saved;
    });
    this.clients = [...this.clients.filter(entry => entry.id !== id && entry.id !== originalId), {...client,id}];
    return this.clients;
  }

  async saveSettings(data) {
    if (data.mode && data.mode !== 'selenium') throw Error('O envio de pedidos usa o robô ERP.');
    const ref = this.ref('config','settings');
    this.settings = await this.transaction(async transaction => {
      const current = productionSettings((await transaction.get(ref)).data());
      for (const key of ['paused','tester_enabled','bonus_enabled']) {
        if (key in data) current[key] = data[key] === true;
      }
      if ('tester_ratio' in data) current.tester_ratio = quantity(data.tester_ratio);
      if ('tester_rounding' in data) current.tester_rounding = data.tester_rounding;
      if (current.tester_ratio < 1 || current.tester_ratio > 1000 || !['review','floor'].includes(current.tester_rounding)) throw Error('Regra de provador inválida.');
      transaction.set(ref, current);
      return current;
    });
    await this.revalidate();
    return this.settings;
  }

  async enqueue(ids, expectedMode) {
    const unique = [...new Set(ids || [])];
    if (!unique.length || unique.length > 100) throw Error('Selecione de 1 a 100 pedidos.');
    if (expectedMode !== 'selenium') throw Error('Confirme o envio ao ERP antes de colocar os pedidos na fila.');
    const refs = unique.map(id => this.ref('orders', id));
    // Older orders may still have the validation that required manual ERP fields.
    // Persist the revalidation first so pending -> ready -> queued uses the normal permissions.
    await this.transaction(async transaction => {
      const [settingsRecord, ...snapshots] = await Promise.all([
        transaction.get(this.ref('config','settings')), ...refs.map(ref=>transaction.get(ref))
      ]);
      const settings = productionSettings(settingsRecord.data());
      for (const [index, snapshot] of snapshots.entries()) {
        const order = snapshot.data();
        if (hasLegacyCustomerIssue(order) && operationalOrder(order)) {
          transaction.set(refs[index], this.validateOrder(order, settings));
        }
      }
    });
    return this.transaction(async transaction => {
      const [settingsRecord, agentRecord, ...snapshots] = await Promise.all([
        transaction.get(this.ref('config','settings')), transaction.get(this.ref('config','agent')),
        ...refs.map(ref => transaction.get(ref))
      ]);
      const settings = productionSettings(settingsRecord.data());
      const arrival = this.storage ? now() : serverTimestamp();
      snapshots.forEach((snapshot,index) => {
        const original = snapshot.data();
        if (original?.status !== 'ready' || !operationalOrder(original)) throw Error('Selecione apenas pedidos prontos para envio.');
        const order = this.validateOrder(original, settings);
        if (order.status !== 'ready') throw Error(order.issues[0] || 'Dados ou regras mudaram. Revalide o pedido antes de executar.');
        if (isBrBrand(order.supplier)) {
          if (this.storage) throw Error('A fila Br Brand requer a operação no Firestore.');
        } else if (!canQueueOrder(order, agentRecord.data())) throw Error(pilotQueueIssue(order, agentRecord.data()));
        transaction.set(refs[index], queueOrder(order, arrival));
      });
      return {ids:unique};
    });
  }

  async changePriority(id, enabled) {
    if (this.storage || typeof enabled !== 'boolean') throw Error('Prioridade indisponível.');
    return this.transaction(async transaction => {
      const ref = this.ref('orders', id);
      const current = (await transaction.get(ref)).data();
      if (!current || !operationalOrder(current) || displayStatus(current.status) !== 'queued') {
        throw Error('A prioridade só pode ser alterada enquanto o pedido estiver na fila de espera.');
      }
      if ((current.prioridade_fila === true) === enabled) return current;
      const message = enabled ? 'Pedido marcado como prioridade.' : 'Prioridade removida. Pedido voltou à ordem de chegada.';
      const order = addEvent({...current, prioridade_fila:enabled}, message);
      transaction.set(ref, order);
      transaction.set(this.ref('config','prioridade_fila'), {revisao:crypto.randomUUID(), pedido_id:id, atualizado_em:serverTimestamp()});
      return this.displayOrder(order);
    });
  }

  async dispatch(path, method, data = {}) {
    if (!['administrador', 'operador', 'consulta'].includes(this.perfil)) throw Error('Este perfil não tem acesso ao painel.');
    if (path === 'state' && method === 'GET') return this.snapshot();
    const readOnly = method === 'GET' && path.startsWith('orders/');
    if (this.perfil === 'consulta' && !readOnly) throw Error('Sua conta tem acesso de consulta.');
    if (this.perfil !== 'administrador' && (
      ['access','access-request','products','products/payot-catalog','clients','settings','empresa','empresas','empresas/configurar'].includes(path) || path.endsWith('/reconcile')
    )) throw Error('Esta operação exige acesso de administrador.');
    if (path === 'access' && !this.storage && ['POST','DELETE'].includes(method)) return this.updateAccess(data, method);
    if (path === 'access-request' && !this.storage && method === 'POST') {
      if (!['aprovar','recusar'].includes(data.decisao)) throw Error('Selecione uma ação para a solicitação.');
      await decideAccessRequest(this.db,this.organization?.codigo,data.uid,this.actor,
        data.decisao === 'recusar' ? null : data.perfil,this.ref.bind(this));
      return {ok:true};
    }
    if (path === 'empresa' && !this.storage && method === 'POST') return this.saveOrganization(data);
    if (path === 'empresas' && method === 'POST') return this.saveReadingCompany(data);
    if(path==='empresas/configurar'&&method==='POST'){
      const company=data.empresa_id?selectedCompany(this.settings,data.empresa_id):saveCompany(this.settings,{nome:data.nome}).company;
      const detected=await analyzeCompanyFile(data,company);
      const saved=await this.saveReadingCompany({...company,...detected,id:data.empresa_id||''});
      return {empresa:saved,diagnostico:detected.diagnostico};
    }
    if (path === 'preview' || path === 'import') {
      if(!data.empresa_id)throw Error('Selecione a representação antes de escolher a planilha.');
      const company=selectedCompany(this.settings,data.empresa_id);
      const parsed = bindCompany(await parseFile({...data,perfil_leitura:company||{}}),company);
      const manualCnpj = path === 'import' ? digits(data.metadata?.cnpj) : '';
      const clients = this.clients.filter(client => client.representacao_id === company.id);
      const lookupCode = path === 'import' && isBrBrand(company.fornecedor) ? data.metadata?.client_code : '';
      parsed.metadata = importMetadata(parsed, clients, data.filename, manualCnpj, lookupCode,
        {useSavedClientCodes:!manualCnpj || company.fornecedor!=='PAYOT'});
      if (company.fornecedor === 'PAYOT') {
        delete parsed.metadata.client_code;
        delete parsed.metadata.client_shop;
      }
      if (path === 'import' && data.send === true && !parsed.order_groups?.length) {
        const code = clean(data.metadata?.client_code ?? parsed.metadata.client_code);
        validateImportCustomer(manualCnpj,code);
      }
      if(company&&data.metadata?.supplier&&data.metadata.supplier!==company.fornecedor)throw Error('O fornecedor do pedido deve corresponder à representação selecionada.');
      return path === 'preview' ? (isBrBrand(company.fornecedor) ? parsed : identifyBarcodeTesters(parsed,this.products,company.fornecedor))
        : this.import(parsed, data.metadata, data.filename, company.id, data.send === true);
    }
    if (path === 'products') return this.saveProduct(data);
    if (path === 'products/payot-catalog' && method === 'POST') return this.importPayotCatalog(data);
    if (path === 'clients') return this.saveClient(data);
    if (path === 'settings') return this.saveSettings(data);
    if (path === 'revalidate') return this.revalidate();
    if (path === 'enqueue') return this.enqueue(data.ids, data.expected_mode);
    const [group, id, action, itemId] = path.split('/');
    if (group !== 'orders' || !id) throw Error('Recurso não encontrado.');
    if (method === 'GET') {
      let order = this.queue?.find(order => order.id === id) ?? this.orders.find(order => order.id === id);
      if (!order && !this.storage) {
        const snapshot = await getDocFromServer(this.ref('orders', id));
        if (snapshot.exists() && this.canDisplayOrder(snapshot.data())) order = {...snapshot.data(), id:snapshot.id};
      }
      if (!order) throw Error('Pedido não encontrado.');
      return this.displayOrder(order);
    }
    if (action === 'prioridade' && method === 'POST') return this.changePriority(id, data.ativa);
    if (action === 'cancel' && method === 'POST') return this.cancelOrder(id);
    if (action === 'remover' && method === 'DELETE') return this.deleteSentOrder(id, data.seq);
    return this.changeOrder(id, order => {
      if (action === 'reconcile' && method === 'POST') {
        if (order.status !== 'review' || order.execution_mode !== 'selenium') throw Error('Somente pedidos em conferência no ERP podem ser confirmados.');
        const byCnpj = validCnpj(order.cnpj);
        const matches = byCnpj ? digits(data.cnpj) === digits(order.cnpj)
          : validCode(order.client_code) && clean(data.client_code).toUpperCase() === order.client_code.toUpperCase();
        if (!matches) throw Error(byCnpj ? 'Confira o CNPJ deste pedido.' : 'Confira o código do cliente deste pedido.');
        const reference = clean(data.external_ref);
        const draft = orderErpDraft(order);
        const expected = order.external_ref || draft?.reference;
        const validReference = order.external_ref ? /^[A-Za-z0-9][A-Za-z0-9._/-]{0,39}$/ : /^[0-9]{3,12}$/;
        if (!validReference.test(reference)) throw Error('Informe o número do pedido localizado no Protheus.');
        if (expected && reference !== expected) throw Error('O número informado é diferente do número registrado para este pedido.');
        const message = draft?.omitted?.length ? 'Envio parcial conferido manualmente no Protheus.'
          : 'Envio conferido manualmente no Protheus.';
        return addEvent({...order, status:'confirmed', external_ref:reference, stage:message},
          `${message} Pedido ${reference}.`, 'success');
      }
      if (method !== 'PATCH' || !editable.has(order.status)) throw Error('Este pedido não pode ser alterado agora.');
      if (action === 'items') {
        const amount = quantity(data.quantity);
        if (!amount || !order.items.some(item => item.id === itemId)) throw Error('Informe uma quantidade maior que zero para um item do pedido.');
        const items = order.items.map(item => item.id === itemId ? {...item, source_qty:amount, input_errors:[]} : item);
        return addEvent(this.validateOrder({...order,items}), 'Quantidade corrigida e pedido revalidado.');
      }
      const fields = {...headFields(data), ...(isBrBrand(order.supplier) ? brBrandFields(data) : {})};
      const changedCnpj = Object.hasOwn(fields, 'cnpj') && fields.cnpj !== digits(order.cnpj);
      const changedCode = Object.hasOwn(fields, 'client_code') && fields.client_code !== order.client_code;
      const draft = {...order, ...fields};
      if (changedCnpj) {
        Object.assign(draft, {client_name:'', client_code:changedCode || !fields.cnpj ? (fields.client_code ?? order.client_code) : '', client_shop:''});
      } else if (changedCode && !Object.hasOwn(fields, 'client_shop')) {
        draft.client_shop = '';
      }
      const usesOnlyCnpj = !isBrBrand(order.supplier) && validCnpj(draft.cnpj) && !draft.client_code && !draft.client_shop
        && (changedCnpj || order.client_code || order.client_shop);
      if (usesOnlyCnpj) {
        draft.stage = '';
        return addEvent(this.validateOrder(draft), 'O cadastro do cliente será consultado somente pelo CNPJ no Protheus.');
      }
      return addEvent(this.validateOrder(draft), changedCnpj
        ? 'CNPJ atualizado. O cadastro do cliente será consultado novamente no ERP.'
        : 'Dados atualizados e pedido revalidado.');
    });
  }

  async exportHistory() {
    const orders = this.storage ? this.orders : [];
    if (!this.storage) {
      const pageSize = 200;
      let cursor;
      while (true) {
        const constraints = [orderBy('seq','desc'), limit(pageSize)];
        if (cursor) constraints.push(startAfter(cursor));
        const page = await getDocsFromServer(query(this.list('orders'), ...constraints));
        if (this.closed) return;
        for (const record of page.docs) {
          const order = record.data();
          if (visibleOrder(order)) orders.push(order);
        }
        if (page.size < pageSize) break;
        cursor = page.docs.at(-1);
      }
    }
    const url = URL.createObjectURL(new Blob([csvReport(orders.filter(order => !order.removido_em))], {type:'text/csv;charset=utf-8'}));
    const link = document.createElement('a');
    link.href = url;
    link.download = 'historico-sod.csv';
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }
}
