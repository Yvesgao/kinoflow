# core/ — 内核核心

| 模块 | 职责 | 对应 demo 交互 |
|---|---|---|
| `artifact.py` | 工件类、四状态机（draft/reviewing/confirmed/stale）、版本策略（小改折叠 v3.1 / 大改升 v4 / 拿不准交人） | 工件卡 + 状态点 |
| `graph.py` | 依赖图、传递下游计算、失效传播、重算 | 依赖传播日志 |
| `thread.py` | 每工件独立对话线程、规则优先意图路由（LLM 留适配器） | 每工件独立对话 |
| `gate.py` | 确认门：存在 stale/reviewing 工件时禁止融合 | 确认门按钮 |
| `timeline.py` | 成片秒数 → 段 → 关联工件反查（环 B） | 成片时间轴打点 |
| `project.py` | 系列 → 季 → 集内容树；JSON 存取 | — |

验收：`python examples/demo/run_demo.py`，输出与 `examples/demo/workbench.html` 的日志逐条对应。
