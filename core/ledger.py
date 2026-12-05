# -*- coding: utf-8 -*-
"""LLM 调用账本：每次调用记 tool / token 估算 / 费用 / 时间。

落实"估价 → 冻结 → 对账"的第一步：调用即记账，界面可查花销。
账本落 .work/llm_ledger.json（已 gitignore），可随时清空重来。
"""
import json
import os
from datetime import datetime

DEFAULT_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    ".work", "llm_ledger.json")


class Ledger:
    def __init__(self, path=None):
        self.path = path or DEFAULT_PATH
        self.entries = []
        self._load()

    def _load(self):
        if os.path.isfile(self.path):
            try:
                with open(self.path, encoding="utf-8") as f:
                    self.entries = json.load(f)
            except (ValueError, OSError):
                self.entries = []

    def record(self, tool, prompt_chars, completion_chars, cost, ok, note=""):
        self.entries.append({
            "ts": datetime.now().isoformat(timespec="seconds"),
            "tool": tool,
            "prompt_chars": prompt_chars,
            "completion_chars": completion_chars,
            "cost": cost,
            "ok": ok,
            "note": note,
        })
        self._save()

    def _save(self):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump(self.entries, f, ensure_ascii=False, indent=1)

    def total_cost(self):
        return round(sum(e["cost"] for e in self.entries), 4)

    def recent(self, n=20):
        return self.entries[-n:]
