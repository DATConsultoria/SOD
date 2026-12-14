'use strict';
const paths={flag:'M5 21V4 M5 4h12l-2 4 2 4H5',grid:'M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z',orders:'M7 3h10v4H7z M5 5H3v16h18V5h-2 M7 12h10 M7 16h7',upload:'M12 16V3 M7 8l5-5 5 5 M4 15v6h16v-6',alert:'M12 3L2 21h20L12 3z M12 9v5 M12 18h.01',book:'M4 3h7a3 3 0 013 3v15a4 4 0 00-4-2H4V3z M14 6a3 3 0 013-3h4v16h-3a4 4 0 00-4 2',settings:'M12 8a4 4 0 100 8 4 4 0 000-8 M9 3h6l1 3 3 1 2 5-2 5-3 1-1 3H9l-1-3-3-1-2-5 2-5 3-1z',arrow:'M5 12h14 M14 7l5 5-5 5',chevron:'M9 5l7 7-7 7',down:'M6 9l6 6 6-6',plus:'M12 5v14 M5 12h14',search:'M10.5 3a7.5 7.5 0 110 15 7.5 7.5 0 010-15 M16 16l5 5',check:'M5 12l4 4L19 6',circle:'M21 12a9 9 0 11-18 0 9 9 0 0118 0 M8 12l3 3 5-6',clock:'M21 12a9 9 0 11-18 0 9 9 0 0118 0 M12 7v5l3 2',file:'M14 2H5v20h14V7l-5-5z M14 2v6h5 M8 13h8 M8 17h5',shield:'M12 2l8 4v6c0 5-8 10-8 10S4 17 4 12V6l8-4z M8 12l3 3 5-6',play:'M8 4l13 8-13 8V4z',pause:'M7 4v16 M17 4v16',refresh:'M20 7a9 9 0 10.5 9 M20 2v6h-6',download:'M12 3v13 M7 11l5 5 5-5 M4 17v4h16v-4',close:'M6 6l12 12 M6 18L18 6',edit:'M16 3l5 5-13 13H3v-5L16 3z M13 6l5 5',box:'M3 7l9-5 9 5v10l-9 5-9-5V7z M3 7l9 5 9-5 M12 12v10',activity:'M2 12h5l3-8 4 16 3-8h5',menu:'M4 6h16 M4 12h16 M4 18h16',logout:'M9 4H4v16h5 M13 7l5 5-5 5 M8 12h13',folder:'M3 5h6l2 3h10v13H3V5z',local:'M3 4h18v13H3z M8 21h8 M12 17v4',leaf:'M20 3C6 2 2 12 6 17c5 5 15 0 14-14z M5 19L16 8',filter:'M3 5h18l-7 8v7l-4-2v-5L3 5z'};
const icon=(name,cls='')=>`<svg viewBox="0 0 24 24" aria-hidden="true" class="${cls}"><path d="${paths[name]||paths.box}"/></svg>`;
const integrationCopy=value=>String(value??'').replace(/Robô TOTVS/gi,'Piloto de Pedidos').replace(/\bTOTVS\b/gi,'ERP');
const esc=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const statusNames={ready:'Pronto',pending:'Pendente',queued:'Na fila',running:'Processando',simulated:'Simulado',confirmed:'Enviado',failed:'Falhou',review:'Conferir envio',cancelled:'Cancelado'};
const modes={normal:'Venda',bonus:'Bonificação',tester:'Provador'};
const payotBonusTypes={
  B1:'Inauguração e introdução de marca e produtos – Enxoval',
  B2:'Catálogo e Tabloides',
  B3:'Espaços, móveis específicos das lojas, fachadas e luminosos',
  B4:'Campanha de vendas para balconistas',
  B5:'Ação de vendas – Preços promocionais',
  B6:'Produtos transformados em provadores',
  B7:'Brinde',
  B8:'Amostra grátis',
  B9:'Rebaixa de preço',
  B10:'Reembolso ST'
};
const defaultPayotBonusType='B2';
const state={data:null,view:'orders',filter:'all',search:'',orderRepresentation:'',catalogSearch:'',clientRepresentation:'',selected:new Set(),catalog:'clients',menu:false,file:null,parsed:null,mapping:{},metadata:{},busy:'',importResult:null,syncError:'',empresaId:'',companySearch:''};
let panelReturnFocus=null,toastTimer=null,pollTimer=null;
let workspaceRevision=0;
let importRevision=0;
let detailRequest=0;
let detailSubscription=null,connectionTimer=null,updateFrame=null;
const panelHistory=[];
let pendingEnqueue=[];
const $=selector=>document.querySelector(selector);
const pendingStatus=new Set(['pending','review','failed']);
const completedStatus=new Set(['simulated','confirmed']);
const activeStatus=new Set(['queued','running']);
const accessLabels={administrador:'Administrador',operador:'Operador',consulta:'Consulta',piloto:'Piloto'};
const canAdminister=()=>state.data?.acl?.perfil==='administrador'||(!window.nexoCloud&&!state.data?.acl);
const canOperate=()=>canAdminister()||state.data?.acl?.perfil==='operador';
const simulationMode=()=>!window.nexoCloud&&state.data.settings.mode==='simulation';
const providedTester=item=>[item.description,item.descricao_provador_por_ean].some(value=>String(value??'').trim().toUpperCase().startsWith('PV'));
const canSendOrders=()=>Boolean(window.nexoCloud)||(!state.data.settings.paused&&(simulationMode()||state.data.connector.ready));
const countFormat=new Intl.NumberFormat('pt-BR');
const formatCount=value=>countFormat.format(value??0);
const cnpjDigits=value=>String(value??'').replace(/\D/g,'');
function formatCnpj(value){
  const text=String(value??'');
  const digits=cnpjDigits(text);
  if(digits.length>14||/[^\d./\s-]/.test(text))return text;
  return [digits.slice(0,2),digits.slice(2,5),digits.slice(5,8),digits.slice(8,12),digits.slice(12,14)]
    .reduce((formatted,part,index)=>part?formatted+['','.','.','/','-'][index]+part:formatted,'');
}
function maskCnpj(input,event){
  const value=input.value,formatted=formatCnpj(cnpjDigits(value));
  if(formatted===value)return;
  const cursor=input.selectionStart;
  const preceding=cnpjDigits(value.slice(0,cursor)).length;
  input.value=formatted;
  if(cursor===value.length){input.setSelectionRange(formatted.length,formatted.length);return;}
  let position=0;
  for(let digits=0;position<formatted.length&&digits<preceding;position++){
    if(/\d/.test(formatted[position]))digits++;
  }
  if(event.inputType==='deleteContentForward'&&/[./-]/.test(formatted.charAt(position)))position++;
  input.setSelectionRange(position,position);
}
const orderClient=order=>order.client_name||(order.cnpj?formatCnpj(order.cnpj):order.client_code?('Código '+order.client_code):'Cliente não informado');
const brandMark='<img class="brand-mark" src="/assets/sod-mark.png" width="40" height="40" alt="">';
const fmtDate=v=>new Date(v).toLocaleString('pt-BR',{day:'2-digit',month:'2-digit',hour:'2-digit',minute:'2-digit'});
const formatCalendarDate=value=>String(value??'').replace(/^(\d{4})-(\d{2})-(\d{2})$/,'$3/$2/$1');
const partialShipment=order=>order.status==='confirmed'&&Boolean(order.erp_draft?.omitted?.length);
const groupedOrder=order=>Boolean(order.erp_draft?.consolidated_count);
const badge=o=>`<span class="badge status-${partialShipment(o)?'review':esc(o.status)}"><span class="dot"></span>${o.removido_em?'Removido anteriormente':partialShipment(o)?'Envio parcial':statusNames[o.status]||esc(o.status)}</span>`;
function toast(message,error=false){const el=$('#toast');el.textContent=message;el.className='visible'+(error?' error':'');clearTimeout(toastTimer);toastTimer=setTimeout(()=>el.className='',4500)}
async function api(path,method='GET',body){if(window.nexoCloud)return window.nexoCloud.api(path,method,body);const r=await fetch('/api/'+path,{method,headers:{'Content-Type':'application/json','X-Nexo-Local':'1'},body:body===undefined?undefined:JSON.stringify(body)});const d=await r.json();if(!r.ok){const e=new Error(d.error||'Não foi possível concluir.');e.details=d.details;throw e}return d}
async function refresh(render=true){
  const revision=workspaceRevision;
  const data=await api('state');
  if(revision!==workspaceRevision)return;
  const previous=state.data;
  const connector={ready:data.connector.ready,online:data.connector.online,update_required:data.connector.update_required,issues:data.connector.issues,customer_lookup:data.connector.customer_lookup};
  const orders=data.orders.filter(order=>order.status!=='cancelled');
  state.data={...data,orders,connector};
  for(const id of state.selected){
    if(!orders.some(order=>order.id===id&&order.status==='ready'))state.selected.delete(id);
  }
  const disappeared=id=>previous?.orders.some(order=>order.id===id)&&!orders.some(order=>order.id===id);
  if(detailSubscription&&disappeared(detailSubscription.id))closePanel({all:true});
  if(state.importResult?.ids.some(disappeared)){
    const ids=state.importResult.ids.filter(id=>!disappeared(id));
    state.importResult=ids.length?{...state.importResult,ids}:null;
  }
  if(window.nexoCloud){
    setSyncError(!navigator.onLine||data.synchronized===false?'Sem conexão com o banco. Reconectando automaticamente…':'');
    clearTimeout(connectionTimer);
    const expirations=[data.connector,data.brbrand_connector].filter(conn=>conn?.online)
      .map(conn=>Date.parse(conn.last_seen)+125000-Date.now()).filter(time=>time>0);
    if(expirations.length)connectionTimer=setTimeout(scheduleLiveUpdate,Math.min(...expirations)+10);
  }
  if(!render)return data;
  if(!previous){renderApp();return data;}
  const changed=(...keys)=>keys.some(key=>JSON.stringify(previous[key])!==JSON.stringify(state.data[key]));
  if(state.view==='settings'){
    if(changed('empresa')){updateShell();updateOrganizationFields();}
    if(changed('settings'))updateSettingsFields();
    if(changed('connector'))updateConnector();
    if(changed('acl'))updateAccessPanel();
  }else if(state.view==='orders'?changed('orders','queue','settings','connector','brbrand_connector','empresas'):changed('products','clients','empresas'))renderApp();
  else if(changed('empresa'))updateShell();
  if(changed('empresas')&&$('#company-search'))renderCompanyChoices();
  if(changed('clients'))updateSavedClients();
  return data;
}
function saveImportDraft(){
  const form=$('#metadata-form');
  if(!form||state.busy==='save')return;
  const data=new FormData(form);
  const payotMode=data.get('payot_modality');
  const modalities=payotMode==='mixed'?['normal','bonus']:payotMode?[payotMode]:data.getAll('modalities');
  const common=Object.fromEntries([...data].filter(([name])=>!name.startsWith('group-')&&
    !['modalities','payot_modality','gerar_provadores_payot'].includes(name)));
  if(data.has('cnpj'))common.cnpj=cnpjDigits(data.get('cnpj'));
  const recipients=[...form.querySelectorAll('[data-import-group]')];
  if(recipients.length)common.order_customers=Object.fromEntries(recipients.map(section=>{
    const row=section.dataset.importGroup, prefix=`group-${row}-`;
    const fields=Object.fromEntries([...section.querySelectorAll('[name]')].map(input=>[input.name.slice(prefix.length),input.value]));
    fields.cnpj=cnpjDigits(fields.cnpj);
    return [row,fields];
  }));
  state.metadata={...state.metadata,...common,modalities,
    ...(state.parsed&&data.has('gerar_provadores_payot')?{gerar_provadores_payot:true}:{})};
}
function go(view,filter='all'){
  if(view==='settings'&&!canAdminister())return;
  detailRequest++;
  closePanel({all:true,restore:false});
  const openClients=view==='catalog'&&state.catalog!=='clients';
  const redraw=openClients||state.view!==view||state.filter!==filter||state.search||state.catalogSearch||state.selected.size||state.importResult;
  if(openClients)state.catalog='clients';
  state.view=view;
  state.menu=false;
  state.filter=filter;
  state.search='';
  state.catalogSearch='';
  state.importResult=null;
  state.selected.clear();
  if(redraw||!$('#work-content'))renderApp();
  else updateShell();
  const heading=$('#view-heading');
  heading?.focus({preventScroll:true});
  if(heading&&(heading.getBoundingClientRect().top<70||heading.getBoundingClientRect().top>innerHeight-50)){
    heading.scrollIntoView({block:'start'});
  }
}
function heading(title,subtitle,actions=''){
  return `<div class="page-heading"><div><h1 id="view-heading" tabindex="-1">${title}</h1>${subtitle?`<p>${subtitle}</p>`:''}</div>${actions?`<div class="heading-actions">${actions}</div>`:''}</div>`;
}
const transformButton=()=>`<button class="btn" type="button" data-action="transform-pdf" aria-controls="context-panel">${icon('file')}Transformar</button>`;
const newButton=()=>`<button class="btn btn-primary" type="button" data-action="new-order" aria-controls="context-panel">${icon('plus')}Novo pedido</button>`;
function empty(title,text,actions=''){return `<div class="empty"><div class="empty-icon">${icon('folder')}</div><h3>${title}</h3><p>${text}</p>${actions?`<div class="actions">${actions}</div>`:''}</div>`}
function mountWorkspace(){
  const nav=[['orders','orders','Pedidos'],['catalog','book','Cadastros']];
  const navItem=([view,ic,label])=>`<button class="nav-button" type="button" data-action="nav" data-view="${view}" aria-controls="work-content">${icon(ic)}${label}</button>`;
  $('#app').innerHTML=`
    <div class="shell">
      <button class="menu-backdrop" data-action="menu" type="button" aria-label="Fechar menu" tabindex="-1"></button>
      <aside class="sidebar" id="workspace-menu">
        <div class="brand">${brandMark}<span title="SALESORDERDESK">SOD</span></div>
        <nav class="nav-list" aria-label="Navegação principal">${nav.map(navItem).join('')}</nav>
        <div class="nav-footer">
          ${canAdminister()?navItem(['settings','settings','Configurações']):''}
          ${window.nexoCloud?`<button class="nav-button" type="button" data-action="sign-out">${icon('logout')}Sair da conta</button>`:''}
        </div>
      </aside>
      <div class="main-shell">
        <header class="topbar">
          <button id="menu-toggle" class="icon-button menu-toggle" data-action="menu" aria-label="Abrir menu" aria-controls="workspace-menu" aria-expanded="false">${icon('menu')}</button>
          <div class="topbar-workspace"><strong id="workspace-name" class="topbar-organization" hidden></strong><small class="topbar-descriptor">Plataforma gerenciador de pedidos</small></div>
          ${window.nexoCloud&&accessLabels[state.data.acl?.perfil]?`<span class="workspace-role">${icon('shield')}${accessLabels[state.data.acl.perfil]}</span>`:''}
        </header>
        <main class="content" id="main-content">
          <div id="workspace-banner">${syncBanner()}</div>
          <div class="workspace-board">
            <div id="work-content"></div>
            <aside id="context-panel" class="context-panel" hidden></aside>
          </div>
        </main>
      </div>
    </div>`;
}
function updateShell(){
  const shell=$('#app .shell');
  const workspaceName=$('#workspace-name');
  const organization=state.data.empresa?.nome||'';
  workspaceName.textContent=organization;
  workspaceName.hidden=!organization;
  shell.classList.toggle('menu-open',state.menu);
  const menu=$('#menu-toggle');
  menu.setAttribute('aria-expanded',String(state.menu));
  menu.setAttribute('aria-label',state.menu?'Fechar menu':'Abrir menu');
  menu.innerHTML=icon(state.menu?'close':'menu');
  for(const item of shell.querySelectorAll('.nav-button[data-view]')){
    const active=item.dataset.view===state.view;
    item.classList.toggle('active',active);
    if(active)item.setAttribute('aria-current','location');
    else item.removeAttribute('aria-current');
  }
  syncNavigation();
}
function renderApp(){
  if(!state.data)return;
  if(state.view==='settings'&&!canAdminister())state.view='orders';
  if(!$('#work-content'))mountWorkspace();
  const content=$('#work-content');
  const focused=content.contains(document.activeElement)?document.activeElement:null;
  const focusId=focused?.id,selection=focused?.selectionStart;
  const focusAction=focused?.dataset.action,focusKey=focused?.dataset.view||focused?.dataset.filter||focused?.dataset.tab||focused?.dataset.id;
  const scrollKey=JSON.stringify([state.view,state.filter,state.search,state.orderRepresentation,state.catalog,state.catalogSearch,state.clientRepresentation]);
  const previousRegions=content.dataset.scrollKey===scrollKey
    ?[...content.querySelectorAll('.table-wrap,.preview-table')].map(region=>({
      left:region.scrollLeft,top:region.scrollTop,focused:focused===region
    }))
    :[];
  updateShell();
  content.innerHTML=renderView();
  content.dataset.scrollKey=scrollKey;
  const regions=content.querySelectorAll('.table-wrap,.preview-table');
  previousRegions.forEach((region,index)=>{
    regions[index]?.scrollTo(region.left,region.top);
    if(region.focused)regions[index]?.focus({preventScroll:true});
  });
  const selectAll=$('#select-all');
  if(selectAll){
    const ready=filteredOrders().filter(order=>order.status==='ready');
    const selected=ready.filter(order=>state.selected.has(order.id)).length;
    selectAll.checked=ready.length>0&&selected===ready.length;
    selectAll.indeterminate=selected>0&&selected<ready.length;
  }
  if(focusId){const el=document.getElementById(focusId);if(el){el.focus({preventScroll:true});if(typeof selection==='number'&&el.setSelectionRange)try{el.setSelectionRange(selection,selection)}catch{}}}
  else if(focusAction){
    [...content.querySelectorAll('[data-action]')].find(el=>el.dataset.action===focusAction&&(el.dataset.view||el.dataset.filter||el.dataset.tab||el.dataset.id)===focusKey)?.focus({preventScroll:true});
  }
}
function syncBanner(){
  return state.syncError?`<div class="notice sync-error" id="sync-banner" role="status">${esc(state.syncError)} <button class="btn btn-small" data-action="reload">Recarregar painel</button></div>`:'';
}
function renderView(){
  return ({orders:ordersView,catalog:catalogView,settings:settingsView}[state.view]||ordersView)();
}
function queueState(){
  const queue=state.data.queue??state.data.orders.filter(order=>activeStatus.has(order.status)).sort((a,b)=>
    String(a.updated_at||'').localeCompare(String(b.updated_at||''))||a.seq-b.seq);
  const processing=queue.filter(order=>order.status==='running');
  const waiting=queue.filter(order=>order.status==='queued');
  return {processing,waiting,orders:[...processing,...waiting]};
}
function queueControls(queue){
  const {orders,settings,connector}=state.data;
  const simulation=simulationMode();
  const active=queue.orders.length>0;
  const processing=ordersForRepresentation(queue.processing);
  const waiting=ordersForRepresentation(queue.waiting);
  const next=waiting[0];
  const representation=state.orderRepresentation;
  const brBrand=representation?representation==='brbrand':(next||processing[0])?.execution_mode==='brbrand';
  const worker=brBrand?state.data.brbrand_connector:connector;
  const blocked=!simulation&&!worker?.ready;
  const canQueue=state.filter==='active'&&!active&&canOperate()&&canSendOrders()&&ordersForRepresentation(orders).some(order=>order.status==='ready');
  const badgeStyle=settings.paused||blocked?'pending':'ready';
  const label=settings.paused?'Fila pausada':simulation?'Simulação ativa':
    brBrand?(worker?.ready?'Robô Br Brand conectado':'Aguardando o robô Br Brand'):
    connector.ready?'Piloto conectado':connector.online?'Piloto com configuração pendente':'Aguardando o Piloto';
  const pendingIssue=blocked&&waiting.length?(brBrand?'Abra Robô Br Brand no aplicativo SOD e conecte à empresa desta fila.':connector.issues?.[0]):'';
  const action=`${settings.paused?'Retomar fila':'Pausar fila'}${representation?' geral':''}`;
  return `
    <section class="queue-panel panel" aria-labelledby="queue-title">
      <div class="queue-heading">
        <span class="queue-icon">${icon('activity')}</span>
        <div class="queue-identity">
          <h2 id="queue-title">${simulation?'Fila de simulação':'Fila de pedidos'}</h2>
          <span class="queue-status queue-status--${badgeStyle}"><span class="dot"></span>${label}</span>
        </div>
      </div>
      <dl class="queue-metrics">
        <div><dt>Aguardando</dt><dd class="numeral">${formatCount(waiting.length)}</dd></div>
        <div><dt>Em execução</dt><dd class="numeral">${formatCount(processing.length)}</dd></div>
        <div class="queue-next"><dt>${representation?'Próximo da representação':'Próximo pedido'}</dt><dd>${next?`<button type="button" class="text-link" data-action="detail" data-id="${esc(next.id)}">${esc(next.number)}</button>`:'—'}</dd>${next?.client_name?`<dd class="queue-client" title="${esc(next.client_name)}">${esc(next.client_name)}</dd>`:''}</div>
      </dl>
      <div class="actions queue-actions">
        ${state.filter!=='active'?`<button type="button" class="text-link queue-link" data-action="filter" data-filter="active">Ver fila${icon('arrow')}</button>`:''}
        ${state.filter==='active'&&canAdminister()&&(active||settings.paused)?`<button class="btn btn-small" data-action="pause">${icon(settings.paused?'play':'pause')}${action}</button>`:''}
        ${canQueue?`<button class="btn btn-small" data-action="queue-ready">${icon('play')}${simulation?'Simular pedidos prontos':representation==='brbrand'?'Colocar prontos na fila':'Enviar pedidos prontos'}</button>`:''}
      </div>
      ${pendingIssue?`<p class="queue-notice" role="status">${esc(pendingIssue)}</p>`:''}
    </section>`;
}
function tableRegion(label,contents,className='table-wrap'){
  return `<div class="${className}" role="region" aria-label="${label}" tabindex="0">${contents}</div>`;
}
function priorityControl(order,detail=false){
  if(!state.data.priority_supported||!activeStatus.has(order.status))return '';
  const priority=order.prioridade_fila===true;
  if(order.status!=='queued'||!canOperate())return priority?'<span class="badge priority-badge">Prioridade</span>':'';
  return `<button type="button" class="btn btn-small priority-button" data-action="priority" data-id="${esc(order.id)}"
    ${detail?`id="detail-priority-${esc(order.id)}"`:''} aria-pressed="${priority}">${icon('flag')}Prioridade</button>`;
}
function ordersTable(orders,selectable=true,positions=new Map()){
  const hasReady=selectable&&orders.some(order=>order.status==='ready');
  const selection=selectable?`<th class="checkbox-cell" role="columnheader" scope="col">${hasReady
    ?'<label class="select-all-label"><input type="checkbox" id="select-all" aria-label="Selecionar pedidos prontos" data-action="select-all"><span>Selecionar pedidos prontos</span></label>'
    :'<span class="sr-only">Seleção</span>'}</th>`:'';
  return tableRegion('Tabela de pedidos',`
    <table class="table records-table orders-table" role="table">
      <thead role="rowgroup"><tr role="row">
        ${selection}
        <th role="columnheader" scope="col">Pedido</th>
        <th role="columnheader" scope="col">Cliente / destino</th>
        <th role="columnheader" scope="col">Modalidade</th>
        <th role="columnheader" scope="col">Itens</th>
        <th role="columnheader" scope="col">Situação</th>
        <th role="columnheader" scope="col"><span class="sr-only">Detalhes</span></th>
      </tr></thead>
      <tbody role="rowgroup">${orders.map(order=>`
        <tr role="row"${order.prioridade_fila===true&&activeStatus.has(order.status)?' class="priority-row"':''}>
          ${selectable?`<td class="checkbox-cell record-select" role="cell">${order.status==='ready'
            ?`<input type="checkbox" aria-label="Selecionar ${esc(order.number)}" data-action="select-order" data-id="${esc(order.id)}" ${state.selected.has(order.id)?'checked':''}>`:''}</td>`:''}
          <td class="record-number" role="cell"><span class="order-number numeral">${esc(order.number)}</span>${order.is_demo?'<span class="tag-demo">EXEMPLO</span>':''}</td>
          <td class="record-main" role="cell">
            <strong class="order-client">${esc(orderClient(order))}</strong>
            <div class="subtext order-meta"><span class="mobile-order-number numeral">${esc(order.number)} · </span>${esc(order.destination||'Destino pendente')}</div>
            ${state.filter==='pending'?`<div class="subtext record-issue">${esc(order.issues?.[0]||order.stage)}</div>`:''}
          </td>
          <td class="record-field" role="cell" data-label="Modalidade">${modes[order.modality]}</td>
          <td class="record-field numeral" role="cell" data-label="Itens"><span>${partialShipment(order)?`${formatCount(order.erp_draft.item_count)} de ${formatCount(order.item_count-(order.erp_draft.consolidated_count||0))}`:formatCount(order.status==='confirmed'&&groupedOrder(order)?order.erp_draft.item_count:order.item_count)}<span class="subtext order-units">${formatCount(partialShipment(order)?order.erp_draft.units:order.units)} un.</span></span></td>
          <td class="record-state" role="cell"><div class="order-state-actions">${badge(order)}${priorityControl(order)}</div>${positions.has(order.id)?`<small class="queue-position numeral">${positions.get(order.id)===0?'Próximo pedido':`${formatCount(positions.get(order.id))} à frente${state.orderRepresentation?' na fila geral':''}`}</small>`:''}</td>
          <td class="record-open" role="cell"><button class="row-action" aria-label="Abrir ${esc(order.number)}" data-action="detail" data-id="${esc(order.id)}">${icon('arrow')}</button></td>
        </tr>`).join('')}</tbody>
    </table>`);
}
const normalizeSearch=value=>String(value??'').normalize('NFD').replace(/\p{M}/gu,'').toLocaleLowerCase('pt-BR');
const representationKey=value=>normalizeSearch(value).replace(/[^a-z0-9]/g,'');
function orderRepresentationOptions(queue){
  const names=new Map();
  for(const company of state.data.empresas||[]){
    const key=representationKey(company.fornecedor);
    if(key)names.set(key,company.nome);
  }
  for(const order of [...state.data.orders,...queue.orders]){
    const key=representationKey(order.supplier);
    if(key&&!names.has(key))names.set(key,order.supplier);
  }
  if(state.orderRepresentation&&!names.has(state.orderRepresentation))state.orderRepresentation='';
  return selectableOptions(names,state.orderRepresentation);
}
function ordersForRepresentation(orders){
  return state.orderRepresentation?orders.filter(order=>representationKey(order.supplier)===state.orderRepresentation):orders;
}
function filteredOrders(queue=queueState()){
  const groups={completed:completedStatus,pending:pendingStatus};
  const filter=state.filter;
  const query=normalizeSearch(state.search.trim());
  const source=ordersForRepresentation(filter==='active'?queue.orders:state.data.orders);
  return source.filter(order=>{
    const matchesStatus=filter==='all'||filter==='active'||(groups[filter]?.has(order.status)??order.status===filter);
    const matchesQuery=!query||normalizeSearch([order.client_name,order.cnpj,formatCnpj(order.cnpj),order.destination,order.number,order.reference,order.external_ref].join(' ')).includes(query);
    return matchesStatus&&matchesQuery;
  });
}
function tab(action,key,label,active){
  return `<button class="tab ${active?'active':''}" type="button" data-action="${action}" data-${action==='filter'?'filter':'tab'}="${key}" aria-pressed="${active}">${label}</button>`;
}
function searchBox(id,label,value,placeholder){
  return `<label class="search">${icon('search')}<input type="search" id="${id}" aria-label="${label}" value="${esc(value)}" placeholder="${placeholder}"></label>`;
}
function ordersView(){
  const queue=queueState();
  const representations=orderRepresentationOptions(queue);
  const orders=filteredOrders(queue);
  const hasOrders=state.data.orders.length>0||queue.orders.length>0;
  const positions=new Map(queue.waiting.map((order,index)=>[order.id,index]));
  const activeCount=ordersForRepresentation(queue.orders).length;
  const pendingCount=ordersForRepresentation(state.data.orders).filter(order=>pendingStatus.has(order.status)).length;
  const filtered=Boolean(state.search||state.orderRepresentation||state.filter!=='all');
  const tabs=[['all','Todos'],['ready','Prontos'],['pending','Pendentes'],['active','Na fila'],['completed','Concluídos']];
  const exportButton=window.nexoCloud
    ?`<button class="btn btn-quiet" data-action="export-cloud">${icon('download')}Exportar histórico</button>`
    :`<a class="btn btn-quiet" href="/api/export" download>${icon('download')}Exportar histórico</a>`;
  const importResult=state.importResult;
  const visibleIds=new Set(orders.map(order=>order.id));
  const outsideList=importResult?.ids.find(id=>!visibleIds.has(id));
  const revalidate=canOperate()&&state.filter==='pending'&&orders.some(order=>order.status==='pending'||order.status==='failed');
  return heading('Pedidos','',`${hasOrders?exportButton:''}${transformButton()}${canOperate()?newButton():''}`)+`
    ${state.filter==='active'||queue.orders.length?queueControls(queue):''}
    ${outsideList?`<div class="order-strip panel" role="status">
      <span>${importResult.duplicate?'Pedido existente fora desta lista.':'Pedido registrado.'}</span>
      ${importResult.ids.length===1
        ?`<button class="btn btn-small" data-action="detail" data-id="${esc(outsideList)}">Ver pedido</button>`
        :'<button class="btn btn-small" data-action="clear-order-search">Mostrar todos</button>'}
    </div>`:''}
    ${revalidate?`<div class="order-filter-action"><button class="btn btn-small" data-action="revalidate">${icon('refresh')}Revalidar pedidos</button></div>`:''}
    ${state.selected.size?`<div class="selection-bar"><span>${countFormat.format(state.selected.size)} selecionado(s)</span><button class="btn btn-primary btn-small" data-action="queue-selected">${icon('play')}${simulationMode()?'Simular selecionados':'Enviar selecionados'}</button></div>`:''}
    <section class="panel record-panel" aria-label="Lista de pedidos">
      ${hasOrders||representations?`<div class="toolbar list-toolbar">
        <div class="tabs order-tabs" aria-label="Situação do pedido">${tabs.map(([key,label])=>{
          const count=key==='active'?activeCount:key==='pending'?pendingCount:0;
          return tab('filter',key,count?`${label} <span class="tab-count numeral">${formatCount(count)}</span>`:label,state.filter===key);
        }).join('')}</div>
        <div class="list-filters">
          ${representations?`<select id="order-representation-filter" aria-label="Filtrar pedidos por representação">
            <option value="">Todas as representações</option>${representations}
          </select>`:''}
          ${searchBox('order-search','Buscar na lista de pedidos',state.search,'Cliente, destino ou número…')}
        </div>
      </div>`:''}
      ${orders.length?ordersTable(orders,canOperate(),state.filter==='active'?positions:undefined):filtered
        ?empty('Nenhum pedido encontrado','Ajuste a busca ou os filtros.','<button class="btn" data-action="clear-order-search">Limpar filtros</button>')
        :empty('Nenhum pedido registrado',canOperate()?'Use Novo pedido para importar sua primeira planilha.':'Os pedidos da operação aparecem aqui.',window.nexoCloud?'':'<button class="text-link" data-action="demo">Carregar exemplos</button>')}
      ${orders.length?`<div class="table-foot">${countFormat.format(orders.length)} ${orders.length===1?'pedido':'pedidos'}</div>`:''}
    </section>`;
}
function field(label,name,value='',type='text',extra=''){return `<div class="field"><label for="${name}">${label}</label><input id="${name}" name="${name}" type="${type}" value="${esc(value)}" ${extra}></div>`}
function cnpjField(label,value,extra='',name='cnpj'){
  return field(label,name,formatCnpj(value),'text',`data-cnpj class="numeral" inputmode="numeric" placeholder="00.000.000/0000-00" ${extra}`);
}
function openImportPanel(){
  if(!canOperate())return;
  detailRequest++;
  const existing=$('#import-content');
  if(existing){
    $('#context-title')?.focus();
    return;
  }
  closePanel({all:true,restore:false});
  openCompanyChooser();
}
let pdfOrders=[];
function openPdfTransform(){
  closePanel({all:true,restore:false});
  pdfOrders=[];
  openPanel('Transformar pedidos em planilhas',`<div class="import-section">
    <p>Use um PDF ou uma planilha de pedidos Payot para gerar um XLSX por pedido no modelo Mundo dos Cosméticos.</p>
    <form id="pdf-transform-form">
      <fieldset class="pdf-transform-fields">
        <div class="field"><label for="pdf-transform-mode">Conferência dos produtos</label>
          <select id="pdf-transform-mode" name="mode"><option value="payot">Catálogo Payot</option><option value="other">Outro fornecedor</option></select></div>
        <div class="field" id="pdf-catalog-field"><label for="pdf-catalog-file">Planilha atual do catálogo Payot (.xlsx)</label>
          <input id="pdf-catalog-file" type="file" accept=".xlsx" aria-describedby="pdf-catalog-hint">
          <small id="pdf-catalog-hint" class="muted"></small></div>
        <div class="field"><label for="pdf-transform-file">Arquivo de pedidos</label>
          <input id="pdf-transform-file" type="file" accept="application/pdf,.pdf,.xlsx" required></div>
        <label class="check-option"><input name="homologacao" type="checkbox" checked>Homologação · conferir antes de baixar</label>
        <button class="btn btn-primary" type="submit">${icon('file')}Conferir pedidos</button>
      </fieldset>
    </form>
    <p id="pdf-transform-status" class="subtext gap-top" role="status" aria-live="polite"></p>
    <div id="pdf-transform-results"></div>
  </div>`,'',true);
  const form=$('#pdf-transform-form');
  const input=form.querySelector('#pdf-catalog-file');
  let previousFile;
  input.addEventListener('click',()=>{
    // Permite escolher o mesmo caminho após salvar a nova versão do XLSX.
    previousFile=input.files[0];
    input.value='';
  });
  input.addEventListener('cancel',()=>{
    if(!previousFile)return;
    const selection=new DataTransfer();
    selection.items.add(previousFile);
    input.files=selection.files;
    previousFile=undefined;
  });
  updatePdfTransformForm(form);
}
function updatePdfTransformForm(form){
  const payot=form.elements.mode.value==='payot';
  form.querySelector('button[type="submit"]').textContent=form.elements.homologacao.checked?'Conferir pedidos':'Gerar planilhas';
  form.querySelector('#pdf-transform-file').accept=payot?'application/pdf,.pdf,.xlsx':'application/pdf,.pdf';
  const saved=window.sodPdfTransform?.savedPayotProducts(state.data.products||[]).length||0;
  const input=form.querySelector('#pdf-catalog-file');
  form.querySelector('#pdf-catalog-field').hidden=!payot;
  input.disabled=!payot;
  input.required=payot&&!saved;
  form.querySelector('#pdf-catalog-hint').textContent=saved
    ? 'Anexe a versão atualizada para usá-la nesta conferência. Sem anexo, o SOD usa o catálogo da empresa.'
    : 'Anexe a versão atualizada com o código do produto, o EAN e a descrição.';
  pdfOrders=[];
  $('#pdf-transform-status').textContent='';
  $('#pdf-transform-results').replaceChildren();
}
async function transformPdfFile(form){
  const file=form.querySelector('#pdf-transform-file').files[0];
  if(!file)return;
  const converter=window.sodPdfTransform, status=$('#pdf-transform-status'),results=$('#pdf-transform-results');
  const payot=form.elements.mode.value==='payot';
  const spreadsheet=/\.xlsx$/i.test(file.name);
  const catalogFile=payot?form.querySelector('#pdf-catalog-file').files[0]:null;
  const homologacao=form.elements.homologacao.checked;
  const products=state.data.products||[];
  form.dataset.comparisonStarted='true';
  pdfOrders=[];
  results.replaceChildren();
  if(!converter){status.textContent='O conversor não carregou. Atualize o painel e tente novamente.';return;}
  const fields=form.querySelector('fieldset');
  fields.disabled=true;
  try{
    if(spreadsheet&&!payot)throw Error('Selecione Catálogo Payot para transformar uma planilha de pedidos.');
    status.textContent=catalogFile?'Lendo o catálogo Payot…':spreadsheet?'Lendo a planilha de pedidos…':'Lendo PDF…';
    const catalog=catalogFile?await converter.readPayotCatalogFile(catalogFile):null;
    if(!form.isConnected)return;
    if(payot&&!catalog&&!converter.savedPayotProducts(products).length)throw Error('Anexe a planilha de catálogo Payot.');
    if(spreadsheet)status.textContent='Lendo a planilha de pedidos…';
    const orders=await converter.convert(file,(page,total)=>{
      if(form.isConnected)status.textContent=`Lendo página ${page} de ${total}…`;
    });
    if(!form.isConnected)return;
    pdfOrders=payot?converter.reconcilePayotOrders(orders,products,catalog):orders;
    const items=pdfOrders.flatMap(order=>order.items);
    const pending=items.filter(item=>item.payotIssue);
    const uniqueIssues=new Map(pending.map(item=>[JSON.stringify([item.ean,item.description,item.payotIssue]),item]));
    const bonusCount=orders.filter(order=>order.modality==='bonus').length;
    status.textContent=`${homologacao?'Homologação · ':''}${orders.length} ${orders.length===1?'pedido identificado':'pedidos identificados'} · ${orders.length-bonusCount} de venda · ${bonusCount} de bonificação · ${items.length} produtos${payot?` · ${items.length-pending.length} conferidos · ${pending.length} pendentes`:''}.`;
    results.innerHTML=`${payot?`<p class="subtext gap-top">Catálogo usado · ${esc(catalogFile?.name||'cadastro da empresa')}</p>`:''}
      ${pending.length?`<details class="notice info"><summary>Ver divergências do catálogo</summary>
      <p>Os itens pendentes ficam com o Código Payot em branco. Corrija o catálogo e gere as planilhas novamente.</p>
      <ul>${[...uniqueIssues.values()].map(item=>`<li><strong>${esc(item.description)}</strong> (${esc(item.ean)})<br>${esc(item.payotIssue)}</li>`).join('')}</ul></details>`:''}
      ${homologacao?'<p class="notice info gap-top">Confira os pedidos e os itens abaixo. Marque a conferência para liberar as planilhas. Esta etapa funciona no navegador, sem enviar pedidos à fila.</p><label class="check-option"><input type="checkbox" id="pdf-homologacao-confirmada">Conferi os tipos e as quantidades</label>':''}
      <button class="btn btn-primary gap-top" type="button" data-action="download-all-pdf" ${homologacao?'disabled':''}>${icon('download')}Baixar todas em ZIP</button>
      <ul class="pdf-orders gap-top">${pdfOrders.map((order,index)=>{
        const count=order.items.filter(item=>item.payotIssue).length;
        const qty=order.items.reduce((sum,item)=>sum+item.qty,0);
        const mode=order.modality==='bonus'?'Bonificação':'Venda';
        const customer=[order.client,order.destination].filter((value,i,values)=>value&&values.indexOf(value)===i).join(' · ');
        return `<li><div><strong>Pedido ${esc(order.reference)} · ${mode}</strong><span>${esc(customer)} · ${formatCount(order.items.length)} produtos · ${formatCount(qty)} unidades${count?` · ${count} pendentes`:''}</span>
          ${homologacao?`<details><summary>Conferir itens</summary><ul class="pdf-item-review">${order.items.map(item=>`<li>${esc(item.description)} · EAN ${esc(item.ean)} · ${formatCount(item.qty)} un.${item.payotCode?` · Cód. Payot ${esc(item.payotCode)}`:''}</li>`).join('')}</ul></details>`:''}
          </div><button type="button" class="btn btn-small" data-action="download-pdf-order" data-index="${index}" aria-label="Baixar planilha do pedido ${esc(order.reference)}" ${homologacao?'disabled':''}>Baixar</button></li>`;
      }).join('')}</ul>`;
    const review=results.querySelector('#pdf-homologacao-confirmada');
    review?.addEventListener('change',()=>results.querySelectorAll('[data-action^="download-"]').forEach(button=>{button.disabled=!review.checked;}));
  }catch(error){if(form.isConnected)status.textContent=error.message||'Não foi possível gerar as planilhas.';}
  finally{fields.disabled=false;}
}
function downloadPdfResult(bytes,name,type){
  const url=URL.createObjectURL(new Blob([bytes],{type}));
  const anchor=document.createElement('a');anchor.href=url;anchor.download=name;document.body.append(anchor);anchor.click();anchor.remove();
  setTimeout(()=>URL.revokeObjectURL(url),60000);
}
async function downloadPdfOrder(index){
  const order=pdfOrders[index];if(!order)throw Error('Selecione o arquivo de pedidos novamente.');
  const bytes=await window.sodPdfTransform.orderSpreadsheet(order);
  if(pdfOrders[index]===order&&$('#pdf-transform-form'))downloadPdfResult(bytes,window.sodPdfTransform.orderFilename(order),'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet');
}
async function downloadAllPdfOrders(){
  if(!pdfOrders.length)throw Error('Selecione o arquivo de pedidos novamente.');
  const orders=pdfOrders,bytes=await window.sodPdfTransform.orderArchive(orders);
  if(pdfOrders===orders&&$('#pdf-transform-form'))downloadPdfResult(bytes,'pedidos-convertidos.zip','application/zip');
}
function currentCompany(){return (state.data.empresas||[]).find(company=>company.id===state.empresaId)}
function isBrBrandCompany(company){return representationKey(company?.fornecedor)==='brbrand'}
function brBrandRepresentation(){return isBrBrandCompany(currentCompany())}
function openCompanyChooser(){
  state.companySearch='';
  const hasCompanies=state.data.empresas?.length>0;
  const register=canAdminister()?'<button type="button" class="btn" data-action="new-company">'+icon('plus')+'Cadastrar representação</button>':'';
  openPanel('Novo pedido · Escolher representação',`<div id="company-content">
    ${hasCompanies||register?`<div class="company-toolbar">${hasCompanies?searchBox('company-search','Buscar representação','','Buscar representação…'):''}${register}</div>`:''}
    <div id="company-list"></div>
  </div>`,'',true);
  renderCompanyChoices();
}
function renderCompanyChoices(){
  const list=$('#company-list');if(!list)return;
  const query=normalizeSearch(state.companySearch||'');
  const companies=(state.data.empresas||[]).filter(company=>normalizeSearch(company.nome).includes(query));
  list.innerHTML=representationCards(companies,true);
}
function representationCards(companies,forImport=false){
  if(!companies.length){
    if(state.data.empresas?.length)return empty('Nenhuma representação encontrada','Confira o nome da representação na busca.');
    return empty('Nenhuma representação cadastrada',canAdminister()?'Cadastre uma representação para importar pedidos.':'Peça ao administrador desta empresa para cadastrar uma representação.');
  }
  return `<div class="company-grid">${companies.map(company=>{
    const label=company.leitura_automatica?'Leitura automática':Object.keys(company.colunas||{}).length?'Colunas configuradas':company.id==='payot'?'Leitura configurada':'Leitura a configurar';
    const summary=`<span class="company-initial" aria-hidden="true">${esc(company.nome.slice(0,2).toUpperCase())}</span><span><strong>${esc(company.nome)}</strong><small>${label}</small></span>`;
    return `<div class="company-option">
      ${forImport?`<button type="button" class="company-select" data-action="select-company" data-id="${esc(company.id)}">${summary}${icon('arrow')}</button>`:`<div class="company-select">${summary}</div>`}
      ${canAdminister()?`<button type="button" class="row-action" data-action="edit-company" data-context="${forImport?'import':'catalog'}" data-id="${esc(company.id)}" aria-label="Configurar leitura de ${esc(company.nome)}">${icon('settings')}</button>`:''}
    </div>`;
  }).join('')}</div>`;
}
function selectReadingCompany(id){
  const company=(state.data.empresas||[]).find(entry=>entry.id===id);
  if(!company)throw Error('Selecione uma representação cadastrada.');
  if(state.empresaId!==id){importRevision++;Object.assign(state,{file:null,parsed:null,mapping:{},metadata:{},busy:''});}
  state.empresaId=id;
  showCompanyImport();
}
function showCompanyImport(){
  const company=currentCompany();if(!company)return openCompanyChooser();
  openPanel(`Novo pedido · ${company.nome}`,'<div id="import-content"></div>',
    `<button class="btn${window.nexoCloud?'':' btn-primary'}" id="create-order" type="submit" form="metadata-form" ${window.nexoCloud?'formnovalidate':''}>${window.nexoCloud?'Salvar para revisar':'Criar pedido'}</button>
    ${window.nexoCloud?'<button class="btn btn-primary" id="create-and-send" type="submit" form="metadata-form" formnovalidate>Importar e enviar</button>':''}`,true);
  renderImportPanel();
}
function readingCompanyPanel(company={},context='import'){
  if(!canAdminister())return;
  openPanel(company.id?'Configurar leitura · '+company.nome:'Cadastrar representação',`<form id="company-form" data-context="${context==='catalog'?'catalog':'import'}">
    <input type="hidden" name="empresa_id" value="${esc(company.id||'')}">
    <div class="form-grid">${field('Nome da representação *','nome',company.nome,'text','required minlength="2" maxlength="40"')}</div>
    <div class="automatic-reading gap-top"><h3>Configurar com uma planilha</h3><p>Envie uma planilha da representação. O sistema identifica a aba, o cabeçalho e as colunas e salva a leitura automaticamente.</p>
      <button type="button" class="btn btn-primary" data-action="configure-company-file">${icon('upload')}Escolher planilha de exemplo</button>
      <input type="file" class="file-input" id="company-example" accept=".xlsx,.csv" aria-label="Planilha de exemplo para configurar a leitura">
      <p id="company-reading-status" class="subtext gap-top" role="status" aria-live="polite">${company.leitura_automatica?'Leitura automática ativa. Novos arquivos serão analisados novamente para reconhecer mudanças de posição das colunas.':'A configuração é salva somente quando as informações necessárias são identificadas sem ambiguidade.'}</p>
    </div>
    <details class="mapping-details" id="company-advanced"><summary>Ajustes avançados de leitura</summary><div class="form-grid gap-top">
      ${field('Nome da aba','aba',company.aba,'text','maxlength="80" placeholder="Identificar automaticamente"')}
      ${field('Linha do cabeçalho','linha_cabecalho',company.linha_cabecalho||'','number','min="1" max="100" placeholder="Identificar automaticamente"')}
    </div>${company.id==='payot'?'<p class="notice info gap-top">A leitura da Payot já está configurada. Ajuste os campos abaixo apenas se o formato da planilha mudar.</p>':''}
    <p class="subtext gap-top">Use o nome da aba e a linha onde estão os títulos. Nos campos abaixo, copie o título de cada coluna, sem informar letras como A ou B e sem preencher códigos ou quantidades de produtos. Em branco, o sistema tenta identificar automaticamente.</p>
    <div class="form-grid gap-top">${[['descricao','Descrição do produto','DESCRIÇÃO'],['codigo_erp','Código no ERP','CÓDIGO ERP'],['ean','EAN / código de barras','EAN'],['codigo_origem','Código de origem','SKU'],['quantidade','Quantidade do pedido','QTD SOLICITADA'],['bonificacao','Quantidade de bonificação','QTD BNF']].map(([key,label,example])=>field(label,'coluna_'+key,company.colunas?.[key]||'','text',`maxlength="100" placeholder="Ex.: ${example}"`)).join('')}</div>
    </details><div id="panel-error" class="error-text" role="alert"></div></form>`,
    `<button type="button" class="btn" data-action="close-panel">Voltar</button><button class="btn btn-primary" type="submit" form="company-form">${context==='catalog'?'Salvar representação':'Salvar e continuar'}</button>`);
}
async function configureCompanyFile(file){
  const form=$('#company-form');
  if(!file||!form||form.dataset.submitting)return;
  if(!form.reportValidity())return;
  if(!/\.(xlsx|csv)$/i.test(file.name)||file.size>12*1024*1024){form.querySelector('#panel-error').textContent='Escolha um arquivo XLSX ou CSV de até 12 MB.';return;}
  const fields=new FormData(form),revision=workspaceRevision;
  const controls=[...form.querySelectorAll('input,button'),...document.querySelectorAll('button[form="company-form"]')];
  form.dataset.submitting='true';controls.forEach(control=>control.disabled=true);
  const status=form.querySelector('#company-reading-status');
  status.textContent='Analisando a planilha da representação…';
  form.querySelector('#panel-error').textContent='';
  try{
    const content=await new Promise((resolve,reject)=>{const reader=new FileReader();reader.onload=()=>resolve(reader.result.split(',')[1]);reader.onerror=()=>reject(Error('Não foi possível ler o arquivo.'));reader.readAsDataURL(file);});
    if(revision!==workspaceRevision)return;
    const result=await api('empresas/configurar','POST',{empresa_id:fields.get('empresa_id'),nome:fields.get('nome'),filename:file.name,content});
    if(revision!==workspaceRevision)return;
    await refresh(false);if(revision!==workspaceRevision)return;
    if(form.dataset.context==='catalog'){
      if(form.isConnected)closePanel({all:true});
      if(state.view==='catalog')renderApp();
      toast(`Leitura de ${result.empresa.nome} configurada automaticamente.`);
      return;
    }
    if(!form.isConnected){renderCompanyChoices();return;}
    importRevision++;
    Object.assign(state,{file:null,parsed:null,mapping:{},metadata:{},busy:''});
    selectReadingCompany(result.empresa.id);
    if(result.diagnostico.produtos_com_quantidade){
      state.file={name:file.name,content};state.mapping={};state.metadata={};
      await parseFile();
    }
    toast(`Leitura de ${result.empresa.nome} configurada automaticamente.`);
  }catch(error){
    if(revision===workspaceRevision&&form.isConnected){status.textContent='A configuração anterior foi preservada.';form.querySelector('#panel-error').textContent=error.message;}
  }finally{
    delete form.dataset.submitting;
    controls.forEach(control=>{if(control.isConnected)control.disabled=false;});
    const input=form.querySelector('#company-example');if(input)input.value='';
  }
}
async function saveCompanyForm(form){
  if(form.dataset.submitting)return;
  form.dataset.submitting='true';
  const button=$('[form="company-form"][type="submit"]');if(button)button.disabled=true;
  const revision=workspaceRevision;
  try{
    const fields=new FormData(form);
    const colunas=Object.fromEntries([...fields].filter(([key])=>key.startsWith('coluna_')).map(([key,value])=>[key.slice(7),value]));
    const company=await api('empresas','POST',{id:fields.get('empresa_id'),nome:fields.get('nome'),aba:fields.get('aba'),linha_cabecalho:Number(fields.get('linha_cabecalho')||0),colunas});
    if(revision!==workspaceRevision)return;
    await refresh(false);
    if(revision!==workspaceRevision)return;
    if(form.dataset.context==='catalog'){
      if(form.isConnected)closePanel({all:true});
      if(state.view==='catalog')renderApp();
      toast('Representação salva.');
      return;
    }
    if(!form.isConnected){renderCompanyChoices();return;}
    const same=state.empresaId===company.id;
    selectReadingCompany(company.id);
    if(same&&state.file){state.mapping={};state.file.metadataLoaded=false;await parseFile();}
    toast('Representação e perfil de leitura salvos.');
  }catch(error){if(revision===workspaceRevision&&form.isConnected)form.querySelector('#panel-error').textContent=error.message;}
  finally{delete form.dataset.submitting;if(button?.isConnected)button.disabled=false;}
}
function renderImportPanel(){
  const content=$('#import-content');
  if(!content)return;
  const body=content.parentElement;
  const scrollTop=body.scrollTop;
  const active=document.activeElement;
  const focusedId=content.contains(active)&&active.form?.id==='metadata-form'?active.id:'';
  const selection=focusedId&&Number.isInteger(active.selectionStart)?[active.selectionStart,active.selectionEnd]:null;
  const company=currentCompany();
  content.innerHTML=`<div class="selected-company"><div><small>Representação selecionada</small><strong>${esc(company?.nome||'')}</strong></div><div class="actions"><button type="button" class="btn btn-small" data-action="choose-company" ${state.busy?'disabled':''}>Trocar representação</button>${canAdminister()?`<button type="button" class="icon-button" data-action="edit-company" data-id="${esc(state.empresaId)}" aria-label="Configurar leitura da representação" ${state.busy?'disabled':''}>${icon('settings')}</button>`:''}</div></div>`+importFile()+importMetadata();
  body.scrollTop=scrollTop;
  if(focusedId){
    const input=document.getElementById(focusedId);
    if(input&&!input.matches(':disabled')){
      input.focus({preventScroll:true});
      if(selection)input.setSelectionRange(...selection);
    }
  }
  const create=$('#create-order');
  create.disabled=Boolean(state.busy||!state.parsed);
  if(window.nexoCloud){
    $('#create-and-send').disabled=create.disabled;
    $('#create-and-send').textContent=state.busy==='save'?'Importando…':'Importar e enviar';
  }else create.textContent=state.busy==='save'?'Salvando…':'Criar pedido';
}
function importFile(){
  const {file,parsed,busy}=state;
  return `
    <section class="import-section" aria-labelledby="import-file-title">
      <div class="import-section-heading">
        <h3 id="import-file-title">Planilha</h3>
        ${file?'':`<a class="text-link" href="/modelo.csv" download>Baixar modelo CSV</a>`}
      </div>
      ${file?`
        <div class="file-chip">
          ${icon('file')}<div><strong>${esc(file.name)}</strong>
          <p>${busy==='read'?'Lendo planilha…':parsed?`${countFormat.format(parsed.row_count)} ${parsed.row_count===1?'produto com quantidade':'produtos com quantidade'}${parsed.unselected_count?` · ${countFormat.format(parsed.unselected_count)} sem pedido`:''}`:'Confira as colunas da planilha'}</p></div>
          <button class="icon-button" type="button" data-action="clear-file" ${busy?'disabled':''} aria-label="Remover arquivo">${icon('close')}</button>
        </div>`:`
        <div class="dropzone" id="dropzone">
          <span class="upload-symbol">${icon('upload')}</span>
          <strong>${busy==='read'?'Lendo planilha…':'Arraste a planilha para cá'}</strong>
          <small class="muted">XLSX ou CSV de até 12 MB</small>
          <label class="btn file-label" for="file-upload">Escolher arquivo</label>
        </div>
        <input class="file-input" type="file" id="file-upload" accept=".xlsx,.csv" aria-label="Escolher planilha" ${busy?'disabled':''}>`}
      ${parsed?documentReading(parsed.leitura)+originalItemsPanel(parsed.items):''}
      ${parsed?.order_groups?.length?`<div class="notice info" role="status"><strong>${parsed.order_groups.length} ${parsed.order_groups.length===1?'pedido encontrado':'pedidos encontrados'} na planilha</strong><p>Confira o cliente e os produtos:</p><ol>${parsed.order_groups.map(group=>`<li>Pedido ${esc(group.reference)} · ${esc(group.client_name)} · ${group.rows.length} produto(s)</li>`).join('')}</ol></div>`:''}
      ${parsed?`<details class="mapping-details"><summary>Resumo dos primeiros ${Math.min(parsed.items.length,5)} produtos</summary>
        ${tableRegion('Prévia da planilha',previewTable(parsed.items.slice(0,5)),'preview-table')}</details>`:''}
      ${parsed?.source_sheet?`<small>Aba do pedido ${esc(parsed.source_sheet)}</small>`:''}
      ${(parsed?.warnings||[]).map(warning=>`<p class="notice warning">${esc(warning)}</p>`).join('')}
      ${file?.headers?mappingHTML():''}
      <div class="error-text" role="alert">${esc(file?.error||'')}</div>
    </section>`;
}
function previewTable(items){
  return `<table class="table"><thead><tr><th>Produto</th><th>Código ERP</th><th>Identificação</th><th class="amount">Quantidade</th><th class="amount">Bonificação</th></tr></thead>
    <tbody>${items.map(item=>`<tr><td>${esc(item.description||item.ean||'Produto')}${item.input_errors?.length?`<div class="detail-issue">${esc(item.input_errors.join(' '))}</div>`:''}</td>
      <td class="code">${esc(item.target_code||item.codigo_erp_no_catalogo||'—')}</td><td>${item.is_tester?'Provador':item.permite_provador===true?'Venda · permite provador':item.permite_provador===false?'Venda · sem provador':'Venda'}</td>
      <td class="amount">${formatCount(item.is_tester?(item.sale_qty||item.bonus_qty):item.sale_qty)}</td><td class="amount">${item.is_tester?'—':formatCount(item.bonus_qty)}</td></tr>`).join('')}</tbody></table>`;
}
function sourceFieldRows(fields){
  return fields.map(field=>{
    const value=field.campo==='CNPJ'?formatCnpj(field.valor):field.campo?.startsWith('Data')?formatCalendarDate(field.valor):field.valor;
    return `<tr><td>${esc(field.campo||'Célula do cabeçalho')}</td><td>${value?esc(value):'<span class="muted">Não informado</span>'}</td><td class="code">${esc(field.celula)}</td></tr>`;
  }).join('');
}
function sourceTable(fields,label){
  return tableRegion(label,`<table class="table source-table"><thead><tr><th>Campo</th><th>Valor na planilha</th><th>Célula</th></tr></thead><tbody>${sourceFieldRows(fields)}</tbody></table>`,'preview-table source-values');
}
function documentReading(reading){
  if(!reading?.campos?.length&&!reading?.celulas?.length)return '';
  return `<details class="mapping-details source-document"><summary>Dados identificados no cabeçalho</summary>
    <p class="subtext gap-top">Fornecedor ${esc(reading.fornecedor_identificado||'A confirmar')}${reading.origem_fornecedor?` · origem ${esc(reading.origem_fornecedor)}`:''}</p>
    ${reading.campos.length?sourceTable(reading.campos,'Campos identificados no cabeçalho'):''}
    <details class="source-header-cells"><summary>Ver todas as células preenchidas do cabeçalho</summary>${sourceTable(reading.celulas,'Células originais do cabeçalho')}</details>
  </details>`;
}
function originalItemsPanel(items){
  const originals=items.filter(item=>item.dados_origem?.campos?.length);
  if(!originals.length)return '';
  return `<details class="mapping-details source-items"><summary>Conferir os dados originais dos ${originals.length} produtos</summary>
    <div class="field gap-top"><label for="origin-choice">Produto da planilha</label><select id="origin-choice" data-origin-choice aria-label="Produto para conferir na planilha">
      ${originals.map(item=>`<option value="${esc(JSON.stringify(item.dados_origem.campos))}">Linha ${esc(item.dados_origem.linha_origem)} · ${esc(item.description)}</option>`).join('')}
    </select></div>
    <p class="subtext gap-top">${originals[0].dados_origem.aba?`Aba ${esc(originals[0].dados_origem.aba)}. `:''}Valores do arquivo original. Correções no pedido preservam este registro para conferência.</p>
    ${sourceTable(originals[0].dados_origem.campos,'Dados originais do produto selecionado')}
  </details>`;
}
function supplierField(value=''){
  const options=[...new Map((state.data?.empresas||[]).map(company=>[company.fornecedor,company.nome])).entries()];
  const selected=String(value??'').trim().toUpperCase();
  if(!window.nexoCloud&&selected&&!options.some(([code])=>code===selected))options.push([selected,value]);
  return `<div class="field"><label for="supplier">Fornecedor *</label><select id="supplier" name="supplier" required>
    <option value="" ${!selected?'selected':''}>Selecione o fornecedor</option>
    ${options.map(([code,label])=>`<option value="${esc(code)}" ${code===selected?'selected':''}>${esc(label)}</option>`).join('')}
  </select></div>`;
}
function mappingHTML(){
  const names={description:'Descrição',sale_qty:'Quantidade de venda *',ean:'EAN',source_code:'Código de origem',target_code:'Código ERP',bonus_qty:'Quantidade de bonificação'};
  const fields=Object.entries(names).map(([key,label])=>{
    const selected=state.mapping[key];
    const options=state.file.headers.map((header,index)=>`<option value="${index}" ${selected!==undefined&&selected!==''&&Number(selected)===index?'selected':''}>${esc(header)}</option>`).join('');
    return `<div class="field"><label for="map-${key}">${label}</label><select id="map-${key}" data-map="${key}"><option value="">Não informado</option>${options}</select></div>`;
  }).join('');
  return `<details class="mapping-details" ${!state.parsed?'open':''}>
    <summary>Conferir ou ajustar as colunas</summary>
    <div class="mapping-fields">${fields}</div>
    <div class="actions gap-top">
      <button type="button" class="btn btn-small" data-action="remap" ${state.busy?'disabled':''}>${icon('refresh')}Aplicar colunas</button>
      ${canAdminister()&&currentCompany()?'<button type="button" class="btn btn-small" data-action="save-company-columns">Salvar colunas para a representação</button>':''}
    </div>
  </details>`;
}
function importClients(){
  return window.nexoCloud?state.data.clients.filter(client=>client.representacao_id===state.empresaId):state.data.clients;
}
function savedImportClient(cnpj,code=''){
  const digits=cnpjDigits(cnpj);
  const clients=importClients();
  if(digits.length===14)return clients.find(client=>cnpjDigits(client.cnpj)===digits);
  if(!digits&&code.trim()&&brBrandRepresentation()){
    const matches=clients.filter(client=>!cnpjDigits(client.cnpj)&&client.code?.toUpperCase()===code.trim().toUpperCase());
    if(matches.length===1)return matches[0];
  }
}
function savedClientOptions(){
  const selected=savedImportClient(state.metadata.cnpj,state.metadata.client_code);
  const clients=[...importClients()].sort((a,b)=>a.name.localeCompare(b.name,'pt-BR')||a.id.localeCompare(b.id));
  return '<option value="">Preencher identificação do cliente</option>'+clients.map(client=>
    `<option value="${esc(client.id)}" ${client===selected?'selected':''}>${esc(client.name)} · ${esc(client.cnpj?formatCnpj(client.cnpj):'Código '+client.code)}</option>`).join('');
}
function updateSavedClients(){
  const select=$('#saved-client');
  if(!select)return;
  select.innerHTML=savedClientOptions();
  select.closest('.field').hidden=!importClients().length;
}
function importMetadata(){
  const m=state.metadata;
  const groups=state.parsed?.order_groups||[];
  const batch=groups.length>1;
  const hasOrderDates=batch&&groups.every(group=>group.delivery_date);
  const onlinePanel=Boolean(window.nexoCloud);
  const brBrand=onlinePanel&&brBrandRepresentation();
  const testers=state.parsed?.items.filter(item=>item.is_tester)||[];
  const payot=(currentCompany()?.fornecedor||m.supplier)==='PAYOT';
  const modalities=m.modalities||['normal'];
  const bonusSelected=modalities.includes('bonus');
  const bonusOnly=bonusSelected&&!modalities.includes('normal');
  const payotMode=bonusOnly?'bonus':bonusSelected?'mixed':'normal';
  const bonusType=m.bonus_type||defaultPayotBonusType;
  const canGeneratePayot=!bonusOnly&&(!state.parsed||!testers.length&&state.parsed.items.some(item=>item.sale_qty>=6));
  const testerCount=formatCount(testers.length);
  return `
    <form id="metadata-form" aria-labelledby="import-data-title">
      <fieldset class="import-fields" ${state.busy==='save'?'disabled':''}>
        <legend id="import-data-title" class="section-title">Dados do pedido</legend>
        ${state.parsed?.metadata?.order_date?`<p class="muted">Data do pedido na planilha ${esc(formatCalendarDate(state.parsed.metadata.order_date))}. Confira a data de entrega abaixo.</p>`:''}
        ${onlinePanel?`<p class="muted" id="customer-lookup-note">${brBrand?'Informe o CNPJ de faturamento ou o código do cliente no Mobagile.':batch?'Informe o CNPJ ou o código do cliente em cada pedido. A data de entrega, as modalidades e a observação abaixo se aplicam ao lote.':'Informe o CNPJ do cliente. Deixe o código em branco para o Piloto localizar o cadastro no Protheus, ou informe o código para distinguir cadastros com o mesmo CNPJ.'}</p>`:''}
        <div class="form-grid">
          ${batch?groups.map(group=>{
            const row=group.rows[0],prefix=`group-${row}-`;
            const values={reference:group.reference,destination:group.destination,...m.order_customers?.[row]};
            return `<fieldset class="import-fields full import-group" data-import-group="${row}"><legend>Pedido ${esc(group.reference)} · ${esc(group.client_name)}</legend>
              <div class="form-grid">${importCustomerFields(values,{onlinePanel,brBrand,prefix})}</div></fieldset>`;
          }).join(''):`
          <div class="field full" ${importClients().length?'':'hidden'}><label for="saved-client">Escolher cliente cadastrado</label>
            <select id="saved-client">${savedClientOptions()}</select></div>
          ${importCustomerFields(m,{onlinePanel,brBrand})}`}
          ${brBrand?`${field('Forma de pagamento','brbrand_payment',m.brbrand_payment)}
            ${field('Condição de pagamento *','brbrand_payment_condition',m.brbrand_payment_condition,'text','required placeholder="Código ou descrição no Mobagile" aria-describedby="brbrand-payment-condition-help"')}
            <p class="muted full" id="brbrand-payment-condition-help">Informe a condição negociada cadastrada no Mobagile. PIX e boleto são formas de pagamento.</p>
            ${field('Tabela de preços','brbrand_price_table',m.brbrand_price_table)}
            ${state.parsed?.items.some(item=>item.sale_qty||item.bonus_qty)?field('Tipo de pedido comercial *','brbrand_order_type',m.brbrand_order_type,'text','required placeholder="Ex.: VENDASEMST"'):''}
            ${state.parsed?.items.some(item=>item.tester_qty)?field('Tipo de pedido de provadores *','brbrand_tester_type',m.brbrand_tester_type,'text','required placeholder="Ex.: código 6949"'):''}
            ${field('Desconto negociado (%)','brbrand_discount_default',m.brbrand_discount_default,'number','min="0" max="100" step="0.01"')}`
            :field(hasOrderDates?'Data de entrega comum (opcional)':'Data de entrega *','delivery_date',m.delivery_date||(hasOrderDates||!state.parsed?'':state.data.local_date),'date',hasOrderDates?'':'required')}
          ${hasOrderDates?'<p class="muted full">Deixe a data comum em branco para usar a data de entrega indicada em cada pedido da planilha.</p>':''}
          ${currentCompany()?field('Representação / fornecedor','supplier',currentCompany().fornecedor,'text','readonly'):supplierField(m.supplier??'')}
          ${!brBrand?`<div class="field full">
            <span>Modalidades</span>
            <div class="modality-options">${payot
              ?[['normal','Venda normal'],['bonus','Bonificação'],['mixed','Venda e bonificação']].map(([key,label])=>`
                <label class="radio-option"><input type="radio" id="payot-modality-${key}" name="payot_modality" value="${key}" ${payotMode===key?'checked':''}>${label}</label>`).join('')
              :[['normal','Venda normal'],['bonus','Bonificação']].map(([key,label])=>`
                <label class="check-option"><input type="checkbox" name="modalities" value="${key}" ${modalities.includes(key)?'checked':''}>${label}</label>`).join('')}
              ${payot&&!bonusOnly?`<label class="check-option"><input type="checkbox" name="gerar_provadores_payot" ${canGeneratePayot?((m.gerar_provadores_payot??!batch)?'checked':''):'disabled'}>Provadores da venda (1 a cada 6)</label>`:''}</div>
          </div>`:''}
          ${payot?`<div class="field full" ${bonusSelected?'':'hidden'}>
            <label for="bonus_type">Tipo de bonificação</label>
            <select id="bonus_type" name="bonus_type" ${bonusSelected?'':'disabled'}>
              ${Object.entries(payotBonusTypes).map(([code,label])=>
                `<option value="${code}"${code===bonusType?' selected':''}>${code} – ${label}</option>`).join('')}
            </select>
            ${bonusOnly?'<small>Usa a coluna QTD BNF quando ela existe. Em planilhas com uma única coluna de quantidade, usa a quantidade do pedido.</small>':''}
          </div>`:''}
          ${testers.length?`<p class="field full notice info" role="status">${testerCount} ${testers.length===1?'linha de provador identificada':'linhas de provador identificadas'}. ${payot&&bonusOnly?'Confira essas linhas antes de enviar a bonificação.':'O SOD separa esses itens em um pedido de provadores.'}</p>`:''}
          <div class="field full"><label for="note">Observação para a nota</label><textarea id="note" name="note">${esc(m.note)}</textarea></div>
        </div>
      </fieldset>
    </form>`;
}
function importCustomerFields(values,{onlinePanel,brBrand,prefix=''}){
  return `
    ${cnpjField(brBrand?'CNPJ de faturamento':onlinePanel?'CNPJ do cliente':'CNPJ do cliente *',values.cnpj,
      onlinePanel?'autocomplete="off" aria-describedby="customer-lookup-note"':'required autocomplete="off"',prefix+'cnpj')}
    ${field('Referência do pedido *',prefix+'reference',values.reference,'text','required')}
    ${onlinePanel?`<input type="hidden" name="${prefix}client_name" value="${esc(values.client_name)}">`:field('Nome do cliente *',prefix+'client_name',values.client_name,'text','required')}
    ${field(brBrand?'Destino':'Loja física de destino *',prefix+'destination',values.destination,'text',brBrand?'':'required')}
    ${field(brBrand?'Código do cliente no Mobagile':onlinePanel?'Código do cliente no Protheus':'Código do cliente no ERP *',
      prefix+'client_code',values.client_code,'text',onlinePanel?'maxlength="60" autocomplete="off"':'required maxlength="60"')}
    ${onlinePanel?`<input type="hidden" name="${prefix}client_shop" value="${esc(values.client_shop)}">${brBrand?'':customerCnpjButton()}`
      :field('Loja cadastral no ERP *',prefix+'client_shop',values.client_shop,'text','required')}`;
}
function importClientFields(client){
  const fields={client_name:client.name||'',destination:client.destination||''};
  if(!window.nexoCloud||currentCompany()?.fornecedor!=='PAYOT'){
    fields.client_code=client.code||'';
    fields.client_shop=client.shop||'';
  }
  return fields;
}
function customerCnpjButton(){
  return '<div class="field full"><div><button type="button" class="btn btn-small" data-action="use-customer-cnpj">Usar apenas o CNPJ</button></div></div>';
}
function useCustomerCnpj(button){
  const form=button.closest('form');
  const group=button.closest('[data-import-group]');
  const prefix=group?`group-${group.dataset.importGroup}-`:'';
  const cnpj=form.elements.namedItem(prefix+'cnpj');
  if(!/^\d{14}$/.test(cnpjDigits(cnpj.value))){
    cnpj.focus();
    return toast('Informe os 14 dígitos do CNPJ do cliente.',true);
  }
  const code=form.elements.namedItem(prefix+'client_code');
  code.value='';
  code.setCustomValidity('');
  form.elements.namedItem(prefix+'client_shop').value='';
  if(form.id==='metadata-form'){
    saveImportDraft();
    return toast('O Piloto consultará o cliente e a loja pelo CNPJ.');
  }
  form.requestSubmit(form.querySelector('[type="submit"]'));
}
function updateImportCustomer(form,cnpj,selectedClient){
  const previous=savedImportClient(state.metadata.cnpj,state.metadata.client_code);
  const client=selectedClient===undefined?savedImportClient(cnpj):selectedClient;
  const explicitBrBrand=Boolean(selectedClient&&brBrandRepresentation());
  state.metadata.cnpj=cnpj;
  const select=form.querySelector('#saved-client');
  if(select)select.value=client?.id||'';
  if(previous===client&&!explicitBrBrand)return;
  const spreadsheet=state.parsed?.metadata||{};
  const defaults=client?importClientFields(client):spreadsheet;
  const previousFields=previous?importClientFields(previous):{};
  for(const name of ['client_name','client_code','client_shop','destination']){
    const field=form.elements.namedItem(name);
    const entered=field?.value??state.metadata[name]??'';
    const keepEntered=!previous||entered!==previousFields[name];
    const fallback=explicitBrBrand?(name==='destination'?spreadsheet.destination:''):(keepEntered?entered:'');
    const identification=name==='client_code'||name==='client_shop';
    const value=identification&&!selectedClient?fallback||'':defaults[name]||fallback||'';
    state.metadata[name]=value;
    if(field)field.value=value;
  }
}
async function handleCompanyAction(action,el){
  if(action==='configure-company-file'){const form=$('#company-form');if(form?.reportValidity())$('#company-example').click();return;}
  if(action==='select-company')return selectReadingCompany(el.dataset.id);
  if(action==='choose-company')return openCompanyChooser();
  if(action==='new-company')return readingCompanyPanel({},el.dataset.context);
  if(action==='edit-company')return readingCompanyPanel((state.data.empresas||[]).find(company=>company.id===el.dataset.id),el.dataset.context);
  if(action==='save-company-columns'){
    const company=currentCompany();if(!company||!canAdminister())return;
    const keys={description:'descricao',ean:'ean',source_code:'codigo_origem',target_code:'codigo_erp',sale_qty:'quantidade',bonus_qty:'bonificacao'};
    const colunas={};
    document.querySelectorAll('[data-map]').forEach(input=>{
      state.mapping[input.dataset.map]=input.value;
      if(input.value!=='')colunas[keys[input.dataset.map]]=state.file.headers[Number(input.value)];
    });
    const revision=workspaceRevision;
    await api('empresas','POST',{...company,colunas});
    if(revision!==workspaceRevision)return;
    await refresh(false);if(revision!==workspaceRevision)return;
    await parseFile();toast('Colunas salvas para os próximos pedidos desta representação.');
  }
}
async function loadFile(file){
  if(!file||state.busy)return;
  if(!currentCompany())return toast('Selecione a representação antes de escolher a planilha.',true);
  if(!/\.(xlsx|csv)$/i.test(file.name))return toast('Selecione uma planilha XLSX ou CSV.',true);
  if(file.size>12*1024*1024)return toast('Limite de 12 MB por arquivo.',true);
  saveImportDraft();
  const revision=workspaceRevision;
  const token=++importRevision;
  state.busy='read';
  renderImportPanel();
  try{
    const content=await new Promise((resolve,reject)=>{
      const reader=new FileReader();
      reader.onload=()=>resolve(reader.result.split(',')[1]);
      reader.onerror=()=>reject(Error('Não foi possível ler a planilha.'));
      reader.readAsDataURL(file);
    });
    if(revision!==workspaceRevision||token!==importRevision)return;
    state.file={name:file.name,content};
    state.mapping={};
    delete state.metadata.order_customers;
    await parseFile();
  }finally{
    if(revision===workspaceRevision&&token===importRevision&&state.busy==='read'){
      state.busy='';
      renderImportPanel();
    }
  }
}
async function parseFile(){
  const revision=workspaceRevision, file=state.file;
  const token=++importRevision;
  saveImportDraft();
  state.busy='read';
  file.error='';
  renderImportPanel();
  try{
    const parsed=await api('preview','POST',{filename:file.name,content:file.content,mapping:state.mapping,empresa_id:state.empresaId});
    if(revision!==workspaceRevision||token!==importRevision)return;
    saveImportDraft();
    state.parsed=parsed;
    state.mapping=parsed.mapping;
    file.headers=parsed.headers;
    if(!file.metadataLoaded){
      const current=state.metadata;
      const groups=parsed.order_groups||[];
      const defaults={...parsed.metadata};
      const [group]=groups;
      if(groups.length===1){
        for(const name of ['reference','client_name','destination','delivery_date']){
          if(group[name])defaults[name]=group[name];
        }
      }
      if(groups.length>1&&groups.every(group=>group.delivery_date))defaults.delivery_date='';
      state.metadata={...defaults,...Object.fromEntries(Object.entries(current).filter(([,value])=>value!=='')),cnpj:current.cnpj};
      if(parsed.items.some(item=>item.bonus_qty>0)&&parsed.items.every(item=>!item.sale_qty)){
        state.metadata.modalities=['bonus'];
        state.metadata.gerar_provadores_payot=false;
      }
      if(currentCompany()?.fornecedor==='PAYOT'){
        state.metadata.client_code=current.client_code||'';
        state.metadata.client_shop=current.client_shop||'';
      }
      const clientCode=state.metadata.client_code;
      const client=savedImportClient(state.metadata.cnpj,clientCode);
      if(client){
        const fields=importClientFields(client);
        for(const [name,value] of Object.entries(fields)){
          if(value&&(!state.metadata[name]||brBrandRepresentation()))state.metadata[name]=value;
        }
      }
      if(clientCode)state.metadata.client_code=clientCode;
      file.metadataLoaded=true;
    }
  }catch(error){
    if(revision!==workspaceRevision||token!==importRevision)return;
    saveImportDraft();
    state.parsed=null;
    file.error=error.message;
    if(error.details){
      file.headers=error.details.headers;
      state.mapping={...error.details.mapping,...state.mapping};
    }
  }finally{
    if(revision===workspaceRevision&&token===importRevision){
      state.busy='';
      renderImportPanel();
    }
  }
}
async function createOrder(send = false){
  if(state.busy||!state.parsed)return;
  saveImportDraft();
  if(send||!window.nexoCloud){
    const form=$('#metadata-form');
    for(const cnpj of form.querySelectorAll('[data-cnpj]')){
      const digits=cnpjDigits(cnpj.value);
      const code=form.elements.namedItem(cnpj.name.replace(/cnpj$/,'client_code'));
      cnpj.setCustomValidity(digits&&digits.length!==14?'Informe os 14 dígitos do CNPJ.':'');
      if(window.nexoCloud)code.setCustomValidity(!digits&&!code.value.trim()?'Informe o CNPJ ou o código do cliente.':'');
    }
    if(!form.reportValidity())return;
  }
  if(!brBrandRepresentation()&&!state.metadata.modalities.length&&!state.metadata.gerar_provadores_payot&&!state.parsed.items.some(item=>item.is_tester)){
    return toast('Selecione ao menos uma modalidade.',true);
  }
  const revision=workspaceRevision;
  const {file,mapping,metadata}=state;
  if(currentCompany()?.fornecedor==='PAYOT'&&metadata.modalities.includes('bonus')&&metadata.modalities.includes('normal')
      &&!state.parsed.items.some(item=>item.bonus_qty>0&&!item.is_tester)){
    return toast('Para enviar venda e bonificação, informe as quantidades bonificadas na coluna QTD BNF.',true);
  }
  if(currentCompany()?.fornecedor==='PAYOT'&&metadata.modalities.length===1&&metadata.modalities[0]==='bonus'){
    metadata.gerar_provadores_payot=false;
  }
  if($('#metadata-form').elements.namedItem('gerar_provadores_payot')?.disabled)metadata.gerar_provadores_payot=false;
  state.busy='save';
  renderImportPanel();
  try{
    const result=await api('import','POST',{filename:file.name,content:file.content,mapping,metadata,send,empresa_id:state.empresaId});
    if(revision!==workspaceRevision)return;
    if($('#import-content'))closePanel({all:true});
    Object.assign(state,{file:null,parsed:null,mapping:{},metadata:{},empresaId:'',importResult:result});
    const parts=[];
    if(result.queued)parts.push(result.queued===1?'1 pedido na fila':`${result.queued} pedidos na fila`);
    if(result.pending)parts.push(result.pending===1?'1 pedido com pendências':`${result.pending} pedidos com pendências`);
    const inserted=result.inserted??result.reimported??result.ids.length;
    const message=result.duplicate?'Já existe um pedido com esta referência.':
      send&&parts.length?parts.join(' · ')+'.':result.reimported?
      (inserted===1?'Planilha reimportada. Novo pedido criado.':`Planilha reimportada. ${inserted} novos pedidos criados.`):
      (inserted===1?'Pedido criado.':`${inserted} pedidos criados.`);
    toast(result.pilot_message ? `Pedido salvo. ${result.pilot_message}` : message);
    try{await refresh(false)}catch(error){if(revision===workspaceRevision)setSyncError(error.message)}
    if(revision===workspaceRevision&&state.view==='orders')renderApp();
  }catch(error){
    if(revision===workspaceRevision)toast(error.message,true);
  }finally{
    if(revision===workspaceRevision){
      state.busy='';
      renderImportPanel();
    }
  }
}
const unassignedRepresentation=':sem-representacao';
function selectableOptions(values,selected){
  return [...values].sort((a,b)=>a[1].localeCompare(b[1],'pt-BR'))
    .map(([id,name])=>`<option value="${esc(id)}"${id===selected?' selected':''}>${esc(name)}</option>`).join('');
}
function clientRepresentationOptions(selected){
  return selectableOptions((state.data.empresas||[]).map(company=>[company.id,company.nome]),selected);
}
function catalogView(){
  const clients=state.catalog==='clients';
  const representations=state.catalog==='representations';
  const query=normalizeSearch(state.catalogSearch.trim());
  const tabs=`<div class="tabs" aria-label="Tipo de cadastro">${tab('catalog-tab','clients','Clientes',clients)}${tab('catalog-tab','products','Produtos',!clients&&!representations)}${tab('catalog-tab','representations','Representações',representations)}</div>`;
  if(representations){
    const rows=(state.data.empresas||[]).filter(company=>normalizeSearch(company.nome).includes(query));
    const register=canAdminister()?'<button type="button" class="btn btn-primary" data-action="new-company" data-context="catalog">'+icon('plus')+'Cadastrar representação</button>':'';
    return heading('Cadastros','',register)+`
      <section class="panel record-panel catalog-record-panel" aria-label="Representações">
        <div class="toolbar list-toolbar">${tabs}${state.data.empresas?.length?searchBox('catalog-search','Buscar representação',state.catalogSearch,'Buscar representação…'):''}</div>
        <div class="representation-list">${representationCards(rows)}</div>
        ${catalogCount(rows.length, 'representação', 'representações')}
      </section>`;
  }
  const cnpjQuery=clients&&/^[\d./\s-]+$/.test(query)?cnpjDigits(query):'';
  const byRepresentation=clients&&Boolean(window.nexoCloud);
  const representation=byRepresentation?state.clientRepresentation:'';
  const rows=(clients?state.data.clients:state.data.products).filter(row=>{
    if(representation&&(row.representacao_id||unassignedRepresentation)!==representation)return false;
    const fields=clients?[row.name,row.destination,row.code]:[row.description,row.ean,row.supplier,row.source_code,row.normal_code,row.tester_code];
    return normalizeSearch(fields.join(' ')).includes(query)||(cnpjQuery&&cnpjDigits(row.cnpj).includes(cnpjQuery));
  });
  const needsRepresentation=window.nexoCloud&&!state.data.empresas?.length;
  const register=canAdminister()?(needsRepresentation
    ?`<button class="btn btn-primary" data-action="new-company" data-context="catalog">${icon('plus')}Cadastrar representação</button>`
    :`<button class="btn btn-primary" data-action="${clients?'new-client':'new-product'}">${icon('plus')}${clients?'Cadastrar cliente':'Cadastrar produto'}</button>`):'';
  const importPayot = window.nexoCloud && canAdminister() && !clients
    ? `<button type="button" class="btn" data-action="import-payot-catalog">${icon('upload')}Importar catálogo Payot</button>` : '';
  return heading('Cadastros','',importPayot+register)+`
    <section class="panel record-panel catalog-record-panel" aria-label="Lista de cadastros">
      <div class="toolbar list-toolbar">${tabs}
        <div class="list-filters">
          ${byRepresentation?`<select id="client-representation-filter" aria-label="Filtrar clientes por representação">
            <option value="">Todas as representações</option>
            ${clientRepresentationOptions(representation)}
            <option value="${unassignedRepresentation}"${representation===unassignedRepresentation?' selected':''}>Sem representação</option>
          </select>`:''}
          ${searchBox('catalog-search',clients?'Buscar clientes':'Buscar produtos',state.catalogSearch,clients?'Nome, CNPJ ou código…':'Descrição, EAN ou código…')}
        </div>
      </div>
      ${rows.length?catalogTable(rows,clients):query?empty('Nenhum cadastro encontrado','Tente outro termo de busca.'):representation?empty('Nenhum cliente neste filtro','Escolha outra representação para consultar mais clientes.'):empty(clients?'Nenhum cliente cadastrado':'Nenhum produto cadastrado',clients?'Cadastre um cliente para selecioná-lo em novos pedidos.':'Associe o EAN ou o código de origem ao cadastro do ERP.')}
      ${clients?catalogCount(rows.length,'cliente','clientes'):catalogCount(rows.length,'produto','produtos')}
    </section>`;
}
function switchCatalogTab(tab){
  if(state.catalog===tab)return;
  closePanel({all:true,restore:false});
  state.catalog=tab;
  state.catalogSearch='';
  renderApp();
  document.querySelector('[data-action="catalog-tab"][aria-pressed="true"]')?.focus({preventScroll:true});
}
function openPayotCatalog(){
  openPanel('Importar catálogo Payot',`
    <form id="payot-catalog-form">
      <p>Escolha a planilha de catálogo da Payot com código do produto, EAN e descrição. Todas as linhas de produtos serão analisadas, inclusive as sem quantidade de pedido.</p>
      <div class="field"><label for="payot-catalog-file">Planilha Payot (.xlsx)</label>
        <input type="file" id="payot-catalog-file" accept=".xlsx" required></div>
      <p id="payot-catalog-status" role="status" aria-live="polite"></p>
      <div id="payot-catalog-issues"></div>
    </form>`,`
    <button type="submit" class="btn" form="payot-catalog-form" value="preview">Conferir catálogo</button>
    <button type="submit" class="btn btn-primary" form="payot-catalog-form" id="payot-catalog-apply" value="apply" disabled>Cadastrar correspondências</button>`);
}
async function submitPayotCatalog(form, button){
  const input=form.querySelector('input[type=file]'), file=input.files[0];
  if(!file || form.dataset.submitting)return;
  const revision=workspaceRevision, status=form.querySelector('#payot-catalog-status');
  const issues=form.querySelector('#payot-catalog-issues'), apply=$('#payot-catalog-apply');
  const preview=button?.value!=='apply';
  form.dataset.submitting='true';
  input.disabled=true;
  if(button)button.disabled=true;
  apply.disabled=true;
  status.textContent=preview?'Conferindo os produtos…':'Cadastrando as correspondências…';
  issues.replaceChildren();
  try {
    if(file.size>12*1024*1024)throw Error('A planilha deve ter até 12 MB.');
    const content=await new Promise((resolve,reject)=>{
      const reader=new FileReader();
      reader.onload=()=>resolve(reader.result.split(',')[1]);
      reader.onerror=()=>reject(Error('Não foi possível abrir a planilha.'));
      reader.readAsDataURL(file);
    });
    if(revision!==workspaceRevision || !form.isConnected)return;
    const result=await api('products/payot-catalog','POST',{filename:file.name,content,preview});
    if(revision!==workspaceRevision || !form.isConnected)return;
    status.textContent=preview
      ? `${result.products.length} correspondências aptas · ${result.duplicates} linhas repetidas · ${result.issues.length} para conferir.`
      : `${result.added} cadastradas · ${result.unchanged} já cadastradas · ${result.issues.length} para conferir.`;
    if(result.issues.length)issues.innerHTML=`<details open><summary>Produtos para conferir</summary><ul>
      ${result.issues.map(entry=>`<li><strong>${esc(entry.description||entry.normal_code)}</strong> · ${esc(entry.original||'Sem EAN')} · ${esc(entry.reason)} · linha(s) ${esc(entry.lines.join(', '))}</li>`).join('')}
    </ul></details>`;
    if(preview)apply.disabled=!result.products.length;
    else {
      if(result.companyCreated)status.textContent+=' Representação Payot cadastrada.';
      if(result.revalidationFailed)status.textContent+=` ${result.revalidationFailed} pedido(s) precisam ser revalidados no painel.`;
      await refresh(false);
    }
  } catch(error){
    if(form.isConnected)status.textContent=error.message;
  } finally {
    delete form.dataset.submitting;
    input.disabled=false;
    if(button && button!==apply)button.disabled=false;
  }
}
function catalogCount(count,singular,plural){
  if(!count)return '';
  return `<footer class="table-foot catalog-count">${formatCount(count)} ${count===1?singular:plural}</footer>`;
}
function catalogTable(rows,clients){
  const editable=canAdminister();
  const representations=new Map((state.data.empresas||[]).map(company=>[company.id,company.nome]));
  const columns=clients?['Cliente','CNPJ','Código do cliente','Destino habitual']:['Produto','EAN / origem','Código ERP','Código do provador'];
  return tableRegion(clients?'Tabela de clientes':'Tabela de produtos',`
    <table class="table records-table catalog-table" role="table">
      <thead role="rowgroup"><tr role="row">
        ${columns.map(label=>`<th role="columnheader" scope="col">${label}</th>`).join('')}
        ${editable?'<th role="columnheader" scope="col"><span class="sr-only">Ações</span></th>':''}
      </tr></thead>
      <tbody role="rowgroup">${rows.map(row=>{
        const name=clients?row.name:row.description;
        const summary=clients?(window.nexoCloud?(representations.get(row.representacao_id)||'Sem representação'):''):row.supplier;
        const values=clients?[formatCnpj(row.cnpj),row.code,row.destination]:[row.ean||row.source_code,row.normal_code,row.tester_code];
        return `<tr role="row">
          <th class="record-main" role="rowheader" scope="row"><strong>${esc(name)}</strong>${summary?`<div class="subtext">${esc(summary)}</div>`:''}</th>
          ${values.map((value,index)=>`<td class="record-field" role="cell" data-label="${columns[index+1]}">
            <span${clients&&index===2?'':' class="code"'}>${esc(value||'—')}</span>${!clients&&index===0&&row.ean&&row.source_code?`<div class="subtext">Origem ${esc(row.source_code)}</div>`:''}
          </td>`).join('')}
          ${editable?`<td class="record-open" role="cell"><button type="button" class="row-action" data-action="${clients?'edit-client':'edit-product'}" data-id="${esc(row.id)}" aria-label="Editar ${esc(name)}">${icon('edit')}</button></td>`:''}
        </tr>`;
      }).join('')}</tbody>
    </table>`);
}
function executionModeSettings(settings, connector){
  if(window.nexoCloud)return '';
  const s=settings,h=connector;
  return `<div class="settings-group"><h2>Modo de execução</h2><p>A simulação percorre o fluxo sem acessar o ERP.</p><div class="radio-row"><label class="radio-option"><input type="radio" name="mode" value="simulation" ${s.mode==='simulation'?'checked':''}><span><strong>Simulação</strong><small>Testar o fluxo sem enviar pedidos</small></span></label><label class="radio-option"><input type="radio" name="mode" value="selenium" ${s.mode==='selenium'?'checked':''} ${!h.ready&&s.mode!=='selenium'?'disabled':''}><span><strong>Piloto de Pedidos</strong><small id="selenium-readiness">${h.ready?'Perfil configurado':'Aguardando configuração'}</small></span></label></div></div>`;
}
function settingsSectionHeader(title,id,iconName,end=''){
  return `<div class="panel-heading settings-card-heading">
    <span class="settings-heading-icon">${icon(iconName)}</span>
    <h2 id="${id}" tabindex="-1">${title}</h2>
    ${end}
  </div>`;
}
function settingsView(){
  const settings=state.data.settings;
  const connector=state.data.connector;
  return heading('Configurações')+`
    <div class="settings-layout settings-overview">
      <div class="settings-column">
        ${organizationPanel()}
        <form class="panel settings-rules" id="settings-form" aria-labelledby="settings-rules-title">
          ${settingsSectionHeader('Regras dos pedidos','settings-rules-title','settings')}
          ${executionModeSettings(settings,connector)}
          <div class="settings-group">
            <label class="switch-row settings-rule">
              <span><strong>Preparação de provadores</strong>
                <small>Calcule provadores pela quantidade comprada. Itens com descrição iniciada em PV mantêm a quantidade da planilha.</small>
              </span>
              <input class="switch" type="checkbox" name="tester_enabled" ${settings.tester_enabled?'checked':''} aria-label="Regras de provador conferidas">
            </label>
            <fieldset class="tester-params" id="tester-params" ${settings.tester_enabled?'':'hidden disabled'}>
              <legend class="sr-only">Parâmetros de provador</legend>
              <div class="form-grid">
                ${field('Uma unidade de provador para cada','tester_ratio',settings.tester_ratio,'number','min="1" max="1000" required')}
                <div class="field">
                  <label for="tester_rounding">Quando a quantidade não for múltipla</label>
                  <select name="tester_rounding" id="tester_rounding">
                    <option value="review" ${settings.tester_rounding==='review'?'selected':''}>Encaminhar para revisão</option>
                    <option value="floor" ${settings.tester_rounding==='floor'?'selected':''}>Arredondar para baixo</option>
                  </select>
                </div>
              </div>
            </fieldset>
          </div>
          <div class="settings-group">
            <label class="switch-row settings-rule">
              <span><strong>Bonificação</strong><small>Usa as quantidades da coluna QTD BNF da planilha.</small></span>
              <input class="switch" type="checkbox" name="bonus_enabled" ${settings.bonus_enabled?'checked':''} aria-label="Regras de bonificação conferidas">
            </label>
          </div>
          <div class="form-actions"><small>Pedidos ainda não enviados serão revalidados.</small>
            <button class="btn btn-primary" type="submit">${icon('check')}Salvar configurações</button>
          </div>
        </form>
      </div>
      <div class="settings-column">
        <section class="panel settings-connection" id="settings-connector" aria-labelledby="settings-connector-title">${connectorCard(connector)}</section>
        ${accessPanel()}
      </div>
    </div>`;
}
function connectorCard(connector){
  const label=connector.ready?'Pronto para receber':connector.online?'Aguardando configuração':'Desconectado';
  const issues=connector.issues.slice(0,4);
  const status=`<span class="badge ${connector.ready?'status-ready':connector.online?'status-pending':'status-cancelled'}" role="status"><span class="dot"></span>${label}</span>`;
  return `
    ${settingsSectionHeader('Piloto de Pedidos','settings-connector-title','local',status)}
    <div class="executor-body">
      ${connector.ready?`<p>${window.nexoCloud?'O próximo pedido da fila será preparado para conferência no ERP.':'O conector local está disponível para a fila.'}</p>`:
        !issues.length?'<p>Os pedidos aguardam até o Piloto estar disponível.</p>':''}
      ${window.nexoCloud?'':'<div class="config-path">config/selenium.json</div>'}
      ${issues.length?`<ul class="issue-list">${issues.map(issue=>`<li>${esc(integrationCopy(issue))}</li>`).join('')}</ul>`:''}
    </div>`;
}
function updateConnector(){
  const connector=state.data.connector;
  const panel=$('#settings-connector');
  if(panel)panel.innerHTML=connectorCard(connector);
  const input=$('#settings-form [value="selenium"]');
  if(input)input.disabled=!connector.ready&&!input.checked;
  const label=$('#selenium-readiness');
  if(label)label.textContent=connector.ready?'Perfil configurado':'Aguardando configuração';
}

