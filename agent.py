from __future__ import annotations

import argparse
import atexit
import json
import os
import subprocess
import sys
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parent
CONFIG_PATH = ROOT / "config" / "tasks.json"
STATE_PATH = ROOT / "data" / "state.json"
LOG_PATH = ROOT / "logs" / "agent.log"
PID_PATH = ROOT / "data" / "agent.pid"


def utc_now() -> datetime:
    return datetime.now(UTC)


def ensure_parent(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)


def append_log(message: str) -> None:
    ensure_parent(LOG_PATH)
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with LOG_PATH.open("a", encoding="utf-8") as fh:
        fh.write(f"[{timestamp}] {message}\n")


def load_json(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    with path.open("r", encoding="utf-8") as fh:
        return json.load(fh)


def save_json(path: Path, payload: Any) -> None:
    ensure_parent(path)
    with path.open("w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=2)


def write_pid_file() -> None:
    ensure_parent(PID_PATH)
    PID_PATH.write_text(str(os.getpid()), encoding="utf-8")


def cleanup_pid_file() -> None:
    try:
        if PID_PATH.exists() and PID_PATH.read_text(encoding="utf-8").strip() == str(os.getpid()):
            PID_PATH.unlink()
    except OSError:
        pass


def normalize_text(value: str) -> str:
    return value.replace("\r\n", "\n").strip()


def shorten(value: str, limit: int = 512) -> str:
    normalized = normalize_text(value)
    if len(normalized) <= limit:
        return normalized
    return f"{normalized[: limit - 3]}..."


@dataclass
class TaskResult:
    exit_code: int
    stdout: str
    stderr: str
    matched_expectation: bool
    reasons: list[str]


@dataclass
class Task:
    task_id: str
    kind: str
    script: str
    args: list[str]
    enabled: bool
    trigger_type: str
    interval_seconds: int
    run_on_startup: bool
    working_directory: str | None
    env: dict[str, str]
    max_retries: int
    retry_delay_seconds: int
    timeout_seconds: int
    expected_result: dict[str, Any]
    zabbix: dict[str, Any]

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "Task":
        trigger = payload.get("trigger", {})
        return cls(
            task_id=payload["id"],
            kind=payload["kind"],
            script=payload["script"],
            args=payload.get("args", []),
            enabled=payload.get("enabled", True),
            trigger_type=trigger.get("type", "interval"),
            interval_seconds=int(trigger.get("interval_seconds", 300)),
            run_on_startup=bool(trigger.get("run_on_startup", False)),
            working_directory=payload.get("working_directory"),
            env=payload.get("env", {}),
            max_retries=int(payload.get("max_retries", 0)),
            retry_delay_seconds=int(payload.get("retry_delay_seconds", 30)),
            timeout_seconds=int(payload.get("timeout_seconds", 600)),
            expected_result=payload.get("expected_result", {}),
            zabbix=payload.get("zabbix", {}),
        )

    def resolve_script(self) -> Path:
        script_path = Path(self.script)
        if script_path.is_absolute():
            return script_path
        return ROOT / script_path

    def resolve_workdir(self) -> Path:
        if self.working_directory:
            workdir_path = Path(self.working_directory)
            return workdir_path if workdir_path.is_absolute() else ROOT / workdir_path
        return self.resolve_script().parent

    def command(self) -> list[str]:
        script_path = str(self.resolve_script())
        if self.kind == "python":
            return [sys.executable, script_path, *self.args]
        if self.kind == "powershell":
            return [
                "powershell.exe",
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                script_path,
                *self.args,
            ]
        if self.kind == "command":
            return [script_path, *self.args]
        raise ValueError(f"Unsupported task kind: {self.kind}")

    def allowed_exit_codes(self) -> list[int]:
        raw = self.expected_result.get("allowed_exit_codes")
        if raw is None:
            return [0]
        return [int(code) for code in raw]

    def zabbix_enabled(self) -> bool:
        return bool(self.zabbix.get("enabled", False))


class Agent:
    def __init__(self, poll_seconds: int = 5) -> None:
        self.poll_seconds = poll_seconds
        self.state = load_json(STATE_PATH, {"tasks": {}})
        self.startup_run_ids: set[str] = set()

    def load_tasks(self) -> list[Task]:
        raw = load_json(CONFIG_PATH, {"tasks": []})
        return [Task.from_dict(item) for item in raw.get("tasks", [])]

    def task_state(self, task: Task) -> dict[str, Any]:
        tasks = self.state.setdefault("tasks", {})
        return tasks.setdefault(
            task.task_id,
            {
                "last_run": None,
                "last_success": None,
                "last_exit_code": None,
                "last_status": None,
                "retries": 0,
                "next_retry_at": None,
            },
        )

    def should_run(self, task: Task) -> bool:
        if not task.enabled:
            return False

        state = self.task_state(task)

        if task.run_on_startup and task.task_id not in self.startup_run_ids:
            self.startup_run_ids.add(task.task_id)
            return True

        if task.trigger_type != "interval":
            return False

        if state["next_retry_at"]:
            retry_at = datetime.fromisoformat(state["next_retry_at"])
            if utc_now() < retry_at:
                return False

        if not state["last_run"]:
            return True

        last_run = datetime.fromisoformat(state["last_run"])
        return utc_now() >= last_run + timedelta(seconds=task.interval_seconds)

    def evaluate_result(self, task: Task, exit_code: int, stdout: str, stderr: str) -> TaskResult:
        expected = task.expected_result or {}
        reasons: list[str] = []
        stdout_normalized = normalize_text(stdout)
        stderr_normalized = normalize_text(stderr)

        allowed_exit_codes = task.allowed_exit_codes()
        if exit_code not in allowed_exit_codes:
            reasons.append(f"exit_code={exit_code} is not in allowed_exit_codes={allowed_exit_codes}")

        match_stdout = expected.get("match_stdout")
        if match_stdout is not None and stdout_normalized != str(match_stdout):
            reasons.append(f"stdout mismatch expected={match_stdout!r} actual={stdout_normalized!r}")

        contains_stdout = expected.get("contains_stdout")
        if contains_stdout is not None and str(contains_stdout) not in stdout_normalized:
            reasons.append(f"stdout does not contain {contains_stdout!r}")

        match_stderr = expected.get("match_stderr")
        if match_stderr is not None and stderr_normalized != str(match_stderr):
            reasons.append(f"stderr mismatch expected={match_stderr!r} actual={stderr_normalized!r}")

        contains_stderr = expected.get("contains_stderr")
        if contains_stderr is not None and str(contains_stderr) not in stderr_normalized:
            reasons.append(f"stderr does not contain {contains_stderr!r}")

        return TaskResult(
            exit_code=exit_code,
            stdout=stdout,
            stderr=stderr,
            matched_expectation=not reasons,
            reasons=reasons,
        )

    def send_zabbix_value(self, task: Task, key: str, value: str) -> None:
        sender_path = str(task.zabbix.get("sender_path", "zabbix_sender"))
        server = task.zabbix.get("server")
        host = task.zabbix.get("host")
        port = int(task.zabbix.get("port", 10051))

        if not server or not host:
            append_log(f"task={task.task_id} zabbix skipped due to missing server/host settings")
            return

        command = [
            sender_path,
            "-z",
            str(server),
            "-p",
            str(port),
            "-s",
            str(host),
            "-k",
            str(key),
            "-o",
            value,
        ]

        try:
            completed = subprocess.run(
                command,
                cwd=str(task.resolve_workdir()),
                env=os.environ.copy(),
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            append_log(
                f"task={task.task_id} zabbix key={key} exit_code={completed.returncode} stdout={shorten(completed.stdout)} stderr={shorten(completed.stderr)}"
            )
        except Exception as exc:
            append_log(f"task={task.task_id} zabbix send failed key={key}: {exc}")

    def notify_zabbix(self, task: Task, result: TaskResult) -> None:
        if not task.zabbix_enabled():
            return

        status_key = str(task.zabbix.get("status_key", f"autonomous.task.status[{task.task_id}]"))
        message_key = str(task.zabbix.get("message_key", f"autonomous.task.message[{task.task_id}]"))
        status_value = "0" if result.matched_expectation else "1"

        if result.matched_expectation:
            message = f"OK: {task.task_id}"
        else:
            details = "; ".join(result.reasons)
            snippets = []
            if normalize_text(result.stdout):
                snippets.append(f"stdout={shorten(result.stdout, 180)}")
            if normalize_text(result.stderr):
                snippets.append(f"stderr={shorten(result.stderr, 180)}")
            suffix = f" | {' | '.join(snippets)}" if snippets else ""
            message = shorten(f"NG: {task.task_id}: {details}{suffix}", 512)

        self.send_zabbix_value(task, status_key, status_value)
        self.send_zabbix_value(task, message_key, message)

    def run_task(self, task: Task) -> None:
        command = task.command()
        state = self.task_state(task)
        state["last_run"] = utc_now().isoformat()
        state["next_retry_at"] = None
        save_json(STATE_PATH, self.state)

        append_log(f"Starting task={task.task_id} command={command}")
        env = os.environ.copy()
        env.update(task.env)

        try:
            completed = subprocess.run(
                command,
                cwd=str(task.resolve_workdir()),
                env=env,
                capture_output=True,
                text=True,
                timeout=task.timeout_seconds,
                check=False,
            )
            exit_code = completed.returncode
            stdout = completed.stdout
            stderr = completed.stderr
        except subprocess.TimeoutExpired as exc:
            exit_code = -1
            stdout = exc.stdout or ""
            stderr = (exc.stderr or "") + f"\nTimed out after {task.timeout_seconds}s"
        except Exception as exc:
            exit_code = -2
            stdout = ""
            stderr = str(exc)

        if normalize_text(stdout):
            append_log(f"task={task.task_id} stdout={shorten(stdout, 1000)}")
        if normalize_text(stderr):
            append_log(f"task={task.task_id} stderr={shorten(stderr, 1000)}")

        result = self.evaluate_result(task, exit_code, stdout, stderr)
        self.notify_zabbix(task, result)

        state["last_exit_code"] = exit_code
        state["last_status"] = "ok" if result.matched_expectation else "ng"

        if result.matched_expectation:
            state["last_success"] = utc_now().isoformat()
            state["retries"] = 0
            append_log(f"Finished task={task.task_id} status=ok exit_code={exit_code}")
        else:
            retries = int(state.get("retries", 0))
            append_log(f"task={task.task_id} expectation_failed reasons={result.reasons}")
            if retries < task.max_retries:
                retries += 1
                state["retries"] = retries
                next_retry = utc_now() + timedelta(seconds=task.retry_delay_seconds)
                state["next_retry_at"] = next_retry.isoformat()
                append_log(
                    f"Retry scheduled task={task.task_id} exit_code={exit_code} retry={retries}/{task.max_retries}"
                )
            else:
                state["retries"] = 0
                append_log(f"Finished task={task.task_id} status=ng exit_code={exit_code}")

        save_json(STATE_PATH, self.state)

    def run_cycle(self) -> None:
        tasks = self.load_tasks()
        for task in tasks:
            if self.should_run(task):
                self.run_task(task)

    def run_forever(self) -> None:
        append_log("Agent started")
        write_pid_file()
        atexit.register(cleanup_pid_file)
        try:
            while True:
                self.run_cycle()
                time.sleep(self.poll_seconds)
        except KeyboardInterrupt:
            append_log("Agent stopped by keyboard interrupt")


def main() -> None:
    parser = argparse.ArgumentParser(description="Autonomous launcher agent")
    parser.add_argument("--run-once", action="store_true", help="Run due tasks once and exit")
    args = parser.parse_args()

    ensure_parent(CONFIG_PATH)
    ensure_parent(STATE_PATH)
    ensure_parent(LOG_PATH)
    if not CONFIG_PATH.exists():
        raise SystemExit(f"Missing config file: {CONFIG_PATH}")

    agent = Agent()
    if args.run_once:
        append_log("Agent single cycle started")
        agent.run_cycle()
        append_log("Agent single cycle finished")
        return

    agent.run_forever()


if __name__ == "__main__":
    main()
