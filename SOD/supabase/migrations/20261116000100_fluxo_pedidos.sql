begin;

create schema if not exists fluxo;
revoke all on schema fluxo from public, anon, authenticated;

create table fluxo.companies (
  id text primary key,
  name text not null,
  revision bigint not null default 0,
  data_revision bigint not null default 0
);

create table fluxo.memberships (
  user_id text primary key,
  company_id text not null references fluxo.companies(id)
);

create table fluxo.orders (
  company_id text not null references fluxo.companies(id),
  id text not null,
  data jsonb not null check (jsonb_typeof(data) = 'object'),
  revision bigint not null,
  seq bigint generated always as ((data ->> 'seq')::bigint) stored,
  status text generated always as (data ->> 'status') stored,
  primary key (company_id, id)
);

create index fluxo_orders_seq on fluxo.orders (company_id, seq desc nulls last);
create index fluxo_orders_status on fluxo.orders (company_id, status, seq);

create table fluxo.clients (
  company_id text not null references fluxo.companies(id),
  id text not null,
  data jsonb not null check (jsonb_typeof(data) = 'object'),
  revision bigint not null,
  primary key (company_id, id)
);

create table fluxo.products (like fluxo.clients including all);
alter table fluxo.products add foreign key (company_id) references fluxo.companies(id);

create table fluxo.product_keys (like fluxo.clients including all);
alter table fluxo.product_keys add foreign key (company_id) references fluxo.companies(id);

create table fluxo.config (like fluxo.clients including all);
alter table fluxo.config add foreign key (company_id) references fluxo.companies(id);

alter table fluxo.companies enable row level security;
alter table fluxo.memberships enable row level security;
alter table fluxo.orders enable row level security;
alter table fluxo.clients enable row level security;
alter table fluxo.products enable row level security;
alter table fluxo.product_keys enable row level security;
alter table fluxo.config enable row level security;

-- The Supabase Data API authenticates Firebase tokens. Within the database, verify
-- the issuing project, the verified address and company membership on every call.
-- Firebase tokens without a custom Postgres role are routed through the anon role.
create function fluxo.actor() returns text
language sql stable set search_path = ''
as $$
  select case
    when jwt ->> 'iss' = 'https://securetoken.google.com/nexo-pedidos-lucas-2026'
     and jwt ->> 'aud' = 'nexo-pedidos-lucas-2026'
     and jwt -> 'email_verified' = 'true'::jsonb
     and length(jwt ->> 'sub') between 1 and 128
    then jwt ->> 'sub'
  end
  from (select auth.jwt() as jwt) as claims
$$;

create function fluxo.company() returns text
language plpgsql stable set search_path = ''
as $$
declare
  actor_id text := fluxo.actor();
  company_id text;
begin
  if actor_id is null then
    raise exception 'Entre com uma conta verificada do Fluxo Pedidos.' using errcode = '42501';
  end if;
  select m.company_id into company_id from fluxo.memberships m where m.user_id = actor_id;
  if company_id is null then
    raise exception 'Abra o painel do Fluxo para vincular esta conta à operação.' using errcode = '42501';
  end if;
  return company_id;
end;
$$;

create function public.fluxo_workspace() returns text
language plpgsql security definer set search_path = ''
as $$
declare
  actor_id text := fluxo.actor();
  workspace_id text;
begin
  if actor_id is null then
    raise exception 'Entre com uma conta verificada do Fluxo Pedidos.' using errcode = '42501';
  end if;
  perform pg_advisory_xact_lock(hashtextextended(actor_id, 0));
  select m.company_id into workspace_id from fluxo.memberships m where m.user_id = actor_id;
  if workspace_id is null then
    insert into fluxo.companies (id, name) values (actor_id, 'Minha empresa') on conflict do nothing;
    insert into fluxo.memberships (user_id, company_id) values (actor_id, actor_id) on conflict do nothing;
    select m.company_id into workspace_id from fluxo.memberships m where m.user_id = actor_id;
  end if;
  return workspace_id;
end;
$$;

create function fluxo.document_table(group_name text) returns text
language plpgsql immutable set search_path = ''
as $$
begin
  if group_name is null or group_name not in ('orders', 'clients', 'products', 'product_keys', 'config') then
    raise exception 'Grupo de documentos inválido.' using errcode = '22023';
  end if;
  return group_name;
end;
$$;

create function public.fluxo_get(document_group text, document_id text) returns jsonb
language plpgsql stable security definer set search_path = ''
as $$
declare
  company_id text := fluxo.company();
  table_name text := fluxo.document_table(document_group);
  result jsonb;
