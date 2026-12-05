# KinoFlow

参数化、可审计的中文视频制作流水线工作台。

把"讲清楚一件事"的短视频，从一句话选题做到可发布成片。内核是确定性的 Python CLI，上层是十阶段流水线工作台，最外层是下载即用的桌面应用。差异化不在生成能力，而在**把实测门槛变成可执行、可审计、可视化的硬约束**。

> **当前状态：P0 定界完成，骨架阶段。实现代码尚未写入。**
> 决策依据见 [DECISIONS.md](DECISIONS.md)。

## 设计要点

- **八条质量门槛**：字数换算后才能配音、响度归一到 -16 LUFS、素材逐段验图、逐秒质检 P0 清零才可发布等，全部落成代码 gate，不靠提示词遵循。
- **配乐是独立阶段**：候选评估 → 抓取 → 逐秒 RMS 信号分析 → 硬起点卡位 → ducking 混音 → 成片实测，六步都有工具与面板。
- **可序列化中间表示**：Timeline IR 描述什么素材在哪一帧、什么参数，可 diff、可断点续跑、可进 CI。
- **泛化四层解耦**：换题材只改 profile，换素材只换 provider，换后端只改 compiler，换质量只调阈值。
- **决策可追溯**：每次供应商/风格/回退选择写入 decision log，附备选与理由。

## 目录结构

| 目录 | 用途 | 阶段 |
|---|---|---|
| `schemas/` | Timeline IR、脚本、素材、质检报告的 JSON Schema | P2 |
| `core/` | IR 定义、gate 引擎、成本账本、检查点 | P2 |
| `tools/` | 统一 CLI 与脚本（scriptlab / audio / bgm / qc / vo） | P1 |
| `backends/` | FFmpeg（默认）、Remotion（可选）、MoviePy | P1–P2 |
| `pipelines/` | 十阶段流水线 YAML | P2 |
| `profiles/` | 题材与版式预设 | P1 |
| `ui/` | 本地 Web 工作台原型 | P3 |
| `desktop/` | Tauri 2 桌面壳（Windows） | P4 |
| `examples/` | 虚构题材示例片（零第三方素材） | P5 |
| `docs/` | 使用文档与配方说明 | P5 |
| `tests/` | 单测与端到端验证 | P1 起 |

## 快速开始

尚未实现。P1 完成后将提供：

```bash
pip install -e .
vf init --workspace <path>      # 立项，采集参数
vf script --draft <file>        # 字数/时长实测
vf audio --in <voice>           # 静音修剪 + 响度归一
vf bgm --analyze <track>        # 逐秒 RMS，找硬起卡点
vf qc --in <video> --mode full  # 逐秒质检，出 P0/P1/P2 报告
```

## 许可证

Apache-2.0。详见 [LICENSE](LICENSE)。

依赖边界：Remotion 以 npm 依赖引用，不 bundled、不修改源码；本仓库不包含任何 Pixabay 音频文件、AI 生成素材或客户文案。第三方素材仅以 URL、脚本与参数形式记录。
