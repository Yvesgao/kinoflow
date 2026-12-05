# -*- coding: utf-8 -*-
"""audio：音频分析（响度、静音修剪）。

wav 走标准库 wave 直读，零依赖；mp3 等压缩格式需要 ffmpeg，
缺失时明确报错，不用假数据糊弄。
"""
import math
import os
import shutil
import wave

from .base import Tool, ToolResult

TARGET_LUFS = -16.0
PEAK_MARGIN_DB = 1.7  # 给 AAC 编码留的余量


def _ffmpeg():
    return shutil.which("ffmpeg")


class AudioAnalyzer(Tool):
    name = "audio_analyze"

    def run(self, params, content_refs=()):
        path = params.get("path", "")
        if not path or not os.path.isfile(path):
            return ToolResult(False, error="音频文件不存在：%s" % path)
        fmt = params.get("format", "wav")
        if fmt != "wav" and _ffmpeg() is None:
            return ToolResult(False, error="ffmpeg 未安装，无法分析 %s" % fmt)
        try:
            if fmt == "wav":
                info = analyze_wav(path)
            else:
                info = analyze_via_ffmpeg(path)
        except Exception as e:
            return ToolResult(False, error="解析失败：%s" % e)
        verdict = check_levels(info)
        return ToolResult(True, output=dict(info, verdict=verdict))


def analyze_wav(path):
    with wave.open(path, "rb") as w:
        n = w.getnframes()
        rate = w.getframerate()
        width = w.getsampwidth()
        ch = w.getnchannels()
        raw = w.readframes(n)
    if width == 2:
        import struct
        samples = struct.unpack("<%dh" % (len(raw) // 2), raw)
        peak = max(abs(s) for s in samples) / 32768.0
        rms = math.sqrt(sum(float(s) ** 2 for s in samples) / len(samples)) / 32768.0
    else:
        peak = rms = 0.0
    return {
        "format": "wav", "duration_s": round(n / rate, 2),
        "peak_db": db(peak), "rms_db": db(rms),
        "channels": ch, "sample_rate": rate,
        "method": "stdlib wave",
    }


def analyze_via_ffmpeg(path):
    """ffmpeg volumedetect 路径：真实响度走 ebur128 需要额外步骤，
    P2 先给 volumedetect 的近似，-16 LUFS 精确校验留 P2 后续。"""
    import json
    import subprocess
    cmd = [_ffmpeg(), "-i", path, "-af", "volumedetect", "-f", "null", "-"]
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    m = {}
    for line in (p.stderr or "").splitlines():
        if "mean_volume" in line:
            m["mean_volume"] = float(line.split(":")[1])
        if "max_volume" in line:
            m["max_volume"] = float(line.split(":")[1])
    if "mean_volume" not in m:
        return {"format": "ffmpeg", "error": "volumedetect 无输出", "raw": p.stderr[-300:]}
    return {
        "format": "ffmpeg", "duration_s": 0,
        "peak_db": round(m["max_volume"], 2),
        "rms_db": round(m["mean_volume"], 2),
        "method": "ffmpeg volumedetect 近似",
        "note": "精确 LUFS 需 ebur128=P2 后续",
    }


def db(x):
    if x <= 0:
        return -999.0
    return round(20 * math.log10(x), 2)


def check_levels(info):
    """响度合格判断：−16±1 LUFS（用 RMS 近似），峰值留余量。"""
    problems = []
    if abs(info.get("rms_db", 0) - TARGET_LUFS) > 1.0:
        problems.append("RMS %.1fdB 偏离 %.0fdB 目标 ±1" % (info["rms_db"], TARGET_LUFS))
    if info.get("peak_db", 0) > -PEAK_MARGIN_DB:
        problems.append("峰值 %.1fdB 超过 -%.1fdB，AAC 编码会削波" % (info["peak_db"], PEAK_MARGIN_DB))
    return {"problems": problems, "pass": not problems}