begin
  execute format('select jsonb_build_object(''data'', d.data, ''revision'', d.revision)
                  from fluxo.%I d where d.company_id = $1 and d.id = $2', table_name)
    into result using company_id, document_id;
  return result;
end;
$$;

create function public.fluxo_queue(order_status text, max_results integer) returns jsonb
language plpgsql stable security definer set search_path = ''
as $$
declare
  workspace_id text := fluxo.company();
begin
  if order_status is null or order_status not in ('queued', 'running') or max_results is null or max_results not between 1 and 10 then
    raise exception 'Consulta da fila inválida.' using errcode = '22023';
  end if;
  return (
    select coalesce(jsonb_agg(jsonb_build_object('data', q.data, 'revision', q.revision)), '[]'::jsonb)
    from (
      select o.data, o.revision from fluxo.orders o
      where o.company_id = workspace_id and o.status = order_status
      order by o.seq, o.id limit max_results
    ) q
  );
end;
$$;

create function public.fluxo_snapshot(since_revision bigint default null) returns jsonb
language plpgsql stable security definer set search_path = ''
as $$
declare
  workspace_id text := fluxo.company();
  workspace_revision bigint;
  agent_state jsonb;
begin
  select c.data_revision into workspace_revision from fluxo.companies c where c.id = workspace_id;
  select c.data into agent_state from fluxo.config c where c.company_id = workspace_id and c.id = 'agent';
  if since_revision = workspace_revision then
    return jsonb_build_object('revision', workspace_revision, 'agent', coalesce(agent_state, '{}'::jsonb));
  end if;
  return jsonb_build_object(
    'revision', workspace_revision,
    'orders', coalesce((
      select jsonb_agg(o.data || jsonb_build_object('id', o.id) order by o.seq desc nulls last, o.id)
      from (select r.id, r.data, r.seq from fluxo.orders r
            where r.company_id = workspace_id order by r.seq desc nulls last, r.id limit 500) o
    ), '[]'::jsonb),
    'clients', coalesce((
      select jsonb_agg(c.data || jsonb_build_object('id', c.id)) from fluxo.clients c
      where c.company_id = workspace_id
    ), '[]'::jsonb),
    'products', coalesce((
      select jsonb_agg(p.data || jsonb_build_object('id', p.id)) from fluxo.products p
      where p.company_id = workspace_id
    ), '[]'::jsonb),
    'settings', coalesce((
      select c.data from fluxo.config c where c.company_id = workspace_id and c.id = 'settings'
    ), '{}'::jsonb),
    'agent', coalesce(agent_state, '{}'::jsonb)
  );
end;
$$;

-- Expected revisions preserve the atomic, retryable writes used by the panel
-- and the robot. Each write shares the revision allocated inside this transaction.
create function public.fluxo_commit(read_checks jsonb, writes jsonb) returns bigint
language plpgsql security definer set search_path = ''
as $$
declare
  company_id text := fluxo.company();
  entry jsonb;
  table_name text;
  document_id text;
  observed_revision bigint;
  new_revision bigint;
begin
  if jsonb_typeof(read_checks) is distinct from 'array'
    or jsonb_typeof(writes) is distinct from 'array'
    or jsonb_array_length(read_checks) > 110
    or jsonb_array_length(writes) not between 1 and 110 then
    raise exception 'Operação em lote inválida.' using errcode = '22023';
  end if;

  update fluxo.companies c
    set revision = c.revision + 1,
        data_revision = case
          when exists (
            select 1 from jsonb_array_elements(writes) as w(entry)
            where w.entry ->> 'group' <> 'config' or w.entry ->> 'id' <> 'agent'
          ) then c.revision + 1 else c.data_revision end
    where c.id = company_id returning c.revision into new_revision;

  for entry in select value from jsonb_array_elements(read_checks)
  loop
    table_name := fluxo.document_table(entry ->> 'group');
    document_id := entry ->> 'id';
    if document_id is null or length(document_id) not between 1 and 256 or not (entry ? 'revision') then
      raise exception 'Verificação de documento inválida.' using errcode = '22023';
    end if;
    execute format('select d.revision from fluxo.%I d where d.company_id = $1 and d.id = $2', table_name)
      into observed_revision using company_id, document_id;
    if observed_revision is distinct from (entry ->> 'revision')::bigint then
      raise exception 'Os dados foram atualizados em outra sessão.' using errcode = '40001';
    end if;
  end loop;

  for entry in select value from jsonb_array_elements(writes)
  loop
    table_name := fluxo.document_table(entry ->> 'group');
    document_id := entry ->> 'id';
    if document_id is null or length(document_id) not between 1 and 256 then
      raise exception 'Documento inválido.' using errcode = '22023';
    end if;

    case entry ->> 'op'
      when 'set' then
        execute format('insert into fluxo.%I (company_id, id, data, revision) values ($1, $2, $3, $4)
                        on conflict (company_id, id) do update set data = excluded.data, revision = excluded.revision', table_name)
          using company_id, document_id, entry -> 'data', new_revision;
      when 'delete' then
        execute format('delete from fluxo.%I where company_id = $1 and id = $2', table_name)
          using company_id, document_id;
      else
        raise exception 'Operação de gravação inválida.' using errcode = '22023';
    end case;
  end loop;
  return new_revision;
end;
$$;

revoke all on all functions in schema fluxo from public, anon, authenticated;
revoke all on function public.fluxo_workspace(), public.fluxo_get(text, text), public.fluxo_queue(text, integer),
  public.fluxo_snapshot(bigint), public.fluxo_commit(jsonb, jsonb) from public;
grant execute on function public.fluxo_workspace(), public.fluxo_get(text, text), public.fluxo_queue(text, integer),
  public.fluxo_snapshot(bigint), public.fluxo_commit(jsonb, jsonb) to anon, authenticated;

commit;
