param(
    [ValidateSet('demo','checks','history','stop')]
    [string]$Action = 'demo',
    [string]$Room = ''
)
$ErrorActionPreference = 'Stop'
$python = (Get-Command python -CommandType Application | Select-Object -First 1).Source
if ($env:CONDA_DEFAULT_ENV -ne 'gptalk-lan') {
    $base = conda info --base
    $candidate = Join-Path $base 'envs/gptalk-lan/python.exe'
    if (Test-Path -LiteralPath $candidate) { $python = $candidate }
}
$env:PYTHONIOENCODING = 'utf-8'
$env:PYTHONDONTWRITEBYTECODE = '1'
switch ($Action) {
    'demo' {
        $exe = (Get-Process codex | Where-Object Path -Like '*\resources\codex.exe' | Select-Object -First 1).Path
        if (-not $exe) { throw 'Open the Codex desktop app first' }
        & $python -B -u "$PSScriptRoot\demo.py" $exe
    }
    'checks' { & $python -B -u "$PSScriptRoot\checks.py" }
    default {
        if ($Room -notmatch '^[a-f0-9]{12}$') { throw 'Provide the 12-character room ID' }
        & $python -B "$PSScriptRoot\rooms.py" $Action $Room
    }
}
if ($LASTEXITCODE -ne 0) { throw "GPTalk exited with code $LASTEXITCODE" }
