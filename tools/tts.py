# -*- coding: utf-8 -*-
"""tts：云端语音合成（edge-tts）。

魔道实测配方：云健 +6% 语速 → 五段 DSP（age heavy k=0.89 → atempo 补时长 →
虚词 −7dB → 重音均衡 → mid）→ −16 LUFS。
本模块负责第一段（真实合成 mp3）；DSP 后处理链需要 ffmpeg，缺它时明确标注。
"""
import asyncio
import os
import shutil
import subprocess

from .base import Tool, ToolResult

VOICES = {
    "云健": "zh-CN-YunjianNeural",   # 苍老男声 · 魔道默认
    "晓晓": "zh-CN-XiaoxiaoNeural",
    "云扬": "zh-CN-YunyangNeural",
}
RATE = "+6%"   # 魔道实测口径


class TTSGenerator(Tool):
    name = "tts_generate"

    def run(self, params, content_refs=()):
        text = params.get("text", "")
        voice_key = params.get("voice", "云健")
        out_dir = params.get("out_dir", "")
        if not text:
            return ToolResult(False, error="缺少 text")
        try:
            path, size = self._synthesize(
                text, VOICES.get(voice_key, VOICES["云健"]), out_dir)
        except ImportError:
            return ToolResult(False, error="edge-tts 未安装：pip install edge-tts")
        except Exception as e:
            return ToolResult(False, error="合成失败：%s" % e)
        return ToolResult(True, output={
            "path": path, "size": size, "voice": voice_key,
            "rate": RATE,
            "note": "mp3 已生成；DSP 后处理（age/atempo/虚词压/响度归一）"
                    "需要 ffmpeg，未安装时跳过并在此标注",
        })

    @staticmethod
    def _synthesize(text, voice, out_dir):
        import edge_tts

        os.makedirs(out_dir, exist_ok=True)
        out = os.path.join(out_dir, "vo_%s.mp3" % str(abs(hash(text)))[:10])

        async def _gen():
            com = edge_tts.Communicate(text, voice, rate=RATE)
            await com.save(out)
            return out

        path = asyncio.run(_gen())
        return path, os.path.getsize(path)
