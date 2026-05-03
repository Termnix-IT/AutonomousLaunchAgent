from datetime import datetime
from pathlib import Path


root = Path(__file__).resolve().parents[1]
log_file = root / "logs" / "heartbeat.log"
log_file.parent.mkdir(parents=True, exist_ok=True)

with log_file.open("a", encoding="utf-8") as fh:
    fh.write(f"{datetime.now().isoformat()} python heartbeat ok\n")

print("python heartbeat ok")
