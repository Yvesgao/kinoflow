# examples/demo/

- `workbench.html`：工作台原型。直开是纯示意版；接内核版需先起服务（见 ui/README.md）
- `run_demo.py`：P1 内核验收——状态机 / 依赖传播 / 确认门 / 环 B / 线程隔离 / 版本策略
- `tools_acceptance.py`：P2 工具验收——scriptlab / audio / bgm / qc，合成 wav 自包含

```
python examples/demo/run_demo.py
python examples/demo/tools_acceptance.py
```

接内核版工作台：

```
python ui/server.py    → http://127.0.0.1:8765
```