function savedFieldValue(input){
  if(input.type==='checkbox')return input.defaultChecked;
  if(input.tagName==='SELECT')return [...input.options].find(option=>option.defaultSelected)?.value??input.options[0]?.value;
  return input.defaultValue;
}
function fieldValue(input){return input.type==='checkbox'?input.checked:input.value;}
function updateSavedFields(form,values){
  for(const [name,value] of Object.entries(values)){
    const input=form?.elements.namedItem(name);
    if(!input)continue;
    const before=fieldValue(input);
    const next=input.type==='checkbox'?Boolean(value):String(value??'');
    const current=before===savedFieldValue(input)?next:before;
    if(input.type==='checkbox'){
      input.defaultChecked=next;
      input.checked=current;
    }else if(input.tagName==='SELECT'){
      for(const option of input.options)option.defaultSelected=option.value===next;
      input.value=current;
    }else{
      input.defaultValue=next;
      if(input.value!==current)input.value=current;
    }
  }
}
function updateOrganizationFields(){
  updateSavedFields($('#organization-form'),{'organization-name':state.data.empresa?.nome,'organization-code':state.data.empresa?.codigo});
}
function updateSettingsFields(){
  const {tester_enabled,tester_ratio,tester_rounding,bonus_enabled}=state.data.settings;
  const form=$('#settings-form');
  updateSavedFields(form,{tester_enabled,tester_ratio,tester_rounding,bonus_enabled});
  const params=$('#tester-params');
  if(params)params.hidden=params.disabled=!form.elements.tester_enabled.checked;
}

