from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
STATE_PATH = ROOT / "data" / "app_watcher_state.json"
ENV_WEBHOOK = "DISCORD_WEBHOOK_URL"
USER_AGENT = "AutonomousLaunchAgent/1.0 (+https://github.com)"


def list_running_processes() -> list[dict[str, str]]:
    completed = subprocess.run(
        [
            "powershell.exe",
            "-NoProfile",
            "-NonInteractive",
            "-Command",
            "Get-CimInstance Win32_Process | Select-Object Name,ExecutablePath | ConvertTo-Json -Compress",
        ],
        capture_output=True,
        text=True,
        timeout=30,
        check=True,
    )
    raw = completed.stdout.strip()
    if not raw:
        return []
    data = json.loads(raw)
    if isinstance(data, dict):
        data = [data]
    result: list[dict[str, str]] = []
    for row in data:
        result.append(
            {
                "name": (row.get("Name") or "").lower(),
                "path": row.get("ExecutablePath") or "",
            }
        )
    return result


def parse_target(spec: str) -> tuple[str, str | None]:
    if "@" in spec:
        name, path_filter = spec.split("@", 1)
        return name.strip().lower(), path_filter.strip()
    return spec.strip().lower(), None


def is_target_running(name: str, path_filter: str | None, processes: list[dict[str, str]]) -> bool:
    for proc in processes:
        if proc["name"] != name:
            continue
        if path_filter is None:
            return True
        if path_filter.lower() in proc["path"].lower():
            return True
    return False


def load_state() -> dict[str, bool]:
    if not STATE_PATH.exists():
        return {}
    try:
        with STATE_PATH.open("r", encoding="utf-8") as fh:
            payload = json.load(fh)
            if isinstance(payload, dict):
                return {str(k): bool(v) for k, v in payload.items()}
    except (OSError, json.JSONDecodeError):
        pass
    return {}


def save_state(state: dict[str, bool]) -> None:
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    with STATE_PATH.open("w", encoding="utf-8") as fh:
        json.dump(state, fh, ensure_ascii=False, indent=2)


def post_discord(webhook: str, content: str) -> None:
    payload = json.dumps({"content": content}).encode("utf-8")
    req = urllib.request.Request(
        webhook,
        data=payload,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "User-Agent": USER_AGENT,
        },
    )
    with urllib.request.urlopen(req, timeout=15) as resp:
        if resp.status >= 300:
            raise RuntimeError(f"Discord returned HTTP {resp.status}")


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Watch Windows apps and notify Discord on start/stop transitions",
    )
    parser.add_argument(
        "--target",
        action="append",
        required=True,
        help=(
            "監視対象。EXE 名のみ、または 'name@<path 部分文字列>' で絞り込み。"
            "例: claude.exe@WindowsApps"
        ),
    )
    parser.add_argument(
        "--on",
        choices=["start", "stop", "both"],
        default="both",
        help="通知するイベント (start / stop / both)",
    )
    parser.add_argument(
        "--label",
        default="",
        help="通知に表示するラベル (省略時は EXE 名)",
    )
    args = parser.parse_args()

    webhook = os.environ.get(ENV_WEBHOOK, "").strip()
    if not webhook:
        print(f"NG env {ENV_WEBHOOK} is not set", file=sys.stderr)
        return 2

    try:
        processes = list_running_processes()
    except (subprocess.SubprocessError, json.JSONDecodeError) as exc:
        print(f"NG list_processes_failed: {exc}", file=sys.stderr)
        return 3

    previous = load_state()
    new_state: dict[str, bool] = dict(previous)
    transitions: list[str] = []
    failures: list[str] = []
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    for spec in args.target:
        name, path_filter = parse_target(spec)
        key = spec.lower()
        is_running = is_target_running(name, path_filter, processes)
        was_running = bool(previous.get(key, False))
        new_state[key] = is_running

        event: str | None = None
        if not was_running and is_running and args.on in ("start", "both"):
            event = "started"
        elif was_running and not is_running and args.on in ("stop", "both"):
            event = "stopped"

        if event is None:
            continue

        label = args.label or name
        message = f"[{'起動' if event == 'started' else '終了'}] {label} ({timestamp})"
        try:
            post_discord(webhook, message)
            transitions.append(f"{key}:{event}")
        except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, RuntimeError) as exc:
            failures.append(f"{key}:{event}:{exc}")

    save_state(new_state)

    if failures:
        print(f"NG discord_failed={'; '.join(failures)}", file=sys.stderr)
        return 1

    if transitions:
        print(f"OK transitions={','.join(transitions)}")
    else:
        print("OK no_change")
    return 0


if __name__ == "__main__":
    sys.exit(main())
