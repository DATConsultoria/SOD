begin;

alter table fluxo.companies rename to empresas;
alter table fluxo.memberships rename to usuarios_empresas;
alter table fluxo.orders rename to pedidos;
alter table fluxo.clients rename to clientes;
alter table fluxo.products rename to produtos;
alter table fluxo.product_keys rename to chaves_produtos;
alter table fluxo.config rename to configuracoes;

alter table fluxo.empresas rename column name to nome;
alter table fluxo.empresas rename column revision to revisao;
alter table fluxo.empresas rename column data_revision to revisao_dados;
alter table fluxo.usuarios_empresas rename column user_id to usuario_id;
alter table fluxo.usuarios_empresas rename column company_id to empresa_id;

do $renomear$
declare tabela text;
begin
  foreach tabela in array array['pedidos','clientes','produtos','chaves_produtos','configuracoes'] loop
    execute format('alter table fluxo.%I rename column company_id to empresa_id', tabela);
    execute format('alter table fluxo.%I rename column data to dados', tabela);
    execute format('alter table fluxo.%I rename column revision to revisao', tabela);
  end loop;
end;
$renomear$;

alter table fluxo.pedidos rename column seq to sequencia;
alter table fluxo.pedidos rename column status to situacao;
alter table fluxo.pedidos alter column sequencia drop expression;
alter table fluxo.pedidos alter column situacao drop expression;
alter index fluxo.fluxo_orders_seq rename to indice_pedidos_sequencia;
alter index fluxo.fluxo_orders_status rename to indice_pedidos_situacao;

do $restricoes$
declare restricao record;
begin
  for restricao in
    select c.conname as nome, t.relname as tabela,
      case c.contype when 'p' then 'chave_primaria' when 'f' then 'empresa_referencia'
        when 'c' then 'dados_objeto' end as tipo
    from pg_constraint c join pg_class t on t.oid = c.conrelid
    join pg_namespace n on n.oid = t.relnamespace
    where n.nspname = 'fluxo' and c.contype in ('p','f','c')
  loop
    execute format('alter table fluxo.%I rename constraint %I to %I',
      restricao.tabela, restricao.nome, restricao.tabela || '_' || restricao.tipo);
  end loop;
end;
$restricoes$;

-- A tradução na fronteira conserva o formato usado pelo painel e pelo robô.
-- Os registros e os valores de situação são armazenados em português.
create function fluxo.traduzir_dados(valor jsonb, para_portugues boolean default true) returns jsonb
language plpgsql immutable set search_path = ''
as $traduzir$
declare
  nomes jsonb := '{
    "name":"nome","code":"codigo_totvs_cliente","shop":"loja_cadastral","destination":"destino",
    "seq":"sequencia","number":"numero","reference":"referencia","filename":"arquivo",
    "client_name":"nome_cliente","client_code":"codigo_cliente","client_shop":"loja_cliente",
    "delivery_date":"data_entrega","note":"observacao","supplier":"fornecedor",
    "modality":"modalidade","items":"itens","is_demo":"exemplo_ficticio",
    "external_ref":"referencia_externa","execution_mode":"modo_execucao",
    "submission_started":"envio_iniciado","attempts":"tentativas","stage":"etapa",
    "created_at":"criado_em","updated_at":"atualizado_em","issues":"pendencias",
    "status":"situacao","item_count":"quantidade_itens","units":"unidades","events":"historico",
    "row":"linha","description":"descricao","source_code":"codigo_origem",
    "supplied_target":"codigo_informado","target_code":"codigo_totvs",
    "source_qty":"quantidade_origem","qty":"quantidade","input_errors":"erros_entrada",
    "message":"mensagem","level":"nivel","normal_code":"codigo_totvs_venda",
    "tester_code":"codigo_totvs_provador","product":"produto_id","mode":"modo","paused":"pausado",
    "tester_enabled":"provador_habilitado","tester_ratio":"proporcao_provador",
    "tester_rounding":"arredondamento_provador","bonus_enabled":"bonificacao_habilitada",
    "worker_id":"robo_id","last_seen":"ultima_comunicacao","ready":"pronto",
    "browser":"navegador"
  }'::jsonb;
  valores jsonb := '{
    "status":{"ready":"pronto","pending":"pendente","queued":"na_fila","running":"processando",
      "simulated":"simulado","confirmed":"enviado","failed":"falhou","review":"conferir_envio","cancelled":"cancelado"},
    "modality":{"normal":"normal","bonus":"bonificacao","tester":"provador"},
    "mode":{"simulation":"simulacao"},
    "execution_mode":{"simulation":"simulacao"},
    "level":{"info":"informacao","success":"sucesso","warning":"aviso","error":"erro"},
    "tester_rounding":{"review":"revisar","floor":"arredondar_para_baixo"}
  }'::jsonb;
  resultado jsonb;
  campo record;
  chave text;
  original text;
  conteudo jsonb;
