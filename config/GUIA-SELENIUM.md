# Configuração do executor Selenium

O perfil deve ser mapeado a partir do DOM e do comportamento do ambiente real. Os nomes de campos mostrados no vídeo não determinam seus seletores. Não substitua os vazios por palpites.

O Piloto de Pedidos percorre todos os produtos do pedido antes de Salvar. Na execução manual, ele mantém o navegador aberto para conferência. No início automático com o Windows, ele usa o navegador em segundo plano, registra uma evidência local e fecha a tela do pedido antes de seguir a fila. Se a evidência ficar indisponível, a fila aguarda conferência.

O perfil mantém `allow_submit` e `headless` como `false`. O executor recebe a instrução de parar antes de Salvar do próprio Piloto. Nas etapas de conferência, use ações de leitura como `assert_value` e `wait_text`.

## Estrutura

- `enabled`: perfil tecnicamente habilitado.
- `allow_submit`: envio real habilitado após homologação.
- `url`: endereço do ambiente autorizado.
- `browser`: `chrome`, `edge` ou `firefox`.
- `headless`: começa `false`, para acompanhar o comportamento.
- `accept_insecure_certs`: aceita o certificado próprio do endereço configurado quando habilitado pelo responsável pelo ambiente.
- `timeout`: limite padrão de espera por etapa.
- `login_steps`: autenticação no Protheus, seleção do ambiente e autenticação na janela **Identificação do Vendedor**, quando exigida. Termine aguardando o acesso à tela de pedidos.
- `prepare_steps`: acessar inclusão e preencher cabeçalho.
- `item_steps`: operações repetidas para cada produto.
- `verify_steps`: conferências antes de salvar.
- `submit`: seletor do botão que envia o pedido.
- `success`: seletor de um sinal que só aparece depois de um envio concluído.
- `confirmation`: elemento do qual será extraído o número do pedido; aceita `attribute` e `pattern` (expressão regular).
- `error`: elemento de mensagem de erro, quando aplicável.
- `modalities`: parâmetros específicos por modalidade, com chaves `normal`, `bonus` e `tester`.

`success` não pode estar visível antes de salvar. O número atribuído na abertura da inclusão, sozinho, não serve como confirmação de gravação.

## Etapas

Cada etapa usa `action`, `by`, `selector`, `value` e, opcionalmente, `timeout`.

Use `typing: "paced"` em `fill` para campos que precisam de tempo entre teclas. O Piloto espera o foco e confere o progresso após cada caractere. Em campos que exibem apenas a máscara de senha, `format: "masked_password"` permite conferir a quantidade de caracteres.

Tipos de seletor: `css`, `xpath`, `id` e `name`.

Em componentes do WebApp com Shadow DOM, separe os níveis por `>>>` em seletores CSS. Um seletor no formato `componente-raiz >>> componente-formulario >>> input[name="cliente"]` entra em cada componente antes de procurar o campo. Os nomes dos componentes devem ser obtidos no ambiente da cliente.

Use `by: "deep_css"` quando houver componentes intermediários com Shadow DOM aberto. O seletor precisa apontar para um único elemento visível. A opção `text` pode restringir a escolha de um botão pelo texto ou pela legenda exata.

Para `fill` e `assert_value` em uma janela com campos sem identificador estável, restrinja o seletor à janela e informe `field_count` e `field_number`. O Piloto exige a quantidade exata de campos visíveis e usa a ordem visual de cima para baixo, da esquerda para a direita. Durante o preenchimento, ele confere o foco e o valor a cada tecla. Nas conferências, ele compara o valor dentro do navegador sem enviá-lo ao log.

| Ação | Comportamento |
|---|---|
| `click` | Aguarda o elemento ficar clicável e clica |
| `fill` | Seleciona o conteúdo, informa o valor e envia Tab; use `blur:false` para desativar Tab |
| `select` | Seleciona por valor em um `<select>` HTML nativo |
| `keys` | Envia teclas como ENTER, TAB ou ARROW_DOWN; separadas por `+` são enviadas sequencialmente |
| `wait` | Aguarda o elemento visível |
| `wait_hidden` | Aguarda o elemento desaparecer |
| `wait_text` | Aguarda o texto indicado em `value` |
| `assert_value` | Aguarda o valor do campo ser igual a `value` |
| `assert_text` | Aguarda o texto visível corresponder a `value` |
| `fill_cell` | Abre a célula da grade com duplo clique, preenche o editor associado e verifica o valor gravado na célula da ficha aberta. Para quantidade inteira com separadores brasileiros, use `format: "integer_br"` |
| `frame` | Entra em um iframe |
| `find_document` | Procura um marcador visível na página principal e nos iframes da mesma origem. Mantém o foco no documento encontrado. Use um seletor específico da tela esperada |
| `default_content` | Volta ao documento principal |

