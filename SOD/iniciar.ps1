param([switch]$RoboFirebase)
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
$nexoPython = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $nexoPython)) {
    $nexoBasePython = $null
    $nexoPyLauncher = Get-Command py.exe -ErrorAction SilentlyContinue
    if ($nexoPyLauncher) {
        $nexoCandidate = & $nexoPyLauncher.Source -3 -c 'import sys; print(sys.executable)' 2>$null
        if ($LASTEXITCODE -eq 0 -and $nexoCandidate) { $nexoBasePython = $nexoCandidate.Trim() }
    }
    if (-not $nexoBasePython) {
        $nexoCandidate = Get-Command python.exe -ErrorAction SilentlyContinue
        if ($nexoCandidate -and $nexoCandidate.Source -notlike '*Microsoft\WindowsApps\python.exe') { $nexoBasePython = $nexoCandidate.Source }
    }
    if (-not $nexoBasePython) {
        $nexoRuntime = Get-AppxPackage -Name 'OpenAI.CodexPrimaryRuntime*' -ErrorAction SilentlyContinue | Sort-Object Version -Descending | Select-Object -First 1
        if ($nexoRuntime) {
            $nexoCandidate = Join-Path $nexoRuntime.InstallLocation 'dependencies\python\python.exe'
            if (Test-Path -LiteralPath $nexoCandidate) { $nexoBasePython = $nexoCandidate }
        }
    }
    if (-not $nexoBasePython) { throw 'Instale Python 3.11 ou superior em https://www.python.org/downloads/ e execute novamente.' }
    Write-Host 'Preparando o ambiente local. Esta etapa acontece uma vez.'
    & $nexoBasePython -m venv (Join-Path $PSScriptRoot '.venv')
    if ($LASTEXITCODE -ne 0) { throw 'Nao foi possivel criar o ambiente Python.' }
}
$nexoDependencies = Join-Path $PSScriptRoot '.venv\nexo-deps-ok'
if (-not (Test-Path -LiteralPath $nexoDependencies)) {
    Write-Host 'Instalando bibliotecas gratuitas do projeto...'
    & $nexoPython -m pip install -r (Join-Path $PSScriptRoot 'requirements.txt')
    if ($LASTEXITCODE -ne 0) { throw 'Falha ao instalar dependencias. Confira a conexao com a internet.' }
    Set-Content -LiteralPath $nexoDependencies -Value 'ok'
}
$nexoEntry = if ($RoboFirebase) { 'robo_firebase.py' } else { 'app.py' }
& $nexoPython (Join-Path $PSScriptRoot $nexoEntry)
exit $LASTEXITCODE
