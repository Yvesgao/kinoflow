# -*- coding: utf-8 -*-
"""工件：状态机 + 版本策略。

状态流转：
  draft → reviewing → confirmed →（上游变更）→ stale → reviewing → confirmed …

版本策略（用户拍板）：
  小改 → 折叠为次版本号 v3.1，界面不升主版本；底层内容寻址永远留快照
  大改 → 升主版本 v4，作为新节点展示
  规则拿不准 → ambiguous，交人工拍板，绝不自动覆盖
"""
import difflib
import hashlib
from datetime import datetime

CONFIRMED = "confirmed"
REVIEWING = "reviewing"
STALE = "stale"
DRAFT = "draft"

STATUS_LABEL = {
    CONFIRMED: "已定",
    REVIEWING: "修改中",
    STALE: "需重算",
    DRAFT: "草稿",
}


class AmbiguousDecision(Exception):
    """版本策略判定规则拿不准，必须人工拍板。"""


def content_sha(content):
    """内容寻址哈希：相同内容永远同一地址，历史可找回。"""
    return hashlib.sha256(
        (content or "").encode("utf-8")
    ).hexdigest()[:16]


def changed_ratio(old_text, new_text):
    """改动字数占比：1 - 相似度。空稿按全部新增处理。"""
    if not old_text:
        return 1.0
    return 1.0 - difflib.SequenceMatcher(
        None, old_text, new_text or ""
    ).ratio()


def classify_change(old_text, new_text, downstream_count):
    """判定小改（折叠次版本）还是大改（升主版本）。

    规则（2026-12-05 拍板）：
      文本改动占比 ≥ 10% → 大改（内容实质变了）
      文本改动占比 < 10% 且 下游失效 ≤ 1 个 → 小改（折叠次版本）
      文本改动占比 < 10% 但 下游失效 ≥ 2 个 → ambiguous：
        字面上是小改，影响面却大，折叠还是升版本由人拍板，绝不自动覆盖
    """
    if old_text == new_text:
        return "none"
    ratio = changed_ratio(old_text, new_text)
    if ratio >= 0.10:
        return "major"
    if downstream_count <= 1:
        return "minor"
    return "ambiguous"


class Artifact:
    """一个有状态、有版本、可单独编辑的交付物。"""

    def __init__(self, id, name, kind, deps=None, content="", version="v1"):
        self.id = id
        self.name = name
        self.kind = kind              # text/audio/subs/anim/bgm/video/cover/meta
        self.deps = list(deps or [])  # 直接依赖的工件 id
        self.status = DRAFT
        self.content = content
        self.version = version
        self.history = []             # [{version, status, sha, ts}]
        self.versions = []            # [{version, content, ts, status}] 最新在前
        self._record()
        self._snapshot()

    def _record(self):
        self.history.append({
            "version": self.version,
            "status": self.status,
            "sha": content_sha(self.content),
            "ts": datetime.now().isoformat(timespec="seconds"),
        })

    # ---- 状态机 ----
    def start_review(self, reason=""):
        if self.status == CONFIRMED:
            self.status = REVIEWING
            self._record()
        return self.status

    def confirm(self):
        if self.status != REVIEWING:
            raise ValueError(
                "工件「%s」不在修改中（当前 %s），无需确认"
                % (self.name, STATUS_LABEL[self.status])
            )
        self.status = CONFIRMED
        self._record()
        return self.status

    def mark_stale(self):
        if self.status == CONFIRMED:
            self.status = STALE
            self._record()

    def recompute_done(self):
        self.status = CONFIRMED
        self._record()

    # ---- 版本策略 ----
    def save_content(self, new_content, downstream_count=0):
        """保存内容并按版本策略定版本号。返回 (new_version, kind)。"""
        decision = classify_change(self.content, new_content, downstream_count)
        if decision == "none":
            return self.version, "none"
        if decision == "ambiguous":
            raise AmbiguousDecision(
                "「%s」改动判定拿不准：建议人工拍板是折叠次版本还是升主版本"
                % self.name
            )
        self.content = new_content
        if decision == "minor":
            parts = self.version.lstrip("v").split(".")
            major = parts[0]
            minor = int(parts[1]) if len(parts) > 1 else 0
            self.version = "v%s.%d" % (major, minor + 1)
        else:
            self.version = "v%d" % (int(self.version.lstrip("v")) + 1)
        self.status = REVIEWING
        self._record()
        self._snapshot()
        return self.version, decision

    def _snapshot(self):
        """把当前内容记为一个版本文件（最新在前）。"""
        self.versions.insert(0, {
            "version": self.version,
            "content": self.content,
            "ts": datetime.now().isoformat(timespec="seconds"),
            "status": self.status,
        })

    def to_dict(self):
        return {
            "id": self.id, "name": self.name, "kind": self.kind,
            "deps": self.deps, "status": self.status, "content": self.content,
            "version": self.version, "history": self.history,
            "versions": self.versions,
        }

    @classmethod
    def from_dict(cls, d):
        a = cls(d["id"], d["name"], d["kind"], d.get("deps", []),
                d.get("content", ""), d.get("version", "v1"))
        a.status = d.get("status", DRAFT)
        a.history = d.get("history", [])
        a.versions = d.get("versions", [])
        return a
