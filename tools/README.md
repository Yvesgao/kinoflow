# tools/ — 工具层

`base.py` 定义工具统一契约：`Tool`（输入 schema、`run()`、内容寻址缓存键）与 `ToolRegistry`。

内容哈希缓存是增量重算的地基：输入哈希不变就复用产物——改口播稿不重渲动画。

P1 只落契约；`scriptlab`（字数双口径）、`audio`（响度归一）、`bgm`（六步链路）、`qc`（逐秒验帧）
由后续阶段收编接入，接口以 `tools/base.py` 为准。
