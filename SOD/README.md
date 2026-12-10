# SOD
Sales Order Desk

[Baixar o SOD para Windows (v1.7.86)](https://github.com/DATConsultoria/SOD/releases/download/v1.7.86/SOD-Pedidos-Windows-1.7.86.zip)

Extraia o ZIP inteiro e abra **SOD Pedidos.exe**. Abra o **Piloto de Pedidos** pelo menu do aplicativo e importe o perfil fornecido pela sua empresa se for a primeira configuração.

**Versão online** disponível em [salesorderdesk](https://sod-pedidos-dd4a22ca.web.app). A operação online usa Firebase Authentication, Firestore e um robô rodando no Windows. Veja os passos no [guia da versão Firebase](FIREBASE.md). A versão abaixo usa o banco local para funcionar no mesmo computador do robô.

Aplicativo local para preparar pedidos da Payot, resolver correspondências de produtos e acompanhar uma fila de execução. Interface em português, servidor Python, banco SQLite e executor Selenium configurável. Não utiliza API de IA, hospedagem ou serviços pagos.

## Abrir no Windows

1. Extraia a pasta completa do projeto para um local de sua preferência.
2. Dê dois cliques em **iniciar.cmd**.
3. Na primeira execução, o inicializador prepara um ambiente Python isolado e instala as bibliotecas gratuitas. Essa etapa usa a internet.
4. O navegador abrirá em **http://127.0.0.1:8765**. Mantenha a janela do servidor aberta durante o uso.
5. Para encerrar, use **Ctrl+C** na janela do servidor. Os dados permanecem salvos.

É necessário Python 3.11 ou superior. O inicializador também reconhece o Python do runtime do Codex neste computador. Em outra máquina, instale Python pelo site oficial, se necessário.

Instalação manual:

```powershell
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe app.py
```

Se a porta estiver ocupada: `python app.py --port 8766`. O servidor aceita apenas conexões locais, sem publicar os dados na internet.

## O que está funcionando

- Novo pedido começa pela seleção de Payot, Br Brand, Belliz, Interbrilho, Volk, Hidramais e Braskim, com cadastro de novas empresas pelo administrador.
- Cada empresa tem um perfil de leitura próprio. Em **Configurar leitura → Escolher planilha de exemplo**, o sistema identifica aba, cabeçalho e colunas e salva a configuração quando a interpretação é única. Configurações ficam salvas na operação, e a origem do pedido registra o perfil escolhido. Payot mantém os modelos reais estudados; os formatos das outras empresas podem ser aprendidos com os arquivos correspondentes.
- Perfis automáticos reanalisam cada arquivo para reconhecer mudanças de posição das colunas, aba e linha do cabeçalho. Modelos sem quantidades podem configurar a leitura. Preço e estoque não são usados como quantidade do pedido; códigos de origem não se tornam códigos do ERP por suposição. Arquivos ambíguos não alteram o perfil anterior.
- Interface responsiva com visão geral, pedidos, importação em três etapas, pendências, cadastros e configurações.
- Importação de `.xlsx` e `.csv`, com prévia, detecção de colunas e seleção manual das colunas.
- Dados do cliente, CNPJ numérico com dígitos verificadores, loja cadastral, destino, data e observações.
- Correspondência por fornecedor + EAN ou código de origem; preservação de identificadores textuais com zeros à esquerda.
- Código TOTVS informado na planilha ou confirmado no cadastro. Erros como `#N/D` são tratados como ausência de código.
- Pedidos separados de venda, bonificação e provador, quando selecionados na importação.
- Bonificação usa QTD BNF. A preparação por cadastro usa a proporção de provador configurada.
- Em uma planilha de venda da Payot, **Provadores da venda (1 a cada 6)** prepara um pedido separado. O SOD soma um ao primeiro dígito do código ERP de venda e divide a quantidade por seis, arredondando para baixo. O Piloto confere no Protheus os códigos candidatos e registra os descartes. As linhas de provador declaradas no arquivo usam as quantidades informadas.
- Regras de bonificação e de preparação por cadastro começam desabilitadas, aguardando confirmação das condições comerciais.
- Correção de quantidades e dados do pedido antes da execução; revalidação após corrigir correspondências.
- Fila sequencial persistente, pausa dos próximos pedidos, cancelamento antes da execução e histórico por pedido.
- Simulação completa e claramente identificada. Uma simulação nunca é gravada como envio real.
- Controle de duplicidade por referência, cliente, fornecedor, modalidades e conteúdo do pedido. Mesmo arquivo com outra referência pode representar uma nova solicitação legítima.
- Resultado inconclusivo em um envio real exige conferência. Não há repetição automática após uma possível gravação.
- Exportação do histórico em CSV, com proteção contra fórmulas em células exportadas.
- Dados de exemplo fictícios, carregados apenas pelo botão correspondente. Esses pedidos são bloqueados para envio real.

## Conhecer a interface

Em **Pedidos**, use **Novo pedido** para selecionar a planilha, preencher os dados e criar o pedido ao lado da lista. Se a lista estiver vazia, use **Carregar exemplos** para testar o fluxo com dados fictícios.

1. Use **Pendentes** para revisar as inconsistências no detalhe do pedido.
2. Use **Prontos** para selecionar os pedidos validados e clique em **Simular selecionados**.
3. Acompanhe o processamento em **Na fila** e consulte o resultado em **Concluídos**.

Os códigos demonstrativos vieram do material de referência e não representam um catálogo homologado para envio. Confira os cadastros antes de configurar o ambiente real.

## Planilhas

Em **Pedidos → Transformar**, escolha um PDF com texto selecionável no modelo de pedidos de compra Mundo dos Cosméticos. O SOD confere o total de itens informado em cada pedido e disponibiliza uma planilha por pedido, além de um ZIP com todas. A leitura ocorre no navegador. PDFs digitalizados ou de outro modelo devem ser conferidos e não são convertidos por suposição. O EAN e o código de origem são preservados; o código do ERP depende das correspondências cadastradas.

O arquivo `exemplos/modelo-pedido.csv` pode ser baixado na interface. O XLSX de exemplo tem o mesmo conteúdo.

Colunas reconhecidas:

| Informação | Cabeçalhos de exemplo |
|---|---|
| Descrição | DESCRICAO, PRODUTO, NOME |
| EAN | EAN, EAN VENDA, GTIN |
| Código de origem | COD PRODUTO, CODIGO ORIGEM, SKU |
| Código no TOTVS | CODIGO TOTVS, COD TOTVS, CODIGO PROTHEUS |
| Venda | QTD VD, QTD VENDA, QUANTIDADE |
| Bonificação | QTD BNF, QTD BONIFICACAO |

Descrição e quantidade de venda são obrigatórias. É necessário ter EAN, código de origem ou código TOTVS. Quantidades devem ser inteiros não negativos. Limites: 12 MB de arquivo, 10.000 linhas e 100 colunas.

O programa lê valores salvos em XLSX. **openpyxl não recalcula fórmulas.** Se uma célula de código depende de PROCV e não tem valor salvo, use o cadastro de correspondências ou informe um código confirmado. Para preservar zeros à esquerda, formate identificadores como texto no arquivo de origem.

Planilhas Payot com as colunas Pedido, Cliente / Empresa e CNPJ do Cliente podem conter vários pedidos em blocos consecutivos. O sistema separa os blocos por número e CNPJ, preserva a sequência e mostra os pedidos antes de importar. Linhas sem identificação ou blocos repetidos são rejeitados para evitar misturas. A data de entrega e as modalidades selecionadas aplicam-se a todos os pedidos do arquivo.

## Dados e recuperação

- Banco e registros: `dados/nexo.sqlite3`.
- Evidências de falhas do navegador real: `dados/evidencias/`.
- Perfil técnico: `config/selenium.json`.

Para fazer backup, encerre o aplicativo e copie a pasta `dados` completa. A pasta não é incluída no pacote limpo do código.

Ao reiniciar, um envio real que estava em andamento muda para **Conferir envio**. O operador consulta o TOTVS e pode informar o número localizado. O programa não oferece reenvio cego desses pedidos. Uma simulação interrompida pode ser revalidada e executada novamente.

## Situação da integração com o TOTVS

O executor Selenium está implementado, mas o perfil real está **desabilitado e sem seletores**, porque não foram fornecidos acesso ao ambiente nem a estrutura dos campos da cliente. O vídeo não permite determinar seletores confiáveis.

O aplicativo começa em **Simulação**. O modo real permanece indisponível até que o perfil esteja configurado. A validação do perfil verifica estrutura; a homologação funcional no ambiente continua necessária.

O executor suporta Chrome, Edge ou Firefox. O Selenium pode baixar o driver correspondente na primeira utilização. O navegador e eventuais componentes exigidos pelo WebApp devem estar instalados.

### Configurar o perfil

Leia `config/GUIA-SELENIUM.md`. Ele documenta as ações, variáveis e confirmações esperadas. O arquivo de exemplo não contém seletores presumidos do TOTVS.

As credenciais são lidas apenas das variáveis de ambiente **NEXO_TOTVS_USER** e **NEXO_TOTVS_PASSWORD** do processo. Elas não são salvas no banco nem no perfil. Configure-as no ambiente da máquina sem colocá-las no código, em planilhas ou em arquivos distribuídos.

O fluxo real preenche os campos, executa verificações, grava a intenção de envio antes de clicar em Salvar, exige um sinal de sucesso posterior ao clique e extrai uma referência. Se a confirmação não ocorrer, classifica como **Conferir envio**.

Esse executor utiliza Selenium diretamente. O TIR foi avaliado como alternativa para a etapa de adaptação; não é uma dependência do aplicativo entregue.

## Limites da primeira versão

- Ainda falta mapear e homologar o perfil real na instalação da cliente, inclusive identificação do vendedor e componentes fora do navegador, se existirem.
- As regras finais de natureza, TES, preços e campos personalizados das três modalidades precisam ser confirmadas. O perfil pode receber esses parâmetros, sem valores fiscais presumidos.
- A confirmação de inclusão do pedido não comprova faturamento ou emissão de nota. Esses processos exigem acompanhamento específico se fizerem parte do escopo contratado.
- Uma execução por vez. Capacidade e tempo por pedido devem ser medidos no TOTVS real.
- Entrada por arquivo local. Captura automática de e-mails e outras plataformas não estão incluídas nesta versão.
- Aplicativo de uso local; não há contas de usuários nem exposição em rede.

## Testes

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

Os testes cobrem leitura de planilhas, preservação de códigos, quantidades inválidas, duplicidade, conflitos de correspondência, modalidades, proporção e arredondamento, fila, simulação, cancelamento, reinício, envios inconclusivos e API HTTP local.

## Estrutura do código

```text
app.py                    Servidor HTTP e rotas locais
nexo/importer.py          Leitura e normalização dos arquivos
nexo/store.py             Banco, validações, regras e transições
nexo/executor.py          Simulador e executor Selenium
nexo/demo.py              Dados fictícios opcionais
web/                      Interface HTML, CSS e JavaScript
config/                   Perfil e documentação da integração
exemplos/                 Modelos de planilha
tests/                    Testes automatizados
```

## Software gratuito

Python, Selenium, openpyxl e SQLite não exigem mensalidade de uso para esta composição. Preserve os avisos das licenças das dependências ao redistribuir. A infraestrutura e o acesso ao TOTVS são os já disponibilizados pela cliente. O projeto não cria nem concede licenças de acesso ao ERP.