function accessCapacity(){
  const {acessos,limite_convites}=state.data.acl;
  return {used:acessos.length, limit:limite_convites, full:acessos.length>=limite_convites};
}

function updateAccessPanel(){
  const list=$('#member-list');
  if(!list)return;
  const rows=accessRows();
  if(list.innerHTML!==rows)list.innerHTML=rows;
  const requests=$('#access-request-list');
  if(requests){
    const pending=accessRequestRows();
    if(requests.innerHTML!==pending)requests.innerHTML=pending;
  }
  const {used,limit,full}=accessCapacity();
  const usage=$('#access-usage');
  const summary=`${formatCount(used)} de ${formatCount(limit)} vagas ocupadas`;
  if(usage.textContent!==summary)usage.textContent=summary;
  $('#add-team-member').disabled=full;
  $('#access-limit-message').hidden=!full;
  const form=$('#member-form');
  if(form?.elements.modo.value==='novo')form.querySelector('[type="submit"]').disabled=full||Boolean(form.dataset.submitting);
}

function accessRows(){
  const accesses=[...state.data.acl.acessos].sort((a,b)=>a.id.localeCompare(b.id,'pt-BR'));
  if(!accesses.length)return '<p class="subtext">Nenhum acesso de equipe cadastrado.</p>';
  return `<ul class="workspace-access-list">${accesses.map(access=>`<li>
    <div><strong>${esc(access.id)}</strong><small>${esc(accessLabels[access.perfil])} · ${access.usuario_id?'Vinculado':'Aguardando primeiro acesso'}</small></div>
    ${access.perfil!=='administrador'||state.data.acl.titular?`<div class="actions"><button type="button" class="btn btn-small" data-action="edit-access" data-email="${esc(access.id)}">Editar</button>
    <button type="button" class="btn btn-small" data-action="revoke-access" data-email="${esc(access.id)}">Revogar</button></div>`:''}
  </li>`).join('')}</ul>`;
}

