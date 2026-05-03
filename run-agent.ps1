$root = Split-Path -Parent $PSCommandPath
$python = Get-Command python -ErrorAction SilentlyContinue

if (-not $python) {
    throw "python コマンドが見つかりません。Python をインストールして PATH に追加してください。"
}

Set-Location $root
& $python.Source "$root\agent.py"
