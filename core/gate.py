# -*- coding: utf-8 -*-
"""确认门：未确认工件不得进入融合。

这是"一遍一遍直到各环节都确定了"的程序化表达：
存在 stale/reviewing 工件时，融合被硬拦。
"""


class ConfirmGate:
    def __init__(self, graph):
        self.graph = graph

    def can_merge(self):
        return not self.graph.any_unconfirmed()

    def block_reason(self):
        if self.can_merge():
            return ""
        stale = [a.name for a in self.graph.artifacts.values()
                 if a.status == "stale"]
        reviewing = [a.name for a in self.graph.artifacts.values()
                     if a.status == "reviewing"]
        parts = []
        if reviewing:
            parts.append("修改中：" + "、".join(reviewing))
        if stale:
            parts.append("需重算：" + "、".join(stale))
        return "确认门拦截：" + "；".join(parts)