function accessRequestRows(){
  if(state.data.acl.erro_solicitacoes)return '<p class="subtext" role="status">Não foi possível carregar as solicitações de acesso.</p>';
  const requests=state.data.acl.solicitacoes||[];
  if(!requests.length)return '<p class="subtext">Nenhuma solicitação pendente.</p>';
  const {full}=accessCapacity();
  return `<ul class="workspace-access-list">${requests.map(request=>`<li>
    <div><strong>${esc(request.email)}</strong><small>E-mail verificado</small></div>
    <form class="actions" data-access-request="${esc(request.id)}">
      <select name="perfil" aria-label="Perfil para ${esc(request.email)}">
        <option value="operador">Operador</option>
        <option value="consulta">Consulta</option>
        <option value="piloto">Piloto</option>
      </select>
      <button type="submit" name="decisao" value="recusar" class="btn btn-small">Recusar</button>
      <button type="submit" name="decisao" value="aprovar" class="btn btn-primary btn-small" ${full?'disabled':''}>Aprovar</button>
    </form>
  </li>`).join('')}</ul>`;
}

function accessPanel(){
  const empresa=state.data.acl?.empresa;
  if(!empresa)return '';
  const {used,limit,full}=accessCapacity();
  const usage=`<span id="access-usage" class="badge numeral" role="status">${formatCount(used)} de ${formatCount(limit)} vagas ocupadas</span>`;
  return `<section class="panel team-access" aria-labelledby="access-heading">
    ${settingsSectionHeader('Acessos da equipe','access-heading','shield',usage)}
    <div class="executor-body">
      <p>Compartilhe o código da empresa para receber solicitações ou adicione um e-mail para convidar a pessoa.</p>
      <div class="actions settings-team-actions">
        <button type="button" id="add-team-member" class="btn btn-primary btn-small" data-action="edit-access" aria-controls="access-editor" aria-expanded="false" ${full?'disabled':''}>${icon('plus')}Adicionar acesso</button>
        <button type="button" class="btn btn-small" data-action="copy-invite">Copiar link da empresa</button>
      </div>
      <p id="access-limit-message" class="notice info" ${full?'':'hidden'}>Limite atingido. Revogue um acesso para liberar uma vaga.</p>
      <div class="team-details gap-top">
        <section id="access-editor" class="access-editor" aria-labelledby="access-editor-title" hidden></section>
        <div id="member-list">${accessRows()}</div>
      </div>
      <section class="gap-top" aria-labelledby="access-requests-title">
        <h3 id="access-requests-title" class="section-title">Solicitações de acesso</h3>
        <div id="access-request-list">${accessRequestRows()}</div>
      </section>
    </div></section>`;
}

