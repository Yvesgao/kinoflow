# -*- coding: utf-8 -*-
"""KinoFlow 工作台本地服务（P3）：http.server 零依赖。

- GET  /                → workbench.html
- GET  /api/state       → 工件状态 / 对话线程 / 确认门 / 日志
- POST /api/action      → 对话与操作（chat/save/confirm/recalc/regen/pin）
- POST /api/pin         → 成片打点反查（环 B）

状态全部在 core 内核里；浏览器只渲染。重启即重置（原型阶段）。
用法：python ui/server.py  → 打开 http://127.0.0.1:8765
"""
import json
import os
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.artifact import Artifact, CONFIRMED, AmbiguousDecision
from core.graph import DependencyGraph
from core.gate import ConfirmGate
from core.thread import IntentRouter, Thread
from core.timeline import TimelineIndex
from core.project import Episode
from core.llm import LLMAdapter, LLMConfigError, LLMCallError, build_messages
from core.ledger import Ledger

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HTML = os.path.join(ROOT, "examples", "demo", "workbench.html")
PORT = 8765

SEED = [
    ("project", "项目名称", "meta", [], "v1",
     "魔道科普 · 第一集：火从哪里来"),
    ("topic", "选题", "text", [], "v2",
     "选题想法：从魔道内部视角讲修仙世界的能量逻辑。\nAI 调研结论：差异化在科普「火」如何决定境界；风险：避免影射现实宗教。"),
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

REPLY = {
    "edit_text": "「{name}」进入修改中，下游已标记需重算。直接在左侧改稿，点「保存修改」定版本——手改稿始终是事实源。",
    "regen_audio": "口播音已重新生成（云健 +6%，五段 DSP，−16 LUFS）。{n} 个下游需重算。",
    "regen_anim": "「{name}」已按新提示词重新生成。{n} 个下游需重算；其他动画段不受影响。",
    "regen_subs": "字幕已按配音时序重排，最小间隙 0.12s。{n} 个下游需重算。",
    "regen_cover": "头图已重新生成。头图在融合片之后，不影响成片本身。",
    "select_bgm": "已切换候选曲目。Content ID 曲目记得留下载页截图。",
    "move_cue": "卡点目标时刻已更新，startFrom 实时重算。点「应用到混音」生效。",
    "apply_mix": "混音曲线已应用：0.82 → duck 0.31 → 段六 −25% → 末尾淡出。{n} 个下游需重算。",
    "verify_bgm": "实测通过：峰值 0.823，无削波；RMS 曲线符合预期。",
    "play": "正在播放「{name}」。",
    "flag_issue": "请在成片时间轴上点出问题所在的秒数，我会反查到对应工件，你选一个改。",
    "change_voice": "音色已切换，点「生成 AI 语音」生效。",
    "change_camera": "运镜已更新，点「重新生成这段」生效。",
    "change_style": "风格已更新，点「重新生成这段」生效。",
    "edit_meta": "发稿物料在融合后才生成，左侧可直接改标题与描述。",
    "confirm": "「{name}」已确认并锁定。下游若仍标需重算，请重新生成。",
    "recalc": "已重算 {n} 个工件，全部回到已定，可以融合。",
    "ask_llm": "这条要求我记下了，但当前版本没有接 LLM，由你决定怎么处理——可以直接在左侧编辑。",
}

STATE_CHANGING = {"edit_text", "regen_audio", "regen_anim", "regen_subs",
                  "regen_cover", "select_bgm", "move_cue", "apply_mix"}


def build_episode(ep_id, title, topic_content, confirmed=True):
    """建一个集的工件树。选题+脚本确认后集即存在。"""
    ep = Episode(ep_id, title)
    for aid, name, kind, deps, ver, content in SEED:
        content = content if aid != "topic" else topic_content
        art = Artifact(aid, name, kind, deps, content, ver)
        art.status = CONFIRMED if confirmed else DRAFT
        art.history = []
        ep.add_artifact(art)
    # 种子历史版本：文件浏览器里能看到"重新生成"留下的旧版（最新在前）
    for aid, hist in (
        ("vo_text", [("v2", "人身上都有一团火。\n只是有人烧了一辈子，还是一根火柴。\n而有些人，能把这团火烧穿天顶。"),
                     ("v1", "人身上都有一团火，生下来就烧。")]),
        ("anim1", [("v3", "暗黑幻想，火星自人物掌心升起，固定镜头")]),
        ("topic", [("v1", "选题想法：讲修仙世界的能量逻辑。")]),
    ):
        art = ep.artifacts[aid]
        art.versions = [{"version": art.version, "content": art.content,
                        "ts": "2026-12-05T20:00:00", "status": art.status}] + \
                       [{"version": v, "content": c,
                         "ts": "2026-12-04T18:20:00", "status": CONFIRMED}
                        for v, c in hist]
    ep.timeline = TimelineIndex(
        [(0, 20, "anim1"), (20, 40, "anim2"), (40, 60, "anim3")],
        related_map={"default": ["vo_text", "vo_audio", "bgm_cue"]},
    )
    for aid in ep.artifacts:
        ep.thread(aid).say(
            "AI", "这是「%s」的独立对话。你在这里提的要求只作用于这个工件。"
            % ep.artifacts[aid].name)
    return ep


class Workbench:
    def __init__(self):
        # 项目管理器：系列 → 季 → 集。选题+脚本确认后集即存在。
        self.project_tree = {
            "series": "魔道科普",
            "season": "第一季",
            "episodes": [
                {"id": "EP01", "title": "火从哪里来",
                 "stage": "选题·脚本已定稿，口播稿 v3"},
                {"id": "EP02", "title": "火怎么分三六九等",
                 "stage": "选题·脚本已定稿，口播稿 v1"},
            ],
        }
        self.episodes = {
            "EP01": build_episode("EP01", "火从哪里来",
                                 "选题想法：从魔道内部视角讲修仙世界的能量逻辑。"
                                 "差异化：科普「火」如何决定境界。"),
            "EP02": build_episode("EP02", "火怎么分三六九等",
                                  "选题想法：修仙世界的火为什么有高下之分。"
                                  "差异化：从「资源」角度讲境界差异。"),
        }
        self.current = "EP01"
        self.router = IntentRouter()
        self.llm = LLMAdapter()
        self.ledger = Ledger()
        self.log = []

    @property
    def episode(self):
        return self.episodes[self.current]

    def switch_episode(self, ep_id):
        if ep_id not in self.episodes:
            return False
        self.current = ep_id
        self.log.append("切换到 %s · %s" % (ep_id,
                                          self.episodes[ep_id].title))
        return True

    # ---- 状态 ----
    def state(self, ep_id=None):
        if ep_id and self.switch_episode(ep_id):
            pass
        ep = self.episode
        arts = [{"id": a.id, "name": a.name, "kind": a.kind,
                 "status": a.status, "version": a.version,
                 "deps": a.deps}
                for a in self.episode.artifacts.values()]
        arts_by_id = {x["id"]: x for x in arts}
        for a in self.episode.artifacts.values():
            arts_by_id[a.id]["versions"] = [
                {"version": v["version"], "ts": v["ts"],
                 "status": v["status"],
                 "content": v["content"] if a.kind in ("text", "meta") else ""}
                for v in a.versions]
        threads = {aid: t.to_list()
                   for aid, t in self.episode.threads.items()}
        return {"artifacts": arts, "threads": threads,
                "gate": {"ok": ep.gate.can_merge(),
                         "reason": ep.gate.block_reason()},
                "project_version": self.project_version(),
                "log": self.log[-40:],
                "project": dict(self.project_tree,
                               current=self.current,
                               title=ep.title)}

    def project_version(self):
        """项目版本：主版本跟随融合片；小数点 = 融合前六工件（口播稿/口播音/
        动画×3/卡点）次版本的加权平均（等权），保留一位小数。"""
        merged = self.episode.artifacts.get("merged")
        major = 1
        if merged is not None:
            try:
                major = int(merged.version.lstrip("v"))
            except ValueError:
                major = 1
        minors = []
        for aid in ("vo_text", "vo_audio", "anim1", "anim2", "anim3", "bgm_cue"):
            art = self.episode.artifacts.get(aid)
            if art is None:
                continue
            parts = art.version.lstrip("v").split(".")
            try:
                minors.append(float(parts[1]) if len(parts) > 1 else 0.0)
            except ValueError:
                minors.append(0.0)
        minor = round(sum(minors) / len(minors), 1) if minors else 0.0
        return "v%d.%d" % (major, int(minor * 10))

    def _reply(self, action, artifact_id, params):
        name = self.episode.artifacts[artifact_id].name
        n = len(self.episode.graph.downstream(artifact_id))
        kwargs = {"name": name, "n": n}
        kwargs.update(params)
        return REPLY.get(action, "").format(**kwargs)

    def _mutate(self, artifact_id):
        """状态变更类动作：转修改中 + 失效下游。"""
        art = self.episode.artifacts[artifact_id]
        art.start_review()
        affected = self.episode.graph.invalidate(artifact_id, self.log)
        return len(affected)

    def do_action(self, body):
        kind = body.get("type")
        art_id = body.get("artifact")
        if art_id not in self.episode.artifacts:
            return 400, {"error": "未知工件：%s" % art_id}

        if kind == "chat":
            text = body.get("text", "")
            t = self.episode.thread(art_id)
            t.say("客户", text)
            action, params = self.router.route(text,
                                              self.episode.artifacts[art_id].kind)
            if action in ("confirm", "recalc"):
                return self._exec(action, art_id)
            if action in STATE_CHANGING:
                self._mutate(art_id)
            if action == "ask_llm":
                reply = self._llm_reply(text, art_id)
            else:
                reply = self._reply(action, art_id, params)
            t.say("AI", reply)
            self.log.append("%s 对话 → %s" % (art_id, action))
            return 200, self.state()

        if kind == "save":
            art = self.episode.artifacts[art_id]
            try:
                art.save_content(body.get("content", ""),
                                 downstream_count=len(
                                     self.episode.graph.downstream(art_id)))
            except AmbiguousDecision as e:
                return 409, {"error": str(e)}
            self._mutate(art_id)
            self.log.append("%s 内容已保存" % art_id)
            return 200, self.state()

        if kind == "confirm":
            return self._exec("confirm", art_id)

        if kind == "recalc":
            return self._exec("recalc", art_id)

        if kind == "regen":
            self._mutate(art_id)
            self.log.append("%s → 重生成" % art_id)
            return 200, self.state()

        return 400, {"error": "未知操作类型：%s" % kind}

    def _exec(self, action, art_id):
        if action == "confirm":
            try:
                self.episode.artifacts[art_id].confirm()
            except ValueError as e:
                return 409, {"error": str(e)}
            t = self.episode.thread(art_id)
            t.say("AI", self._reply("confirm", art_id, {}))
        else:  # recalc：全局动作，artifact 可为空
            done = self.episode.graph.recalc(self.log)
            if art_id in self.episode.artifacts:
                t = self.episode.thread(art_id)
                t.say("AI", self._reply("recalc", art_id, {"n": len(done)}))
            else:
                self.log.append("已重算 %d 个工件" % len(done))
        return 200, self.state()

    def _llm_reply(self, text, art_id):
        """规则未命中的创意请求 → 云端 LLM；未配置或失败都如实回报。"""
        art = self.episode.artifacts[art_id]
        try:
            out = self.llm.chat(build_messages(
                text, art.name, art.content))
        except (LLMConfigError, LLMCallError) as e:
            self.ledger.record("chat:%s" % art_id, 0, 0, 0.0,
                              False, note=str(e)[:120])
            self.log.append("LLM 调用失败：%s" % str(e)[:60])
            return "云端 LLM 不可用：%s。你可以直接在左侧手工修改。" % e
        self.ledger.record("chat:%s" % art_id, out["prompt_chars"],
                          out["completion_chars"], out["cost"], True)
        self.log.append("LLM 调用完成 · 费用 ¥%.4f" % out["cost"])
        return out["text"]

    def do_pin(self, body):
        sec = float(body.get("seconds", 0))
        seg = self.episode.timeline.locate(sec)
        related = self.episode.timeline.related(sec)
        self.log.append("成片打点 %.1fs → 反查 %d 个工件" % (sec, len(related)))
        return 200, {"seconds": sec,
                     "segment": seg,
                     "related": related,
                     "names": [self.episode.artifacts[a].name for a in related]}


class Handler(BaseHTTPRequestHandler):
    bench = Workbench()  # 单例状态

    def log_message(self, fmt, *args):
        pass  # 不刷访问日志

    def _send(self, code, payload):
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path.startswith("/api/state"):
            from urllib.parse import urlparse, parse_qs
            q = parse_qs(urlparse(self.path).query)
            ep = q.get("episode", [None])[0]
            self._send(200, self.bench.state(ep))
            return
        if self.path in ("/", "/workbench.html"):
            with open(HTML, "rb") as f:
                data = f.read()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        self._send(404, {"error": "not found"})

    def do_POST(self):
        if self.path != "/api/action":
            self._send(404, {"error": "not found"})
            return
        length = int(self.headers.get("Content-Length", 0))
        try:
            body = json.loads(self.rfile.read(length).decode("utf-8"))
        except Exception as e:
            self._send(400, {"error": "请求体解析失败：%s" % e})
            return
        ep = body.get("episode")
        if body.get("type") == "pin":
            code, payload = self.bench.do_pin(body)
        else:
            code, payload = self.bench.do_action(body)
        self._send(code, payload)


def main():
    server = HTTPServer(("127.0.0.1", PORT), Handler)
    print("KinoFlow 工作台：http://127.0.0.1:%d  （Ctrl+C 退出）" % PORT)
    server.serve_forever()


if __name__ == "__main__":
    main()
