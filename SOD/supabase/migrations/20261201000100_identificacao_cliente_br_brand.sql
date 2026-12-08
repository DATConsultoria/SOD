alter table fluxo.clientes
  drop constraint cliente_dados_obrigatorios,
  add constraint cliente_dados_obrigatorios check (
    length(btrim(coalesce(nome, ''))) > 0
    and (
      coalesce(cnpj, '') ~ '^[0-9]{14}$'
      or (
        coalesce(cnpj, '') = ''
        and replace(coalesce(dados_adicionais ->> 'representacao_id', ''), '-', '') = 'brbrand'
        and length(btrim(coalesce(codigo_totvs_cliente, ''))) > 0
        and codigo_totvs_cliente ~ '^[A-Za-z0-9._ /-]{1,60}$'
      )
    )
  );