function organizationPanel(){
  if(!state.data.acl?.empresa)return '';
  const codigo=state.data.empresa?.codigo||'';
  return `<section class="panel organization-settings" aria-labelledby="organization-heading">
    ${settingsSectionHeader('Dados da empresa','organization-heading','grid')}
    <form id="organization-form" class="executor-body">
      <div class="form-grid">
        ${field('Nome da empresa','organization-name',state.data.empresa?.nome,'text','required minlength="2" maxlength="100" autocomplete="organization"')}
        ${field('Código da empresa','organization-code',codigo,'text','class="numeral" readonly')}
      </div>
      <div class="error-text" role="alert"></div>
      <div class="actions organization-actions gap-top">
        <button class="btn btn-small" type="button" data-action="copy-invite" data-copy="code">Copiar código</button>
        <button class="btn btn-primary btn-small" type="submit">Salvar nome</button>
      </div>
    </form>
  </section>`;
}

function memberPanel(email=''){
  const access=state.data.acl.acessos.find(row=>row.id===email);
  if(email&&!access)return toast('Acesso não encontrado.',true);
  if(access?.perfil==='administrador'&&!state.data.acl.titular)return toast('Somente o titular da empresa pode alterar este acesso.',true);
  if(!access&&accessCapacity().full)return toast('Limite de acessos atingido.',true);
  const profiles=[['operador','Operador · importar, corrigir e enviar pedidos'],['administrador','Administrador · acesso completo e uso do robô'],['consulta','Consulta · acompanhar pedidos e cadastros'],['piloto','Piloto · processar a fila no computador da empresa']];
  openAccessEditor(access?'Editar acesso':'Adicionar acesso',`<form id="member-form">
    <input type="hidden" name="modo" value="${access?'editar':'novo'}">
    <div class="form-grid">
    ${field('E-mail','email',email,'email',access?'required readonly':'required maxlength="254"')}
    <div class="field"><label for="perfil">Perfil de acesso</label><select id="perfil" name="perfil" required>
    ${profiles.filter(([name])=>name!=='administrador'||state.data.acl.titular).map(([name,label])=>`<option value="${name}" ${access?.perfil===name?'selected':''}>${label}</option>`).join('')}</select></div>
    </div><div class="error-text" role="alert"></div>
    <div class="actions gap-top"><button type="button" class="btn btn-small" data-action="close-access-editor">Cancelar</button>
    <button class="btn btn-primary btn-small" type="submit">Salvar acesso</button></div>
  </form>`);
  $('#add-team-member').setAttribute('aria-expanded',String(!access));
  $(access?'#perfil':'#email')?.focus();
}

