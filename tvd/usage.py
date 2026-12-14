"""Append-only usage ledger (JSON lines). Tolerates a corrupt or partial trailing line."""
from __future__ import annotations

import datetime
import json
import pathlib
from typing import List, Optional


class UsageLedger:
    def __init__(self, path: pathlib.Path):
        self.path = pathlib.Path(path)

    def add(self, when: datetime.datetime, seconds: int, child_keys: List[str]) -> None:
        line = json.dumps({"at": when.isoformat(), "seconds": int(seconds),
                           "children": list(child_keys)})
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with open(str(self.path), "a+b") as f:
            # A crash can leave a partial line without newline; start a fresh line.
            f.seek(0, 2)
            if f.tell() > 0:
                f.seek(-1, 2)
                if f.read(1) != b"\n":
                    f.write(b"\n")
            f.write(line.encode() + b"\n")

    def used_seconds(self, day: datetime.date, child_key: str,
                     start: Optional[datetime.time] = None, end: Optional[datetime.time] = None) -> int:
        """Seconds charged to the child on `day`; with start/end only charges with start <= time < end."""
        try:
            text = self.path.read_text()
        except FileNotFoundError:
            return 0
        total = 0
        for raw in text.splitlines():
            try:
                rec = json.loads(raw)
                at = datetime.datetime.fromisoformat(rec["at"])
                if at.date() == day and child_key in rec["children"] \
                        and (start is None or start <= at.time() < end):
                    total += int(rec["seconds"])
            except (ValueError, KeyError, TypeError):
                continue  # corrupt line: skip
        return total
