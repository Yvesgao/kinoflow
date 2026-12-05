# ui/ — 工作台界面

`server.py`：本地服务（http.server 零依赖），浏览器界面与内核之间的接线层。

```
python ui/server.py     → 打开 http://127.0.0.1:8765
```

- GET `/` → workbench.html（examples/demo 里的原型，现接真实内核）
- GET `/api/state` → 工件状态 / 对话线程 / 确认门 / 日志
- POST `/api/action` → chat（意图路由）/ save（版本策略）/ confirm / recalc / regen / pin（环 B）

所有状态在 `core/` 内核里，浏览器只渲染；重启服务即重置（原型阶段）。
Tauri 2 套壳为 P4 发行层，本目录只负责本地交互验证。
