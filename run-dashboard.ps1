$root = Split-Path -Parent $PSCommandPath
$python = Get-Command pythonw -ErrorAction SilentlyContinue
if (-not $python) {
    $python = Get-Command python -ErrorAction SilentlyContinue
}

if (-not $python) {
    throw "python / pythonw コマンドが見つかりません。Python をインストールして PATH に追加してください。"
}

Set-Location $root
Start-Process -FilePath $python.Source -ArgumentList "$root\dashboard.py" -WorkingDirectory $root | Out-Null
