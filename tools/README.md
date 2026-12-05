# tools/ — 工具层

## 契约
`base.py`：`Tool`（name / input_schema / run / 内容寻址缓存键）+ `ToolRegistry`。
相同缓存键复用产物——改口播稿不重渲动画，这是增量重算的地基。

## 已实现

| 工具 | 能力 | 依赖 |
|---|---|---|
| `scriptlab` | 字数双口径：含标点字符 ÷ 4.9 = 预估秒数；超长句自动列备砍字位 | 标准库 |
| `tts_generate` | 真实语音合成（edge-tts，云健/晓晓/云扬，+6% 语速）→ mp3 落盘 | edge-tts |
| `audio_analyze` | wav 直读（stdlib wave）响度分析；mp3 走 ffmpeg、缺失明确报错；峰值余量 1.7dB 检查 |
| `bgm_analyze` | 逐秒 RMS 扫描；硬起点 = 1 秒窗内提升 ≥6dB |
| `bgm_cue_align` | 卡点对齐：startFrom = 爆发点 − 目标时刻；负值即"装不下"报错 |
| `bgm_mix_curve` | 帧级音量纯函数：人声 duck、末尾淡出 |
| `qc_report` | P0（削波/逐帧验图）清零才能融合；P1（响度/尾静音）建议修复；缺 ffmpeg 时明确 blocked |

## 边界
- 候选抓取（yt-dlp 绕 Cloudflare）依赖网络，不在工具层实现；工具接收已下载文件
- 精确 LUFS（ebur128）留后续；P2 用 RMS 近似并已注明
- 验收：`python examples/demo/tools_acceptance.py`（合成 wav，自包含）