function openAccessEditor(title,body){
  const editor=$('#access-editor');
  if(!editor)return;
  editor.innerHTML=`<h3 id="access-editor-title" tabindex="-1">${esc(title)}</h3>${body}`;
  editor.hidden=false;
  $('#access-editor-title').focus();
}

function closeAccessEditor(){
  const editor=$('#access-editor');
  if(!editor||editor.hidden)return;
  editor.hidden=true;
  editor.replaceChildren();
  const add=$('#add-team-member');
  add.setAttribute('aria-expanded','false');
  (add.disabled?$('#access-heading'):add).focus({preventScroll:true});
}

function confirmRevoke(email){
  openAccessEditor('Revogar acesso',`<p><strong>${esc(email)}</strong> perderá o acesso à empresa. A vaga ficará disponível para outro convite.</p>
    <div class="actions"><button type="button" class="btn btn-small" data-action="close-access-editor">Cancelar</button>
    <button type="button" class="btn btn-danger btn-small" data-action="confirm-revoke" data-email="${esc(email)}">Revogar acesso</button></div>`);
  $('#add-team-member').setAttribute('aria-expanded','false');
}

async function revokeAccess(email){
  const editor=$('#access-editor')?.firstElementChild;
  const revision=workspaceRevision;
  await api('access','DELETE',{email});
  if(revision!==workspaceRevision)return;
  await refresh();
  if(revision!==workspaceRevision)return;
  if(editor?.isConnected)closeAccessEditor();
  toast('Acesso revogado.');
}

