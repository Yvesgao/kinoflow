# ui/ — 工作台界面

`server.py`：本地服务（http.server），浏览器界面与内核 + 真实工具之间的接线层。

```
python ui/server.py     → 打开 http://127.0.0.1:8765
```

- GET `/` → workbench.html（文件浏览器 + 检视器含 AI 对话 + 顶部项目管理器）
- GET `/api/state?episode=EP01` → 工件状态 / 版本文件 / 对话线程 / 项目树 / 确认门
- POST `/api/action` → new_project（选题→调研→建档）/ chat / save / confirm / recalc / regen（口播音走真实 TTS）/ pin（环 B）
- POST `/api/qc` → 对已合成口播音跑真实质检

**状态落盘** `.work/project.json`：重启不丢，对话线程与媒体文件一并保留。
工具失败时明确报错（缺 ffmpeg/edge-tts 都不假装成功）。
Tauri 2 套壳为发行层，本目录负责本地交互验证。
