# -*- coding: utf-8 -*-
"""项目树：系列 → 季 → 集；集持有工件、对话线程、时间轴索引。

存储：JSON 文件（P1 阶段不上 SQLite，等并发和历史版本量上来再换，
数据结构不用推倒重来）。
"""
import json
import os

from .artifact import Artifact, DRAFT
from .graph import DependencyGraph
from .gate import ConfirmGate
from .thread import Thread, Message
from .timeline import TimelineIndex


class Episode:
    def __init__(self, id, title):
        self.id = id
        self.title = title
        self.artifacts = {}       # id -> Artifact
        self.threads = {}         # artifact_id -> Thread
        self.graph = None
        self.gate = None
        self.timeline = None

    def add_artifact(self, artifact):
        self.artifacts[artifact.id] = artifact
        self.threads[artifact.id] = Thread(artifact.name)
        if self.graph is None:
            self.graph = DependencyGraph(self.artifacts)
            self.gate = ConfirmGate(self.graph)

    def thread(self, artifact_id):
        return self.threads[artifact_id]

    def to_dict(self):
        return {
            "id": self.id, "title": self.title,
            "artifacts": {aid: a.to_dict()
                          for aid, a in self.artifacts.items()},
            "threads": {aid: t.to_list()
                        for aid, t in self.threads.items()},
        }

    @classmethod
    def from_dict(cls, d):
        ep = cls(d["id"], d["title"])
        for aid, ad in d.get("artifacts", {}).items():
            ep.add_artifact(Artifact.from_dict(ad))
        for aid, msgs in d.get("threads", {}).items():
            if aid in ep.threads:
                ep.threads[aid].messages = [
                    Message(m["who"], m["text"]) for m in msgs]
        return ep


class Season:
    def __init__(self, id, title):
        self.id = id
        self.title = title
        self.episodes = {}

    def to_dict(self):
        return {"id": self.id, "title": self.title,
                "episodes": {eid: e.to_dict()
                             for eid, e in self.episodes.items()}}


class Series:
    """系列 → 季 → 集。系列级共享 profile（品牌/画风/版式/平台）后续接入。"""

    def __init__(self, id, title):
        self.id = id
        self.title = title
        self.seasons = {}
        self.profile = {}

    def add_season(self, season):
        self.seasons[season.id] = season
        return season

    def to_dict(self):
        return {"id": self.id, "title": self.title,
                "seasons": {sid: s.to_dict()
                            for sid, s in self.seasons.items()},
                "profile": self.profile}

    def save(self, path):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(self.to_dict(), f, ensure_ascii=False, indent=2)

    @classmethod
    def load(cls, path):
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        s = cls(d["id"], d["title"])
        s.profile = d.get("profile", {})
        for sid, sd in d.get("seasons", {}).items():
            season = Season(sid, sd["title"])
            for eid, ed in sd.get("episodes", {}).items():
                season.episodes[eid] = Episode.from_dict(ed)
            s.add_season(season)
        return s
