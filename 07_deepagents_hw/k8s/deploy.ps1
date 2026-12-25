# Sestaví image, nahraje je do k3d a nasadí aplikaci. PowerShell verze deploy.sh (Windows PowerShell 5.1 i PowerShell 7):
#   .\k8s\deploy.ps1                build + deploy + port-forward na http://localhost:8080
#   .\k8s\deploy.ps1 -NoForward     bez port-forwardu
#   powershell -ExecutionPolicy Bypass -File .\k8s\deploy.ps1     když Windows spouštění skriptů blokuje
# Opakované spuštění po změně kódu je bezpečné: znovu sestaví image a restartuje pody.
param(
    [switch]$NoForward,
    [string]$Cluster = $(if ($env:CLUSTER) { $env:CLUSTER } else { 'repairs' }),
    [int]$Port = $(if ($env:PORT) { $env:PORT } else { 8080 })
)
$ErrorActionPreference = 'Stop'
$Namespace = 'tenant-repairs'
$Utf8 = New-Object System.Text.UTF8Encoding($false)   # bez BOM, kubectl by ho vzal jako součást názvu klíče

# nativní program při chybě sám výjimku nevyhodí, proto kontrola návratového kódu
function Invoke-Checked([string]$Program, [string[]]$Arguments) {
    & $Program @Arguments
    if ($LASTEXITCODE -ne 0) { throw "$Program $($Arguments[0]) skončil s kódem $LASTEXITCODE" }
}
function Invoke-Kube([string[]]$Arguments) { Invoke-Checked 'kubectl' (@('--context', "k3d-$Cluster") + $Arguments) }

# hodnota z prostředí má přednost před .env:  $env:LLM_PROVIDER = 'anthropic'; .\k8s\deploy.ps1
function Get-EnvValue([string]$Name) {
    if (Test-Path "env:$Name") { return (Get-Item "env:$Name").Value }
    $line = $EnvLines | Where-Object { $_ -match "^$Name=" } | Select-Object -Last 1
    if ($line) { return $line.Substring($Name.Length + 1).Trim() }
    return ''
}

$tempFiles = @()
Push-Location (Join-Path $PSScriptRoot '..')
try {
    if (-not (Test-Path .env)) { throw 'chybí .env - zkopíruj .env.example a doplň klíče' }
    $EnvLines = @(Get-Content .env -Encoding UTF8)

    # 1. cluster
    $clusters = Invoke-Checked 'k3d' @('cluster', 'list', '--no-headers')
    if (-not ($clusters | Where-Object { ($_ -split '\s+')[0] -eq $Cluster })) {
        Write-Host "==> vytvářím k3d cluster $Cluster"
        Invoke-Checked 'k3d' @('cluster', 'create', $Cluster, '--config', 'k8s/cluster.yaml')
    }
    Invoke-Checked 'k3d' @('cluster', 'start', $Cluster) | Out-Null

    # 2. image (bez registry: docker build + k3d image import)
    Write-Host '==> build'
    Invoke-Checked 'docker' @('build', '-q', '-f', 'mcp_server/Dockerfile', '-t', 'localhost/repairs-mcp:1.0', '.')
    Invoke-Checked 'docker' @('build', '-q', '-t', 'localhost/repairs-app:1.0', 'app')
    Write-Host '==> import do k3d'
    Invoke-Checked 'k3d' @('image', 'import', 'localhost/repairs-mcp:1.0', 'localhost/repairs-app:1.0', '-c', $Cluster)

    # 3. Secret z .env - jen klíče a heslo; dočasné soubory se na konci smažou a do Gitu nejdou
    Invoke-Kube @('apply', '-f', 'k8s/namespace.yaml')
    $secrets = @($EnvLines | Where-Object { $_ -match '^(PGPASSWORD|OPENAI_API_KEY|ANTHROPIC_API_KEY|LITELLM_API_KEY)=.+' })
    if (-not ($secrets -match '^PGPASSWORD=')) {
        $secrets += "PGPASSWORD=repairs-$([DateTimeOffset]::UtcNow.ToUnixTimeSeconds())"
    }
    $secretFile = [IO.Path]::GetTempFileName(); $tempFiles += $secretFile
    [IO.File]::WriteAllLines($secretFile, [string[]]$secrets, $Utf8)
    $secretYaml = [IO.Path]::GetTempFileName(); $tempFiles += $secretYaml
    [IO.File]::WriteAllLines($secretYaml, [string[]](Invoke-Kube @('-n', $Namespace, 'create', 'secret', 'generic',
        'repairs-secrets', "--from-env-file=$secretFile", '--dry-run=client', '-o', 'yaml')), $Utf8)
    Invoke-Kube @('apply', '-f', $secretYaml)

    # 4. manifesty; seed Job je neměnný objekt - smazat a pustit znovu (je idempotentní)
    Invoke-Kube @('-n', $Namespace, 'delete', 'job', 'seed', '--ignore-not-found')
    # volba modelu z .env se doplní do ConfigMap PŘED apply (v Gitu má výchozí hodnoty) - seed Job startuje hned
    # a s výchozím nastavením by spočítal embeddingy jiným modelem, než jakým se pak hledá
    $manifests = Invoke-Kube @('kustomize', 'k8s/') | ForEach-Object {
        if ($_ -match '^  (LLM_PROVIDER|LLM_MODEL|EMBEDDING_PROVIDER): ') { "  $($Matches[1]): `"$(Get-EnvValue $Matches[1])`"" }
        else { $_ }
    }
    $manifestFile = [IO.Path]::GetTempFileName(); $tempFiles += $manifestFile
    [IO.File]::WriteAllLines($manifestFile, [string[]]$manifests, $Utf8)
    Invoke-Kube @('apply', '-f', $manifestFile)

    # 5. počkat na data a restartovat pody (tag zůstává 1.0, apply sám pod nevymění)
    Write-Host '==> seed'
    Invoke-Kube @('-n', $Namespace, 'wait', '--for=condition=complete', 'job/seed', '--timeout=600s')
    Invoke-Kube @('-n', $Namespace, 'logs', 'job/seed', '--tail=3')
    Invoke-Kube @('-n', $Namespace, 'rollout', 'restart', 'deploy/mcp-server', 'deploy/backend')
    Invoke-Kube @('-n', $Namespace, 'rollout', 'status', 'deploy/mcp-server', '--timeout=300s')
    Invoke-Kube @('-n', $Namespace, 'rollout', 'status', 'deploy/backend', '--timeout=300s')
    Invoke-Kube @('-n', $Namespace, 'get', 'pods', '-o', 'wide')
}
finally {
    $tempFiles | ForEach-Object { Remove-Item $_ -Force -ErrorAction SilentlyContinue }
    Pop-Location
}

if ($NoForward) { return }
Write-Host "==> http://localhost:$Port  (chat)   http://localhost:$Port/manager  (správce)   Ctrl-C = konec"
while ($true) {  # port-forward skončí, když se pod vymění - spustí se znovu
    & kubectl --context "k3d-$Cluster" -n $Namespace port-forward svc/backend "${Port}:80"
    Start-Sleep -Seconds 1
}