async function copyInvite(codeOnly=false){
  const url=new URL('/',location.origin);
  const codigo=state.data.empresa?.codigo;
  if(!/^[1-9][0-9]{9}$/.test(codigo))return toast('Recupere o código da empresa antes de compartilhar o acesso.',true);
  url.searchParams.set('empresa',codigo);
  const title=codeOnly?'Código da empresa':'Link da empresa';
  const value=codeOnly?codigo:url.href;
  try{await navigator.clipboard.writeText(value);toast(title+' copiado.');}
  catch{openPanel(title,field(title,'organization-share',value,'text','readonly'));}
}
function openPanel(title,body,footer='',replace=false){
  const panel=$('#context-panel');
  if(!panel)return;
  saveImportDraft();
  const previous=panel.firstElementChild;
  const focus=document.activeElement;
  if(!replace){
    if(previous&&panel.contains(focus))panelHistory.push({section:previous,focus});
    else{
      panelHistory.length=0;
      panelReturnFocus=focus;
    }
  }else panelHistory.length=0;
  panel.hidden=false;
  panel.innerHTML=`<section class="panel context-card" aria-labelledby="context-title">
    <header class="panel-heading"><h2 id="context-title" tabindex="-1">${esc(title)}</h2><button class="icon-button" data-action="close-panel" aria-label="${panelHistory.length?'Voltar ao conteúdo anterior':'Fechar painel'}">${icon(panelHistory.length?'chevron':'close')}</button></header>
    <div class="context-body" role="region" aria-label="Conteúdo do painel" tabindex="0">${body}</div>${footer?`<div class="context-footer">${footer}</div>`:''}
  </section>`;
  releaseClosedDetail();
  const heading=$('#context-title');
  heading.focus({preventScroll:true});
  if(heading.getBoundingClientRect().top<72||heading.getBoundingClientRect().top>innerHeight-60)heading.scrollIntoView({block:'start'});
}
function closePanel({all=false,restore=true}={}){
  const panel=$('#context-panel');
  if(!panel||panel.hidden)return;
  if(panel.querySelector('#pdf-transform-form'))pdfOrders=[];
  saveImportDraft();
  pendingEnqueue=[];
  if(!all&&panelHistory.length){
    const previous=panelHistory.pop();
    panel.replaceChildren(previous.section);
    releaseClosedDetail();
    previous.focus?.focus({preventScroll:true});
    return;
  }
  panel.replaceChildren();
  panel.hidden=true;
  panelHistory.length=0;
  releaseClosedDetail();
  if(restore){
    if(panelReturnFocus?.isConnected)panelReturnFocus.focus({preventScroll:true});
    else $('#view-heading')?.focus({preventScroll:true});
  }
  panelReturnFocus=null;
}
function focusOrderSearch(){
  if(!state.data)return;
  if(state.view!=='orders')go('orders');
  $('#order-search')?.focus();
}
function releaseClosedDetail(){
  if(detailSubscription&&!detailSubscription.section.isConnected&&!panelHistory.some(entry=>entry.section===detailSubscription.section)){
    detailSubscription.stop();
    detailSubscription=null;
  }
}
function updateDetail(section,order){
  const body=section.querySelector('.context-body');
  const focus=body.contains(document.activeElement)?document.activeElement:null;
  const focusedId=focus?.id,selection=focus?.selectionStart,selectionEnd=focus?.selectionEnd;
  const offset={top:body.scrollTop,left:body.scrollLeft};
  const draft=[...(body.querySelector('#detail-form')?.elements||[])]
    .filter(input=>input.name&&!input.disabled&&fieldValue(input)!==savedFieldValue(input));
  body.innerHTML=order?detailContent(order):'<p role="status">Este pedido não está mais disponível.</p>';
  const form=body.querySelector('#detail-form');
  for(const old of draft){
    const input=form?.elements.namedItem(old.name);
    if(input&&!input.disabled)input.value=old.value;
  }
  body.scrollTo(offset);
  if(focus){
    const next=focusedId&&document.getElementById(focusedId);
    (next&&!next.disabled?next:body).focus({preventScroll:true});
    if(next&&typeof selection==='number'&&next.setSelectionRange)next.setSelectionRange(selection,selectionEnd);
  }
}
async function showDetail(id,replace=false){
  const revision=workspaceRevision;
  const request=++detailRequest;
  const o=await api('orders/'+id);
  if(revision!==workspaceRevision||request!==detailRequest)return;
  if(!replace)closePanel({all:true,restore:false});
  openPanel(o.number,detailContent(o),'',replace);
  const section=$('#context-panel').firstElementChild;
  let current=JSON.stringify(o);
  const stop=window.nexoCloud?.observeOrder(id,next=>{
    const snapshot=JSON.stringify(next);
    if(snapshot===current)return;
    current=snapshot;
    if(!next||next.seq!==o.seq){closePanel({all:true});return;}
    updateDetail(section,next);
  },()=>section.querySelector('.context-body')?.insertAdjacentHTML('afterbegin','<p class="notice" role="status">Falha ao acompanhar este pedido. Reabra o pedido para tentar novamente.</p>'))??(()=>{});
  detailSubscription={id,section,stop};
}
function detailContent(order){
  const editable=canOperate()&&['ready','pending','failed'].includes(order.status);
  const orderId=esc(order.id);
  const brBrand=order.execution_mode==='brbrand';
  const bonusType=order.supplier==='PAYOT'&&order.modality==='bonus'
    ?order.bonus_type||defaultPayotBonusType:'';
  const details=[
    ...(window.nexoCloud?[]:[['Cliente', 'client_name', order.client_name]]),
    ['CNPJ', 'cnpj', order.cnpj],
    [window.nexoCloud&&!brBrand?'Código do cliente no Protheus':'Código do cliente', 'client_code', order.client_code],
    ...(window.nexoCloud?[]:[
      ['Loja cadastral', 'client_shop', order.client_shop]
    ]),
    ['Destino', 'destination', order.destination],
    ...(brBrand?[
      ['Forma de pagamento','brbrand_payment',order.brbrand_payment],
      ['Condição de pagamento','brbrand_payment_condition',order.brbrand_payment_condition],
      ['Tabela de preços','brbrand_price_table',order.brbrand_price_table],
      ['Tipo de pedido','brbrand_order_type',order.brbrand_order_type]
    ]:[['Data de entrega','delivery_date',order.delivery_date]])
  ];
  const readValue=(name,value)=>name==='cnpj'?formatCnpj(value):name==='delivery_date'?formatCalendarDate(value):value;
  const originalDocument=order.items.find(item=>item.dados_origem?.documento)?.dados_origem.documento;
  const send=canOperate()&&order.status==='ready';
  const cancel=canOperate()&&['ready','pending','queued','failed'].includes(order.status);
  const remove=Boolean(window.nexoCloud)&&canAdminister()&&order.status==='confirmed';
  const reconcile=canAdminister()&&order.status==='review'&&order.execution_mode==='selenium';
  const omitted=order.erp_draft?.omitted;
  return `
    <div class="detail-summary">
      <div>
        <p class="detail-modality">${modes[order.modality]||'Pedido'}${brBrand?' · Mobagile':order.is_demo?' · Exemplo fictício':''}</p>
        ${bonusType?`<p class="subtext">Tipo de bonificação · ${esc(bonusType)} – ${esc(payotBonusTypes[bonusType])}</p>`:''}
        <h3>${esc(orderClient(order))}</h3>
        <p class="subtext detail-reference">${esc([order.reference,order.filename].filter(Boolean).join(' · '))}</p>
      </div>
      <div class="order-state-actions">${badge(order)}${priorityControl(order,true)}</div>
    </div>
    ${order.execution_mode==='simulation'?'<div class="notice info">Execução em simulação, sem envio ao ERP.</div>':''}
    ${order.external_ref?`<div class="notice info">${order.status==='simulated'?'Referência simulada':'Número no ERP'} <strong>${esc(order.external_ref)}</strong></div>`:''}
    ${order.stage?`<p class="detail-stage">${icon('activity')}${esc(integrationCopy(order.stage))}</p>`:''}
    ${groupedOrder(order)?`<div class="notice info">${formatCount(order.item_count)} linhas da planilha agrupadas em ${formatCount(order.item_count-order.erp_draft.consolidated_count)} produtos no Protheus.</div>`:''}
    ${omitted?.length?`<div class="notice">
      <strong>${formatCount(order.erp_draft.item_count)} de ${formatCount(order.item_count-(order.erp_draft.consolidated_count||0))} produtos ${order.status==='confirmed'?'gravados':'preparados'}</strong>
      <ul class="issue-list">${omitted.map(item=>`<li>Produto ${esc(item.position)} · Código ${esc(item.code)} · ${item.reason==='tester'?'Provador descartado na consulta':'Recusado no ERP'} </li>`).join('')}</ul>
    </div>`:''}
    ${order.issues.length?`<div class="notice"><strong>${formatCount(order.issues.length)} ${order.issues.length===1?'pendência':'pendências'}</strong><ul class="issue-list">${order.issues.map(issue=>`<li>${esc(integrationCopy(issue))}</li>`).join('')}</ul></div>`:''}
    ${send||cancel||reconcile||remove?`<div class="actions detail-actions">
      ${send?`<button class="btn btn-primary" data-action="queue-one" data-id="${orderId}">${icon('play')}${simulationMode()?'Simular pedido':'Enviar pedido'}</button>`:''}
      ${reconcile?`<button class="btn btn-primary" data-action="reconcile" data-id="${orderId}">Conferir envio</button>`:''}
      ${remove?`<button class="btn btn-quiet detail-cancel" data-action="ask-remove-sent" data-id="${orderId}">Excluir pedido</button>`:''}
      ${cancel?`<button class="btn btn-quiet detail-cancel" data-action="ask-cancel" data-id="${orderId}">Cancelar pedido</button>`:''}
    </div>`:''}
    <section class="detail-section" aria-labelledby="detail-data-title">
      <h3 id="detail-data-title" class="section-title">Dados do pedido</h3>
      ${editable?`
        <form id="detail-form" data-id="${orderId}">
          <div class="form-grid">
            ${details.map(([label,name,value])=>name==='cnpj'?cnpjField(label,value):field(label,name,value,name==='delivery_date'?'date':'text')).join('')}
            ${window.nexoCloud&&!brBrand?`<input type="hidden" name="client_shop" value="${esc(order.client_shop)}">${customerCnpjButton()}`:''}
            <div class="field full"><label for="detail-note">Observação para a nota</label><textarea id="detail-note" name="note">${esc(order.note)}</textarea></div>
          </div>
          <div class="error-text" role="alert"></div>
          <button class="btn btn-small gap-top" type="submit">Salvar dados e revalidar</button>
        </form>`:`
        <dl class="detail-data">
          ${details.map(([label,name,value])=>`<div><dt>${label}</dt><dd data-field="${name}" class="${['cnpj','delivery_date','client_code','client_shop'].includes(name)?'numeral':''}">${esc(readValue(name,value)||'—')}</dd></div>`).join('')}
          ${order.note?`<div class="detail-data-note"><dt>Observação para a nota</dt><dd>${esc(order.note)}</dd></div>`:''}
        </dl>`}
    </section>
    <section class="detail-section" aria-labelledby="detail-items-title">
      <h3 id="detail-items-title" class="section-title">Produtos <span class="inline-count">${formatCount(order.item_count)}</span></h3>
      ${order.items.some(item=>item.provador_payot)?'<p class="subtext">Códigos candidatos de provador. Confira no histórico os itens descartados pelo Protheus.</p>':''}
      <div class="table-wrap" role="region" aria-label="Produtos do pedido" tabindex="0">
        <table class="table detail-table">
          <thead><tr><th scope="col">Produto</th><th scope="col">${brBrand?'Código Mobagile':'Código ERP'}</th>${brBrand?'<th scope="col" class="amount">Desconto</th>':''}<th scope="col" class="amount">Qtd.</th></tr></thead>
          <tbody>${order.items.map(item=>`<tr>
            <td><strong>${esc(item.description)}</strong>${item.ean||item.source_code?`<div class="subtext">${esc(item.ean||item.source_code)}</div>`:''}
              ${item.issues?.length?`<div class="detail-issue">${item.issues.map(issue=>esc(integrationCopy(issue))).join('<br>')}</div>`:''}</td>
            <td><div class="detail-item-code"><span class="code">${esc(item.target_code||(brBrand&&item.ean)||'Não encontrado')}</span>${!brBrand&&editable&&canAdminister()?`<button type="button" class="row-action" data-action="map-item" data-id="${orderId}" data-item="${esc(item.id)}" aria-label="Cadastrar código de ${esc(item.description)}">${icon('edit')}</button>`:''}</div></td>
            ${brBrand?`<td class="amount">${item.brbrand_discount==null?'—':esc(Number(item.brbrand_discount).toLocaleString('pt-BR'))+'%'}</td>`:''}
            <td class="amount"><div class="detail-quantity">${formatCount(item.qty)}${editable?`<button type="button" class="row-action" data-action="edit-quantity" data-id="${orderId}" data-item="${esc(item.id)}" aria-label="Corrigir quantidade de ${esc(item.description)}">${icon('edit')}</button>`:''}</div></td>
          </tr>`).join('')}</tbody>
        </table>
      </div>
      ${documentReading(originalDocument)}${originalItemsPanel(order.items)}
    </section>
    <section class="detail-section" aria-labelledby="detail-history-title">
      <h3 id="detail-history-title" class="section-title">Histórico deste pedido</h3>
      <ul class="timeline">${order.events.map(event=>`<li><span>${esc(integrationCopy(event.message))}</span><time datetime="${esc(event.created_at)}">${esc(fmtDate(event.created_at))}</time></li>`).join('')}</ul>
    </section>`;
}
function productPanel(product={}){openPanel(product.id?'Editar produto':'Cadastrar produto',`<form id="product-form"><input type="hidden" name="id" value="${esc(product.id||'')}"><div class="form-grid">${field('Descrição do produto *','description',product.description,'text','required')}${supplierField(product.supplier??(!window.nexoCloud?state.data.settings.supplier:state.data.empresas?.length===1?state.data.empresas[0].fornecedor:''))}${field('Código de barras (EAN)','ean',product.ean,'text','inputmode="numeric"')}${field('Código de origem','source_code',product.source_code)}${field('Código normal no ERP *','normal_code',product.normal_code,'text','required')}${field('Código de provador','tester_code',product.tester_code)}</div><div class="notice info">Registre a correspondência entre o código de barras e o código no ERP. Os pedidos ainda não enviados serão revalidados.</div><div id="panel-error" class="error-text" role="alert"></div></form>`,`<button class="btn" data-action="close-panel">Voltar</button><button class="btn btn-primary" type="submit" form="product-form">${icon('check')}Salvar produto</button>`)}
function clientPanel(client={}){
  const representation=client.id?client.representacao_id:state.clientRepresentation;
  openPanel(client.id?'Editar cliente':'Cadastrar cliente',`<form id="client-form" data-cnpj-locked="${Boolean(client.id&&client.cnpj)}">
    ${window.nexoCloud&&client.id?`<input type="hidden" name="cliente_id" value="${esc(client.id)}">`:''}
    <div class="form-grid">
      ${window.nexoCloud?`<div class="field full"><label for="client-representation">Representação *</label>
        <select id="client-representation" name="representacao_id" required>
          <option value="">Selecione a representação</option>${clientRepresentationOptions(representation)}
        </select></div>`:''}
      ${cnpjField('CNPJ *',client.cnpj,'required'+(client.id&&client.cnpj?' readonly':''))}
      ${field('Nome *','name',client.name,'text','required')}
      ${field('Código do cliente','code',client.code,'text','maxlength="60" autocomplete="off"')}
      <div class="field full"><label for="destination">Destino habitual</label><input name="destination" id="destination" value="${esc(client.destination)}"></div>
      ${window.nexoCloud?'<small class="field full muted" id="client-mobagile-help" hidden>Informe pelo menos um identificador para localizar o cliente no Mobagile.</small>':''}
    </div><div id="panel-error" class="error-text" role="alert"></div></form>`,
    `<button class="btn" data-action="close-panel">Voltar</button><button class="btn btn-primary" type="submit" form="client-form">Salvar cliente</button>`);
  if(window.nexoCloud)updateClientForm($('#client-form'));
}
function updateClientForm(form){
  const representation=form.elements.representacao_id.value;
  const brBrand=isBrBrandCompany(state.data.empresas.find(company=>company.id===representation));
  const {cnpj,code}=form.elements;
  cnpj.required=!brBrand;
  cnpj.readOnly=!brBrand&&form.dataset.cnpjLocked==='true';
  form.querySelector('label[for="cnpj"]').textContent=brBrand?'CNPJ de faturamento':'CNPJ *';
  form.querySelector('label[for="code"]').textContent=brBrand?'Código do cliente no Mobagile':'Código do cliente';
  form.querySelector('#client-mobagile-help').hidden=!brBrand;
  for(const input of [cnpj,code]){
    if(brBrand)input.setAttribute('aria-describedby','client-mobagile-help');
    else input.removeAttribute('aria-describedby');
  }
  form.querySelector('#panel-error').textContent='';
}
async function requestEnqueue(ids){
  if(!ids.length)return toast('Não há pedidos prontos para processar.');
  if(!window.nexoCloud&&state.data.settings.paused)return toast('A fila está pausada. Abra Na fila e clique em Retomar fila.',true);
  if(simulationMode())return enqueue(ids,'simulation');
  if(!canSendOrders())return toast('O envio está indisponível. Confira o Piloto de Pedidos em Configurações.',true);
  pendingEnqueue=ids;
  const brandIds=new Set(state.data.orders.filter(order=>order.execution_mode==='brbrand').map(order=>order.id));
  const brBrand=ids.every(id=>brandIds.has(id));
  const count=ids.length===1?'1 pedido será adicionado':`${formatCount(ids.length)} pedidos serão adicionados`;
  openPanel(brBrand?'Confirmar fila da Br Brand':'Confirmar envio ao ERP',`
    <p>${count} ${brBrand?'à fila da Br Brand.':'à fila de envio real.'}</p>
    <p class="subtext gap-top">${brBrand?'O robô preenche a ficha no Mobagile e aguarda a gravação manual.':window.nexoCloud&&!state.data.connector.ready?'Pedidos que dependem de consulta ao cliente precisam de um perfil do Piloto compatível com o Protheus.':'Confira o cliente, o destino e as quantidades antes de confirmar.'}</p>`,
    `<button class="btn" data-action="close-panel">Voltar</button><button class="btn btn-primary" data-action="confirm-enqueue">${icon('check')}${brBrand?'Colocar na fila':'Confirmar envio'}</button>`);
}
async function enqueue(ids,mode='selenium'){
  if(!ids.length)return;
  const revision=workspaceRevision;
  const openedPanel=$('#context-panel')?.firstElementChild;
  await api('enqueue','POST',{ids,expected_mode:mode});
  if(revision!==workspaceRevision)return;
  ids.forEach(id=>state.selected.delete(id));
  if(openedPanel?.isConnected)closePanel({all:true});
  await refresh();
  if(revision!==workspaceRevision)return;
  if(state.view==='orders')renderApp();
  toast(mode==='simulation'?'Pedidos adicionados à fila de simulação.':'Pedidos adicionados à fila de envio ao ERP.');
}
async function openReconciliation(id){
  const revision=workspaceRevision;
  const request=++detailRequest;
  const order=await api('orders/'+id);
  if(revision!==workspaceRevision||request!==detailRequest)return;
  if(order.status!=='review'||order.execution_mode!=='selenium'){
    return toast('O pedido já saiu da etapa de conferência.',true);
  }
  const cnpj=formatCnpj(order.cnpj);
  const hasCnpj=/^\d{2}\.\d{3}\.\d{3}\/\d{4}-\d{2}$/.test(cnpj);
  const code=String(order.client_code??'').trim();
  const hasIdentifier=hasCnpj||Boolean(code);
  const identifier=hasCnpj?'CNPJ':'código do cliente';
  const expected=order.external_ref||order.erp_draft?.reference;
  const referenceInput=order.external_ref&&!/^[0-9]+$/.test(order.external_ref)
    ?'required maxlength="40"':'required inputmode="numeric" pattern="[0-9]{3,12}" maxlength="12"';
  openPanel('Conferir envio',`
    <form id="reconcile-form" data-id="${esc(id)}">
      ${hasCnpj?field('CNPJ do cliente','cnpj',cnpj,'text','readonly class="numeral"')
        :field('Código do cliente','client_code',code,'text','readonly class="numeral"')}
      ${field('Número do pedido no Protheus','external_ref','','text',referenceInput)}
      <div class="notice">${hasIdentifier
        ?`Localize o cliente pelo ${identifier} e digite o número do pedido gravado que aparece na lista do Protheus.${expected?` Número da ficha do Piloto <strong>${esc(expected)}</strong>.`:''}`
        :'O pedido precisa de um CNPJ ou código do cliente para registrar a conferência.'}
      </div>
      <div id="panel-error" class="error-text" role="alert"></div>
    </form>`,
    `<button class="btn" data-action="close-panel">Voltar</button><button class="btn btn-primary" type="submit" form="reconcile-form" ${hasIdentifier?'':'disabled'}>Registrar conferência</button>`);
}
function confirmCancel(id){
  const order=state.data.orders.find(item=>item.id===id)??state.data.queue?.find(item=>item.id===id);
  if(!order)return toast('O pedido não está mais disponível nesta lista.',true);
  openPanel('Cancelar pedido',`<p>O pedido <strong>${esc(order.number)}</strong> sairá da fila, da lista e da exportação.</p>`,
    `<button class="btn" data-action="close-panel">Voltar</button><button class="btn btn-danger" data-action="cancel-order" data-id="${esc(id)}">Confirmar cancelamento</button>`);
}
async function cancelOrder(button){
  const id=button.dataset.id;
  const revision=workspaceRevision;
  button.disabled=true;
  try{
    await api('orders/'+id+'/cancel','POST',{});
    if(revision!==workspaceRevision)return;
    state.selected.delete(id);
    if(state.importResult?.ids.includes(id))state.importResult=null;
    if(button.isConnected)closePanel({all:true});
    await refresh();
    if(revision===workspaceRevision)toast('Pedido cancelado e removido da lista.');
  }finally{button.disabled=false;}
}
function confirmRemoveSent(id){
  const order=state.data.orders.find(item=>item.id===id);
  if(order?.status!=='confirmed')return toast('O pedido enviado não está mais disponível nesta lista.',true);
  openPanel('Excluir pedido do SOD',`<p>O pedido <strong>${esc(order.number)}</strong>, seus itens e seu histórico serão excluídos definitivamente do salesorderdesk.</p>
    <p>O pedido continua no Protheus. Você poderá importar a mesma planilha de novo. Se enviar o novo pedido pela fila, o Piloto poderá criar outro pedido no ERP.</p>`,
    `<button class="btn" data-action="close-panel">Voltar</button><button class="btn btn-danger" data-action="remove-sent" data-id="${esc(id)}" data-seq="${esc(order.seq)}">Excluir definitivamente</button>`);
}
async function removeSentOrder(button){
  const revision=workspaceRevision;
  button.disabled=true;
  try{
    await api('orders/'+button.dataset.id+'/remover','DELETE',{seq:Number(button.dataset.seq)});
    if(revision!==workspaceRevision)return;
    if(button.isConnected)closePanel({all:true});
    await refresh();
    if(revision===workspaceRevision)toast('Pedido excluído. Você pode importar a mesma planilha novamente.');
  }finally{button.disabled=false;}
}
async function changePriority(button){
  const active=button.getAttribute('aria-pressed')!=='true';
  await api('orders/'+button.dataset.id+'/prioridade','POST',{ativa:active});
  await refresh();
  toast(active?'Pedido marcado como prioridade.':'Prioridade removida.');
}
async function handleAction(el,event){const action=el.dataset.action;if(['select-company','choose-company','new-company','edit-company','save-company-columns','configure-company-file'].includes(action))return handleCompanyAction(action,el);switch(action){case'reload':window.location.reload();break;case'transform-pdf':openPdfTransform();break;case'download-pdf-order':await downloadPdfOrder(Number(el.dataset.index));break;case'download-all-pdf':await downloadAllPdfOrders();break;case'new-order':openImportPanel();break;case'clear-order-search':state.filter='all';state.search='';state.orderRepresentation='';state.selected.clear();state.importResult=null;renderApp();$('#order-search')?.focus({preventScroll:true});break;case'priority':await changePriority(el);break;case'ask-cancel':confirmCancel(el.dataset.id);break;case'ask-remove-sent':return confirmRemoveSent(el.dataset.id);case'remove-sent':return removeSentOrder(el);case'confirm-enqueue':await enqueue([...pendingEnqueue]);break;case'copy-invite':await copyInvite(el.dataset.copy==='code');break;case'close-access-editor':closeAccessEditor();break;case'edit-access':memberPanel(el.dataset.email||'');break;case'revoke-access':confirmRevoke(el.dataset.email);break;case'confirm-revoke':await revokeAccess(el.dataset.email);break;case'sign-out':await window.nexoCloud.signOut();break;case'export-cloud':await window.nexoCloud.exportHistory();break;case'nav':event.preventDefault();go(el.dataset.view,el.dataset.filter||'all');break;case'menu':toggleMenu();break;case'filter':state.filter=el.dataset.filter;state.selected.clear();state.importResult=null;renderApp();break;case'catalog-tab':switchCatalogTab(el.dataset.tab);break;case'demo':{const r=await api('demo','POST',{});await refresh();toast(r.created?`${r.created} pedidos fictícios adicionados.`:'Os exemplos já estão carregados.');break}case'detail':await showDetail(el.dataset.id);break;case'close-panel':closePanel();break;case'new-product':productPanel();break;case'edit-product':productPanel(state.data.products.find(p=>p.id===el.dataset.id));break;case'new-client':clientPanel();break;case'edit-client':clientPanel(state.data.clients.find(c=>c.id===el.dataset.id));break;case'map-item':{const request=++detailRequest;const o=await api('orders/'+el.dataset.id);if(request!==detailRequest)return;const i=o.items.find(i=>i.id===el.dataset.item);if(!i)throw Error('O item não está mais disponível.');const inputBarcode=String(i.ean||'').replace(/[\s.-]/g,'');const matches=state.data.products.filter(p=>p.supplier===o.supplier&&(inputBarcode?String(p.ean||'').replace(/[\s.-]/g,'')===inputBarcode:i.source_code&&p.source_code===i.source_code));const existing=matches.length===1?matches[0]:undefined;productPanel({...existing,description:existing?.description||i.description,supplier:o.supplier,ean:i.ean,source_code:i.source_code});break}case'revalidate':await api('revalidate','POST',{});await refresh();toast('Pedidos revalidados.');break;case'clear-file':if(state.busy)break;Object.assign(state,{file:null,parsed:null,mapping:{},metadata:{}});renderImportPanel();break;case'remap':if(state.busy)break;document.querySelectorAll('[data-map]').forEach(el=>state.mapping[el.dataset.map]=el.value);await parseFile();break;case'queue-ready':await requestEnqueue(ordersForRepresentation(state.data.orders).filter(o=>o.status==='ready').map(o=>o.id));break;case'queue-selected':await requestEnqueue([...state.selected]);break;case'queue-one':await requestEnqueue([el.dataset.id]);break;case'pause':await api('settings','POST',{paused:!state.data.settings.paused});await refresh();toast(state.data.settings.paused?'Próximos pedidos pausados. A execução atual continua.':'Fila retomada.');break;case'edit-quantity':{const request=++detailRequest;const o=await api('orders/'+el.dataset.id);if(request!==detailRequest)return;const item=o.items.find(i=>i.id===el.dataset.item);if(!item)throw Error('O item não está mais disponível.');quantityPanel(o,item);break}case'cancel-order':return cancelOrder(el);case'reconcile':return openReconciliation(el.dataset.id)}}
document.addEventListener('click',async event=>{const el=event.target.closest('[data-action]');if(!el||el.matches('input'))return;if(el.disabled||el.getAttribute('aria-busy')==='true')return;el.setAttribute('aria-busy','true');try{
  if(el.dataset.action==='import-payot-catalog')openPayotCatalog();
  else if(el.dataset.action==='use-customer-cnpj')useCustomerCnpj(el);
  else await handleAction(el,event);
}catch(e){toast(e.message,true)}finally{el.removeAttribute('aria-busy')}});
document.addEventListener('change',async event=>{
  const el=event.target;
  if(el.matches('#metadata-form [name="payot_modality"]')){
    saveImportDraft();
    renderImportPanel();
    return;
  }
  if(el.id==='payot-catalog-file'){
    $('#payot-catalog-apply').disabled=true;
    $('#payot-catalog-status').textContent='';
    $('#payot-catalog-issues').replaceChildren();
    return;
  }
  if(el.id==='client-representation-filter'){
    state.clientRepresentation=el.value;
    renderApp();
    return;
  }
  if(el.id==='order-representation-filter'){
    state.orderRepresentation=el.value;
    state.selected.clear();
    state.importResult=null;
    renderApp();
    return;
  }
  if(el.id==='client-representation'){
    updateClientForm(el.form);
    return;
  }
  if(el.id==='saved-client'){
    const client=importClients().find(client=>client.id===el.value);
    const cnpj=el.form.elements.namedItem('cnpj');
    cnpj.value=formatCnpj(client?.cnpj);
    cnpj.setCustomValidity('');
    updateImportCustomer(el.form,cnpjDigits(cnpj.value),client||null);
    if(!client)cnpj.focus();
    return;
  }
  if(el.form?.id==='pdf-transform-form'){
    const form=el.form;
    updatePdfTransformForm(form);
    if(el.id==='pdf-catalog-file' && el.files.length && form.dataset.comparisonStarted==='true'){
      void transformPdfFile(form);
    }
    return;
  }
  if(el.id==='company-example'){await configureCompanyFile(el.files[0]);return;}
  if(el.matches('[data-origin-choice]')){
    el.closest('.source-items').querySelector('tbody').innerHTML=sourceFieldRows(JSON.parse(el.value));
    return;
  }
  if(el.matches('#settings-form [name="tester_enabled"]')){
    const params=$('#tester-params');
    params.hidden=params.disabled=!el.checked;
  }
  if(el.matches('#metadata-form [name="gerar_provadores_payot"]'))state.metadata.gerar_provadores_payot=el.checked;
  try{if(el.id==='file-upload')await loadFile(el.files[0]);if(el.dataset.action==='select-order'){el.checked?state.selected.add(el.dataset.id):state.selected.delete(el.dataset.id);renderApp()}if(el.dataset.action==='select-all'){filteredOrders().filter(o=>o.status==='ready').forEach(o=>el.checked?state.selected.add(o.id):state.selected.delete(o.id));renderApp()}}catch(e){toast(e.message,true)}});
