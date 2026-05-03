from __future__ import annotations

import ctypes
import json
import os
import sys
import tkinter as tk
from datetime import datetime
from pathlib import Path
from tkinter import ttk
from typing import Any


ROOT = Path(__file__).resolve().parent
CONFIG_PATH = ROOT / "config" / "tasks.json"
STATE_PATH = ROOT / "data" / "state.json"
LOG_PATH = ROOT / "logs" / "agent.log"
PID_PATH = ROOT / "data" / "agent.pid"

REFRESH_MS = 2000
LOG_TAIL_LINES = 25
COLUMNS = (
    ("id", "ID", 160),
    ("enabled", "有効", 50),
    ("kind", "種別", 80),
    ("interval", "間隔(秒)", 80),
    ("last_run", "最終実行", 150),
    ("last_success", "最終成功", 150),
    ("exit_code", "終了", 50),
    ("status", "状態", 60),
    ("retries", "再試行", 60),
    ("next_retry", "次リトライ", 150),
)


def load_json(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    try:
        with path.open("r", encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, json.JSONDecodeError):
        return default


def utc_iso_to_local(value: str | None) -> str:
    if not value:
        return "-"
    try:
        dt = datetime.fromisoformat(value)
    except ValueError:
        return value
    if dt.tzinfo is not None:
        dt = dt.astimezone()
    return dt.strftime("%Y-%m-%d %H:%M:%S")


def is_process_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if sys.platform == "win32":
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return False
        exit_code = ctypes.c_ulong()
        still_active = kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code))
        kernel32.CloseHandle(handle)
        return bool(still_active) and exit_code.value == 259
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def read_pid() -> int | None:
    if not PID_PATH.exists():
        return None
    try:
        text = PID_PATH.read_text(encoding="utf-8").strip()
    except OSError:
        return None
    if not text.isdigit():
        return None
    return int(text)


def tail_log(lines: int) -> list[str]:
    if not LOG_PATH.exists():
        return []
    try:
        with LOG_PATH.open("rb") as fh:
            fh.seek(0, os.SEEK_END)
            size = fh.tell()
            block = 4096
            data = b""
            while size > 0 and data.count(b"\n") <= lines:
                step = min(block, size)
                size -= step
                fh.seek(size)
                data = fh.read(step) + data
        decoded = data.decode("utf-8", errors="replace").splitlines()
    except OSError:
        return []
    return decoded[-lines:]


