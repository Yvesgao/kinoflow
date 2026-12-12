# KinoFlow

交互式 AI 视频制作工作台——从项目名称到可发布成片，每一步可编辑、可确认、可回退。

不是"一句话出片"的黑盒，而是**把视频制作拆成可审计的工件链**：每个阶段独立生成、独立确认、独立版本管理，客户在每一步都能介入修改。

## 当前状态

✅ **可运行**——Python HTTP 服务 + 浏览器工作台，已集成多方案动画生成、AE 自动化、Tone.js 程序化配乐。

## 工作流程

```
首页多对话（DeepSeek 式）→ 聊出选题 → 一键建档
  → 项目名称（确认）
  → 脚本（LLM 编剧，去 AI 味 + 精确到秒分镜）
  → 口播稿（TTS 友好，拆短句 + 标停顿）
  → 配音（edge-tts 真实合成）
  → 字幕（按配音时长自动对齐）
  → 动画段 1-3（三档方案，自动判断）
  → AE 合成（after-effects-automation JSON 配置）
  → BGM（Tone.js 程序化配乐）
  → 融合片（FFmpeg 合成）
  → 头图 + 标题描述
```

每个工件有**独立版本链 + 独立 AI 对话线程 + 确认门**——上游确认后下游才生成，改上游自动失效下游。

## 动画段三档方案

| 方案 | 触发条件 | 技术 | 适合 |
|---|---|---|---|
| **A**（Blender） | 场景含电影/质感/材质/物理/光影关键词 | bpy 脚本 → `blender --background` 渲染 MP4 | 电影级画质、复杂材质、物理模拟 |
| **B**（Three.js） | 默认 | img2threejs 8 阶段方法论 + threejs.cc 参考 → HTML → Playwright 逐帧截图 → ffmpeg | 程序化几何、快速迭代、交互预览 |
| **C**（素材库） | 场景含快速/素材/图库关键词 | LLM 生成英文搜索关键词 → Pexels/Pixabay 匹配 | 快速出片、素材拼接 |

方案 B 集成：**GSAP**（相机动画 timeline 编排）+ **simplex-noise**（程序化纹理）+ **Matter.js**（物理模拟）。

## 集成生态

| 集成项 | 来源 | 用途 |
|---|---|---|
| 专业提示词 | [drama-skills](https://github.com/zenstory-ai/drama-skills) (5.6K⭐) + [space-video-script](https://github.com/spacezephyr/creator-buddy) (2.1K⭐) | 选题/脚本/口播稿/分镜各阶段专业提示词 |
| img2threejs 方法论 | [img2threejs](https://github.com/img2threejs/img2threejs) (18.7K⭐) | 8 阶段重建流程（分析→评估→规格→Blockout→Structure→Form→Material→Lighting） |
| threejs.cc 案例库 | [threejs.cc](https://threejs.cc) | 1218 个 Three.js 案例，AI 生成代码时参考 |
| Blender 无头渲染 | [Blender](https://www.blender.org) 5.3 + [mcp-for-blender](https://github.com/ahujasid/blender-mcp) (36K⭐) | 电影级 3D 渲染 |
| AE 自动化 | [after-effects-automation](https://github.com/jhd3197/after-effects-automation) (66⭐) | JSON 配置驱动 AE 程序化出片 |
| Tone.js 配乐 | [Tone.js](https://tonejs.github.io) (15K⭐) | 程序化 BGM（Transport + PolySynth + Reverb） |
| GSAP 动画 | [GSAP](https://gsap.com) | 相机动画 timeline 编排 |
| MoneyPrinterTurbo 借鉴 | [MPT](https://github.com/harry0703/MoneyPrinterTurbo) (148K⭐) | 素材库匹配 + 批量生成 + 一键发布 |

## 快速开始

### Windows（推荐）

1. 下载本项目（或 git clone）
2. **双击 `install.bat`**——自动检测并安装 Python 依赖、FFmpeg
3. **双击 `start.bat`**——启动服务
4. 浏览器打开 http://127.0.0.1:8765

### 手动安装

```bash
pip install -r requirements.txt
python ui/server.py
# 浏览器打开 http://127.0.0.1:8765
```

### 前置依赖

| 依赖 | 必需 | 说明 |
|---|---|---|
| Python 3.10+ | ✅ | install.bat 自动检测 |
| FFmpeg | ✅ | install.bat 自动检测/安装 |
| edge-tts | ✅ | pip 自动安装 |
| Playwright | 可选 | 动画方案 B（Three.js 逐帧截图），`npx playwright install chromium` |
| Blender 5.3+ | 可选 | 动画方案 A（电影级渲染），手动安装 |
| after-effects-automation | 可选 | AE 合成阶段，`pip install after-effects-automation` |

## 架构

```
kinoflow/
├── ui/
│   ├── server.py          # HTTP 服务 + 工件内核 + 工具链接线
│   └── workbench.html     # 浏览器工作台（多对话 + 工件浏览器 + 确认门）
├── core/
│   ├── artifact.py        # 工件模型（版本链 + 确认状态 + 对话线程）
│   └── llm.py             # LLM 调用封装（天翼/OpenAI/本地）
├── tools/
│   ├── tts.py             # edge-tts 语音合成
│   └── qc.py              # 质检
├── .work/                 # 运行时状态（project.json + media/）
└── examples/              # 虚构题材示例
```

### 工件内核

每个工件（artifact）有：
- **版本链**：每次修改存为新版本，可回退到任意历史版本
- **确认门**：上游确认后下游才生成，改上游自动失效下游
- **AI 对话线程**：每个工件有独立对话，可单独提要求
- **依赖图**：script → vo_text → vo_audio → subs → anim → ae → bgm → merged

### API

| 端点 | 方法 | 用途 |
|---|---|---|
| `/api/state` | GET | 当前工作台状态 |
| `/api/action` | POST | 建档/确认/生成下一步/对话/保存 |
| `/api/tts` | POST | 语音合成 |
| `/api/qc` | POST | 质检 |
| `/api/publish` | POST | 发布准备（TikTok/YouTube） |
| `/api/batch` | POST | 批量生成多集 |

## 许可证

Apache-2.0。详见 [LICENSE](LICENSE)。

第三方素材仅以 URL、脚本与参数形式记录，不包含任何 Pixabay 音频文件、AI 生成素材或客户文案。
