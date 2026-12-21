param([string]$CodexPath = $env:GPTALK_CODEX)
& (Join-Path $PSScriptRoot 'install.ps1') -Action uninstall -CodexPath $CodexPath
