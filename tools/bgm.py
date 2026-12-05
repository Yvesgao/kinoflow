# -*- coding: utf-8 -*-
"""bgm：配乐六步链路的可计算部分。

候选抓取（yt-dlp）依赖网络与目标站点，本模块不实现下载，
只接收已下载的曲目文件；计算部分全部本地完成：
  ②③ 信号提取与 RMS 扫描  ④ 卡点对齐  ⑤⑥ 混音曲线与验证
"""
import math
import wave

from .base import Tool, ToolResult

HARD_START_JUMP_DB = 6.0   # 硬起判定：1 秒窗内提升 ≥6dB
SCAN_WINDOW = 1.0          # 逐秒窗口


class BgmAnalyzer(Tool):
    name = "bgm_analyze"

    def run(self, params, content_refs=()):
        path = params.get("path", "")
        if not path:
            return ToolResult(False, error="缺少 path（已下载的曲目文件）")
        try:
            scan = rms_scan(path)
        except Exception as e:
            return ToolResult(False, error="RMS 扫描失败：%s" % e)
        hard = find_hard_start(scan, HARD_START_JUMP_DB)
        return ToolResult(True, output={
            "scan": scan,
            "hard_start": hard,
            "note": "配乐六步：①候选拍板（人工）→ ②③本步扫描 → ④卡点对齐 → ⑤⑥混音验证",
        })


class CueAligner(Tool):
    name = "bgm_cue_align"

    def run(self, params, content_refs=()):
        hard_start = params.get("hard_start")
        target = params.get("target")
        if hard_start is None or target is None:
            return ToolResult(False, error="需要 hard_start 与 target 两个参数")
        start_from = hard_start - target
        if start_from < 0:
            return ToolResult(False, error="startFrom 为负：曲目太短，爆发点装不下目标时刻")
        return ToolResult(True, output={
            "hard_start": hard_start,
            "target": target,
            "start_from": round(start_from, 2),
            "note": "音乐爆发精确落在画面高潮帧",
        })


class MixCurve(Tool):
    name = "bgm_mix_curve"

    def run(self, params, content_refs=()):
        duration = params.get("duration_s", 60.0)
        voice_start = params.get("voice_start", 2.15)
        fade_out = params.get("fade_out", 2.6)
        p = params
        curve = []
        for t in [round(i * 0.5, 1) for i in range(int(duration / 0.5) + 1)]:
            vol = p.get("base", 0.82)
            if t >= voice_start:
                vol = p.get("duck", 0.31)
            if t >= duration - fade_out:
                vol *= max(0.0, (duration - t) / fade_out)
            curve.append({"t": t, "vol": round(vol, 3)})
        return ToolResult(True, output={"curve": curve, "points": len(curve)})


def rms_scan(path, window=SCAN_WINDOW):
    """逐秒 RMS 扫描（wav 直读）。返回 [{t, db}]。"""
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
    out = []
    win = int(rate * window)
    for i in range(0, len(mono) - win + 1, win):
        seg = mono[i:i + win]
        rms = math.sqrt(sum(s * s for s in seg) / len(seg))
        out.append({"t": round(i / rate, 1), "db": round(20 * math.log10(rms) if rms > 0 else -999.0, 1)})
    return out


def find_hard_start(scan, jump_db=HARD_START_JUMP_DB):
    """硬起点：1 秒窗内提升 ≥ jump_db 的第一个点。"""
    for i in range(1, len(scan)):
        if scan[i]["db"] - scan[i - 1]["db"] >= jump_db:
            return scan[i]["t"]
    return None
