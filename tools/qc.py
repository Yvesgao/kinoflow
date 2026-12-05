# -*- coding: utf-8 -*-
"""qc：质检。音频项零依赖可跑（wav 直读）；逐帧验图需要 ffmpeg，缺失时明确报 blocked。

P0 清零才能进融合——这是硬门槛，不是建议。
"""
import math
import os
import shutil
import wave

from .base import Tool, ToolResult


class QcReport(Tool):
    name = "qc_report"

    def run(self, params, content_refs=()):
        path = params.get("path", "")
        fmt = params.get("format", "wav")
        checks = []

        # 音频项：峰值余量 / 末尾静音 / 响度带
        if fmt == "wav" and os.path.isfile(path):
            try:
                checks.extend(audio_checks(path))
            except Exception as e:
                checks.append({"check": "audio", "level": "P1",
                               "msg": "音频解析失败：%s" % e})
        elif fmt != "wav" and shutil.which("ffmpeg") is None:
            checks.append({"check": "audio", "level": "P1",
                           "msg": "blocked：ffmpeg 未安装，%s 无法质检" % fmt})

        # 逐帧验图：需要 ffmpeg；缺失时明确 blocked，不用跳过糊弄
        if params.get("check_frames") and shutil.which("ffmpeg") is None:
            checks.append({"check": "frames", "level": "P0",
                           "msg": "blocked：逐帧验图需要 ffmpeg，未安装；P0 未验证不得融合"})

        p0 = [c for c in checks if c.get("level") == "P0" and c["msg"]]
        p1 = [c for c in checks if c.get("level") == "P1" and c["msg"]]
        passed = not p0 and not p1
        return ToolResult(True, output={
            "checks": checks, "p0": len(p0), "p1": len(p1),
            "pass": passed,
            "gate": "P0 清零才能融合" + ("；P1 建议修复" if p1 else ""),
        })


def audio_checks(path):
    with wave.open(path, "rb") as w:
        rate = w.getframerate()
        width = w.getsampwidth()
        ch = w.getnchannels()
        import struct
        samples = []
        while True:
            raw = w.readframes(65536)
            if not raw:
                break
            if width == 2:
                samples.extend(struct.unpack("<%dh" % (len(raw) // 2), raw))
    mono = []
    for i in range(0, len(samples), max(1, ch)):
        mono.append(float(samples[i]) / 32768.0)
    peak = max(abs(s) for s in mono) if mono else 0.0
    rms = math.sqrt(sum(s * s for s in mono) / len(mono)) if mono else 0.0
    checks = []
    peak_db = 20 * math.log10(peak) if peak > 0 else -999
    rms_db = 20 * math.log10(rms) if rms > 0 else -999
    if peak_db > -1.7:
        checks.append({"check": "peak", "level": "P0",
                       "msg": "峰值 %.1fdB 超过 -1.7dB，AAC 编码会削波" % peak_db})
    if abs(rms_db + 16) > 1.0:
        checks.append({"check": "loudness", "level": "P1",
                       "msg": "RMS %.1fdB 偏离 -16 LUFS ±1" % rms_db})
    # 末尾静音：最后 0.5s 应有声（尾静音超标通常是截断错误）
    tail = mono[-int(rate * 0.5):]
    tail_rms = math.sqrt(sum(s * s for s in tail) / len(tail)) if tail else 0.0
    tail_db = 20 * math.log10(tail_rms) if tail_rms > 0 else -999
    if tail_db < -50:
        checks.append({"check": "tail_silence", "level": "P1",
                       "msg": "末尾 0.5s 静音 %.1fdB，疑似截断错误" % tail_db})
    return checks
