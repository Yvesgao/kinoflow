# -*- coding: utf-8 -*-
"""时间轴索引：成片秒数 → 段 → 关联工件（环 B 的落地机制）。

客户在融合片上打一个点，系统反查这一段关联的工件。
没有这层映射，成片反馈就退化成"从头再来一遍"。
"""


class TimelineIndex:
    def __init__(self, segments, related_map=None):
        # segments: [(start_s, end_s, artifact_id)]
        self.segments = sorted(segments)
        self.related_map = related_map or {}

    def locate(self, seconds):
        """返回秒数所属段的工件 id；不在任何段内返回 None。"""
        for start, end, aid in self.segments:
            if start <= seconds < end:
                return aid
        return None

    def related(self, seconds):
        """打点反查：该秒关联的工件 id 列表（口播稿/口播音/动画段/配乐卡点）。"""
        seg = self.locate(seconds)
        related = list(self.related_map.get("default", []))
        if seg is not None:
            related.append(seg)
        return related
