# examples/demo/

- `workbench.html`：交互式工作台原型（浏览器直接打开），用于核对产品理解
- `run_demo.py`：P1 内核验收脚本，命令行跑通最小示例

```
python examples/demo/run_demo.py
```

验收项：状态机 / 依赖传播（配乐不受口播改动影响）/ 确认门 / 环 B 打点反查 /
线程隔离 / 版本策略 / JSON 存取往返。
