# Autonomous Launch Agent

PowerShell と Python スクリプトの自動起動に特化した、自立型の Windows 向けエージェントです。Python の標準ライブラリのみで動作します。

## できること

- PowerShell / Python / 任意コマンドの定期実行
- エージェント起動時の自動実行 (`run_on_startup`)
- 失敗時の自動リトライ (`max_retries`)
- 実行状態の永続化 (`data/state.json`)
- Windows ログオン時の自動起動登録
- `--run-once` による単発検証
- `stop-agent.ps1` による安全な停止
- `zabbix_sender` による異常通知（任意）
- 対象アプリの起動 / 終了を **Discord Webhook** に通知（`scripts/app_watcher.py`）
- **Tkinter 製の GUI ダッシュボード** で稼働状況を可視化 (`dashboard.py`)

フォルダ構造の俯瞰は [`STRUCTURE.md`](STRUCTURE.md) を参照してください。

## 必要なもの

- Windows 10 / 11
- Python 3.x（PATH に `python` コマンドがあること）
- 任意: `zabbix_sender.exe`（Zabbix 連携を使う場合）

## セットアップ

clone 直後は `config/tasks.json` が存在しないので、テンプレートから複製します。

```powershell
cd .\AutonomousLaunchAgent
Copy-Item .\config\tasks.json.example .\config\tasks.json
```

その後、必要に応じて `tasks.json` のシークレット項目（例: `DISCORD_WEBHOOK_URL`）を実値に書き換えてください。

## 使い方

### 1. 常駐起動

```powershell
.\run-agent.ps1
```

### 2. 停止

```powershell
.\stop-agent.ps1
```

### 3. 単発テスト

```powershell
python .\agent.py --run-once
```

設定変更後の動作確認はこのコマンドが最短です。`logs/agent.log` と `data/state.json` で結果を確認できます。

### 4. Windows 起動時の自動起動

```powershell
.\install-startup.ps1
```

スタートアップフォルダにショートカットが作成され、ログオン時にエージェントが自動起動します。停止したいときは `stop-agent.ps1` を実行してください。

### 5. GUI ダッシュボード

```powershell
.\run-dashboard.ps1
```

タスク一覧・状態・最終実行時刻・終了コードを色付きで表示し、`agent.log` の末尾を 2 秒ごとに更新します。エージェント本体とは別プロセスで `state.json` / `agent.log` を読むだけの **読み取り専用ビューア** なので、本体には影響しません。

## タスク定義

`config/tasks.json` の `tasks` 配列にエントリを追加します。最小例:

```json
{
  "id": "example-python",
  "kind": "python",
  "script": "scripts/example.py",
  "args": [],
  "enabled": true,
  "trigger": {
    "type": "interval",
    "interval_seconds": 600,
    "run_on_startup": true
  },
  "working_directory": ".",
  "env": {},
  "max_retries": 2,
  "retry_delay_seconds": 30,
  "timeout_seconds": 120,
  "expected_result": {
    "allowed_exit_codes": [0],
    "contains_stdout": "OK"
  }
}
```

### 主な設定

| キー | 役割 |
| --- | --- |
| `kind` | `python` / `powershell` / `command` |
| `script` | 実行ファイル / スクリプトのパス（リポジトリルート相対 OK） |
| `trigger.interval_seconds` | 実行間隔（秒） |
| `trigger.run_on_startup` | エージェント起動直後にも実行するか |
| `max_retries` / `retry_delay_seconds` | 失敗時の再試行回数と待機秒数 |
| `timeout_seconds` | サブプロセスのタイムアウト |
| `expected_result` | 正常判定条件（`allowed_exit_codes` / `match_*` / `contains_*`） |
| `env` | 追加で渡す環境変数 |
| `zabbix` | `zabbix_sender` の送信設定（任意） |

## アプリ監視 (app_watcher)

特定の Windows アプリの起動 / 終了を Discord にプッシュします。`scripts/app_watcher.py` を `tasks.json` に登録するだけで使えます。

```json
{
  "id": "claude-app-watcher",
  "kind": "python",
  "script": "scripts/app_watcher.py",
  "args": ["--target", "claude.exe@WindowsApps", "--label", "Claude Desktop", "--on", "both"],
  "enabled": true,
  "trigger": { "type": "interval", "interval_seconds": 30, "run_on_startup": true },
  "env": { "DISCORD_WEBHOOK_URL": "https://discord.com/api/webhooks/..." },
  "expected_result": { "allowed_exit_codes": [0], "contains_stdout": "OK" }
}
```

- `--target name@<path 部分文字列>` でパスでも絞り込めます。同名 EXE が複数ある場合（例: Claude Desktop と Claude Code CLI はどちらも `claude.exe`）に有効です。
- `--on` は `start` / `stop` / `both` のいずれか。
- 前回検知状態は `data/app_watcher_state.json` に保存され、状態が遷移したときだけ POST します（毎ポーリング送ることはありません）。
- Webhook URL はタスクの `env.DISCORD_WEBHOOK_URL` から読み込みます。

## Zabbix 連携（任意）

各タスクに `zabbix` ブロックを足すと、`zabbix_sender` 経由で正常時 `0` / 異常時 `1` を送ります。

```json
"zabbix": {
  "enabled": true,
  "server": "127.0.0.1",
  "port": 10051,
  "host": "AutonomousLaunchAgent",
  "status_key": "autonomous.task.status[example-python]",
  "message_key": "autonomous.task.message[example-python]",
  "sender_path": "zabbix_sender.exe"
}
```

## ログ・状態ファイル

| パス | 内容 |
| --- | --- |
| `logs/agent.log` | エージェントの実行ログ（ローカル時刻のタイムスタンプで追記） |
| `data/state.json` | 各タスクの最終実行状態（UTC ISO） |
| `data/agent.pid` | 常駐プロセスの PID |
| `data/app_watcher_state.json` | app_watcher の前回検知状態 |

これらは `.gitignore` で除外されているため、リポジトリには含まれません。

## git 管理ポリシー

`.gitignore` で以下を除外しています。

- `config/tasks.json` — シークレット（Webhook URL 等）を含む実設定
- `data/` / `logs/` — 実行時生成物
- `__pycache__/` / `*.pyc` — Python バイトコードキャッシュ

`config/tasks.json.example` がテンプレートとして公開対象です。タスク構成を変えたときは `.example` 側も同期してください（秘匿値はプレースホルダのまま）。

## 補足

- 外部 Python ライブラリは不要です（標準ライブラリのみ）。
- 新規 `.ps1` を追加する場合は **UTF-8 BOM 付き** で保存してください。BOM 無しだと Windows PowerShell 5.1 が CP932 として読み、日本語を含む文字列でパースエラーになることがあります。