class Dashboard:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("AutonomousLaunchAgent Dashboard")
        self.root.geometry("1100x600")
        self.root.minsize(900, 480)

        self._build_header()
        self._build_table()
        self._build_log_pane()
        self._build_footer()

        self.refresh()

    def _build_header(self) -> None:
        header = ttk.Frame(self.root, padding=(10, 8))
        header.pack(fill=tk.X)

        self.status_var = tk.StringVar(value="状態: 確認中")
        self.pid_var = tk.StringVar(value="PID: -")
        self.updated_var = tk.StringVar(value="更新: -")

        ttk.Label(header, textvariable=self.status_var, font=("Yu Gothic UI", 11, "bold")).pack(side=tk.LEFT)
        ttk.Label(header, textvariable=self.pid_var).pack(side=tk.LEFT, padx=12)
        ttk.Label(header, textvariable=self.updated_var).pack(side=tk.LEFT, padx=12)

        ttk.Button(header, text="再読込", command=self.refresh).pack(side=tk.RIGHT)
        ttk.Button(header, text="ログを開く", command=self.open_log).pack(side=tk.RIGHT, padx=6)

    def _build_table(self) -> None:
        frame = ttk.Frame(self.root, padding=(10, 0))
        frame.pack(fill=tk.BOTH, expand=True)

        cols = [c[0] for c in COLUMNS]
        self.tree = ttk.Treeview(frame, columns=cols, show="headings", height=12)
        for key, label, width in COLUMNS:
            anchor = tk.W if key in ("id", "last_run", "last_success", "next_retry") else tk.CENTER
            self.tree.heading(key, text=label)
            self.tree.column(key, width=width, anchor=anchor, stretch=False)

        vsb = ttk.Scrollbar(frame, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=vsb.set)
        self.tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        vsb.pack(side=tk.RIGHT, fill=tk.Y)

        self.tree.tag_configure("ok", background="#e6f4ea")
        self.tree.tag_configure("ng", background="#fce8e6")
        self.tree.tag_configure("disabled", background="#f1f3f4", foreground="#5f6368")
        self.tree.tag_configure("pending", background="#fff8e1")

    def _build_log_pane(self) -> None:
        frame = ttk.LabelFrame(self.root, text="agent.log (末尾)", padding=(8, 4))
        frame.pack(fill=tk.BOTH, expand=False, padx=10, pady=(8, 4))

        self.log_text = tk.Text(frame, height=10, wrap="none", font=("Consolas", 9))
        self.log_text.configure(state=tk.DISABLED, background="#0b1021", foreground="#e8eaed")

        vsb = ttk.Scrollbar(frame, orient="vertical", command=self.log_text.yview)
        hsb = ttk.Scrollbar(frame, orient="horizontal", command=self.log_text.xview)
        self.log_text.configure(yscrollcommand=vsb.set, xscrollcommand=hsb.set)

        self.log_text.grid(row=0, column=0, sticky="nsew")
        vsb.grid(row=0, column=1, sticky="ns")
        hsb.grid(row=1, column=0, sticky="ew")
        frame.rowconfigure(0, weight=1)
        frame.columnconfigure(0, weight=1)

    def _build_footer(self) -> None:
        footer = ttk.Frame(self.root, padding=(10, 4))
        footer.pack(fill=tk.X)
        ttk.Label(
            footer,
            text=f"自動更新: {REFRESH_MS // 1000}秒  |  config: {CONFIG_PATH}  |  state: {STATE_PATH}",
            foreground="#5f6368",
        ).pack(side=tk.LEFT)

    def refresh(self) -> None:
        self._refresh_header()
        self._refresh_table()
        self._refresh_log()
        self.updated_var.set(f"更新: {datetime.now().strftime('%H:%M:%S')}")
        self.root.after(REFRESH_MS, self.refresh)

    def _refresh_header(self) -> None:
        pid = read_pid()
        if pid is None:
            self.status_var.set("状態: 停止中")
            self.pid_var.set("PID: -")
            return
        if is_process_alive(pid):
            self.status_var.set("状態: 稼働中")
        else:
            self.status_var.set("状態: PIDファイルが残存（プロセスなし）")
        self.pid_var.set(f"PID: {pid}")

    def _refresh_table(self) -> None:
        config = load_json(CONFIG_PATH, {"tasks": []})
        state = load_json(STATE_PATH, {"tasks": {}})
        task_states = state.get("tasks", {})

        for item in self.tree.get_children():
            self.tree.delete(item)

        for task in config.get("tasks", []):
            task_id = task.get("id", "?")
            ts = task_states.get(task_id, {})
            enabled = bool(task.get("enabled", True))
            trigger = task.get("trigger", {})
            interval = trigger.get("interval_seconds", "-")
            status = ts.get("last_status") or "-"
            next_retry = ts.get("next_retry_at")

            if not enabled:
                tag = "disabled"
            elif next_retry:
                tag = "pending"
            elif status == "ok":
                tag = "ok"
            elif status == "ng":
                tag = "ng"
            else:
                tag = ""

            values = (
                task_id,
                "Y" if enabled else "N",
                task.get("kind", "-"),
                interval,
                utc_iso_to_local(ts.get("last_run")),
                utc_iso_to_local(ts.get("last_success")),
                ts.get("last_exit_code") if ts.get("last_exit_code") is not None else "-",
                status,
                ts.get("retries", 0),
                utc_iso_to_local(next_retry),
            )
            self.tree.insert("", tk.END, values=values, tags=(tag,) if tag else ())

    def _refresh_log(self) -> None:
        lines = tail_log(LOG_TAIL_LINES)
        self.log_text.configure(state=tk.NORMAL)
        self.log_text.delete("1.0", tk.END)
        if lines:
            self.log_text.insert(tk.END, "\n".join(lines) + "\n")
            self.log_text.see(tk.END)
        else:
            self.log_text.insert(tk.END, "(ログがまだありません)\n")
        self.log_text.configure(state=tk.DISABLED)

    def open_log(self) -> None:
        if not LOG_PATH.exists():
            return
        if sys.platform == "win32":
            os.startfile(str(LOG_PATH))  # type: ignore[attr-defined]
        else:
            import subprocess

            subprocess.Popen(["xdg-open", str(LOG_PATH)])


def main() -> None:
    root = tk.Tk()
    try:
        style = ttk.Style(root)
        if "vista" in style.theme_names():
            style.theme_use("vista")
    except tk.TclError:
        pass
    Dashboard(root)
    root.mainloop()


if __name__ == "__main__":
    main()
