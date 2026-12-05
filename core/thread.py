# -*- coding: utf-8 -*-
"""对话线程：每个工件一条独立对话；意图先走规则，规则之外留 LLM 适配器。

为什么每工件一条线程：给 AI 提的要求总是对应于具体工件，
口播稿的对话不该和配乐卡点的对话混在一起。
"""
from datetime import datetime

# 意图常量
EDIT_TEXT = "edit_text"
REGEN_AUDIO = "regen_audio"
RETIME_SUBS = "retime_subs"
REGEN_ANIM = "regen_anim"
SELECT_BGM = "select_bgm"
MOVE_CUE = "move_cue"
APPLY_MIX = "apply_mix"
VERIFY_BGM = "verify_bgm"
PLAY = "play"
CONFIRM = "confirm"
RECALC = "recalc"
MERGE = "merge"
GEN_COVER = "gen_cover"
ASK_LLM = "ask_llm"   # 规则没命中，交给 LLM（或人工）

KIND_ACTIONS = {
    "text": [
        (("改", "短", "长", "钩子", "润色", "文案"), EDIT_TEXT),
        (("字数", "时长", "核算"), "measure"),
    ],
    "audio": [
        (("试听", "播放", "听"), PLAY),
        (("音色", "换"), "change_voice"),
        (("生成", "重生成", "语音"), REGEN_AUDIO),
    ],
    "subs": [
        (("重排", "时序", "间隙"), RETIME_SUBS),
    ],
    "anim": [
        (("重新生成", "生成"), REGEN_ANIM),
        (("运镜",), "change_camera"),
        (("风格",), "change_style"),
    ],
    "bgm": [
        (("试听", "播放", "换曲", "候选"), SELECT_BGM),
        (("卡点", "后移", "前移", "挪"), MOVE_CUE),
        (("应用", "混音"), APPLY_MIX),
        (("实测", "验证"), VERIFY_BGM),
    ],
    "video": [
        (("播放", "看片", "预览"), PLAY),
        (("这里", "问题", "不好", "快", "慢"), "flag_issue"),
        (("融合",), MERGE),
    ],
    "cover": [
        (("生成", "头图"), GEN_COVER),
    ],
    "meta": [
        (("标题", "描述", "风格"), "edit_meta"),
    ],
}

GLOBAL_ACTIONS = [
    (("确认",), CONFIRM),
    (("重算", "重新生成下游"), RECALC),
]


class Message:
    def __init__(self, who, text):
        self.who = who          # "AI" 或 "客户"
        self.text = text
        self.ts = datetime.now().isoformat(timespec="seconds")

    def to_dict(self):
        return {"who": self.who, "text": self.text, "ts": self.ts}


class Thread:
    """一个工件的对话线程。"""

    def __init__(self, artifact_name):
        self.artifact_name = artifact_name
        self.messages = []

    def say(self, who, text):
        self.messages.append(Message(who, text))

    def to_list(self):
        return [m.to_dict() for m in self.messages]


class IntentRouter:
    """规则优先路由：命中规则直接执行；没命中留 ask_llm 接口。"""

    def route(self, text, artifact_kind):
        t = text.strip()
        for keywords, action in GLOBAL_ACTIONS:
            if any(k in t for k in keywords):
                return action, {}
        for keywords, action in KIND_ACTIONS.get(artifact_kind, []):
            if any(k in t for k in keywords):
                params = {}
                if action == MOVE_CUE:
                    delta = 2.0 if "后移" in t else -2.0
                    params["delta"] = delta
                return action, params
        return ASK_LLM, {"text": t}

    def llm_route(self, text, artifact_kind):
        """LLM 适配器占位：P1 不接 LLM，未命中规则一律交人工。

        后续接入时在这里换成真实调用，并在返回处加置信度阈值。
        """
        return None
