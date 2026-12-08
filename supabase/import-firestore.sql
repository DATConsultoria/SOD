-- Execute in the same transaction as an insert into the temporary fluxo_import table.
do $copy$
declare
  source_user jsonb;
  source_document jsonb;
  actor_id text;
  table_name text;
  document_id text;
  contents jsonb;
  installed jsonb;
  workspace_id text;
  copy_revision bigint;
begin
  for source_user in select value from pg_temp.fluxo_import, lateral jsonb_array_elements(fluxo_import.data)
  loop
    actor_id := source_user ->> 'uid';
    if actor_id is null or length(actor_id) not between 1 and 128 then
      raise exception 'Conta de origem inválida.';
    end if;
    insert into fluxo.empresas (id, nome) values (actor_id, 'Minha empresa') on conflict (id) do nothing;
    insert into fluxo.usuarios_empresas (usuario_id, empresa_id) values (actor_id, actor_id) on conflict (usuario_id) do nothing;
    select m.empresa_id into workspace_id from fluxo.usuarios_empresas m where m.usuario_id = actor_id;
    if workspace_id is distinct from actor_id then
      raise exception 'Existe um vínculo de empresa diferente para esta conta. Revise a migração.';
    end if;
    update fluxo.empresas c set revisao = c.revisao + 1, revisao_dados = c.revisao + 1
      where c.id = actor_id returning c.revisao into copy_revision;
    for source_document in select value from jsonb_array_elements(source_user -> 'documents')
    loop
      table_name := fluxo.document_table(source_document ->> 'group');
      document_id := fluxo.identificador_documento(source_document ->> 'group', source_document ->> 'id');
      contents := source_document -> 'data';
      execute format('select fluxo.documento_da_linha(to_jsonb(r)) from fluxo.%I r where r.empresa_id = $1 and r.id = $2', table_name)
        into installed using actor_id, document_id;
      if installed is null then
        perform fluxo.gravar_documento(source_document ->> 'group', actor_id, document_id, contents, copy_revision);
      elsif installed - 'id' is distinct from contents - 'id' then
        raise exception 'Um documento já existe com dados diferentes. Revise a migração antes de continuar.';
      end if;
    end loop;
  end loop;
end;
$copy$;
