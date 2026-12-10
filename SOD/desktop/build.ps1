param(
    [string]$NsisCompiler,
    [Parameter(Mandatory)][string]$WebView2Sdk,
    [Parameter(Mandatory)][string]$BuildDirectory,
    [string]$Python = "$PSScriptRoot\..\.venv\Scripts\python.exe",
    [switch]$BundlePanel,
    [switch]$Portable
)

$ErrorActionPreference = 'Stop'
$project = (Resolve-Path "$PSScriptRoot\..").Path
if (!$Portable) {
    if (!$NsisCompiler) { throw 'Informe o compilador NSIS ou use -Portable.' }
    $compiler = (Resolve-Path $NsisCompiler).Path
}
$sdk = (Resolve-Path $WebView2Sdk).Path
$pythonExe = (Resolve-Path $Python).Path
$assemblyPath = Join-Path $sdk 'lib\net462'
$csc = "$env:WINDIR\Microsoft.NET\Framework64\v4.0.30319\csc.exe"
$build = (New-Item -ItemType Directory -Path $BuildDirectory -Force).FullName
$payload = (New-Item -ItemType Directory -Path (Join-Path $build 'payload') -Force).FullName
$setup = Join-Path $build 'salesorderdesk-Setup.exe'
$icon = Join-Path $PSScriptRoot 'sod.ico'

