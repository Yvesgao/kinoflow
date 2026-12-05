# -*- coding: utf-8 -*-
"""工具统一契约。

每个工具声明：输入 schema、输出类型、缓存键。
内容寻址缓存（content hash）让"改口播稿不重渲动画"成为可能——
输入哈希不变就复用产物，这是增量重算的地基。
"""
import hashlib
import json


class ToolResult:
    def __init__(self, ok, output="", error=""):
        self.ok = ok
        self.output = output
        self.error = error

    def __repr__(self):
        if self.ok:
            return "ToolResult(ok, output=%r)" % (self.output[:60],)
        return "ToolResult(FAIL, error=%r)" % (self.error[:60],)


class Tool:
    """所有工具的基类。run 由子类实现；缓存键由契约统一计算。"""

    name = ""
    input_schema = {}   # 字段名 -> 类型（P1 用 dict 描述，后续换 JSON Schema）

    def cache_key(self, params, content_refs):
        """缓存键 = 工具名 + 参数 + 内容哈希。相同键复用产物。"""
        blob = json.dumps({
            "tool": self.name,
            "params": params,
            "content": sorted(content_refs),
        }, ensure_ascii=False, sort_keys=True)
        return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]

    def run(self, params, content_refs=()):
        raise NotImplementedError("工具 %s 未实现 run()" % self.name)


class ToolRegistry:
    def __init__(self):
        self._tools = {}

    def register(self, tool):
        self._tools[tool.name] = tool
        return tool

    def get(self, name):
        if name not in self._tools:
            raise KeyError("未注册的工具：%s" % name)
        return self._tools[name]

    def names(self):
        return sorted(self._tools)