begin
  if jsonb_typeof(valor) = 'array' then
    select coalesce(jsonb_agg(fluxo.traduzir_dados(item, para_portugues) order by posicao), '[]'::jsonb)
      into resultado from jsonb_array_elements(valor) with ordinality as itens(item, posicao);
    return resultado;
  end if;
  if jsonb_typeof(valor) is distinct from 'object' then return valor; end if;
  resultado := '{}'::jsonb;
  for campo in select key, value from jsonb_each(valor) loop
    if para_portugues then
      original := campo.key;
      chave := coalesce(nomes ->> campo.key, campo.key);
    else
      select n.key into original from jsonb_each_text(nomes) n where n.value = campo.key;
      original := coalesce(original, campo.key);
      chave := original;
    end if;
    conteudo := fluxo.traduzir_dados(campo.value, para_portugues);
    if jsonb_typeof(campo.value) = 'string' and valores ? original then
      if para_portugues then
        conteudo := coalesce(valores -> original -> (campo.value #>> '{}'), conteudo);
      else
        select to_jsonb(n.key) into conteudo from jsonb_each_text(valores -> original) n
          where n.value = campo.value #>> '{}';
        conteudo := coalesce(conteudo, campo.value);
      end if;
    end if;
    resultado := resultado || jsonb_build_object(chave, conteudo);
  end loop;
  return resultado;
end;
$traduzir$;

alter table fluxo.clientes add column nome text;
alter table fluxo.clientes add column cnpj text;
alter table fluxo.clientes add column codigo_totvs_cliente text;
alter table fluxo.clientes add column loja_cadastral text;
alter table fluxo.clientes add column destino text;
update fluxo.clientes r set dados = fluxo.traduzir_dados(r.dados);
update fluxo.clientes r set nome = (jsonb_populate_record(null::fluxo.clientes, r.dados)).nome, cnpj = (jsonb_populate_record(null::fluxo.clientes, r.dados)).cnpj, codigo_totvs_cliente = (jsonb_populate_record(null::fluxo.clientes, r.dados)).codigo_totvs_cliente, loja_cadastral = (jsonb_populate_record(null::fluxo.clientes, r.dados)).loja_cadastral, destino = (jsonb_populate_record(null::fluxo.clientes, r.dados)).destino, dados = r.dados - array['empresa_id', 'id', 'revisao', 'nome', 'cnpj', 'codigo_totvs_cliente', 'loja_cadastral', 'destino'];
alter table fluxo.clientes rename column dados to dados_adicionais;
alter table fluxo.produtos add column descricao text;
alter table fluxo.produtos add column fornecedor text;
alter table fluxo.produtos add column ean text;
alter table fluxo.produtos add column codigo_origem text;
alter table fluxo.produtos add column codigo_totvs_venda text;
alter table fluxo.produtos add column codigo_totvs_provador text;
alter table fluxo.produtos add column atualizado_em text;
update fluxo.produtos r set dados = fluxo.traduzir_dados(r.dados);
update fluxo.produtos r set descricao = (jsonb_populate_record(null::fluxo.produtos, r.dados)).descricao, fornecedor = (jsonb_populate_record(null::fluxo.produtos, r.dados)).fornecedor, ean = (jsonb_populate_record(null::fluxo.produtos, r.dados)).ean, codigo_origem = (jsonb_populate_record(null::fluxo.produtos, r.dados)).codigo_origem, codigo_totvs_venda = (jsonb_populate_record(null::fluxo.produtos, r.dados)).codigo_totvs_venda, codigo_totvs_provador = (jsonb_populate_record(null::fluxo.produtos, r.dados)).codigo_totvs_provador, atualizado_em = (jsonb_populate_record(null::fluxo.produtos, r.dados)).atualizado_em, dados = r.dados - array['empresa_id', 'id', 'revisao', 'descricao', 'fornecedor', 'ean', 'codigo_origem', 'codigo_totvs_venda', 'codigo_totvs_provador', 'atualizado_em'];
alter table fluxo.produtos rename column dados to dados_adicionais;
alter table fluxo.chaves_produtos add column produto_id text;
update fluxo.chaves_produtos r set dados = fluxo.traduzir_dados(r.dados);
update fluxo.chaves_produtos r set produto_id = (jsonb_populate_record(null::fluxo.chaves_produtos, r.dados)).produto_id, dados = r.dados - array['empresa_id', 'id', 'revisao', 'produto_id'];
alter table fluxo.chaves_produtos rename column dados to dados_adicionais;
alter table fluxo.configuracoes add column modo text;
alter table fluxo.configuracoes add column pausado boolean;
alter table fluxo.configuracoes add column provador_habilitado boolean;
alter table fluxo.configuracoes add column proporcao_provador integer;
alter table fluxo.configuracoes add column arredondamento_provador text;
alter table fluxo.configuracoes add column bonificacao_habilitada boolean;
alter table fluxo.configuracoes add column fornecedor text;
alter table fluxo.configuracoes add column sequencia bigint;
alter table fluxo.configuracoes add column robo_id text;
alter table fluxo.configuracoes add column ultima_comunicacao text;
alter table fluxo.configuracoes add column pronto boolean;
alter table fluxo.configuracoes add column navegador text;
alter table fluxo.configuracoes add column pendencias jsonb;
update fluxo.configuracoes r set dados = fluxo.traduzir_dados(r.dados);
update fluxo.configuracoes r set modo = (jsonb_populate_record(null::fluxo.configuracoes, r.dados)).modo, pausado = (jsonb_populate_record(null::fluxo.configuracoes, r.dados)).pausado, provador_habilitado = (jsonb_populate_record(null::fluxo.configuracoes, r.dados)).provador_habilitado, proporcao_provador = (jsonb_populate_record(null::fluxo.configuracoes, r.dados)).proporcao_provador, arredondamento_provador = (jsonb_populate_record(null::fluxo.configuracoes, r.dados)).arredondamento_provador, bonificacao_habilitada = (jsonb_populate_record(null::fluxo.configuracoes, r.dados)).bonificacao_habilitada, fornecedor = (jsonb_populate_record(null::fluxo.configuracoes, r.dados)).fornecedor, sequencia = (jsonb_populate_record(null::fluxo.configuracoes, r.dados)).sequencia, robo_id = (jsonb_populate_record(null::fluxo.configuracoes, r.dados)).robo_id, ultima_comunicacao = (jsonb_populate_record(null::fluxo.configuracoes, r.dados)).ultima_comunicacao, pronto = (jsonb_populate_record(null::fluxo.configuracoes, r.dados)).pronto, navegador = (jsonb_populate_record(null::fluxo.configuracoes, r.dados)).navegador, pendencias = (jsonb_populate_record(null::fluxo.configuracoes, r.dados)).pendencias, dados = r.dados - array['empresa_id', 'id', 'revisao', 'modo', 'pausado', 'provador_habilitado', 'proporcao_provador', 'arredondamento_provador', 'bonificacao_habilitada', 'fornecedor', 'sequencia', 'robo_id', 'ultima_comunicacao', 'pronto', 'navegador', 'pendencias'];
alter table fluxo.configuracoes rename column dados to dados_adicionais;
alter table fluxo.pedidos add column numero text;
alter table fluxo.pedidos add column referencia text;
alter table fluxo.pedidos add column arquivo text;
alter table fluxo.pedidos add column nome_cliente text;
alter table fluxo.pedidos add column cnpj text;
alter table fluxo.pedidos add column codigo_cliente text;
alter table fluxo.pedidos add column loja_cliente text;
alter table fluxo.pedidos add column destino text;
alter table fluxo.pedidos add column data_entrega text;
alter table fluxo.pedidos add column observacao text;
alter table fluxo.pedidos add column fornecedor text;
alter table fluxo.pedidos add column modalidade text;
alter table fluxo.pedidos add column itens jsonb;
alter table fluxo.pedidos add column exemplo_ficticio boolean;
alter table fluxo.pedidos add column referencia_externa text;
alter table fluxo.pedidos add column modo_execucao text;
alter table fluxo.pedidos add column envio_iniciado boolean;
alter table fluxo.pedidos add column tentativas integer;
alter table fluxo.pedidos add column etapa text;
alter table fluxo.pedidos add column criado_em text;
alter table fluxo.pedidos add column atualizado_em text;
alter table fluxo.pedidos add column pendencias jsonb;
alter table fluxo.pedidos add column quantidade_itens integer;
alter table fluxo.pedidos add column unidades bigint;
alter table fluxo.pedidos add column historico jsonb;
update fluxo.pedidos r set dados = fluxo.traduzir_dados(r.dados);
update fluxo.pedidos r set numero = (jsonb_populate_record(null::fluxo.pedidos, r.dados)).numero, referencia = (jsonb_populate_record(null::fluxo.pedidos, r.dados)).referencia, arquivo = (jsonb_populate_record(null::fluxo.pedidos, r.dados)).arquivo, nome_cliente = (jsonb_populate_record(null::fluxo.pedidos, r.dados)).nome_cliente, cnpj = (jsonb_populate_record(null::fluxo.pedidos, r.dados)).cnpj, codigo_cliente = (jsonb_populate_record(null::fluxo.pedidos, r.dados)).codigo_cliente, loja_cliente = (jsonb_populate_record(null::fluxo.pedidos, r.dados)).loja_cliente, destino = (jsonb_populate_record(null::fluxo.pedidos, r.dados)).destino, data_entrega = (jsonb_populate_record(null::fluxo.pedidos, r.dados)).data_entrega, observacao = (jsonb_populate_record(null::fluxo.pedidos, r.dados)).observacao, fornecedor = (jsonb_populate_record(null::fluxo.pedidos, r.dados)).fornecedor, modalidade = (jsonb_populate_record(null::fluxo.pedidos, r.dados)).modalidade, itens = (jsonb_populate_record(null::fluxo.pedidos, r.dados)).itens, exemplo_ficticio = (jsonb_populate_record(null::fluxo.pedidos, r.dados)).exemplo_ficticio, referencia_externa = (jsonb_populate_record(null::fluxo.pedidos, r.dados)).referencia_externa, modo_execucao = (jsonb_populate_record(null::fluxo.pedidos, r.dados)).modo_execucao, envio_iniciado = (jsonb_populate_record(null::fluxo.pedidos, r.dados)).envio_iniciado, tentativas = (jsonb_populate_record(null::fluxo.pedidos, r.dados)).tentativas, etapa = (jsonb_populate_record(null::fluxo.pedidos, r.dados)).etapa, criado_em = (jsonb_populate_record(null::fluxo.pedidos, r.dados)).criado_em, atualizado_em = (jsonb_populate_record(null::fluxo.pedidos, r.dados)).atualizado_em, pendencias = (jsonb_populate_record(null::fluxo.pedidos, r.dados)).pendencias, quantidade_itens = (jsonb_populate_record(null::fluxo.pedidos, r.dados)).quantidade_itens, unidades = (jsonb_populate_record(null::fluxo.pedidos, r.dados)).unidades, historico = (jsonb_populate_record(null::fluxo.pedidos, r.dados)).historico, sequencia = (jsonb_populate_record(null::fluxo.pedidos, r.dados)).sequencia, situacao = (jsonb_populate_record(null::fluxo.pedidos, r.dados)).situacao, dados = r.dados - array['empresa_id', 'id', 'revisao', 'numero', 'referencia', 'arquivo', 'nome_cliente', 'cnpj', 'codigo_cliente', 'loja_cliente', 'destino', 'data_entrega', 'observacao', 'fornecedor', 'modalidade', 'itens', 'exemplo_ficticio', 'referencia_externa', 'modo_execucao', 'envio_iniciado', 'tentativas', 'etapa', 'criado_em', 'atualizado_em', 'pendencias', 'quantidade_itens', 'unidades', 'historico', 'sequencia', 'situacao'];
alter table fluxo.pedidos rename column dados to dados_adicionais;

update fluxo.configuracoes set id = case id
  when 'settings' then 'parametros' when 'counter' then 'numeracao' when 'agent' then 'robo' else id end
where id in ('settings','counter','agent');

alter table fluxo.produtos add constraint produto_descricao_obrigatoria
  check (length(btrim(coalesce(descricao, ''))) > 0);
alter table fluxo.produtos add constraint produto_fornecedor_obrigatorio
  check (length(btrim(coalesce(fornecedor, ''))) > 0);
alter table fluxo.produtos add constraint produto_codigo_totvs_obrigatorio
  check (length(btrim(coalesce(codigo_totvs_venda, ''))) > 0);
alter table fluxo.produtos add constraint produto_identificador_obrigatorio
  check (length(btrim(coalesce(ean, ''))) > 0 or length(btrim(coalesce(codigo_origem, ''))) > 0);
alter table fluxo.clientes add constraint cliente_dados_obrigatorios
  check (length(btrim(coalesce(nome, ''))) > 0 and length(btrim(coalesce(codigo_totvs_cliente, ''))) > 0
    and length(btrim(coalesce(loja_cadastral, ''))) > 0 and coalesce(cnpj, '') ~ '^[0-9]{14}$');
alter table fluxo.chaves_produtos add constraint chave_produto_referencia
  foreign key (empresa_id, produto_id) references fluxo.produtos (empresa_id, id) deferrable initially deferred;

create or replace function fluxo.company() returns text
language plpgsql stable set search_path = '' as $empresa$
declare usuario text := fluxo.actor(); empresa text;
begin
  if usuario is null then
    raise exception 'Entre com uma conta verificada do Fluxo Pedidos.' using errcode = '42501';
  end if;
  select v.empresa_id into empresa from fluxo.usuarios_empresas v where v.usuario_id = usuario;
  if empresa is null then
    raise exception 'Abra o painel do Fluxo para vincular esta conta à operação.' using errcode = '42501';
  end if;
  return empresa;
end;
$empresa$;

create or replace function public.fluxo_workspace() returns text
language plpgsql security definer set search_path = '' as $operacao$
declare usuario text := fluxo.actor(); empresa text;
begin
  if usuario is null then
    raise exception 'Entre com uma conta verificada do Fluxo Pedidos.' using errcode = '42501';
  end if;
  perform pg_advisory_xact_lock(hashtextextended(usuario, 0));
  select v.empresa_id into empresa from fluxo.usuarios_empresas v where v.usuario_id = usuario;
  if empresa is null then
    insert into fluxo.empresas (id, nome) values (usuario, 'Minha empresa') on conflict do nothing;
    insert into fluxo.usuarios_empresas (usuario_id, empresa_id) values (usuario, usuario) on conflict do nothing;
    select v.empresa_id into empresa from fluxo.usuarios_empresas v where v.usuario_id = usuario;
  end if;
  return empresa;
end;
$operacao$;

create or replace function fluxo.document_table(group_name text) returns text
language plpgsql immutable set search_path = '' as $tabela$
declare tabela text;
begin
  tabela := case group_name when 'orders' then 'pedidos' when 'clients' then 'clientes'
    when 'products' then 'produtos' when 'product_keys' then 'chaves_produtos'
    when 'config' then 'configuracoes' else null end;
  if tabela is null then raise exception 'Grupo de documentos inválido.' using errcode = '22023'; end if;
  return tabela;
end;
$tabela$;

create function fluxo.identificador_documento(grupo text, identificador text) returns text
language sql immutable set search_path = '' as $identificar$
  select case when grupo = 'config' then case identificador
    when 'settings' then 'parametros' when 'counter' then 'numeracao' when 'agent' then 'robo'
    else identificador end else identificador end
$identificar$;

create function fluxo.documento_da_linha(linha jsonb) returns jsonb
language sql immutable set search_path = '' as $documento$
  select fluxo.traduzir_dados(
    coalesce(linha -> 'dados_adicionais', '{}'::jsonb) || coalesce((
      select jsonb_object_agg(c.key, c.value) from jsonb_each(linha) c
      where c.key not in ('empresa_id','revisao','dados_adicionais') and c.value <> 'null'::jsonb
    ), '{}'::jsonb), false)
$documento$;

create function fluxo.gravar_documento(grupo text, empresa text, identificador text, conteudo jsonb, versao bigint)
returns void language plpgsql set search_path = '' as $documento$
declare
  tabela text := fluxo.document_table(grupo);
  campos text[];
  atribuicoes text;
  extras jsonb;
  origem_anterior text := current_setting('fluxo.origem_gravacao', true);
begin
  select array_agg(a.attname::text order by a.attnum),
         string_agg(format('%I = excluded.%I', a.attname, a.attname), ', ' order by a.attnum)
    filter (where a.attname not in ('empresa_id','id'))
    into campos, atribuicoes from pg_attribute a
    where a.attrelid = format('fluxo.%I', tabela)::regclass and a.attnum > 0 and not a.attisdropped;
  conteudo := fluxo.traduzir_dados(conteudo);
  extras := conteudo - campos;
  conteudo := conteudo || jsonb_build_object('empresa_id', empresa, 'id', identificador,
    'revisao', versao, 'dados_adicionais', extras);
  perform set_config('fluxo.origem_gravacao', 'api', true);
  execute format('insert into fluxo.%I select (jsonb_populate_record(null::fluxo.%I, $1)).*
                  on conflict (empresa_id, id) do update set %s', tabela, tabela, atribuicoes) using conteudo;
  perform set_config('fluxo.origem_gravacao', coalesce(origem_anterior, ''), true);
end;
$documento$;

create or replace function public.fluxo_get(document_group text, document_id text) returns jsonb
language plpgsql stable security definer set search_path = '' as $consultar$
declare
  empresa text := fluxo.company();
  tabela text := fluxo.document_table(document_group);
  identificador text := fluxo.identificador_documento(document_group, document_id);
  resultado jsonb;
begin
  execute format('select jsonb_build_object(''data'', fluxo.documento_da_linha(to_jsonb(r)), ''revision'', r.revisao)
                  from fluxo.%I r where r.empresa_id = $1 and r.id = $2', tabela)
    into resultado using empresa, identificador;
  return resultado;
end;
$consultar$;

create or replace function public.fluxo_queue(order_status text, max_results integer) returns jsonb
language plpgsql stable security definer set search_path = '' as $fila$
declare empresa text := fluxo.company(); situacao_consulta text;
begin
  if order_status is null or order_status not in ('queued','running') or max_results is null or max_results not between 1 and 10 then
    raise exception 'Consulta da fila inválida.' using errcode = '22023';
  end if;
  situacao_consulta := case order_status when 'queued' then 'na_fila' else 'processando' end;
  return (
    select coalesce(jsonb_agg(jsonb_build_object('data', fluxo.documento_da_linha(p.linha), 'revision', p.revisao)), '[]'::jsonb)
    from (select to_jsonb(r) as linha, r.revisao from fluxo.pedidos r
      where r.empresa_id = empresa and r.situacao = situacao_consulta order by r.sequencia, r.id limit max_results) p
  );
end;
$fila$;

create or replace function public.fluxo_snapshot(since_revision bigint default null) returns jsonb
language plpgsql stable security definer set search_path = '' as $painel$
declare empresa text := fluxo.company(); revisao_atual bigint; robo jsonb;
begin
  select e.revisao_dados into revisao_atual from fluxo.empresas e where e.id = empresa;
  select fluxo.documento_da_linha(to_jsonb(c)) - 'id' into robo from fluxo.configuracoes c
    where c.empresa_id = empresa and c.id = 'robo';
  if since_revision = revisao_atual then
    return jsonb_build_object('revision', revisao_atual, 'agent', coalesce(robo, '{}'::jsonb));
  end if;
  return jsonb_build_object(
    'revision', revisao_atual,
    'orders', coalesce((select jsonb_agg(fluxo.documento_da_linha(p.linha)
                        order by p.sequencia desc nulls last, p.id)
      from (select r.id, to_jsonb(r) as linha, r.sequencia from fluxo.pedidos r where r.empresa_id = empresa
            order by r.sequencia desc nulls last, r.id limit 500) p), '[]'::jsonb),
    'clients', coalesce((select jsonb_agg(fluxo.documento_da_linha(to_jsonb(c)))
      from fluxo.clientes c where c.empresa_id = empresa), '[]'::jsonb),
    'products', coalesce((select jsonb_agg(fluxo.documento_da_linha(to_jsonb(p)))
      from fluxo.produtos p where p.empresa_id = empresa), '[]'::jsonb),
    'settings', coalesce((select fluxo.documento_da_linha(to_jsonb(c)) - 'id' from fluxo.configuracoes c
      where c.empresa_id = empresa and c.id = 'parametros'), '{}'::jsonb),
    'agent', coalesce(robo, '{}'::jsonb)
  );
end;
$painel$;

create or replace function public.fluxo_commit(read_checks jsonb, writes jsonb) returns bigint
language plpgsql security definer set search_path = '' as $gravar$
declare
  empresa text := fluxo.company();
  registro jsonb;
  tabela text;
  identificador text;
  revisao_encontrada bigint;
  nova_revisao bigint;
  origem_anterior text := current_setting('fluxo.origem_gravacao', true);
begin
  if jsonb_typeof(read_checks) is distinct from 'array' or jsonb_typeof(writes) is distinct from 'array'
    or jsonb_array_length(read_checks) > 110 or jsonb_array_length(writes) not between 1 and 110 then
    raise exception 'Operação em lote inválida.' using errcode = '22023';
  end if;
  perform set_config('fluxo.origem_gravacao', 'api', true);
  update fluxo.empresas e set revisao = e.revisao + 1,
    revisao_dados = case when exists (select 1 from jsonb_array_elements(writes) as r(valor)
      where r.valor ->> 'group' <> 'config' or r.valor ->> 'id' <> 'agent') then e.revisao + 1 else e.revisao_dados end
    where e.id = empresa returning e.revisao into nova_revisao;
  for registro in select value from jsonb_array_elements(read_checks) loop
    tabela := fluxo.document_table(registro ->> 'group');
    identificador := fluxo.identificador_documento(registro ->> 'group', registro ->> 'id');
    if identificador is null or length(identificador) not between 1 and 256 or not (registro ? 'revision') then
      raise exception 'Verificação de documento inválida.' using errcode = '22023';
    end if;
    execute format('select r.revisao from fluxo.%I r where r.empresa_id = $1 and r.id = $2', tabela)
      into revisao_encontrada using empresa, identificador;
    if revisao_encontrada is distinct from (registro ->> 'revision')::bigint then
      raise exception 'Os dados foram atualizados em outra sessão.' using errcode = '40001';
    end if;
  end loop;
  for registro in select value from jsonb_array_elements(writes) loop
    tabela := fluxo.document_table(registro ->> 'group');
    identificador := fluxo.identificador_documento(registro ->> 'group', registro ->> 'id');
    if identificador is null or length(identificador) not between 1 and 256 then
      raise exception 'Documento inválido.' using errcode = '22023';
    end if;
    case registro ->> 'op'
      when 'set' then
        perform fluxo.gravar_documento(registro ->> 'group', empresa, identificador, registro -> 'data', nova_revisao);
      when 'delete' then
        execute format('delete from fluxo.%I where empresa_id = $1 and id = $2', tabela) using empresa, identificador;
      else raise exception 'Operação de gravação inválida.' using errcode = '22023';
    end case;
  end loop;
  perform set_config('fluxo.origem_gravacao', coalesce(origem_anterior, ''), true);
  return nova_revisao;
end;
$gravar$;

create function fluxo.registrar_alteracao() returns trigger
language plpgsql set search_path = '' as $alteracao$
declare empresa text; versao bigint;
begin
  if current_setting('fluxo.origem_gravacao', true) = 'api' then
    if tg_op = 'DELETE' then return old; else return new; end if;
  end if;
  if tg_op = 'DELETE' then empresa := old.empresa_id; else empresa := new.empresa_id; end if;
  update fluxo.empresas e set revisao = e.revisao + 1, revisao_dados = e.revisao + 1
    where e.id = empresa returning e.revisao into versao;
  if tg_op = 'DELETE' then return old; end if;
  if tg_op = 'UPDATE' and old.empresa_id is distinct from new.empresa_id then
    raise exception 'A empresa de um registro existente não pode ser alterada.' using errcode = '22023';
  end if;
  new.revisao := versao;
  return new;
end;
$alteracao$;

do $gatilhos$
declare tabela text;
begin
  foreach tabela in array array['pedidos','clientes','produtos','chaves_produtos','configuracoes'] loop
    execute format('create trigger registrar_alteracao before insert or update or delete on fluxo.%I
                    for each row execute function fluxo.registrar_alteracao()', tabela);
  end loop;
end;
$gatilhos$;

revoke all on all functions in schema fluxo from public, anon, authenticated;
comment on table fluxo.empresas is 'Empresas que utilizam o Fluxo Pedidos.';
comment on table fluxo.usuarios_empresas is 'Vínculos das contas com as empresas autorizadas.';
comment on table fluxo.pedidos is 'Pedidos com itens, situação e histórico da operação.';
comment on table fluxo.clientes is 'Cadastros dos clientes e dos códigos utilizados no TOTVS.';
comment on table fluxo.produtos is 'Produtos e correspondências dos códigos de venda e provador.';
comment on table fluxo.chaves_produtos is 'Busca de produtos por fornecedor, EAN e código de origem.';
comment on table fluxo.configuracoes is 'Parâmetros, numeração de pedidos e conexão do robô.';
comment on column fluxo.produtos.descricao is 'Descrição do produto exibida no cadastro.';
comment on column fluxo.produtos.fornecedor is 'Fornecedor do produto, por exemplo PAYOT.';
comment on column fluxo.produtos.ean is 'Código de barras informado na planilha.';
comment on column fluxo.produtos.codigo_origem is 'Código do produto na planilha do fornecedor.';
comment on column fluxo.produtos.codigo_totvs_venda is 'Código normal no TOTVS usado na venda.';
comment on column fluxo.produtos.codigo_totvs_provador is 'Código do provador cadastrado no TOTVS.';
comment on column fluxo.clientes.codigo_totvs_cliente is 'Código do cliente no cadastro do TOTVS.';
comment on column fluxo.clientes.loja_cadastral is 'Loja cadastral do cliente no TOTVS.';
comment on column fluxo.clientes.destino is 'Loja física habitual de destino do pedido.';
commit;