Combos e grades personalizados precisam das ações adequadas ao seu DOM. `select` não funciona em todo componente visual que se parece com um seletor.

## Variáveis

Use `{{nome_da_variavel}}` em `selector` ou `value`.

Cabeçalho: `client_code`, `client_shop`, `client_name`, `cnpj`, `destination`, `delivery_date`, `delivery_date_br` (DD/MM/AAAA), `delivery_date_digits` (DDMMAAAA), `note`, `reference`, `modality`.

Nos passos de login, use `{{username}}` e `{{password}}` para entrar no Protheus. Na janela **Identificação do Vendedor**, use `{{seller_username}}` e `{{seller_password}}` com os campos mapeados para essa janela. Preencha as credenciais na janela local do Piloto para que o perfil contenha só os nomes das variáveis. Na execução por terminal, configure `NEXO_TOTVS_USER`, `NEXO_TOTVS_PASSWORD`, `NEXO_TOTVS_SELLER_USER` e `NEXO_TOTVS_SELLER_PASSWORD`.

Itens: `target_code`, `description`, `qty`, `ean`, `source_code`, `row_index` (começa em 1) e `zero_index` (começa em 0).

O cabeçalho original também fornece `cliente_planilha`, `cnpj_planilha`, `fornecedor_planilha`, `endereco_cliente`, `complemento_cliente`, `cidade_cliente`, `uf_cliente`, `cep_cliente`, `inscricao_estadual_cliente`, `telefone_cliente`, `email_cliente`, `contato_cliente`, `representante`, `prazo_pagamento`, `frete`, `data_pedido` e `observacoes_planilha`. Valores ausentes ficam vazios. Use `client_name`, `client_code`, `cnpj` e os demais campos do pedido para os dados conferidos ou corrigidos pelo operador.

Os valores originais de cada produto ficam disponíveis em `planilha_ncm`, `planilha_icms`, `planilha_preco_liquido`, `planilha_preco_desconto`, `planilha_desconto`, `planilha_valor_tabela` e `planilha_total_item`. São textos conforme o arquivo, preservando vírgulas e percentuais. Usá-los em uma etapa exige confirmar o significado, o formato e o campo correspondente no ambiente real. O importador não transforma percentual financeiro em quantidade de bonificação.

A origem dos dados pode ser consultada no próprio pedido, em **Dados identificados no cabeçalho** e **Conferir os dados originais dos produtos**, com aba, linha e célula. O formulário separa marca/fornecedor e cliente comprador. A marca no título não preenche o nome do comprador.

As propriedades definidas em `modalities.normal`, por exemplo, também ficam disponíveis. Assim, parâmetros confirmados como natureza e tipo comercial podem ser informados no perfil sem alterar o código Python.

Exemplo de formato, com seletor ilustrativo que deve ser substituído:

```json
{
  "action": "fill",
  "by": "css",
  "selector": "SELETOR_REAL_DO_CAMPO_DE_CLIENTE",
  "value": "{{client_code}}"
}
```

## Homologação sugerida

1. Identifique os campos e o comportamento da grade na versão utilizada.
2. Mapeie a autenticação e a seleção de contexto.
3. Preencha um cliente e poucos produtos em ambiente de teste.
4. Confira a associação das quantidades às linhas, os preços retornados e os parâmetros da modalidade.
5. Mapeie o sinal de sucesso e a consulta ao pedido criado.
6. Teste uma rejeição e uma resposta inconclusiva. O executor não pode concluir um pedido sem referência.
7. Valide pedidos maiores, o desempenho e as três modalidades antes da operação regular.

Dados fictícios carregados pelo botão de exemplos nunca são aceitos na fila Selenium.
## Provadores e bonificação Payot

No Piloto 1.7.56, importe o perfil Payot que acompanha o pacote. A opção de gravação automática fica desmarcada no perfil distribuído. Confira uma ficha de provadores com **Natureza 2 - Remessa**, **Tipo Pedido P - Provador** e a escolha **P1-Provador** confirmada. Para uma ficha de bonificação, confira **Natureza 2 - Remessa** e **Tipo Pedido B - Bonificado**.

O Piloto registra no histórico o código de cada candidato recusado. Se o ERP deixar a última linha recusada aberta, o Piloto tenta limpá-la ou reabre a ficha só com os produtos que o ERP aceitou. Uma ficha sem provadores reconhecidos é descartada.