Push-Location $project
try {
    $panelDefines = 'TRACE'
    $panelNsi = @()
    if ($BundlePanel) {
        $panelDist = Join-Path $build 'panel-dist'
        & node "$project\cloud\build.mjs" $panelDist
        if ($LASTEXITCODE -ne 0) { throw 'Falha ao preparar o painel do instalador.' }
        $panel = (New-Item -ItemType Directory -Path "$payload\PainelLocal" -Force).FullName
        $panelAssets = (New-Item -ItemType Directory -Path "$panel\assets" -Force).FullName
        foreach ($name in @('index.html','app.js','cloud.js','transformar.js','pdf.worker.min.mjs',
                           'access.css','administration.css','responsive.css','styles.css','modelo.csv')) {
            Copy-Item -LiteralPath "$panelDist\$name" -Destination $panel -Force
        }
        foreach ($name in @('sod-mark.png','fluxo-mark.png','geist.woff2','geist-mono.woff2','geist-license.txt')) {
            Copy-Item -LiteralPath "$panelDist\assets\$name" -Destination $panelAssets -Force
        }
        $hosting = (Get-Content -LiteralPath "$project\firebase.json" -Raw -Encoding UTF8 | ConvertFrom-Json).hosting[0]
        $headers = $hosting.headers | Where-Object { $_.source -eq '**' } | Select-Object -ExpandProperty headers |
            Where-Object { $_.key -ne 'Cache-Control' } | ForEach-Object { "$($_.key): $($_.value)" }
        [IO.File]::WriteAllText("$panel\headers.txt", ($headers -join "`r`n"))
        $panelDefines += ',BUNDLED_PANEL'
        $panelNsi = @('/DBUNDLED_PANEL')
    }
    & $csc /nologo /target:winexe /platform:x64 /optimize+ "/define:$panelDefines" /codepage:65001 "/out:$payload\SOD Pedidos.exe" `
        "/win32icon:$icon" /reference:System.Windows.Forms.dll /reference:System.Drawing.dll `
        "/reference:$assemblyPath\Microsoft.Web.WebView2.Core.dll" `
        "/reference:$assemblyPath\Microsoft.Web.WebView2.WinForms.dll" "$PSScriptRoot\NexoPedidos.cs"
    if ($LASTEXITCODE -ne 0) { throw 'Falha ao compilar a janela do salesorderdesk.' }

    # Preserve the executable path already registered by existing Pilot tasks.
    & $csc /nologo /target:winexe /platform:x64 /optimize+ /define:TRACE /codepage:65001 "/out:$payload\Fluxo Pedidos.exe" `
        "/win32icon:$icon" /reference:System.Windows.Forms.dll /reference:System.Drawing.dll `
        /reference:System.Web.Extensions.dll /reference:System.Security.dll /reference:Microsoft.CSharp.dll `
        "$PSScriptRoot\PilotProgram.cs" "$PSScriptRoot\RobotWindow.cs" "$PSScriptRoot\PilotStartup.cs" "$PSScriptRoot\PilotAccess.cs"
    if ($LASTEXITCODE -ne 0) { throw 'Falha ao compilar o Piloto de Pedidos.' }

    Copy-Item -LiteralPath "$assemblyPath\Microsoft.Web.WebView2.Core.dll", "$assemblyPath\Microsoft.Web.WebView2.WinForms.dll", `
        "$sdk\runtimes\win-x64\native\WebView2Loader.dll" -Destination $payload -Force
    Copy-Item -LiteralPath "$sdk\LICENSE.txt" -Destination "$payload\WebView2-LICENSE.txt" -Force
    Copy-Item -LiteralPath "$sdk\NOTICE.txt" -Destination "$payload\WebView2-NOTICE.txt" -Force
    $guide = @"
salesorderdesk (SOD) — Piloto de Pedidos

O aplicativo salesorderdesk abre ao entrar no Windows com a conta que fez a instalação.

1. Abra Piloto de Pedidos no menu Iniciar, dentro de salesorderdesk.
2. Informe o endereço do ERP e escolha o navegador instalado.
3. Importe o perfil do ambiente da cliente.
4. Informe o usuário e a senha do Protheus. Se o ambiente usa Identificação do Vendedor, preencha também o usuário e a senha do vendedor.
5. Use Testar acesso ao ERP para verificar o acesso sem consumir pedidos. No primeiro acesso pelo Chrome ou Edge do Piloto, aceite o acesso ao dispositivo, marque Sempre permitir e clique em Abrir Web Agent. Cada navegador mantém essas escolhas para o endereço do ERP neste computador.
6. Para conectar o Piloto à fila, informe também a conta do SOD e o código da empresa.
7. Para acompanhar o navegador na máquina da empresa, marque Exibir navegador no início automático (ao entrar no Windows) e clique em Ativar início automático. O Piloto abre o ERP na sessão dessa conta e acompanha a fila.
8. Para iniciar antes de entrar no Windows, deixe Exibir navegador no início automático desmarcado. Ao ativar o início automático, confirme a permissão administrativa e informe a senha da conta do Windows. A fila roda em segundo plano.
9. Para gravar os pedidos no Protheus, marque Salvar pedidos automaticamente no Protheus antes de conectar ou ativar o início automático. O pedido só fica Enviado após a confirmação pelo ERP. Se houver itens recusados, confira a falha no painel.
10. Com a gravação automática desmarcada, o Piloto prepara a ficha para conferência. Na conexão manual, use Fechar ficha e voltar à fila. No início automático com navegador visível, confira a ficha e feche a janela correspondente do Protheus para liberar a próxima. Em segundo plano, consulte as evidências no computador da empresa.

Edite %LOCALAPPDATA%\SOD Pedidos Novo\config\selenium.json para homologar o robô.
Para a Br Brand, abra Robô Br Brand no menu Iniciar. Informe a conta do SOD e os acessos do Mobagile.
Use Testar acesso ao Mobagile para conferir a entrada. Ative o início automático para o robô conectar ao entrar no Windows.
Em Novo pedido, selecione Br Brand. A ficha no Mobagile fica aberta para conferência antes de Salvar.
Em Janelas simultâneas, escolha de 1 a 3 janelas enquanto o Piloto estiver desconectado. Cada janela preenche todos os itens de uma ficha por vez. Com o salvamento automático desligado, feche a janela do ERP depois de conferir a ficha para liberar a próxima.
As evidências ficam em %LOCALAPPDATA%\SOD Pedidos Novo\dados\evidencias.
O Piloto guarda os acessos verificados na conta atual do Windows. Em novas conexões, deixe os campos de senha vazios para reutilizar os acessos salvos. Use Esquecer acessos salvos para removê-los.
O Windows protege as credenciais do salesorderdesk e do ERP no perfil de usuário que cadastrou a tarefa. O Agendador do Windows administra a credencial da própria conta do Windows.
Se o início automático já estiver ativado, use Atualizar acessos do ERP para corrigir os logins do Protheus e do vendedor.
O painel mostra as pendências do perfil que ainda precisam ser configuradas.

"@
    $guide += Get-Content -LiteralPath "$project\config\GUIA-SELENIUM.md" -Raw -Encoding UTF8
    Set-Content -LiteralPath "$payload\Guia-do-robo.txt" -Value $guide -Encoding UTF8

    # Build the installed program from a disabled profile, even on a configured machine.
    $profile = Join-Path $build 'selenium.json'
    Copy-Item -LiteralPath "$PSScriptRoot\selenium-modelo.json" -Destination $profile -Force
    $publicCloud = (New-Item -ItemType Directory -Path "$build\public-cloud" -Force).FullName
    & $pythonExe -c 'import json; from cloud.package_download import public_config; print(json.dumps(public_config()))' |
        Set-Content -LiteralPath "$publicCloud\firebase-config.json" -Encoding UTF8
    if ($LASTEXITCODE -ne 0) { throw 'Falha ao preparar a configuração pública do Firebase.' }

    # Some build runtimes load an adjacent distrust list from ssl.py.
    $tlsData = @()
    $sslModule = & $pythonExe -c 'import ssl; print(ssl.__file__)'
    if ($LASTEXITCODE -ne 0) { throw 'Falha ao localizar a configuração TLS do Python.' }
    $tlsPolicy = Join-Path (Split-Path -Parent $sslModule) 'codex-rejected-cas.pem'
    if (Test-Path -LiteralPath $tlsPolicy -PathType Leaf) {
        $tlsData = @('--add-data', "${tlsPolicy}:.")
    }
    & $pythonExe -m PyInstaller --noconfirm --onedir --console --name Nexo-Robo --distpath $payload `
        --workpath "$build\pyinstaller" --specpath $build --add-data "${publicCloud}\firebase-config.json:cloud" `
        --add-data "${profile}:config" --add-data "${project}\config\leitura-colunas.json:config" --recursive-copy-metadata selenium --copy-metadata openpyxl `
        --copy-metadata et-xmlfile --collect-data tzdata @tlsData robo_firebase.py
    if ($LASTEXITCODE -ne 0) { throw 'Falha ao empacotar o robô.' }

    $pythonBase = & $pythonExe -c 'import sys; print(sys.base_prefix)'
    if (Test-Path -LiteralPath "$pythonBase\LICENSE.txt" -PathType Leaf) {
        Copy-Item -LiteralPath "$pythonBase\LICENSE.txt" -Destination "$payload\Nexo-Robo\Python-LICENSE.txt" -Force
    }

    if ($Portable) {
        Get-Item -LiteralPath $payload
        return
    }
    & $compiler /V3 /INPUTCHARSET UTF8 "/DPAYLOAD=$payload" "/DOUTPUT=$setup" "/DPROFILE=$profile" @panelNsi "$PSScriptRoot\setup.nsi"
    if ($LASTEXITCODE -ne 0) { throw 'Falha ao compilar o instalador.' }
    Get-Item -LiteralPath $setup
}
finally {
    Pop-Location
}
