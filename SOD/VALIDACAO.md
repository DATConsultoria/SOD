# Validação do salesorderdesk

Verificação atualizada em 23/11/2026, versão 1.6.0.

## Testes automatizados

65 testes Python e 29 testes JavaScript passaram. As versões Python e navegador foram comparadas com os três arquivos reais enviados, incluindo a configuração automática da leitura e a identificação de cliente, fornecedor, contatos e origem dos campos.

## Seleção de empresa e perfis de leitura

- Novo pedido abre primeiro a seleção de Payot, Br Brand, Belliz, Interbrilho, Volk, Hidramais e Braskim. O arquivo só pode ser escolhido após selecionar uma empresa.
- O administrador pode cadastrar empresas e usar **Escolher planilha de exemplo** para identificar e salvar automaticamente aba, linha do cabeçalho e títulos das colunas. Os perfis ficam nas configurações da própria operação; operador e consulta não podem alterá-los.
- A leitura automática reanalisa cada arquivo: mudança de aba, posição das colunas e linha do cabeçalho foram verificadas sem ajuste manual. Uma amostra sem quantidades também pode configurar o perfil.
- Descrição, quantidade, EAN, código de origem, código do ERP e bonificação são reconhecidos por títulos e regras compartilhados entre navegador e Python. Código de origem não é tratado como código do ERP sem uma identificação explícita ou o layout Payot já estudado.
- Ambiguidade entre colunas, pedidos em duas abas, ausência de identificador e empresa incompatível impedem salvar a leitura. A configuração anterior é preservada. Um perfil aprendido não oculta uma nova ambiguidade.
- Configurar a leitura não cria nem enfileira pedidos. Uma amostra preenchida é reutilizada na conferência de importação; modelos sem quantidades voltam à escolha do arquivo.
- A tela não apresenta seletor de modelo de leitura. A Payot preserva automaticamente o leitor já configurado, e as outras empresas mantêm seus próprios ajustes. Os campos manuais ficam recolhidos em **Ajustes avançados de leitura**.
- A leitura Payot conserva os três modelos reais estudados. Para outras empresas, as colunas são configuráveis e a detecção usa os títulos disponíveis; layouts específicos ainda precisam das respectivas planilhas para homologação.
- Perfil independente da Belliz testado com títulos distintos, cabeçalho na terceira linha e seleção de aba. Testados cadastro, busca, atualização e persistência após recarregar.
- Trocar de empresa limpa a planilha da seleção anterior. Respostas de leitura antigas não são aplicadas a uma seleção diferente.
- Planilha que identifica outra empresa é bloqueada. O perfil e a empresa escolhidos ficam registrados na origem dos dados do pedido.
- Conferidos os layouts de 390, 768 e 1600 pixels. O cabeçalho foi alterado para “Plataforma gerenciador de pedidos”.

## Leitura das planilhas da empresa

- A marca no título, o fornecedor explícito e o nome do arquivo são considerados separadamente do cliente comprador. Um título PAYOT não preenche o comprador.
- Razão Social, CNPJ, contatos, endereço, representante, prazo, frete e datas são identificados com célula de origem. Campos ausentes não são inventados.
- Todos os produtos do catálogo são percorridos. Linhas sem quantidade não geram pedido. As três planilhas conferidas resultaram em 24 produtos/246 unidades, 23/354 e 23/354, respectivamente.
- Os valores originais das linhas selecionadas, incluindo preços, descontos, impostos e totais, são preservados no JSON de itens do pedido, com aba, linha e célula. Eles não alteram automaticamente as regras financeiras do ERP.
- A origem pode ser consultada na importação e no pedido salvo, sem abrir outra tela. O registro usa chaves que não colidem com a tradução de campos do Supabase.
- As abas PRODUTOS TESTER e PRODUTOS NÃO TESTER indicam elegibilidade. Os códigos de venda não são convertidos por cálculo em códigos de provador.
- O executor recebe os dados adicionais através de variáveis do perfil. O teste de contrato confirmou o uso de telefone, prazo e NCM sem gravar o pedido.
- O Piloto percorre os produtos de um pedido e para antes de Salvar, com o navegador aberto para conferência.

Cobertura: importação CSV/XLSX, códigos com zeros à esquerda, fórmulas sem valor salvo, erros de quantidade, correção de itens, seleção de colunas, CNPJ numérico, duplicidade, correspondências conflitantes, separação de modalidades, regras de provador, pausa, cancelamento, simulação, reinício, resultado inconclusivo e endpoints HTTP locais.

O contrato do executor Selenium foi testado com um WebDriver simulado: preenchimento e leitura de campos, intenção de envio antes de salvar, sinal posterior de sucesso, extração da referência e classificação de falhas antes/depois da submissão. Esses testes não acessaram o TOTVS.

## Robô para Windows

- Atualização de uma instalação isolada com preservação do perfil existente e verificação do atalho Robô TOTVS.
- Leitura da fila no Firestore com conta de teste, preenchimento de dois produtos no Edge e gravação única em uma página local de teste. O robô registrou a referência retornada pela página e encerrou a conexão após o processamento.

## Verificação no navegador

- Carregamento explícito dos quatro pedidos fictícios.
- Produto sem correspondência resolvido pelo cadastro; pedido revalidado automaticamente.
- Upload do CSV de exemplo pela interface.
- Preenchimento dos dados, prévia e criação do pedido.
- Execução de simulação e consulta de referência SIM e histórico.
- Correção da quantidade de um item e persistência do novo valor.
- Configurações com modo Selenium indisponível enquanto o perfil estiver incompleto.
- Verificação do layout de computador e de tela pequena.

## Limite da verificação

Não houve autenticação, lançamento ou envio no TOTVS da cliente. A etapa pendente é configurar e homologar os seletores, as regras e o comportamento de confirmação nesse ambiente.
