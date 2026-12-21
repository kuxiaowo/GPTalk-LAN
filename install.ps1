[CmdletBinding()]
param(
    [string]$CodexPath = $env:GPTALK_CODEX,
    [switch]$WaitMode,
    [ValidateSet('install','uninstall','doctor')][string]$Action = 'install'
)
$ErrorActionPreference = 'Stop'
if (-not $CodexPath) {
    $CodexPath = Get-Process codex -ErrorAction SilentlyContinue |
        Where-Object Path -Like '*\resources\codex.exe' |
        Select-Object -First 1 -ExpandProperty Path
}
$prefixes = conda env list --json | ConvertFrom-Json
if ($LASTEXITCODE -ne 0) { throw 'Install Conda first' }
$prefix = $prefixes.envs | Where-Object { (Split-Path $_ -Leaf) -eq 'gptalk-lan' } | Select-Object -First 1
if (-not $prefix -and $Action -eq 'install') {
    conda env create -y -f (Join-Path $PSScriptRoot 'environment.yml')
    if ($LASTEXITCODE -ne 0) { throw 'Could not create gptalk-lan' }
}
$arguments = @('-B', (Join-Path $PSScriptRoot 'installer.py'), $Action)
if ($Action -eq 'doctor') { $arguments = @('-B', (Join-Path $PSScriptRoot 'doctor.py')) }
if ($CodexPath) { $arguments += @('--codex', $CodexPath) }
if ($WaitMode -and $Action -eq 'install') { $arguments += '--wait' }
if ($prefix) {
    & (Join-Path $prefix 'python.exe') @arguments
} else {
    conda run -n gptalk-lan python @arguments
}
if ($LASTEXITCODE -ne 0) { throw "GPTalk $Action failed" }
