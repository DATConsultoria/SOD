# salesorderdesk no Firebase

Abra o salesorderdesk, clique em **Cadastrar empresa** e informe um nome disponível e o e-mail da conta administradora. Abra o link na sua caixa de entrada e clique em **Já confirmei meu e-mail**. Nessa etapa, o sistema registra a empresa e exibe o código de 10 dígitos. Se digitou o endereço errado, clique em **Corrigir e-mail** na própria confirmação, informe o endereço correto e solicite um novo link. O código é obrigatório no login e pode ser copiado em **Configurações → Dados da empresa**. Use **Recuperar código** para consultar o código ou continuar um cadastro iniciado. [salesorderdesk](https://sod-pedidos-dd4a22ca.web.app)

Em **Configurações → Acessos da equipe**, cadastre o e-mail e o perfil da pessoa e compartilhe o link com o código atualizado. Quem ainda não tem conta usa **Criar conta com convite**, informa o e-mail autorizado e cria a própria senha. Quem já tem conta usa **Entrar**, com o mesmo código. O botão de convite cadastra a conta da pessoa. O vínculo depende do e-mail autorizado e confirmado.

Os endereços do painel abrem na tela **Entrar**. Links de convite preenchem o código da empresa no formulário. Marque **Lembrar de mim** para manter a sessão neste navegador depois de fechá-lo. Com a caixa desmarcada, a sessão fica apenas na aba atual. Quando há uma sessão ativa, a tela mostra o e-mail da conta e o botão **Entrar** retoma a sessão. Use **Usar outra conta** para preencher outro e-mail e senha.

A conta que conclui o cadastro da empresa se torna administradora automaticamente. A tela **Configurações** e o gerenciamento dos acessos ficam disponíveis apenas para essa conta. Cada operação tem cinco vagas para convidados, incluindo convites pendentes. A conta administradora fica fora desse total. Use **Revogar** para liberar uma vaga.

Em **Cadastros → Representações**, o administrador cadastra as marcas e configura a leitura de cada planilha. A lista começa vazia e é compartilhada apenas com a equipe da própria empresa. No Firestore, os perfis são gravados em `users/{id da empresa}/config/settings`, no campo `empresas_leitura`. Em **Pedidos → Novo pedido**, selecione a representação, anexe um XLSX ou CSV, confira os dados e clique em **Importar e enviar**. Os pedidos válidos entram na fila da operação e os demais ficam com pendências. Use **Salvar para revisar** para preparar o pedido antes de enviar. Os arquivos são lidos no navegador e os dados dos pedidos são salvos no Firestore.

O modelo CSV inclui colunas opcionais para preencher os dados do pedido na importação. A planilha Payot com colunas Pedido, Cliente / Empresa e CNPJ do Cliente pode conter vários pedidos em blocos consecutivos. Cada linha deve identificar o pedido e o cliente. O painel apresenta a lista de pedidos antes da importação. A data de entrega e as modalidades selecionadas aplicam-se a todos. O documento deve conter descrição, quantidade e pelo menos um identificador por produto. No Piloto desconectado, **Janelas simultâneas** permite escolher de 1 a 3 janelas. Cada janela preenche todos os itens de uma ficha por vez.

Em **Pedidos → Transformar**, selecione **Catálogo Payot** e o PDF no modelo de pedidos de compra Mundo dos Cosméticos. O SOD usa as correspondências cadastradas na empresa ou a planilha Payot anexada à conversão. A planilha de cada pedido preserva o EAN, a descrição e a quantidade do PDF e traz o código e a descrição Payot conferidos pelo EAN. Para pedidos com BONIFICADO no cabeçalho, a quantidade vai para QTD BNF, a venda fica zerada e a importação sugere Bonificação. Use Homologação para conferir o tipo, os itens e as quantidades antes de liberar os downloads. Os itens pendentes aparecem no painel e na planilha. Corrija o catálogo e gere a planilha novamente para resolver as divergências. Baixe um pedido por vez ou todos em ZIP. Para outros fornecedores, selecione **Outro fornecedor** para manter a conversão sem cruzamento com o catálogo Payot. Os arquivos são processados no navegador e os totais de itens precisam coincidir. O PDF precisa conter texto selecionável.

Para **Provadores da venda (1 a cada 6)**, conecte o Piloto 1.7.56 ou superior com o perfil Payot de remessa. Importe a planilha de uma loja e confira a coluna de quantidade de venda. O Piloto seleciona **Remessa**, **Provador** e **P1-Provador** e registra no histórico os códigos que o ERP não reconheceu como provadores.

O cadastro da empresa fica em `users/{id da operação}/empresa/cadastro`. O Firestore registra o nome e o código junto com o cadastro em uma transação. `nomes_empresa` garante a exclusividade do nome na criação e na alteração. `codigos_empresa` vincula o código ao identificador interno. As representações e seus perfis de leitura continuam nas configurações da operação. A versão hospedada mostra os 500 pedidos mais recentes no histórico e na exportação CSV. A fila é consultada separadamente. A importação online aceita até 1.000 produtos por arquivo.

- **Administrador** gerencia pedidos, cadastros, configurações e acessos da empresa, além de conectar o Piloto de Pedidos. A conta proprietária já tem esse perfil e pode convidar outros administradores em Configurações → Acessos da equipe.
- **Operador**: importa, corrige e envia pedidos. Pode consultar os cadastros e acompanhar a fila.
- **Consulta**: visualiza pedidos, histórico e cadastros.
- **Piloto**: conta usada no aplicativo do robô. Pode ler e processar a fila da empresa vinculada.

## Instalar no Windows

1. Extraia o ZIP e execute `SOD-Novo-Setup.exe` no Windows 10 ou 11 de 64 bits. [Download para Windows](https://sod-pedidos-dd4a22ca.web.app/downloads/salesorderdesk-windows.zip)
2. Abra **SOD Pedidos Novo** na área de trabalho ou **SOD Novo** no menu Iniciar. O executável `SOD Pedidos.exe` abre o Firebase em uma janela própria pelo Microsoft Edge WebView2. Use a mesma conta do site.
3. Na máquina que acessa o ERP, abra **salesorderdesk → Piloto de Pedidos** no menu Iniciar ou no menu do aplicativo Windows. Importe o perfil do ambiente, informe os acessos do Protheus e do vendedor e use **Testar acesso ao ERP**. Para conectar a fila, entre com a sua conta **Piloto** ou **Administrador** e com o e-mail verificado, informe o código de 10 dígitos da empresa e clique em **Conectar robô**. Para usar um administrador convidado, instale a versão 1.7.81 ou superior. O instalador inclui Python e as bibliotecas do robô.
4. Em **Configurações → Piloto de Pedidos**, confira a conexão. Quem tem acesso de operador pode enviar planilhas de outro computador com a própria conta. Os pedidos aguardam enquanto o Piloto estiver indisponível ou a fila estiver pausada. Acompanhe o processamento em **Na fila** e consulte a conferência no detalhe do pedido. Com o salvamento automático desabilitado, o Piloto preenche a ficha e para antes de **Salvar**.

Uma conta aceita um robô ativo por vez. Para rodar com outra conta, encerre o processo e inicie-o novamente com o novo acesso. O processo usa apenas conexões de saída para o Firebase e para o ERP.

O Piloto guarda os acessos verificados com a proteção do Windows para o usuário local que os cadastrou. Em uma máquina nova, informe os acessos novamente. **Desconectar** encerra a conexão depois da operação em andamento. As pendências do perfil aparecem na janela e em **Configurações** no painel.

## Homologar o ERP

Configure os seletores em `%LOCALAPPDATA%\SOD Pedidos Novo\config\selenium.json` seguindo o **Guia do robô**, disponível no menu Iniciar. Confira o cabeçalho, os itens e o resultado de um pedido normal em ambiente de homologação antes de habilitar o envio real. Configure as credenciais do ERP na máquina de execução conforme o guia. Pedidos fictícios são sempre bloqueados para envio. Se uma execução real ficar inconclusiva, consulte o número no ERP e registre a conferência manual pelo painel.

## Republicar

Na máquina de desenvolvimento, use Python com as dependências de `requirements.txt` e o PyInstaller 6.22.3 para compilar. Aponte o script para o NSIS 3.13 e a pasta extraída do pacote Microsoft.Web.WebView2 1.0.4314.35. Com PowerShell 7, Node.js, pnpm e a CLI do Firebase disponíveis, execute na raiz do projeto.

```powershell
pnpm --dir cloud install --frozen-lockfile
node cloud/build.mjs
.\desktop\build.ps1 -NsisCompiler C:\NSIS\makensis.exe -WebView2Sdk C:\WebView2SDK -BuildDirectory .\build-desktop
New-Item -ItemType Directory -Force .\firebase-dist\downloads
Copy-Item -LiteralPath .\build-desktop\salesorderdesk-Setup.exe -Destination .\build-desktop\SOD-Novo-Setup.exe -Force
Compress-Archive -LiteralPath .\build-desktop\SOD-Novo-Setup.exe -DestinationPath .\firebase-dist\downloads\salesorderdesk-windows.zip -Force
firebase deploy --only hosting --project sod-pedidos-dd4a22ca
```

O Firebase Hosting recebe `firebase-dist`. O Firestore usa a edição Standard em São Paulo (`southamerica-east1`). As regras do banco exigem e-mail verificado e restringem as contas da equipe aos perfis cadastrados pelo administrador.

## Migração de dados para o Supabase

O painel e o robô têm suporte a PostgreSQL no Supabase. O Firebase Hosting continua servindo o painel e o Firebase Authentication preserva os logins existentes. A integração de autenticação de terceiros do Supabase precisa confiar no projeto Firebase `sod-pedidos-dd4a22ca`. A compatibilidade do token deve ser testada no projeto Supabase escolhido.

1. Crie o projeto Supabase e aplique as migrações da pasta `supabase/migrations` em ordem de nome. O SQL mantém as tabelas em um esquema privado, com acesso pelas funções do banco e vínculo de conta por empresa. A segunda migração traduz tabelas, colunas, registros de configuração e campos dos dados para português.
2. Adicione a configuração abaixo em `cloud/supabase-config.json` com a URL e a chave **publicável** do projeto. O build do painel e o instalador usam esse arquivo.
3. Em um teste isolado, confirme que uma conta verificada abre o painel, um usuário de outra empresa recebe apenas os próprios dados e o robô lê e atualiza a fila. Confira também a reconexão do robô e o registro do número confirmado pelo ambiente de teste.
4. Para copiar a base existente, encerre o processamento e faça a cópia final durante uma janela sem gravação na origem. Execute `node cloud/prepare-supabase-copy.mjs CAMINHO_DA_CLI_FIREBASE/lib ARQUIVO_PRIVADO.sql`. O arquivo SQL contém os dados da operação. Aplique-o em uma sessão administrativa e compare as contagens com o resumo da cópia.
5. Depois de validar o destino, publique o painel e o instalador compilados com o mesmo projeto Supabase. Use a nova versão do robô para processar a fila do Supabase.

```json
{
  "url": "https://referencia-do-projeto.supabase.co",
  "publishableKey": "sb_publishable_exemplo"
}
```

Cada conta da origem começa em uma empresa isolada como medida de preservação do acesso atual. Vínculos com outras contas da mesma empresa são cadastrados pelo administrador em `fluxo.usuarios_empresas` após conferir a configuração da operação.

No esquema `fluxo`, as tabelas são `empresas`, `usuarios_empresas`, `pedidos`, `clientes`, `produtos`, `chaves_produtos` e `configuracoes`. As colunas usam nomes como `empresa_id`, `dados`, `revisao`, `sequencia` e `situacao`. O banco traduz os campos dos dados ao receber e devolver operações do painel e do robô, preservando o contrato existente da aplicação.
