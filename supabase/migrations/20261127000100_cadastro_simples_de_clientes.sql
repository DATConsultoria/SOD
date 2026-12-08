alter table fluxo.clientes drop constraint cliente_dados_obrigatorios;

alter table fluxo.clientes add constraint cliente_dados_obrigatorios
  check (length(btrim(coalesce(nome, ''))) > 0 and coalesce(cnpj, '') ~ '^[0-9]{14}$');
