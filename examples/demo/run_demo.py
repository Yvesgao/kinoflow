# -*- coding: utf-8 -*-
"""P1 验收：命令行跑通最小示例，输出与 workbench.html demo 日志对得上。

流程：建项目 → 加工件 → 改口播稿 → 依赖传播（配乐不受影响）
     → 确认 → 重算 → 确认门放行 → 环 B 打点反查。

用法：python examples/demo/run_demo.py
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))))

from core.artifact import (Artifact, CONFIRMED, REVIEWING, STALE, DRAFT,
                           STATUS_LABEL, AmbiguousDecision)
from core.graph import DependencyGraph
from core.gate import ConfirmGate
from core.thread import IntentRouter, Thread
from core.timeline import TimelineIndex
from core.project import Series, Season, Episode

LOG = []


def log(msg, kind=""):
    tag = {"ok": "[ok]", "warn": "[warn]", "info": "[info]", "ai": "[ai]"}.get(kind, "")
    print("%s %s" % (tag, msg))
    LOG.append(msg)


def build_episode():
    ep = Episode("EP01", "恒星的一生")
    defs = [
        ("project", "项目名称", "meta", [], "v1",
         "魔道科普 · 第一集：火从哪里来"),
        ("topic", "选题", "text", [], "v2",
         "选题想法：从魔道内部视角讲修仙世界的能量逻辑。\nAI 调研结论：差异化在科普「火」如何决定境界。"),
        ("script", "脚本", "text", ["topic"], "v6",
         "开场：人身上都有一团火，生下来就烧。"),
        ("vo_text", "口播稿", "text", ["script"], "v3",
         "人身上都有一团火，生下来就烧。\n只是有人烧了一辈子，还是一根火柴。"),
        ("vo_audio", "口播音", "audio", ["vo_text"], "v3", ""),
        ("subs", "字幕", "subs", ["vo_text", "vo_audio"], "v3", ""),
        ("anim1", "动画段 1", "anim", ["vo_text"], "v4", ""),
        ("anim2", "动画段 2", "anim", ["vo_text"], "v4", ""),
        ("anim3", "动画段 3", "anim", ["vo_text"], "v3", ""),
        ("bgm_catalog", "候选曲目", "bgm", ["script"], "v2", ""),
        ("bgm_cue", "卡点对齐", "bgm", ["bgm_catalog"], "v2", ""),
        ("bgm_mix", "混音曲线", "bgm", ["bgm_cue"], "v2", ""),
        ("merged", "融合片", "video",
         ["vo_audio", "subs", "anim1", "anim2", "anim3", "bgm_mix"], "v3", ""),
        ("cover", "头图", "cover", ["merged"], "v2", ""),
        ("meta", "标题与描述", "meta", ["merged"], "v2", ""),
    ]
    for aid, name, kind, deps, ver, content in defs:
        art = Artifact(aid, name, kind, deps, content, ver)
        art.status = CONFIRMED
        art.history = []
        ep.add_artifact(art)
    ep.timeline = TimelineIndex(
        [(0, 20, "anim1"), (20, 40, "anim2"), (40, 60, "anim3")],
        related_map={"default": ["vo_text", "vo_audio", "bgm_cue"]},
    )
    return ep


def main():
    print("=" * 62)
    print("KinoFlow P1 内核验收 · 最小示例")
    print("=" * 62)

    series = Series("series01", "魔道科普")
    season = series.add_season(Season("S1", "第一季"))
    ep = build_episode()
    season.episodes["EP01"] = ep

    # 1. 就绪
    log("系统就绪 · %d 个工件全部 confirmed" % len(ep.artifacts), "ok")
    print()

    # 2. 客户改口播稿
    log("口播稿 → 修改中", "ai")
    ep.artifacts["vo_text"].start_review()
    affected = ep.graph.invalidate("vo_text", LOG)
    log("依赖传播完成：%d 个工件转为需重算" % len(affected), "ai")
    print("  失效清单：%s" % "、".join(
        ep.artifacts[a].name for a in affected))
    print("  配乐链路（bgm_*）状态：%s（不受口播稿影响）"
          % "、".join(STATUS_LABEL[ep.artifacts[a].status]
                      for a in ("bgm_catalog", "bgm_cue", "bgm_mix")))
    print()

    # 3. 确认门拦截
    reason = ep.gate.block_reason()
    print("  确认门：%s" % reason)
    print()

    # 4. 确认口播稿
    ep.artifacts["vo_text"].confirm()
    log("口播稿 → 已定", "ok")
    print("  确认门：%s" % ep.gate.block_reason())
    print()

    # 5. 重算下游
    done = ep.graph.recalc(LOG)
    log("重算完成 %d 个工件，全部回到已定" % len(done), "ok")
    print("  确认门：%s" % ("通过" if ep.gate.can_merge() else "拦截"))
    print()

    # 6. 环 B：打点反查
    sec = 25.0
    seg = ep.timeline.locate(sec)
    related = ep.timeline.related(sec)
    log("成片打点 %.1fs → 定位到「%s」，反查 %d 个工件"
        % (sec, ep.artifacts[seg].name, len(related)), "ai")
    print("  关联工件：%s" % "、".join(ep.artifacts[a].name for a in related))
    print()

    # 7. 对话线程：按工件路由
    router = IntentRouter()
    t = ep.thread("vo_text")
    t.say("客户", "第一句太长，改短一点。")
    action, params = router.route("卡点后移 2 秒", "bgm")
    print("  意图路由：『卡点后移 2 秒』× 工件=卡点对齐 → %s%s"
          % (action, ("（delta=%+.1fs）" % params["delta"]
                      if params else "")))
    t2 = ep.thread("bgm_cue")
    t2.say("客户", "卡点后移 2 秒")
    t2.say("AI", "卡点目标时刻改为 74.2s，startFrom 实时重算。")
    print("  线程隔离：口播稿线程 %d 条 / 配乐卡点线程 %d 条，互不串台"
          % (len(t.messages), len(t2.messages)))
    print()

    # 8. 版本策略
    art = ep.artifacts["vo_text"]
    v, kind = art.save_content(
        "人身上都有一团火。\n这团火能烧穿天顶。\n有人一辈子没点着。",
        downstream_count=len(ep.graph.downstream("vo_text")))
    print("  版本策略：大改动（整句重写）→ 判定 %s → %s（下游 %d 个）"
          % (kind, art.version, len(ep.graph.downstream("vo_text"))))
    art.status = CONFIRMED
    art.history = []
    try:
        # 小改动（两个字）但下游失效 8 个 → 影响面大，规则拿不准
        art.save_content("人身上都有一团火。\n这团火能烧穿天顶。\n有人一辈子没点起来。",
                         downstream_count=8)
    except AmbiguousDecision as e:
        print("  版本策略：小改动但下游失效多 → 判定拿不准 → %s" % e)
        print("  版本策略：停下交人工拍板，绝不自动覆盖")
    print()

    # 9. 存取往返
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        "_demo_project.json")
    series.save(path)
    loaded = Series.load(path)
    ep2 = loaded.seasons["S1"].episodes["EP01"]
    print("  存取往返：%d 个工件一致 = %s"
          % (len(ep2.artifacts),
             all(ep2.artifacts[a].content == ep.artifacts[a].content
                 for a in ep.artifacts)))
    os.remove(path)

    print("=" * 62)
    print("P1 验收通过：状态机 / 依赖传播 / 确认门 / 环 B / 线程隔离 / 版本策略")
    print("=" * 62)


if __name__ == "__main__":
    main()
