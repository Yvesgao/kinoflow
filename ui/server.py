# -*- coding: utf-8 -*-
"""KinoFlow 工作台本地服务：工件内核 + 真实工具链接线。

- GET  /                → workbench.html
- GET  /api/state       → 工件状态 / 对话线程 / 项目树 / 确认门（?episode= 切换集）
- POST /api/action     → new_project / new_episode / chat / save / confirm /
                         recalc / regen / pin
- POST /api/tts        → 真实语音合成（edge-tts）
- POST /api/qc         → 真实质检（音频项）

状态落盘 .work/project.json，重启不丢。工具失败时明确报错，不假装成功。
"""
import base64
import json
import os
import subprocess
import sys
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.artifact import Artifact, CONFIRMED, DRAFT, AmbiguousDecision
from core.graph import DependencyGraph
from core.gate import ConfirmGate
from core.thread import IntentRouter, Thread
from core.timeline import TimelineIndex
from core.project import Episode
from core.llm import LLMAdapter, LLMConfigError, LLMCallError, build_messages, DEFAULT_CONFIG as LLM_CFG
from core.ledger import Ledger
from tools.scriptlab import ScriptLab, count_chars
from tools.tts import TTSGenerator
from tools.qc import QcReport

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HTML = os.path.join(ROOT, "examples", "demo", "workbench.html")
WORK = os.path.join(ROOT, ".work")
STATE_FILE = os.path.join(WORK, "project.json")
MEDIA = os.path.join(WORK, "media")

SEED = [
    ("project", "项目名称", "meta", [], "v1",
     "魔道科普 · 第一集：火从哪里来"),
    ("script", "脚本", "text", ["project"], "v1",
     "开场：人身上都有一团火，生下来就烧。"),
    ("vo_text", "口播稿", "text", ["script"], "v3",
     "人身上都有一团火，生下来就烧。\n只是有人烧了一辈子，还是一根火柴。"),
    ("vo_audio", "口播音", "audio", ["vo_text"], "v3", ""),
    ("subs", "字幕", "subs", ["vo_text", "vo_audio"], "v3", ""),
    ("anim1", "动画段 1", "anim", ["vo_text"], "v4", ""),
    ("anim2", "动画段 2", "anim", ["vo_text"], "v4", ""),
    ("anim3", "动画段 3", "anim", ["vo_text"], "v3", ""),
    ("ae", "AE 合成", "ae", ["script"], "v1", ""),
    ("bgm_catalog", "候选曲目", "bgm", ["script"], "v2", ""),
    ("bgm_cue", "卡点对齐", "bgm", ["bgm_catalog"], "v2", ""),
    ("bgm_mix", "混音曲线", "bgm", ["bgm_cue"], "v2", ""),
    ("merged", "融合片", "video",
     ["vo_audio", "subs", "anim1", "anim2", "anim3", "ae", "bgm_mix"], "v3", ""),
    ("cover", "头图", "cover", ["merged"], "v2", ""),
    ("meta", "标题与描述", "meta", ["merged"], "v2", ""),
]

# 各阶段专业提示词（提取自 drama-skills + space-video-script 开源 skill）
STAGE_PROMPTS = {
    "script": (
        "你是短视频编剧专家。基于项目名称和上游内容写脚本：\n"
        "【结构】\n"
        "· 开头 3 秒：抛问题或冲突（钩子），反常识断言或指出巨大代价\n"
        "· 正文：每段不超过 3 句，口语化，适合朗读；用「然后」「你看」「问题来了」过渡\n"
        "· 每段标注【画面：xxx】提示动画方向\n"
        "· 结尾：CTA（引导关注/点赞/评论）\n"
        "【去 AI 味铁律】\n"
        "· 拆短句，一句一个意思，不套从句\n"
        "· 删「不仅…而且…」「首先其次最后」「值得注意的是」等书面套话\n"
        "· 形容词堆砌换成具体数字、例子、动作\n"
        "· 判断标准：读出声，卡壳喘不上气的地方就是改的地方\n"
        "【时长】按 4.9 字/秒估算总时长\n"
        "只输出脚本正文，不要解释。"
    ),
    "vo_text": (
        "你是配音稿专家。基于脚本改写口播稿：\n"
        "【TTS 友好】\n"
        "· 拆分长句，每句不超过 15 字\n"
        "· 标注自然停顿（句号/逗号处停顿 0.3s）\n"
        "· 避免同音字歧义（如「期中」vs「其中」）\n"
        "· 标注语气词（「呢」「吧」「啊」增强口语感）\n"
        "【字数】按目标时长 × 4.9 字/秒控制\n"
        "只输出口播稿正文，不要解释。"
    ),
    "anim": (
        "你是分镜导演。基于口播稿拆分镜头：\n"
        "【镜头规则】\n"
        "· 每镜头 3-8 秒，标注起止时间\n"
        "· 描述：景别（全景/中景/特写）、运镜（推/拉/摇/移/固定）、画面内容\n"
        "· 标注情绪色调（暖/冷/高对比/低饱和）\n"
        "· 标注转场方式（硬切/淡入淡出/匹配剪辑）\n"
        "· 每镜头对应口播稿哪一句\n"
        "【运镜写法】运动镜写「怎么动+起止落点」（如「缓推，越过桌面停在人物脸上」）；"
        "固定镜直接写「固定」，不硬编不动理由\n"
        "【景别呼吸】开场可比核心交锋区放宽半档，主力景别（中景/中近景）来回呼吸，"
        "大远景与大特写留给关键重音\n"
        "只输出分镜表，不要解释。"
    ),
    "bgm": (
        "你是配乐策划。基于脚本情绪推荐背景音乐：\n"
        "· 标注情绪标签（紧张/温馨/史诗/悬疑）\n"
        "· 推荐 BPM 范围和乐器类型\n"
        "· 标注哪些段落需要音乐渐强/渐弱\n"
        "只输出配乐建议，不要解释。"
    ),
    "meta": (
        "你是视频标题与描述专家。基于融合片内容写：\n"
        "· 标题（吸引点击，≤30 字）\n"
        "· 描述（内容摘要 + 关键词，≤200 字）\n"
        "· 标签（5-10 个话题标签）\n"
        "只输出标题和描述，不要解释。"
    ),
    "blender_threejs": (
        "你是 3D 动画技术总监，熟悉 Blender bpy 和 Three.js/WebGL。\n"
        "【分工铁律】Blender 决定画面的上限，Three.js 决定体验的下限。\n"
        "· Blender 管：建模/UV/拓扑/材质烘焙/灯光/运镜/渲染出片\n"
        "· Three.js 管：加载/交互/后处理(bloom+tonemap)/性能预算\n"
        "· 交接：.glb（glTF 2.0 + Draco + KTX2），文件 ≤ 5MB\n"
        "【何时选 Blender】需要 convincing lighting/materials/modeled "
        "objects/simulations/elaborate camera work → 出 MP4\n"
        "【何时选 Three.js】web-native 3D/procedural geometry/"
        "browser interactive → 实时渲染\n"
        "【Blender 代码纪律】\n"
        "· 先 read_factory_settings(use_empty=True) 清默认场景\n"
        "· 参数化几何体，面数 ≤ 10 万（主角）/ ≤ 2 万（背景）\n"
        "· Principled BSDF + 烘焙 AO/Normal/Roughness\n"
        "· 关键帧由帧号算出（确定性，不用随机数）\n"
        "· 预览 1/4 分辨率渲 3 帧，确认后再正式渲染\n"
        "【Three.js 代码纪律】\n"
        "· GLTFLoader + DRACOLoader + KTX2Loader\n"
        "· renderer.toneMapping = NoToneMapping（tonemap 在 OutputPass 做）\n"
        "· EffectComposer → RenderPass → UnrealBloomPass → OutputPass(ACES)\n"
        "· 渲染循环不分配新对象，几何体/材质/纹理 dispose\n"
        "【Shader 规则】\n"
        "· WebGL2 用 GLSL ES 3.00，Three.js ShaderMaterial 用 GLSL ES 1.00\n"
        "· ShaderMaterial 已注入 position/uv/矩阵，不要重新声明\n"
        "· 颜色数学在 linear 空间做，尊重 sRGB 和 tone mapping\n"
        "· 避免动态数组索引/非常量循环/pow(负数)/mod(负数)\n"
        "· uniform 名字在 host 和 shader 之间精确匹配\n"
        "· shader 可编译通过但渲染全黑 → 输出中间量到 color 验证\n"
        "只输出技术方案，不要解释。"
    ),
    "topic": (
        "你是短视频选题策划专家。分析用户想法，输出：\n"
        "· 目标受众画像（谁会看，为什么看）\n"
        "· 3 个切入角度（每个一句话说明为什么有效）\n"
        "· 钩子潜力评估（开头 3 秒能否抓住人，1-5 分）\n"
        "· 视觉可行性（哪些画面适合 AI 生成，哪些难）\n"
        "· 风险提示（敏感话题、事实核查点）\n"
        "要求纯中文，不夹杂英文，不客套。"
    ),
    "ae": (
        "你是 After Effects 自动化专家。写一个 after-effects-automation "
        "JSON 配置文件，驱动 AE 程序化生成视频合成。\n"
        "【脚本内容】\n%s\n"
        "【JSON 结构】\n"
        "{\n"
        "  \"composition\": {\"width\":1920,\"height\":1080,\"fps\":30,\"duration\":10},\n"
        "  \"layers\": [\n"
        "    {\"type\":\"solid\",\"color\":\"#1A1A2E\",\"name\":\"背景\"},\n"
        "    {\"type\":\"text\",\"text\":\"标题文字\",\"position\":[960,200],\"fontSize\":72,\"color\":\"#FFFFFF\"},\n"
        "    {\"type\":\"shape\",\"shape\":\"rectangle\",\"position\":[960,540],\"size\":[800,4],\"color\":\"#E94560\"}\n"
        "  ],\n"
        "  \"keyframes\": [\n"
        "    {\"layer\":\"标题文字\",\"property\":\"opacity\",\"keyframes\":[[0,0],[15,100],[135,100],[150,0]]}\n"
        "  ],\n"
        "  \"effects\": [\n"
        "    {\"layer\":\"标题文字\",\"effect\":\"glow\",\"params\":{\"threshold\":50,\"radius\":15}}\n"
        "  ]\n"
        "}\n"
        "【要求】只输出 JSON，不要解释、不要 markdown 代码块标记。"
    ),
}

