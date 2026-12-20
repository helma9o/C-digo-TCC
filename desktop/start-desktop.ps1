# Inicia a versão desktop (Electron) do ValidaAPS Mirador
$desktopPath = Split-Path -Path $MyInvocation.MyCommand.Definition -Parent
Set-Location $desktopPath

if (-not (Test-Path (Join-Path $desktopPath "node_modules\electron"))) {
    Write-Host "Instalando dependências do Electron pela primeira vez..."
    npm install
}

npm start