document.addEventListener('input',event=>{
  if(event.target.matches('[data-cnpj]')){
    if(event.isComposing)return;
    maskCnpj(event.target,event);
    event.target.setCustomValidity('');
    if(event.target.form?.id==='metadata-form'&&event.target.name==='cnpj')updateImportCustomer(event.target.form,cnpjDigits(event.target.value));
    return;
  }
  if(event.target.id==='company-search'){state.companySearch=event.target.value;renderCompanyChoices();}
  if(event.target.id==='order-search'){
    state.search=event.target.value;
    state.selected.clear();
    state.importResult=null;
    renderApp();
  }
  if(event.target.id==='catalog-search'){
    state.catalogSearch=event.target.value;
    renderApp();
  }
});

document.addEventListener('submit',async event=>{
  const form=event.target;
  if(form.id==='access-form')return;
  event.preventDefault();
  if(form.dataset.accessRequest){
    const revision=workspaceRevision;
    const button=event.submitter;
    if(!button||form.dataset.submitting)return;
    const decisao=button.value;
    form.dataset.submitting='true';
    button.disabled=true;
    try{
      await api('access-request','POST',{uid:form.dataset.accessRequest,decisao,perfil:form.elements.perfil.value});
      if(revision===workspaceRevision)toast(decisao==='aprovar'?'Acesso aprovado.':'Solicitação recusada.');
    }catch(error){
      if(revision===workspaceRevision)toast(error.message,true);
    }finally{
      delete form.dataset.submitting;
      if(button.isConnected)button.disabled=decisao==='aprovar'&&accessCapacity().full;
    }
    return;
  }
  if(form.id==='pdf-transform-form'){await transformPdfFile(form);return;}
  if(form.id==='payot-catalog-form'){await submitPayotCatalog(form,event.submitter);return;}
  if(form.id==='company-form'){await saveCompanyForm(form);return;}
  if(form.id==='metadata-form'){
    await createOrder(event.submitter?.id==='create-and-send');
    return;
  }
  if(form.dataset.submitting)return;
  const fields=new FormData(form);
  if(fields.has('cnpj'))fields.set('cnpj',cnpjDigits(fields.get('cnpj')));
  const orderPath='orders/'+form.dataset.id;
  const actions={
    'product-form':['products','POST','Correspondência salva. Pedidos revalidados.'],
    'client-form':['clients','POST','Cliente salvo.'],
    'member-form':['access','POST','Acesso salvo.'],
    'organization-form':['empresa','POST','Nome da empresa salvo.'],
    'detail-form':[orderPath,'PATCH','Dados atualizados.'],
    'quantity-form':[orderPath+'/items/'+form.dataset.item,'PATCH','Quantidade corrigida e pedido revalidado.'],
    'settings-form':['settings','POST','Configurações salvas e pedidos revalidados.'],
    'reconcile-form':[orderPath+'/reconcile','POST','Conferência registrada.']
  };
  const action=actions[form.id];
  if(!action)return;
  const [path,method,message]=action;
  const revision=workspaceRevision;
  const button=event.submitter;
  form.dataset.submitting='true';
  if(button)button.disabled=true;
  try{
    const mode=fields.get('mode');
    let payload=Object.fromEntries(fields);
    if(form.id==='settings-form'){
      payload={mode:mode===state.data.settings.mode?undefined:mode||undefined};
      for(const name of ['tester_enabled','bonus_enabled','tester_ratio','tester_rounding']){
        const input=form.elements.namedItem(name);
        const value=fieldValue(input);
        if(!input.matches(':disabled')&&(!window.nexoCloud||value!==savedFieldValue(input)))payload[name]=name==='tester_ratio'?Number(value):value;
      }
    }else if(form.id==='organization-form')payload={nome:fields.get('organization-name')};
    else if(form.id==='detail-form'&&window.nexoCloud){
      payload=Object.fromEntries([...fields].filter(([name])=>{
        const input=form.elements.namedItem(name);
        return fieldValue(input)!==savedFieldValue(input);
      }));
    }
    await api(path,method,payload);
    if(revision!==workspaceRevision)return;
    const showUpdatedOrder=form.id==='detail-form'||form.id==='quantity-form';
    if(!showUpdatedOrder&&form.closest('#context-panel')&&form.isConnected)closePanel({all:true});
    await refresh();
    if(revision!==workspaceRevision)return;
    if(form.id==='member-form'&&form.isConnected)closeAccessEditor();
    if(showUpdatedOrder&&form.isConnected)await showDetail(form.dataset.id,true);
    toast(message);
  }catch(error){
    if(revision!==workspaceRevision)return;
    const inlineError=form.querySelector('.error-text[role="alert"], #panel-error');
    if(inlineError&&form.isConnected)inlineError.textContent=error.message;
    else toast(error.message,true);
  }finally{
    delete form.dataset.submitting;
    if(button&&button.isConnected)button.disabled=form.id==='member-form'&&form.elements.modo.value==='novo'&&accessCapacity().full;
  }
});
document.addEventListener('keydown',event=>{
  if(event.key==='Escape'){
    if(state.menu)toggleMenu();
    else if(event.target.closest('#access-editor'))closeAccessEditor();
    else if(event.target.closest('#context-panel'))closePanel();
  }
  if((event.ctrlKey||event.metaKey)&&event.key.toLowerCase()==='k'&&state.data&&!state.menu){
    event.preventDefault();
    focusOrderSearch();
  }
});
document.addEventListener('dragover',event=>{if(event.target.closest('#dropzone')){event.preventDefault();$('#dropzone').classList.add('dragover')}});
document.addEventListener('dragleave',event=>{if(event.target.closest('#dropzone'))$('#dropzone')?.classList.remove('dragover')});
document.addEventListener('drop',async event=>{if(event.target.closest('#dropzone')){event.preventDefault();try{await loadFile(event.dataTransfer.files[0])}catch(e){toast(e.message,true)}}});
function setSyncError(message){
  if(state.syncError===message)return;
  state.syncError=message;
  $('#sync-banner')?.remove();
  if(message)$('#workspace-banner')?.insertAdjacentHTML('afterbegin',syncBanner());
}
function scheduleLiveUpdate(){
  if(updateFrame!==null||!state.data||!$('#work-content'))return;
  const revision=workspaceRevision;
  updateFrame=requestAnimationFrame(async()=>{
    updateFrame=null;
    try{await refresh();}
    catch(error){if(revision===workspaceRevision)setSyncError(error.message);}
  });
}
async function init(){
  const revision=workspaceRevision;
  try{
    await refresh(false);
    if(revision!==workspaceRevision)return;
    renderApp();
    if(window.nexoCloud)return;
    const poll=async()=>{
      try{
        await refresh();
        if(revision===workspaceRevision)setSyncError('');
      }catch(error){
        if(revision===workspaceRevision)setSyncError('Conexão com o servidor local interrompida.');
      }
      if(revision===workspaceRevision)pollTimer=setTimeout(poll,1800);
    };
    pollTimer=setTimeout(poll,1800);
  }catch(error){
    if(revision!==workspaceRevision)return;
    $('#app').innerHTML=`<div class="boot"><h1>Não foi possível abrir a central</h1><p>${esc(error.message)}</p><button class="btn btn-primary" data-action="reload">Recarregar painel</button></div>`;
  }
}
function toggleMenu(){
  state.menu=!state.menu;
  updateShell();
  if(state.menu)($('#workspace-menu [aria-current]')||$('#workspace-menu .nav-button'))?.focus();
  else $('#menu-toggle')?.focus();
}
function syncNavigation(){
 const sidebar=document.querySelector('.sidebar');if(!sidebar)return;
 const hidden=window.matchMedia('(max-width:760px)').matches&&!state.menu;
 sidebar.inert=hidden;
  $('.main-shell').inert=window.matchMedia('(max-width:760px)').matches&&state.menu;
 if(hidden)sidebar.setAttribute('aria-hidden','true');else sidebar.removeAttribute('aria-hidden');
}
window.addEventListener('resize',syncNavigation);
function quantityPanel(order,item){
 const tester=order.modality==='tester'&&!providedTester(item);
 const calculation=item.provador_payot?' Será calculado um provador a cada seis unidades.':
   tester?' A quantidade de provadores será recalculada pela proporção configurada.':'';
 openPanel('Corrigir quantidade',`<form id="quantity-form" data-id="${esc(order.id)}" data-item="${esc(item.id)}"><p class="section-title">${esc(item.description)}</p>${field(tester?'Quantidade de venda que originou os provadores':'Quantidade deste item','quantity',tester?item.source_qty:item.qty,'number','min="1" max="1000000" step="1" required')}<div class="notice info">Esta correção vale apenas para este pedido.${calculation}</div><div id="panel-error" class="error-text" role="alert"></div></form>`,`<button class="btn" data-action="close-panel">Voltar</button><button class="btn btn-primary" type="submit" form="quantity-form">Salvar quantidade</button>`);
}

function clearCloudSession(){
  workspaceRevision++;
  detailRequest++;
  clearTimeout(pollTimer);
  clearTimeout(connectionTimer);
  cancelAnimationFrame(updateFrame);
  updateFrame=null;
  closePanel({all:true,restore:false});
  Object.assign(state,{empresaId:'',companySearch:'',data:null,view:'orders',filter:'all',search:'',orderRepresentation:'',catalogSearch:'',clientRepresentation:'',catalog:'clients',syncError:'',menu:false,file:null,parsed:null,mapping:{},metadata:{},busy:'',importResult:null});
  state.selected.clear();
}
if(window.nexoCloud){
  window.addEventListener('offline',scheduleLiveUpdate);
  window.addEventListener('online',scheduleLiveUpdate);
  window.nexoCloud.start(init,clearCloudSession,scheduleLiveUpdate);
}
else init();