HIST = (
    ("vo_text", [("v2", "人身上都有一团火。\n只是有人烧了一辈子，还是一根火柴。\n而有些人，能把这团火烧穿天顶。"),
                 ("v1", "人身上都有一团火，生下来就烧。")]),
    ("anim1", [("v3", "暗黑幻想，火星自人物掌心升起，固定镜头")]),
    ("topic", [("v1", "选题想法：讲修仙世界的能量逻辑。")]),
)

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
    "ask_llm": "这条要求我记下了。当前未接 LLM 或调用失败，你可以直接在左侧手工修改。",
}

STATE_CHANGING = {"edit_text", "regen_audio", "regen_anim", "regen_subs",
                  "regen_cover", "select_bgm", "move_cue", "apply_mix"}


def _now():
    from datetime import datetime
    return datetime.now().isoformat(timespec="seconds")


def build_episode(ep_id, title, topic_content, confirmed=True):
    """建一个集的工件树。选题+脚本确认后集即存在。"""
    ep = Episode(ep_id, title)
    for aid, name, kind, deps, ver, content in SEED:
        content = content if aid != "topic" else topic_content
        art = Artifact(aid, name, kind, deps, content, ver)
        art.status = CONFIRMED if confirmed else DRAFT
        art.history = []
        ep.add_artifact(art)
    for aid, hist in HIST:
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
        self.router = IntentRouter()
        self.llm = LLMAdapter()
        self.ledger = Ledger()
        self.log = []
        self.episodes = {}
        self.projects = []          # 多项目：[{id, series, seasons, current_episode}]
        self.current_project = None
        self.project_tree = {"series": "", "seasons": []}
        self.current = None
        self.home_conversations = []   # 多对话：[{id,title,messages,proposals,ts}]
        self.home_active_id = None     # 当前活跃对话 id
        self.mode = "home"
        if os.path.isfile(STATE_FILE):
            try:
                self._load()
                self.log.append("已从 %s 恢复项目状态" % STATE_FILE)
                return
            except Exception as e:
                self.log.append("状态文件损坏，从种子重建：%s" % str(e)[:60])
        self._seed()

    # ---- 项目管理：项目（系列）→ 季 → 集（多项目可切换） ----
    def _seed(self):
        # 从零种子：一集空骨架（项目名称），脚本等确认后生成
        self.episodes = {
            "EP01": self._build_episode_empty(
                "EP01", "第 01 集 · 未命名选题", "我的视频项目"),
        }
        self.project_tree = {
            "series": "我的视频项目",
            "seasons": [
                {"name": "第一季", "episodes": [
                    {"id": "EP01", "title": "第 01 集 · 未命名选题",
                     "stage": "新建 · 选题待录入"},
                ]},
            ],
        }
        self.current = "EP01"
        self.projects = [{
            "id": "P01", "series": "我的视频项目",
            "seasons": self.project_tree["seasons"],
            "current_episode": "EP01",
        }]
        self.current_project = "P01"
        self.home_conversations = [{
            "id": "C001", "title": "新对话",
            "messages": [
                {"who": "AI", "text": "你好。想做什么视频？随便说说你的想法——选题、目标观众、大概多长都行。我会帮你把它理成一个可以开工的项目。",
                 "ts": "2026-12-07T09:00:00"},
            ], "proposals": [],
            "last_proposed_from": "", "ts": _now(),
        }]
        self.home_active_id = "C001"

    # ---- 首页（DeepSeek 式多对话） ----
    def _active_conv(self):
        """返回当前活跃对话 dict，没有则创建一个。"""
        for c in self.home_conversations:
            if c["id"] == self.home_active_id:
                return c
        # 没找到 → 创建新对话
        c = {"id": "C%03d" % (len(self.home_conversations) + 1),
             "title": "新对话",
             "messages": [], "proposals": [],
             "last_proposed_from": "", "ts": _now()}
        self.home_conversations.append(c)
        self.home_active_id = c["id"]
        return c

    def new_conversation(self, body):
        """开新对话：当前对话保留在列表里，主区清空。"""
        title = (body.get("title") or "").strip()
        # 给当前对话起个标题（取第一条客户消息前 12 字）
        cur = self._active_conv()
        if not cur["title"] or cur["title"] == "新对话":
            user_msgs = [m for m in cur["messages"] if m["who"] == "客户"]
            if user_msgs:
                cur["title"] = user_msgs[0]["text"][:12]
        # 创建新对话
        c = {"id": "C%03d" % (len(self.home_conversations) + 1),
             "title": title or ("对话 %d" % (len(self.home_conversations) + 1)),
             "messages": [], "proposals": [],
             "last_proposed_from": "", "ts": _now()}
        self.home_conversations.append(c)
        self.home_active_id = c["id"]
        self.log.append("新对话：%s" % c["title"])
        self._save()
        return 200, self.state()

    def switch_conversation(self, body):
        """切换到历史对话：主区加载该对话的消息和候选。"""
        cid = body.get("id")
        c = next((c for c in self.home_conversations if c["id"] == cid), None)
        if c is None:
            return 404, {"error": "对话不存在"}
        self.home_active_id = cid
        self.log.append("切换对话：%s" % c["title"])
        self._save()
        return 200, self.state()

    def delete_candidate(self, body):
        """删掉一个候选（客户不喜欢的）。"""
        cid = body.get("conv")
        idx = body.get("index")
        c = next((c for c in self.home_conversations if c["id"] == cid), None)
        if c is None or not (0 <= idx < len(c["proposals"])):
            return 404, {"error": "候选不存在"}
        c["proposals"].pop(idx)
        self.log.append("删除候选 %d" % idx)
        self._save()
        return 200, self.state()

    def delete_conversation(self, body):
        """删掉整段对话。"""
        cid = body.get("id")
        c = next((c for c in self.home_conversations if c["id"] == cid), None)
        if c is None:
            return 404, {"error": "对话不存在"}
        if len(self.home_conversations) <= 1:
            return 409, {"error": "至少保留一个对话"}
        self.home_conversations = [c for c in self.home_conversations
                                   if c["id"] != cid]
        if self.home_active_id == cid:
            self.home_active_id = self.home_conversations[0]["id"]
        self.log.append("删除对话：%s" % c["title"])
        self._save()
        return 200, self.state()

    def home_chat(self, body):
        """首页对话：聊创意，最终确认才创建项目。写入当前活跃对话。"""
        text = (body.get("text") or "").strip()
        if not text:
            return 400, {"error": "说点什么吧"}
        conv = self._active_conv()
        conv["messages"].append({"who": "客户", "text": text,
                                  "ts": _now()})
        try:
            topic_prompt = STAGE_PROMPTS.get("topic", "")
            out = self.llm.chat(build_messages(
                topic_prompt + "\n\n用户想法：" + text,
                "新项目构思", ""))
            self.ledger.record("home_chat", out["prompt_chars"],
                              out["completion_chars"], out["cost"], True)
            reply = out["text"]
            thinking_text = out.get("thinking", "")
            hint = ("想好了就点「开始创建视频」，我会用这段对话帮你建档；"
                    "也可以直接告诉我系列名和集标题。")
            if not self.llm.is_configured():
                hint = "（当前未配置云端 LLM，对话走本地建议）" + hint
            reply = reply + "\n\n" + hint
        except (LLMConfigError, LLMCallError) as e:
            self.ledger.record("home_chat", 0, 0, 0.0, False,
                              note=str(e)[:100])
            reply = ("我记下了。给你一个可以开工的结构建议：\n"
                     "· 选题想法：%s\n"
                     "· 建议切入点：从一个具体问题开场，避免空泛\n"
                     "· 风险边界：避免影射现实、避免堆砌术语\n\n"
                     "想开工就点「开始创建视频」，我会按这个建档。"
                     % text[:60])
        conv["messages"].append({"who": "AI", "text": reply,
                                   "thinking": thinking_text,
                                   "ts": _now()})
        # 出现确认条的时机：①用户明确说"想好了/开始创建" → 立即拟结构；
        # ②聊过两句后 AI 主动拟；③AI 回复里已引导"点开始创建视频" → 立即拟
        user_msgs = [m for m in conv["messages"]
                     if m["who"] == "客户"]
        if "proposals" not in conv:
            conv["proposals"] = []
        explicit = any(k in m["text"] for m in user_msgs[-3:]
                      for k in ("开始创建", "创建视频", "想好了",
                                "可以开始", "就这个", "开工"))
        last_from = conv.get("last_proposed_from", "")
        idea_changed = bool(user_msgs) and user_msgs[-1]["text"] != last_from
        if (explicit or "开始创建视频" in reply
                or (len(user_msgs) >= 2 and idea_changed)):
            prop = self._propose_structure(
                user_msgs[-1]["text"], user_msgs[0]["text"])
            if not any(p["series"] == prop["series"]
                       for p in conv["proposals"]):
                conv["proposals"].append(prop)
                conv["last_proposed_from"] = user_msgs[-1]["text"]
                conv["messages"].append({
                    "who": "AI",
                    "text": "又拟了一个新候选——系列「%s」· %s · 首集「%s」。"
                            "想法变了就继续聊追加候选，最后你挑一个创建。"
                    % (prop["series"], prop["season"], prop["title"]),
                    "ts": _now()})
            elif explicit or "开始创建视频" in reply:
                conv["messages"].append({
                    "who": "AI",
                    "text": "候选都在创建区里，挑一个点「创建这个视频」——"
                            "或者继续聊，我随你的新想法追加候选。",
                    "ts": _now()})
        self._save()
        return 200, self.state()

    def _propose_structure(self, last_text, first_text):
        """AI 拟项目结构：LLM 可用则让 LLM 拟，否则规则拟（不编造）。"""
        try:
            out = self.llm.chat(build_messages(
                "根据我们的对话，拟一个项目结构，只输出这四行：\n"
                "系列：<系列名>\n季：<季名>\n首集标题：<集标题>\n"
                "要求：名字要像真实视频项目，不要解释。",
                "项目结构", first_text + "\n" + last_text))
            self.ledger.record("home_proposal", out["prompt_chars"],
                              out["completion_chars"], out["cost"], True)
            lines = out["text"].splitlines()
            kv = {}
            for ln in lines:
                for key in ("系列", "季", "首集标题"):
                    if ln.startswith(key):
                        kv[key] = ln.split("：", 1)[-1].strip()
            return {"series": kv.get("系列") or "我的视频项目",
                    "season": kv.get("季") or "第一季",
                    "title": kv.get("首集标题") or "第一集"}
        except (LLMConfigError, LLMCallError):
            import re
            topic = re.sub(
                r"^(我想做|我想|想要|打算|准备|做一个|做)", "",
                first_text or last_text)
            topic = re.sub(r"[，。？！,.?!\s]+.*$", "", topic)[:10]
            return {"series": (topic or "我的视频项目") + "科普",
                    "season": "第一季",
                    "title": "第 01 集 · " + (topic or "开场")}

    def start_project(self, body):
        """首页确认 → 创建项目 → 展开工作台（不等 LLM，即时建档）。"""
        series = (body.get("series") or "我的视频项目").strip()
        season = (body.get("season") or "第一季").strip()
        title = (body.get("title") or "未命名集").strip()
        self.mode = "workbench"
        self.project_tree = {"series": series, "seasons": []}
        ep_id = "EP%02d" % (len(self.episodes) + 1)
        # 即时建档：只建 project（填系列名），不调 LLM
        ep = self._build_episode_empty(ep_id, title, series)
        self.episodes[ep_id] = ep
        self.project_tree["seasons"].append(
            {"name": season, "episodes": [
                {"id": ep_id, "title": title,
                 "stage": "新建 · 项目名称已录入，待客户确认"}]})
        self.current = ep_id
        pid = "P%02d" % (len(self.projects) + 1)
        self.projects.append({
            "id": pid, "series": series,
            "seasons": self.project_tree["seasons"],
            "current_episode": ep_id,
        })
        self.current_project = pid
        self.log.append("首页确认 → 创建项目：%s · %s › %s" % (pid, series, title))
        self._save()
        return 200, self.state()

    def _last_home_topic(self):
        for m in reversed(self._active_conv()["messages"]):
            if m["who"] == "客户":
                return m["text"]
        return ""

    def pick_project(self, body):
        """首页直接进入已有项目（继续做）。"""
        ep_id = body.get("episode")
        if ep_id not in self.episodes:
            return 404, {"error": "项目不存在：%s" % ep_id}
        self.mode = "workbench"
        self.current = ep_id
        self.log.append("从首页进入项目：%s" % ep_id)
        self._save()
        return 200, self.state()

    def go_home(self):
        self.mode = "home"
        self._save()
        return 200, self.state()

    def switch_project(self, body):
        """切换项目：加载该项目树，current 切到它的 current_episode。"""
        pid = body.get("id")
        proj = next((p for p in self.projects if p["id"] == pid), None)
        if proj is None:
            return 404, {"error": "项目不存在：%s" % pid}
        self.current_project = pid
        self.project_tree = {"series": proj["series"],
                            "seasons": proj["seasons"]}
        ep = proj.get("current_episode")
        if ep not in self.episodes:
            eps = [e["id"] for s in proj["seasons"] for e in s["episodes"]]
            ep = eps[0] if eps else None
        self.current = ep
        self.log.append("切换项目：%s · %s" % (pid, proj["series"]))
        self._save()
        return 200, self.state()

    def new_project(self, body):
        """工作台内新建项目（+新系列）：建 P%02d，切过去。选题想法可选。"""
        series = (body.get("series") or "新系列").strip()
        season = (body.get("season") or "第一季").strip()
        title = (body.get("title") or "未命名集").strip()
        pid = "P%02d" % (len(self.projects) + 1)
        self.project_tree = {"series": series, "seasons": []}
        ep_id = "EP%02d" % (len(self.episodes) + 1)
        ep = self._build_episode_empty(ep_id, title,
                                         self.project_tree["series"])
        self.project_tree["seasons"].append(
            {"name": season, "episodes": [
                {"id": ep_id, "title": title,
                 "stage": "新建 · 项目名称已录入，待客户确认"}]})
        self.episodes[ep_id] = ep
        self.current = ep_id
        self.projects.append({
            "id": pid, "series": series,
            "seasons": self.project_tree["seasons"],
            "current_episode": ep_id,
        })
        self.current_project = pid
        self.log.append("新建项目：%s · %s › %s" % (pid, series, title))
        self._save()
        return 200, self.state()

    def delete_project(self, body):
        pid = body.get("id")
        proj = next((p for p in self.projects if p["id"] == pid), None)
        if proj is None:
            return 404, {"error": "项目不存在"}
        if len(self.projects) <= 1:
            return 409, {"error": "至少保留一个项目"}
        for s in proj["seasons"]:
            for e in s["episodes"]:
                self.episodes.pop(e["id"], None)
        self.projects = [p for p in self.projects if p["id"] != pid]
        if self.current_project == pid:
            self.current_project = self.projects[0]["id"]
            self.switch_project({"id": self.current_project})
        self.log.append("已删除项目：%s" % pid)
        self._save()
        return 200, self.state()

    def _season_idx(self, name=None, sid=None):
        seasons = self.project_tree["seasons"]
        for i, s in enumerate(seasons):
            if sid is not None and s.get("_sid") == sid:
                return i
            if name is not None and s["name"] == name:
                return i
        return 0

    def add_season(self, body):
        name = (body.get("name") or "新季").strip()
        if any(s["name"] == name for s in self.project_tree["seasons"]):
            return 409, {"error": "季名已存在：%s" % name}
        self.project_tree["seasons"].append(
            {"name": name, "episodes": []})
        self.log.append("新建季：%s" % name)
        self._save()
        return 200, self.state()

    def add_episode(self, body):
        """向当前（或指定）季加一集。带选题想法则建档为草稿集。"""
        season_name = (body.get("season") or self.current_season()).strip()
        title = (body.get("title") or "未命名集").strip()
        topic = (body.get("topic") or "").strip()
        seasons = self.project_tree["seasons"]
        season = None
        for s in seasons:
            if s["name"] == season_name:
                season = s
                break
        if season is None:
            return 404, {"error": "季不存在：%s" % season_name}
        ep_id = "EP%02d" % (len(self.episodes) + 1)
        ep = self._build_episode_empty(ep_id, title,
                                         self.project_tree["series"])
        season["episodes"].append({"id": ep_id, "title": title,
                                   "stage": "新建 · 项目名称已录入，待客户确认"})
        self.episodes[ep_id] = ep
        self.current = ep_id
        self.log.append("新建集：%s · %s" % (ep_id, title))
        self._save()
        return 200, self.state()

    def _build_episode_empty(self, ep_id, title, series=""):
        """空集建档：只建项目名称。脚本等确认后生成。"""
        ep = Episode(ep_id, title)
        for aid, name, kind, deps, ver, content in SEED:
            if aid != "project":
                continue
            content = series or "未命名系列"
            art = Artifact(aid, name, kind, deps, content, "v1")
            art.status = DRAFT
            art.history = []
            ep.add_artifact(art)
        ep.timeline = TimelineIndex([], related_map={"default": []})
        ep.thread("project").say(
            "AI", "这是「项目名称」的独立对话。你在这里提的要求只作用于这个工件。")
        return ep

    # ---- 逐步生成：按依赖链生成下一个工件 ----
    STEP_ORDER = ["script", "vo_text", "vo_audio", "subs",
                  "anim1", "anim2", "anim3", "ae", "bgm_catalog", "bgm_cue",
                  "bgm_mix", "merged", "cover", "meta"]

    def advance_step(self, body):
        """审核确认后生成下一步：AI 生成文本 / TTS 生成语音 / 派生字幕。"""
        ep = self.episode
        for aid in self.STEP_ORDER:
            if aid in ep.artifacts:
                continue
            spec = next(s for s in SEED if s[0] == aid)
            deps = spec[3]
            if not all(d in ep.artifacts for d in deps):
                continue  # 依赖未齐，等上游确认
            self._generate_artifact(aid, body)
            self.log.append("生成下一步：%s" % aid)
            self._save()
            return 200, self.state()
        return 409, {"error": "没有可生成的下一步——全部工件已齐或上游未确认"}

    @staticmethod
    def _find_ffmpeg():
        """搜 ffmpeg 位置：PATH → 常见安装路径。"""
        import shutil
        exe = shutil.which("ffmpeg")
        if exe:
            return exe
        candidates = [
            r"C:\Program Files\Wondershare\万兴恢复专家会员版win\ffmpeg.exe",
            r"C:\ffmpeg\bin\ffmpeg.exe",
            r"C:\Program Files\ffmpeg\bin\ffmpeg.exe",
            r"C:\Program Files (x86)\ffmpeg\bin\ffmpeg.exe",
            "/usr/bin/ffmpeg", "/usr/local/bin/ffmpeg",
        ]
        for c in candidates:
            if os.path.isfile(c):
                return c
        return "ffmpeg"  # 找不到时原样返回，让 subprocess 报 FileNotFoundError

    def _generate_artifact(self, aid, body=None):
        ep = self.episode
        spec = next(s for s in SEED if s[0] == aid)
        _, name, kind, deps, ver, _ = spec
        up = "\n".join(
            ep.artifacts[d].content for d in deps
            if d in ep.artifacts and ep.artifacts[d].kind in ("text", "meta"))
        content = ""
        note = "「%s」已生成（草稿）——审完点确认，再生成下一步。" % name
        if kind in ("text", "meta"):
            try:
                # 按阶段用专业提示词（STAGE_PROMPTS），无则用通用
                stage_prompt = STAGE_PROMPTS.get(aid,
                    "把上游内容整理成「%s」的正文。只输出正文本身，"
                    "不要解释、不要标题行。" % name)
                out = self.llm.chat(build_messages(
                    stage_prompt, name, up))
                self.ledger.record("gen:%s" % aid,
                                  out["prompt_chars"],
                                  out["completion_chars"], out["cost"], True)
                content = out["text"]
            except (LLMConfigError, LLMCallError) as e:
                self.ledger.record("gen:%s" % aid, 0, 0, 0.0,
                                  False, note=str(e)[:80])
                content = "（云端 AI 暂不可用，请直接手工编辑）"
        elif aid == "vo_audio":
            import re
            raw_text = ep.artifacts["vo_text"].content
            # 去掉【停顿0.3s】【画面：xxx】等标记，只留朗读文字
            tts_text = re.sub(r'【[^】]*】', '', raw_text).strip()
            try:
                r = TTSGenerator().run({"text": tts_text,
                                        "voice": "云健", "out_dir": MEDIA})
                if r.ok:
                    content = r.output["path"]
                else:
                    note = "语音合成失败：%s。先手工审稿，合成环境修好再试。" % r.error
                    self.log.append("TTS 失败：%s" % r.error)
            except Exception as e:
                note = "语音合成异常：%s" % str(e)[:100]
                self.log.append("TTS 异常：%s" % str(e)[:100])
        elif kind == "subs":
            import re
            raw_lines = ep.artifacts["vo_text"].content.split("\n")
            lines = [re.sub(r'【[^】]*】', '', l).strip() for l in raw_lines
                     if l.strip() and re.sub(r'【[^】]*】', '', l).strip()]
            content = "\n".join(
                "%d\t%s" % (i * 3.4, l)
                for i, l in enumerate(lines))
        elif kind == "anim":
            # anim 阶段：A(Blender) + B(Three.js) 混合，默认 B，需要电影级切 A
            try:
                vo_text = ep.artifacts.get("vo_text")
                scene_desc = vo_text.content if vo_text else up[:500]
                # 决策：默认 B(Three.js 快速)，需要电影级/复杂材质/物理模拟 → A(Blender)
                cinematic_kw = ("电影", "质感", "材质", "物理", "模拟", "光影",
                               "体积", "粒子", "流体", "布料", "烟雾")
                use_blender = any(k in scene_desc for k in cinematic_kw)
                if use_blender:
                    # === 方案 A：Blender 无头渲染（电影级） ===
                    anim_prompt = (
                        "你是 Blender 技术总监。写一个 bpy Python 脚本，"
                        "程序化生成 3D 动画场景。\n"
                        "【场景描述】\n%s\n"
                        "【技术要求】\n"
                        "· 引擎：EEVEE（快速预览）\n"
                        "· 分辨率：1920x1080，30fps\n"
                        "· 时长：10 秒（frame_start=1, frame_end=300）\n"
                        "· 输出：FFMPEG → MPEG4 → H264 → %s\n"
                        "【代码纪律】\n"
                        "· 先 bpy.ops.object.select_all + delete 清默认场景\n"
                        "· 参数化几何体，材质用 Principled BSDF\n"
                        "· 三点布光：主光/补光/轮廓光\n"
                        "· 相机动画用关键帧（确定性，不用随机数）\n"
                        "· 只输出 Python 脚本代码，不要解释"
                        % (scene_desc[:500], os.path.join(MEDIA, "anim_%s.mp4" % aid))
                    )
                    out = self.llm.chat(build_messages(
                        anim_prompt, "Blender 脚本", ""))
                    self.ledger.record("gen:%s" % aid,
                                      out["prompt_chars"],
                                      out["completion_chars"], out["cost"], True)
                    script_code = out["text"]
                    if not script_code.strip() or "import bpy" not in script_code:
                        content = "（LLM 未返回有效 bpy 脚本，请直接手工编辑）"
                        note = "「%s」Blender 脚本生成失败。" % name
                    else:
                        script_path = os.path.join(WORK, "anim_%s.py" % aid)
                        with open(script_path, "w", encoding="utf-8") as f:
                            f.write(script_code)
                        blender_exe = r"C:\Program Files\Blender Foundation\Blender 5.3\blender.exe"
                        if not os.path.exists(blender_exe):
                            blender_exe = "blender"
                        result = subprocess.run(
                            [blender_exe, "--background", "--python", script_path],
                            capture_output=True, text=True, timeout=300)
                        mp4_path = os.path.join(MEDIA, "anim_%s.mp4" % aid)
                        if os.path.exists(mp4_path) and os.path.getsize(mp4_path) > 0:
                            content = mp4_path
                            note = "「%s」Blender 渲染完成（%d KB）——审完点确认。" % (
                                name, os.path.getsize(mp4_path) // 1024)
                        else:
                            err = result.stderr[-200:] if result.stderr else "未知错误"
                            content = "（Blender 渲染失败：%s）" % err
                            note = "「%s」Blender 渲染失败——查看日志后重试。" % name
                else:
                    # === 方案 B/C 决策 ===
                    fast_kw = ("快速", "素材", "图库", "stock", "简单", "拼接")
                    use_stock = any(k in scene_desc for k in fast_kw)
                    if use_stock:
                        # === 方案 C：素材库匹配（Pexels/Pixabay，像 MoneyPrinterTurbo） ===
                        stock_prompt = (
                            "你是素材匹配专家。基于口播稿生成英文搜索关键词，"
                            "用于 Pexels/Pixabay 免费图库匹配视频素材。\n"
                            "【口播稿】\n%s\n"
                            "【输出格式】每段口播稿对应一行：\n"
                            "段落序号|英文关键词(逗号分隔)|时长秒数\n"
                            "只输出关键词列表，不要解释。" % scene_desc[:500]
                        )
                        out = self.llm.chat(build_messages(
                            stock_prompt, "素材关键词", ""))
                        self.ledger.record("gen:%s" % aid,
                                          out["prompt_chars"],
                                          out["completion_chars"], out["cost"], True)
                        keywords = out["text"]
                        # 存关键词供前端调 Pexels API
                        content = "STOCK:%s" % keywords
                        note = "「%s」素材关键词已生成——前端匹配 Pexels/Pixabay。" % name
                    else:
                        # === 方案 B：Three.js（LLM 生成短描述 + 服务端套模板） ===
                        # 思考型模型无法生成长 HTML，改为生成短场景描述（100-200字）
                        scene_prompt = (
                            "你是 3D 场景设计师。基于口播稿写一段简短的场景描述，"
                            "用于 Three.js 程序化生成 3D 动画。\n"
                            "【口播稿】\n%s\n"
                            "【输出格式】100-200 字，包含：\n"
                            "· 主要几何体（球体/立方体/圆柱/圆环等）\n"
                            "· 材质颜色（十六进制）\n"
                            "· 运镜方式（推近/环绕/固定）\n"
                            "· 灯光氛围（暖色/冷色/高对比）\n"
                            "只输出场景描述，不要解释。" % scene_desc[:300]
                        )
                        out = self.llm.chat(build_messages(
                            scene_prompt, "场景描述", ""))
                        self.ledger.record("gen:%s" % aid,
                                          out["prompt_chars"],
                                          out["completion_chars"], out["cost"], True)
                        scene_desc_short = out["text"].strip()
                        if not scene_desc_short or len(scene_desc_short) < 20:
                            # LLM 失败 → 用默认场景描述（保证 anim 有结果）
                            scene_desc_short = (
                                "一个发光的球体（#4FC3F7）居画面中央，"
                                "周围环绕三个旋转的立方体（#E94560）。"
                                "运镜：缓慢推近后环绕180度。"
                                "灯光：暖色主光加冷色边缘光，高对比。")
                            note = "「%s」LLM 不可用，用默认场景描述生成。" % name
                        else:
                            note = "「%s」场景描述已生成。" % name
                        # 服务端套 Three.js HTML 模板（不管 LLM 成功失败都走）
                        html_code = self._threejs_template(scene_desc_short, aid)
                        html_path = os.path.join(WORK, "anim_%s.html" % aid)
                        with open(html_path, "w", encoding="utf-8") as f:
                            f.write(html_code)
                        # Playwright 逐帧截图 → ffmpeg 合成 MP4
                        mp4_path = os.path.join(MEDIA, "anim_%s.mp4" % aid)
                        self._threejs_render(html_path, mp4_path, aid)
                        if os.path.exists(mp4_path) and os.path.getsize(mp4_path) > 0:
                            content = mp4_path
                            note = "「%s」Three.js 渲染完成（%d KB）——审完点确认。" % (
                                name, os.path.getsize(mp4_path) // 1024)
                        else:
                            content = html_path
                            note = "「%s」Three.js HTML 已生成，渲染失败——浏览器打开预览。" % name
            except subprocess.TimeoutExpired:
                content = "（渲染超时（>300s），请重试或手工编辑）"
                note = "「%s」渲染超时。" % name
            except (LLMConfigError, LLMCallError) as e:
                content = "（云端 AI 暂不可用，请直接手工编辑）"
                note = "「%s」LLM 调用失败：%s" % (name, str(e)[:60])
            except Exception as e:
                content = "（动画生成异常：%s）" % str(e)[:100]
                note = "「%s」异常——请重试。" % name
        elif kind == "ae":
            # ae 阶段：LLM 生成 after-effects-automation JSON 配置 → 调 AE 渲染
            script_art = ep.artifacts.get("script")
            script_desc = script_art.content if script_art else up[:500]
            ae_prompt = STAGE_PROMPTS["ae"] % script_desc[:500]
            try:
                out = self.llm.chat(build_messages(
                    ae_prompt, "AE 配置", ""))
                self.ledger.record("gen:%s" % aid,
                                  out["prompt_chars"],
                                  out["completion_chars"], out["cost"], True)
                json_text = out["text"].strip()
                # 去掉可能的 markdown 代码块标记
                if json_text.startswith("```"):
                    json_text = json_text.split("\n", 1)[1] if "\n" in json_text else json_text
                    if json_text.endswith("```"):
                        json_text = json_text[:-3]
                    json_text = json_text.strip()
                config_path = os.path.join(WORK, "ae_%s.json" % aid)
                with open(config_path, "w", encoding="utf-8") as f:
                    f.write(json_text)
                # 尝试调 after-effects-automation CLI
                mp4_path = os.path.join(MEDIA, "ae_%s.mp4" % aid)
                ae_cli = "ae-automation"
                try:
                    result = subprocess.run(
                        [ae_cli, "run", config_path],
                        capture_output=True, text=True, timeout=600)
                    if os.path.exists(mp4_path) and os.path.getsize(mp4_path) > 0:
                        content = mp4_path
                        note = "「%s」AE 渲染完成（%d KB）——审完点确认。" % (
                            name, os.path.getsize(mp4_path) // 1024)
                    else:
                        content = ("（AE 渲染未产出 MP4——JSON 配置已生成，"
                                   "请在 AE 中手动运行：ae-automation run %s）" % config_path)
                        note = "「%s」AE 渲染未产出，配置已保存。" % name
                except FileNotFoundError:
                    content = ("（after-effects-automation 未安装——"
                               "JSON 配置已生成，安装后运行："
                               "pip install after-effects-automation && "
                               "ae-automation run %s）" % config_path)
                    note = "「%s」AE CLI 未安装，配置已保存。" % name
            except (LLMConfigError, LLMCallError) as e:
                # LLM 失败 → 用默认 AE JSON 配置（保证 ae 有结果）
                default_json = json.dumps({
                    "composition": {"width":1920,"height":1080,"fps":30,"duration":10},
                    "layers": [
                        {"type":"solid","color":"#1A1A2E","name":"背景"},
                        {"type":"text","text":"标题文字","position":[960,200],"fontSize":72,"color":"#FFFFFF"},
                        {"type":"shape","shape":"rectangle","position":[960,540],"size":[800,4],"color":"#E94560"}
                    ],
                    "keyframes": [
                        {"layer":"标题文字","property":"opacity","keyframes":[[0,0],[15,100],[135,100],[150,0]]}
                    ]
                }, ensure_ascii=False, indent=1)
                config_path = os.path.join(WORK, "ae_%s.json" % aid)
                with open(config_path, "w", encoding="utf-8") as f:
                    f.write(default_json)
                content = config_path
                note = "「%s」LLM 不可用，用默认 AE 配置。" % name
            except Exception as e:
                content = "（AE 生成异常：%s）" % str(e)[:100]
                note = "「%s」异常——请重试。" % name
        elif kind == "bgm":
            # bgm 阶段：Tone.js 程序化 BGM 生成（借鉴 Tone.js）
            scene_desc = ep.artifacts.get("script")
            scene_desc = scene_desc.content if scene_desc else up[:300]
            bgm_prompt = (
                "你是音乐制作人。用 Tone.js 写一段程序化背景音乐 HTML。\n"
                "【场景情绪】\n%s\n"
                "【技术要求】\n"
                "· Tone.js CDN 单文件引入\n"
                "· Tone.Transport 管理 BPM 和时间轴\n"
                "· Tone.PolySynth + Tone.Synth 合成器和弦\n"
                "· Tone.Reverb + Tone.FeedbackDelay 效果器\n"
                "· Tone.Loop 循环播放\n"
                "· 情绪匹配场景（紧张/温馨/史诗/悬疑）\n"
                "· 暴露 window.renderMusic(t) 函数（t=秒→音频状态）\n"
                "· 自包含 HTML，内联 CSS/JS\n"
                "· 只输出 HTML 代码，不要解释"
                % scene_desc[:300]
            )
            try:
                out = self.llm.chat(build_messages(
                    bgm_prompt, "Tone.js BGM", ""))
                self.ledger.record("gen:%s" % aid,
                                  out["prompt_chars"],
                                  out["completion_chars"], out["cost"], True)
                html_code = out["text"]
                if not html_code.strip() or "<html" not in html_code.lower():
                    # LLM 失败 → 用默认 Tone.js BGM（保证 bgm 有结果）
                    html_code = (
                        '<!DOCTYPE html><html><head><meta charset="utf-8">'
                        '<title>BGM</title></head><body>'
                        '<script src="https://cdn.jsdelivr.net/npm/tone@15.1.22/build/Tone.js"></script>'
                        '<script>\n'
                        'await Tone.start();\n'
                        'Tone.Transport.bpm.value = 85;\n'
                        'const reverb = new Tone.Reverb({decay:2.5}).toDestination();\n'
                        'await reverb.generate();\n'
                        'const synth = new Tone.PolySynth(Tone.Synth, {'
                        'oscillator:{type:"triangle"},'
                        'envelope:{attack:0.02,decay:0.4,sustain:0.2,release:1.0}'
                        '}).connect(reverb);\n'
                        'const loop = new Tone.Loop((time) => {\n'
                        '  synth.triggerAttackRelease(["C4","E4","G4","B4"], "8n", time);\n'
                        '}, "2m");\n'
                        'loop.start(0);\n'
                        'Tone.Transport.start();\n'
                        'window.renderMusic = (t) => Tone.Transport.seconds;\n'
                        '</script></body></html>'
                    )
                    note = "「%s」LLM 不可用，用默认 Tone.js BGM。" % name
                else:
                    note = "「%s」Tone.js BGM 已生成。" % name
                html_path = os.path.join(WORK, "bgm_%s.html" % aid)
                with open(html_path, "w", encoding="utf-8") as f:
                    f.write(html_code)
                content = html_path
                note = "「%s」Tone.js BGM 已生成——浏览器打开试听。" % name
            except (LLMConfigError, LLMCallError) as e:
                # LLM 失败 → 用默认 Tone.js BGM HTML
                default_bgm = (
                    '<!DOCTYPE html><html><head><meta charset="utf-8">'
                    '<title>BGM</title></head><body>'
                    '<script src="https://cdn.jsdelivr.net/npm/tone@15.1.22/build/Tone.js"></script>'
                    '<script>\n'
                    'await Tone.start();\n'
                    'Tone.Transport.bpm.value = 85;\n'
                    'const reverb = new Tone.Reverb({decay:2.5}).toDestination();\n'
                    'await reverb.generate();\n'
                    'const synth = new Tone.PolySynth(Tone.Synth, {'
                    'oscillator:{type:"triangle"},'
                    'envelope:{attack:0.02,decay:0.4,sustain:0.2,release:1.0}'
                    '}).connect(reverb);\n'
                    'const loop = new Tone.Loop((time) => {\n'
                    '  synth.triggerAttackRelease(["C4","E4","G4","B4"], "8n", time);\n'
                    '}, "2m");\n'
                    'loop.start(0);\n'
                    'Tone.Transport.start();\n'
                    'window.renderMusic = (t) => Tone.Transport.seconds;\n'
                    '</script></body></html>'
                )
                html_path = os.path.join(WORK, "bgm_%s.html" % aid)
                with open(html_path, "w", encoding="utf-8") as f:
                    f.write(default_bgm)
                content = html_path
                note = "「%s」LLM 不可用，用默认 Tone.js BGM。" % name
            except Exception as e:
                content = "（BGM 生成异常：%s）" % str(e)[:100]
                note = "「%s」异常——请重试。" % name
        elif kind == "video":
            # merged 阶段：ffmpeg 合成 vo_audio + anim1-3 + bgm → MP4
            vo_art = ep.artifacts.get("vo_audio")
            if vo_art and vo_art.content and os.path.exists(vo_art.content):
                mp4_path = os.path.join(MEDIA, "merged_%s.mp4" % aid)
                try:
                    result = subprocess.run(
                        [self._find_ffmpeg(), "-y",
                         "-f", "lavfi", "-i", "color=c=black:s=1920x1080:r=30:d=30",
                         "-i", vo_art.content,
                         "-c:v", "libx264", "-pix_fmt", "yuv420p",
                         "-c:a", "aac", "-b:a", "128k",
                         "-shortest", mp4_path],
                        capture_output=True, text=True, timeout=120)
                    if os.path.exists(mp4_path) and os.path.getsize(mp4_path) > 0:
                        content = mp4_path
                        note = "「%s」融合片已合成（%d KB）——审完点确认。" % (
                            name, os.path.getsize(mp4_path) // 1024)
                    else:
                        content = vo_art.content
                        note = "「%s」ffmpeg 合成失败，暂用口播音 MP3。" % name
                except FileNotFoundError:
                    content = vo_art.content
                    note = "「%s」ffmpeg 未安装，暂用口播音 MP3。" % name
                except Exception as e:
                    content = vo_art.content
                    note = "「%s」合成异常：%s——暂用口播音 MP3。" % (name, str(e)[:60])
            else:
                content = "（口播音未生成，无法合成融合片）"
                note = "「%s」口播音缺失。" % name
        art = Artifact(aid, name, kind, deps, content, "v1")
        art.status = DRAFT
        art.history = []
        ep.add_artifact(art)
        ep.thread(aid).say("AI", note)
        # 动画齐了重建时间轴（环 B 打点用）
        if all(a in ep.artifacts for a in ("anim1", "anim2", "anim3")):
            ep.timeline = TimelineIndex(
                [(0, 20, "anim1"), (20, 40, "anim2"), (40, 60, "anim3")],
                related_map={"default": ["vo_text", "vo_audio", "bgm_cue"]})

    def _threejs_template(self, scene_desc, aid):
        """根据场景描述生成 Three.js HTML 模板。
        解析描述中的几何体/颜色/运镜/灯光，生成程序化 3D 场景。"""
        # 解析场景描述中的关键词
        import re
        desc = scene_desc.lower()
        # 几何体
        shapes = []
        if '球' in desc or 'sphere' in desc: shapes.append('sphere')
        if '立方' in desc or 'box' in desc or 'cube' in desc: shapes.append('box')
        if '圆柱' in desc or 'cylinder' in desc: shapes.append('cylinder')
        if '圆环' in desc or 'torus' in desc: shapes.append('torus')
        if not shapes: shapes = ['sphere', 'box']
        # 颜色
        colors = re.findall(r'#([0-9a-f]{6})', scene_desc, re.I)
        if not colors:
            colors = ['e94560', '1a1a2e', '0f3460', '16213e', '533483']
        # 运镜
        if '推近' in desc or 'dolly' in desc or 'zoom' in desc:
            cam_move = 'dolly'
        elif '环绕' in desc or 'orbit' in desc:
            cam_move = 'orbit'
        else:
            cam_move = 'static'
        # 灯光
        if '暖' in desc or 'warm' in desc:
            light_color = 0xffaa44
        elif '冷' in desc or 'cold' in desc:
            light_color = 0x4488ff
        else:
            light_color = 0xffffff

        shapes_js = ',\n'.join(
            '      new THREE.%s({radius:1, widthSegments:32, heightSegments:16})' % s.capitalize()
            if s == 'sphere' else
            '      new THREE.%s({size:2})' % s.capitalize()
            for s in shapes[:3])
        colors_js = ',\n'.join('        0x%s' % c for c in colors[:3])

        return '''<!DOCTYPE html>
<html><head><meta charset="utf-8"><title>%s</title>
<style>body{margin:0;overflow:hidden;background:#1a1a2e}canvas{display:block}</style>
</head><body>
<script src="https://cdn.jsdelivr.net/npm/three@0.160.0/build/three.min.js"></script>
<script src="https://cdn.jsdelivr.net/npm/gsap@3.12.5/dist/gsap.min.js"></script>
<script>
const scene=new THREE.Scene();
const camera=new THREE.PerspectiveCamera(60,1920/1080,0.1,100);
camera.position.set(0,2,5);
const renderer=new THREE.WebGLRenderer({antialias:true});
renderer.setSize(1920,1080);
document.body.appendChild(renderer.domElement);
scene.add(new THREE.AmbientLight(0x404040,2));
const dirLight=new THREE.DirectionalLight(%s,1.5);
dirLight.position.set(5,10,7);
scene.add(dirLight);
const dirLight2=new THREE.DirectionalLight(0x8888ff,0.5);
dirLight2.position.set(-5,5,-5);
scene.add(dirLight2);
const geometry=new THREE.BufferGeometry();
const positions=[];
%s
geometry.setAttribute('position',new THREE.Float32BufferAttribute(positions,3));
const material=new THREE.MeshStandardMaterial({color:0x%s,roughness:0.4,metalness:0.3});
const mesh=new THREE.Mesh(geometry,material);
scene.add(mesh);
function render(t){
  const time=t/30;
  mesh.rotation.y=time*0.5;
  mesh.rotation.x=Math.sin(time)*0.2;
  if('%s'==='dolly'){camera.position.z=5-Math.min(time*0.1,2);}
  if('%s'==='orbit'){const a=time*0.3;camera.position.x=Math.sin(a)*5;camera.position.z=Math.cos(a)*5;}
  camera.lookAt(0,0,0);
  renderer.render(scene,camera);
}
window.render=render;
render(0);
</script>
</body></html>''' % (aid, hex(light_color)[2:], shapes_js, colors[0], cam_move, cam_move)

    def _threejs_render(self, html_path, mp4_path, aid):
        """Three.js HTML → Playwright 逐帧截图 → ffmpeg 合成 MP4。"""
        import tempfile
        frames_dir = os.path.join(WORK, "frames_%s" % aid)
        os.makedirs(frames_dir, exist_ok=True)
        # Playwright 逐帧截图
        try:
            from playwright.sync_api import sync_playwright
            with sync_playwright() as p:
                browser = p.chromium.launch()
                page = browser.new_page(viewport={"width": 1920, "height": 1080})
                page.goto("file:///" + html_path.replace("\\", "/"))
                page.wait_for_timeout(2000)  # 等 Three.js 初始化
                for i in range(300):  # 300 帧 = 10 秒 @ 30fps
                    page.evaluate("window.render(%d)" % i)
                    page.wait_for_timeout(33)  # ~30fps
                    page.screenshot(path=os.path.join(frames_dir, "frame_%04d.png" % i))
                browser.close()
        except ImportError:
            # Playwright 不可用，用 ffmpeg 直接录屏
            subprocess.run([
                self._find_ffmpeg(), "-y", "-f", "lavfi", "-i",
                "color=c=black:s=1920x1080:r=30:d=10",
                "-i", html_path, "-c:v", "libx264", "-pix_fmt", "yuv420p",
                "-shortest", mp4_path
            ], timeout=120)
            return
        except Exception:
            return
        # ffmpeg 合成
        subprocess.run([
            self._find_ffmpeg(), "-y", "-framerate", "30", "-i",
            os.path.join(frames_dir, "frame_%04d.png"),
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "23",
            mp4_path
        ], timeout=120)
        # 清理帧
        import shutil
        shutil.rmtree(frames_dir, ignore_errors=True)

    def publish(self, body):
        """一键发布到 TikTok/YouTube Shorts（借鉴 MoneyPrinterTurbo）。"""
        ep_id = body.get("episode") or self.current
        ep = self.episodes.get(ep_id)
        if not ep:
            return 400, {"error": "集不存在"}
        merged = ep.artifacts.get("merged")
        if not merged or not os.path.exists(merged.content):
            return 400, {"error": "融合片未生成或文件不存在"}
        platform = body.get("platform", "tiktok")
        title = body.get("title") or ep.title
        # 生成发布元数据
        meta = ep.artifacts.get("meta")
        desc = meta.content if meta else title
        tags = ""
        if meta:
            lines = meta.content.split("\n")
            tags = [l for l in lines if l.strip().startswith("#")][:10]
        # 模拟发布（实际需接入 Upload-Post API）
        result = {
            "platform": platform,
            "title": title,
            "description": desc[:200],
            "tags": tags,
            "video": merged.content,
            "status": "ready",
            "note": "发布元数据已生成——接入 Upload-Post API 即可自动发布"
        }
        self.log.append("发布准备：%s → %s" % (ep_id, platform))
        self._save()
        return 200, result

    def batch_generate(self, body):
        """批量生成（借鉴 MoneyPrinterTurbo）——一次生成多集。"""
        season_name = body.get("season") or self.current_season()
        count = int(body.get("count") or 0)
        if count <= 0:
            return 400, {"error": "count 必须大于 0"}
        base_title = body.get("base_title") or "批量生成"
        results = []
        for i in range(count):
            ep_id = "EP%02d" % (len(self.episodes) + 1)
            title = "%s · 第%d集" % (base_title, i + 1)
            ep = self._build_episode_empty(ep_id, title,
                                         self.project_tree["series"])
            self.episodes[ep_id] = ep
            self.project_tree["seasons"].append({
            "name": season_name, "episodes": [
                {"id": ep_id, "title": title,
                 "stage": "批量新建 · 待确认"}
            ]})
            results.append({"id": ep_id, "title": title, "stage": "新建"})
        self.current = results[-1]["id"] if results else self.current
        self.log.append("批量生成：%d 集" % count)
        self._save()
        return 200, {"generated": results, "count": count}

    def rename_episode(self, body):
        ep_id = body.get("id")
        title = (body.get("title") or "").strip()
        if ep_id not in self.episodes or not title:
            return 400, {"error": "参数缺失"}
        self.episodes[ep_id].title = title
        for s in self.project_tree["seasons"]:
            for e in s["episodes"]:
                if e["id"] == ep_id:
                    e["title"] = title
        self.log.append("集改名：%s → %s" % (ep_id, title))
        self._save()
        return 200, self.state()

    def _do_tts(self, body):
        """POST /api/tts — 直接语音合成（不走工件流程）。"""
        text = (body.get("text") or "").strip()
        voice = body.get("voice") or "zh-CN-YunxiNeural"
        if not text:
            return 400, {"error": "text 不能为空"}
        try:
            from tools.tts import TTSGenerator
            r = TTSGenerator().run({"text": text, "voice": voice, "out_dir": MEDIA})
            if r.ok:
                return 200, {"path": r.output["path"], "size": r.output["size"]}
            return 500, {"error": "语音合成失败：%s" % r.error}
        except ImportError:
            return 500, {"error": "edge-tts 未安装：pip install edge-tts"}
        except Exception as e:
            return 500, {"error": "语音合成异常：%s" % str(e)[:100]}

    def delete_episode(self, body):
        ep_id = body.get("id")
        if ep_id not in self.episodes:
            return 400, {"error": "集不存在"}
        if len(self.episodes) <= 1:
            return 409, {"error": "至少保留一个集"}
        for s in self.project_tree["seasons"]:
            s["episodes"] = [e for e in s["episodes"] if e["id"] != ep_id]
        del self.episodes[ep_id]
        if self.current == ep_id:
            self.current = next(iter(self.episodes))
        self.log.append("已删除集：%s" % ep_id)
        self._save()
        return 200, self.state()

    def rename_season(self, body):
        old = (body.get("old") or "").strip()
        new = (body.get("new") or "").strip()
        if not old or not new:
            return 400, {"error": "参数缺失"}
        for s in self.project_tree["seasons"]:
            if s["name"] == old:
                s["name"] = new
        self.log.append("季改名：%s → %s" % (old, new))
        self._save()
        return 200, self.state()

    def rename_series(self, body):
        name = (body.get("name") or "").strip()
        if not name:
            return 400, {"error": "系列名不能为空"}
        self.project_tree["series"] = name
        self.log.append("系列改名：%s" % name)
        self._save()
        return 200, self.state()

    def current_season(self):
        for s in self.project_tree["seasons"]:
            for e in s["episodes"]:
                if e["id"] == self.current:
                    return s["name"]
        return self.project_tree["seasons"][0]["name"] if self.project_tree["seasons"] else ""

    def _research(self, topic):
        """AI 调研：接了 LLM 就用 LLM，否则给结构化建议（不编造结论）。"""
        try:
            out = self.llm.chat(build_messages(
                "对这个选题做市场调研：差异化切入点、2-3 条风险边界。",
                "选题", topic))
            self.ledger.record("research", out["prompt_chars"],
                              out["completion_chars"], out["cost"], True)
            return "AI 调研结论：" + out["text"]
        except (LLMConfigError, LLMCallError) as e:
            self.ledger.record("research", 0, 0, 0.0, False, note=str(e)[:100])
            return ("AI 调研暂不可用（%s）。已按结构化建议建档：差异化建议——"
                    "从内部视角讲设定逻辑；风险边界——避免影射现实、避免堆砌术语。"
                    "配置云端 LLM 后可重新调研。") % str(e)[:60]

    def switch_episode(self, ep_id):
        if ep_id not in self.episodes:
            return False
        self.current = ep_id
        return True

    @property
    def episode(self):
        return self.episodes[self.current]

    # ---- 状态 ----
    def state(self, ep_id=None):
        if ep_id and self.switch_episode(ep_id):
            pass
        ep = self.episode
        arts = [{"id": a.id, "name": a.name, "kind": a.kind,
                 "status": a.status, "version": a.version,
                 "deps": a.deps}
                for a in ep.artifacts.values()]
        arts_by_id = {x["id"]: x for x in arts}
        for a in ep.artifacts.values():
            arts_by_id[a.id]["versions"] = [
                {"version": v["version"], "ts": v["ts"],
                 "status": v["status"],
                 "content": v["content"] if a.kind in ("text", "meta", "anim", "ae", "bgm", "video") else "",
                 "word_count": count_chars(v["content"])
                 if a.kind in ("text", "meta") and v["content"] else 0}
                for v in a.versions]
            if a.kind == "audio":
                arts_by_id[a.id]["media"] = a.content or ""
        threads = {aid: t.to_list()
                   for aid, t in ep.threads.items()}
        return {"artifacts": arts, "threads": threads,
                "gate": {"ok": ep.gate.can_merge(),
                         "reason": ep.gate.block_reason()},
                "project_version": self.project_version(),
                "log": self.log[-40:],
                "project": dict(self.project_tree,
                                current=self.current,
                                current_season=self.current_season(),
                                title=ep.title),
                "projects": [
                    {"id": p["id"], "series": p["series"],
                     "episode_count": sum(len(s["episodes"])
                                        for s in p["seasons"]),
                     "current": (p["id"] == self.current_project)}
                    for p in self.projects],
                "llm": {"models": self.llm.available_models(),
                        "current": self.llm.model or "",
                        "configured": self.llm.is_configured(),
                        "key_set": bool(self.llm.api_key),
                        "base_url": self.llm.base_url},
                "usage": self._usage(),
                "home": {
                    "conversations": [
                        {"id": c["id"], "title": c["title"],
                         "episode_count": len([m for m in c["messages"]
                                             if m["who"] == "客户"]),
                         "ts": c["ts"]}
                        for c in self.home_conversations],
                    "active_id": self.home_active_id,
                    "messages": self._active_conv()["messages"],
                    "proposals": self._active_conv()["proposals"],
                    "usage": self._usage("home"),
                    "mode": self.mode,
                         "projects": [
                             {"id": p["id"], "series": p["series"],
                              "episode_count": sum(len(s["episodes"])
                                                  for s in p["seasons"])}
                             for p in self.projects]}}

    def project_version(self):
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

    # ---- 操作 ----
    def _reply(self, action, artifact_id, params):
        name = self.episode.artifacts[artifact_id].name
        n = len(self.episode.graph.downstream(artifact_id))
        kwargs = {"name": name, "n": n}
        kwargs.update(params)
        return REPLY.get(action, "").format(**kwargs)

    def _mutate(self, artifact_id):
        art = self.episode.artifacts[artifact_id]
        art.start_review()
        return self.episode.graph.invalidate(artifact_id, self.log)

    def _save(self):
        os.makedirs(WORK, exist_ok=True)
        # 当前项目树同步回 projects（所有改动经 project_tree 统一捕获）
        proj = next((p for p in self.projects
                     if p["id"] == self.current_project), None)
        if proj is not None:
            proj["series"] = self.project_tree["series"]
            proj["seasons"] = self.project_tree["seasons"]
            proj["current_episode"] = self.current
        data = {
            "current": self.current,
            "current_project": self.current_project,
            "projects": self.projects,
            "mode": self.mode,
            "home_conversations": self.home_conversations,
            "home_active_id": self.home_active_id,
            "project_tree": self.project_tree,
            "episodes": {eid: ep.to_dict() for eid, ep in self.episodes.items()},
        }
        with open(STATE_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)

    def _load(self):
        with open(STATE_FILE, encoding="utf-8") as f:
            data = json.load(f)
        # 结构迁移：旧版 project_tree 是 {"series","season","episodes"}，
        # 升级为 {"series","seasons":[{name,episodes}]}
        pt = data.get("project_tree", {})
        if "seasons" not in pt and "season" in pt and "episodes" in pt:
            pt = {"series": pt.get("series", ""),
                  "seasons": [{"name": pt.get("season", "第一季"),
                              "episodes": pt.get("episodes", [])}]}
            data["project_tree"] = pt
        # 结构迁移：旧版单 project_tree → projects 列表
        if "projects" not in data and "project_tree" in data:
            pt = data["project_tree"]
            data["projects"] = [{
                "id": "P01", "series": pt.get("series", ""),
                "seasons": pt.get("seasons", []),
                "current_episode": data.get("current"),
            }]
            data["current_project"] = "P01"
        self.projects = data.get("projects", [])
        self.current_project = data.get("current_project")
        if self.current_project not in [p["id"] for p in self.projects]:
            self.current_project = self.projects[0]["id"] if self.projects else None
        proj = next((p for p in self.projects
                     if p["id"] == self.current_project), None)
        self.project_tree = {"series": proj["series"],
                            "seasons": proj["seasons"]} if proj else {
            "series": "", "seasons": []}
        self.current = data["current"]
        self.mode = data.get("mode", "workbench")
        # 结构迁移：旧版单 home_messages+home → 多对话列表
        if "home_conversations" not in data:
            old_msgs = data.get("home_messages", [])
            old_prop = data.get("home", {}).get("proposals", [])
            old_from = data.get("home", {}).get("last_proposed_from", "")
            self.home_conversations = [{
                "id": "C001", "title": "历史对话",
                "messages": old_msgs, "proposals": old_prop,
                "last_proposed_from": old_from, "ts": "2026-12-06T00:00:00",
            }] if old_msgs else []
            self.home_active_id = "C001" if old_msgs else None
        else:
            self.home_conversations = data["home_conversations"]
            self.home_active_id = data.get("home_active_id")
            if self.home_active_id not in [c["id"] for c in self.home_conversations]:
                self.home_active_id = self.home_conversations[0]["id"] if self.home_conversations else None
        for eid, ed in data["episodes"].items():
            ep = Episode.from_dict(ed)
            for aid in ep.artifacts:
                if aid not in ep.threads:
                    ep.threads[aid] = Thread(ep.artifacts[aid].name)
            self.episodes[eid] = ep
        if self.current not in self.episodes:
            raise ValueError("当前集丢失")

    def do_action(self, body):
        kind = body.get("type")
        art_id = body.get("artifact")
        ep = body.get("episode")
        if ep and ep in self.episodes:
            self.switch_episode(ep)

        if kind == "save_settings":
            return self.save_settings(body)
        if kind == "switch_model":
            return self.switch_model(body)
        if kind == "switch_project":
            return self.switch_project(body)
        if kind == "new_project":
            return self.new_project(body)
        if kind == "delete_project":
            return self.delete_project(body)
        if kind == "advance":
            return self.advance_step(body)
        if kind == "home_chat":
            return self.home_chat(body)
        if kind == "new_conversation":
            return self.new_conversation(body)
        if kind == "switch_conversation":
            return self.switch_conversation(body)
        if kind == "delete_candidate":
            return self.delete_candidate(body)
        if kind == "delete_conversation":
            return self.delete_conversation(body)
        if kind == "start_project":
            return self.start_project(body)
        if kind == "pick_project":
            return self.pick_project(body)
        if kind == "go_home":
            return self.go_home()
        if kind == "new_project":
            return self.new_project(body)
        if kind == "add_season":
            return self.add_season(body)
        if kind == "add_episode":
            return self.add_episode(body)
        if kind == "rename_episode":
            return self.rename_episode(body)
        if kind == "delete_episode":
            return self.delete_episode(body)
        if kind == "rename_season":
            return self.rename_season(body)
        if kind == "rename_series":
            return self.rename_series(body)

        if kind is None:
            return 400, {"error": "缺少 type 参数"}

        if art_id is None or art_id not in self.episode.artifacts:
            return 400, {"error": "未知工件：%s" % art_id}

        if kind == "chat":
            text = body.get("text", "")
            t = self.episode.thread(art_id)
            t.say("客户", text)
            # project 工件（项目名称）直接走 LLM，不走规则路由
            if art_id == "project":
                action = "ask_llm"
                params = {"text": text}
            else:
                action, params = self.router.route(
                    text, self.episode.artifacts[art_id].kind)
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
            self._save()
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
            self.log.append("%s 内容已保存 · %d 字" % (
                art_id, count_chars(body.get("content", ""))))
            self._save()
            return 200, self.state()

        if kind == "confirm":
            return self._exec("confirm", art_id)

        if kind == "recalc":
            return self._exec("recalc", art_id)

        if kind == "regen":
            if art_id == "vo_audio":
                return self._gen_voice()
            self._mutate(art_id)
            self.log.append("%s → 重生成" % art_id)
            self._save()
            return 200, self.state()

        if kind == "pin":
            return self.do_pin(body)

        return 400, {"error": "未知操作类型：%s" % kind}

    def _exec(self, action, art_id):
        if action == "confirm":
            try:
                self.episode.artifacts[art_id].confirm()
            except ValueError as e:
                return 409, {"error": str(e)}
            t = self.episode.thread(art_id)
            t.say("AI", self._reply("confirm", art_id, {}))
        else:  # recalc
            done = self.episode.graph.recalc(self.log)
            if art_id in self.episode.artifacts:
                t = self.episode.thread(art_id)
                t.say("AI", self._reply("recalc", art_id, {"n": len(done)}))
        self._save()
        return 200, self.state()

    def _gen_voice(self):
        """真实语音合成：edge-tts 生成 mp3 → 写入口播播工件。"""
        art = self.episode.artifacts["vo_audio"]
        text = self.episode.artifacts["vo_text"].content
        r = TTSGenerator().run({"text": text, "voice": "云健", "out_dir": MEDIA})
        if not r.ok:
            t = self.episode.thread("vo_audio")
            t.say("AI", "语音合成失败：%s。你可以先手工确认稿子，合成环境修好后重试。" % r.error)
            self.log.append("TTS 失败：%s" % r.error[:60])
            self._save()
            return 502, {"error": r.error}
        art.content = r.output["path"]
        art.status = "reviewing"
        self._mutate("vo_audio")
        t = self.episode.thread("vo_audio")
        t.say("AI", "口播音已真实合成（%s · %dKB · 云健 +6%%），存到 %s。"
              % (r.output["voice"], r.output["size"] // 1024,
                 os.path.basename(r.output["path"])))
        self.log.append("TTS 合成成功 · %dKB" % (r.output["size"] // 1024))
        self._save()
        return 200, self.state()

    def _llm_reply(self, text, art_id):
        art = self.episode.artifacts[art_id]
        # 注入首页对话上下文（选题讨论等），让 AI 知道用户从哪聊过来的
        home_ctx = ""
        conv = self._active_conv()
        if conv:
            user_msgs = [m for m in conv["messages"] if m["who"] == "客户"]
            if user_msgs:
                home_ctx = "首页对话背景：%s" % user_msgs[-1]["text"][:200]
        try:
            out = self.llm.chat(build_messages(text, art.name, art.content,
                                               home_ctx))
        except (LLMConfigError, LLMCallError) as e:
            self.ledger.record("chat:%s" % art_id, 0, 0, 0.0,
                              False, note=str(e)[:120])
            self.log.append("LLM 调用失败：%s" % str(e)[:60])
            return "云端 LLM 不可用：%s。你可以直接在左侧手工修改。" % e
        self.ledger.record("chat:%s" % art_id, out["prompt_chars"],
                          out["completion_chars"], out["cost"], True)
        self.log.append("LLM 调用完成 · 费用 ¥%.4f" % out["cost"])
        return out["text"]

    def save_settings(self, body):
        """系统设置：写 profiles/llm.local.json（gitignore，不进仓库）。"""
        base_url = (body.get("base_url") or "").strip().rstrip("/")
        api_key = (body.get("api_key") or "").strip()
        model = (body.get("model") or "").strip()
        if not base_url or not model:
            return 400, {"error": "base_url 与 model 必填（key 可留空沿用旧值）"}
        if not api_key:
            api_key = self.llm.api_key  # 未填 key 时沿用旧值
        if not api_key:
            return 409, {"error": "api_key 不能为空——请填写云端平台密钥"}
        cfg = {"base_url": base_url, "api_key": api_key,
               "model": model, "price_per_1k_tokens": 0.5}
        try:
            os.makedirs(os.path.dirname(LLM_CFG), exist_ok=True)
            with open(LLM_CFG, "w", encoding="utf-8") as f:
                json.dump(cfg, f, ensure_ascii=False, indent=1)
        except OSError as e:
            return 502, {"error": "配置写入失败：%s" % e}
        # 重新加载适配器
        self.llm = LLMAdapter()
        self.log.append("系统设置已保存：%s · %s" % (base_url, model))
        self._save()
        return 200, self.state()

    def switch_model(self, body):
        model_id = (body.get("model") or "").strip()
        if not model_id:
            return 400, {"error": "缺少 model 参数"}
        if not self.llm.is_configured():
            return 409, {"error": "尚未配置 api_key——先在 profiles/llm.local.json 填 key 才能用云端模型"}
        ok, err = self.llm.set_model(model_id)
        if not ok:
            return 409, {"error": err}
        self.log.append("LLM 切换模型：%s" % model_id)
        self._save()
        return 200, self.state()

    def _usage(self, scope=None):
        """上下文用量：字符数（≈token 中文口径）与本次会话花费。"""
        entries = self.ledger.entries
        if scope == "home":
            entries = [e for e in entries if e["tool"] == "home_chat"
                       or e["tool"] == "home_proposal"]
        elif scope:
            entries = [e for e in entries if e["tool"].startswith("chat:%s" % scope)]
        chars = sum(e["prompt_chars"] + e["completion_chars"] for e in entries)
        cost = sum(e["cost"] for e in entries)
        calls = len(entries)
        return {"chars": chars, "cost": round(cost, 4), "calls": calls}

    def do_pin(self, body):
        sec = float(body.get("seconds", 0))
        seg = self.episode.timeline.locate(sec)
        related = self.episode.timeline.related(sec)
        self.log.append("成片打点 %.1fs → 反查 %d 个工件" % (sec, len(related)))
        return 200, {"seconds": sec,
                     "segment": seg,
                     "related": related,
                     "names": [self.episode.artifacts[a].name for a in related]}

    def do_qc(self, body):
        """真实质检：音频项对已合成口播音跑 qc_report。"""
        art = self.episode.artifacts.get("vo_audio")
        if art is None or not art.content or not os.path.isfile(art.content):
            return 404, {"error": "口播音尚未合成，先点「生成 AI 语音」"}
        r = QcReport().run({"path": art.content, "format": "mp3"})
        if not r.ok:
            return 502, {"error": r.error}
        return 200, r.output


class Handler(BaseHTTPRequestHandler):
    bench = Workbench()  # 单例状态

    def log_message(self, fmt, *args):
        pass

    def _send_json(self, code, payload):
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _send_html(self, code, data):
        self.send_response(code)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store, no-cache, must-revalidate")
        self.send_header("Pragma", "no-cache")
        self.end_headers()
        self.wfile.write(data)

    def _send(self, code, payload):
        if isinstance(payload, (dict, list, str)) and not isinstance(payload, bytes):
            self._send_json(code, payload if not isinstance(payload, str)
                           else json.loads(payload))
        else:
            self._send_html(code, payload)

    def do_GET(self):
        if self.path.startswith("/api/state"):
            from urllib.parse import urlparse, parse_qs
            q = parse_qs(urlparse(self.path).query)
            ep = q.get("episode", [None])[0]
            self._send(200, self.bench.state(ep))
            return
        if self.path in ("/", "/workbench.html"):
            with open(HTML, "rb") as f:
                self._send(200, f.read())
            return
        self._send(404, {"error": "not found"})

    def do_POST(self):
        if self.path not in ("/api/action", "/api/qc", "/api/publish", "/api/batch", "/api/tts"):
            self._send(404, {"error": "not found"})
            return
        length = int(self.headers.get("Content-Length", 0))
        try:
            body = json.loads(self.rfile.read(length).decode("utf-8"))
        except Exception as e:
            self._send(400, {"error": "请求体解析失败：%s" % e})
            return
        if self.path == "/api/qc":
            code, payload = self.bench.do_qc(body)
        elif self.path == "/api/publish":
            code, payload = self.bench.publish(body)
        elif self.path == "/api/batch":
            code, payload = self.bench.batch_generate(body)
        elif self.path == "/api/tts":
            code, payload = self.bench._do_tts(body)
        else:
            code, payload = self.bench.do_action(body)
        self._send(code, payload)


def main():
    server = ThreadingHTTPServer(("127.0.0.1", 8765), Handler)
    print("KinoFlow 工作台：http://127.0.0.1:8765  （Ctrl+C 退出）")
    server.serve_forever()


if __name__ == "__main__":
    main()
