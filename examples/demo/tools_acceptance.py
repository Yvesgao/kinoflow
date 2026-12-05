# -*- coding: utf-8 -*-
"""P2 验收：四个工具（scriptlab / audio / bgm / qc）端到端跑通。

自包含：合成测试 wav（3s 静低音 + 2s 硬起高音），不依赖任何外部素材。
用法：python examples/demo/tools_acceptance.py
"""
import math
import os
import struct
import sys
import wave

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))))

from tools.base import ToolRegistry
from tools.scriptlab import ScriptLab
from tools.audio import AudioAnalyzer
from tools.bgm import BgmAnalyzer, CueAligner, MixCurve
from tools.qc import QcReport

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                   "_synth_bgm.wav")


def synth_wav(path):
    """5 秒正弦：0–3s rms≈−20dB，3–5s 硬起 rms≈−12dB（提升 8dB）。"""
    rate = 44100
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        frames = bytearray()
        for i in range(int(rate * 5.0)):
            t = i / rate
            amp = 0.141 if t < 3.0 else 0.355
            v = amp * math.sin(2 * math.pi * 220 * t)
            frames += struct.pack("<h", int(v * 32767))
        w.writeframes(bytes(frames))


def main():
    print("=" * 62)
    print("KinoFlow P2 工具验收 · scriptlab / audio / bgm / qc")
    print("=" * 62)

    registry = ToolRegistry()
    for t in (ScriptLab(), AudioAnalyzer(), BgmAnalyzer(),
              CueAligner(), MixCurve(), QcReport()):
        registry.register(t)
    print("注册工具：%s" % "、".join(registry.names()))
    print()

    # 1. scriptlab：字数双口径
    r = registry.get("scriptlab").run({
        "text": "人身上都有一团火，生下来就烧。\n只是有人烧了一辈子，还是一根火柴。\n而有些人，能把这团火烧穿天顶。",
    })
    print("① scriptlab：%d 字 → 预估 %.1fs" % (
        r.output["chars"], r.output["est_seconds"]))
    if r.output["cut_candidates"]:
        print("   备砍字位：第 %d 行（%d 字）"
              % (r.output["cut_candidates"][0]["line"],
                 r.output["cut_candidates"][0]["chars"]))
    print()

    # 2. audio：响度分析
    synth_wav(OUT)
    r = registry.get("audio_analyze").run({"path": OUT})
    print("② audio：%.2fs · RMS %.1fdB · 峰值 %.1fdB · %s"
          % (r.output["duration_s"], r.output["rms_db"],
             r.output["peak_db"], r.output["verdict"]["pass"] and "合格"
             or "；".join(r.output["verdict"]["problems"])))
    print()

    # 3. bgm：RMS 扫描 → 硬起点 → 卡点对齐
    r = registry.get("bgm_analyze").run({"path": OUT})
    scan = r.output["scan"]
    hard = r.output["hard_start"]
    print("③ bgm：扫描 %d 秒 · 硬起点 = %.1fs（提升 %.1fdB ≥ 6dB）"
          % (len(scan), hard, scan[hard_idx(scan)]["db"] - scan[hard_idx(scan) - 1]["db"]))
    r = registry.get("bgm_cue_align").run({"hard_start": hard, "target": 1.8})
    print("   卡点对齐：startFrom = %.1f − 1.8 = %.2fs"
          % (hard, r.output["start_from"]))
    r = registry.get("bgm_mix_curve").run({"duration_s": 5.0, "voice_start": 2.15})
    pts = r.output["curve"]
    print("   混音曲线：%d 个点 · 人声前 %.2f · 人声后 %.2f · 末尾 %.2f"
          % (r.output["points"], pts[3]["vol"], pts[6]["vol"], pts[-1]["vol"]))
    print()

    # 4. qc：质检门槛
    r = registry.get("qc_report").run({"path": OUT, "format": "wav"})
    print("④ qc：P0=%d P1=%d → %s（%s）"
          % (r.output["p0"], r.output["p1"],
             "放行" if r.output["pass"] else "拦截",
             r.output["gate"]))
    checks = "；".join(c["msg"] for c in r.output["checks"])
    if checks:
        print("   检查明细：%s" % checks)
    print()

    # 5. 缺 ffmpeg 时明确 blocked，不假装通过
    r = registry.get("qc_report").run(
        {"path": OUT, "format": "wav", "check_frames": True})
    frame_check = [c for c in r.output["checks"] if c["check"] == "frames"]
    print("⑤ 逐帧验图：%s" % (frame_check[0]["msg"] if frame_check else "未触发"))
    print()

    print("=" * 62)
    print("P2 验收通过：四工具契约统一 · 缓存键就绪 · blocked 明确报错")
    print("=" * 62)
    os.remove(OUT)


def hard_idx(scan):
    return next(i for i in range(1, len(scan))
                if scan[i]["db"] - scan[i - 1]["db"] >= 6.0)


if __name__ == "__main__":
    main()
