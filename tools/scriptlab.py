# -*- coding: utf-8 -*-
"""scriptlab：文案字数双口径与时长核算。

口径（魔道实测）：含标点字符数 ÷ 4.9 = 口播预估秒数；
配音以实测为准，估算只用于开工前判断"大概多长"。
"""
import re

from .base import Tool, ToolResult

CHARS_PER_SECOND = 4.9


class ScriptLab(Tool):
    name = "scriptlab"

    def run(self, params, content_refs=()):
        text = params.get("text", "")
        if not text:
            return ToolResult(False, error="缺少 text 参数")
        chars = count_chars(text)
        est = chars / CHARS_PER_SECOND
        cut = cut_candidates(text)
        out = {
            "chars": chars,
            "est_seconds": round(est, 1),
            "cut_candidates": cut,
            "note": "估算口径：含标点字符 ÷ %.1f；配音以实测为准" % CHARS_PER_SECOND,
        }
        return ToolResult(True, output=out)


def count_chars(text):
    """含标点字符数（中文习惯口径：汉字、字母、数字、标点都算）。"""
    return len(re.sub(r"\s", "", text))


def cut_candidates(text, min_len=28):
    """备砍字位：超长句清单，开工前就知道哪里要砍。"""
    lines = [l for l in text.split("\n") if l.strip()]
    long_lines = [{"line": i + 1, "chars": count_chars(l), "text": l[:30]}
                  for i, l in enumerate(lines)
                  if count_chars(l) > min_len]
    return long_lines
