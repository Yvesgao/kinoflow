# -*- coding: utf-8 -*-
"""云端 LLM 适配器：OpenAI 兼容协议，厂商配置化。

厂商不锁定：换 DeepSeek / 通义 / Kimi / OpenAI 只改 profiles/llm.local.json。
key 只读本地配置（gitignore），不进仓库、不进安装包。
未配置 key 时明确报错，绝不假装生成。
"""
import json
import os
import urllib.error
import urllib.request

DEFAULT_CONFIG = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "profiles", "llm.local.json")


class LLMConfigError(Exception):
    """未配置或配置非法。"""


# 常见 OpenAI 兼容模型（用户可自行扩展，key 填本地配置）
KNOWN_MODELS = [
    {"id": "xing4.1-preview", "vendor": "天翼 · 星辰语义",
     "base_url": "https://api-maas.teleai.com.cn/v1", "price": 0.5},
    {"id": "telechat3-438b-a24b", "vendor": "天翼 · 星辰语义",
     "base_url": "https://api-maas.teleai.com.cn/v1", "price": 0.5},
    {"id": "xing4.0-29b-intent", "vendor": "天翼 · 星辰语义",
     "base_url": "https://api-maas.teleai.com.cn/v1", "price": 0.5},
    {"id": "deepseek-chat", "vendor": "DeepSeek",
     "base_url": "https://api.deepseek.com/v1", "price": 0.5},
    {"id": "qwen-plus", "vendor": "通义千问",
     "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1", "price": 1.0},
    {"id": "glm-4-flash", "vendor": "智谱 GLM",
     "base_url": "https://open.bigmodel.cn/api/paas/v4", "price": 0.1},
    {"id": "kimi-k2", "vendor": "Kimi",
     "base_url": "https://api.moonshot.cn/v1", "price": 1.5},
    {"id": "gpt-4o-mini", "vendor": "OpenAI",
     "base_url": "https://api.openai.com/v1", "price": 1.5},
]


class LLMAdapter:
    def __init__(self, config_path=None):
        self.config_path = config_path or DEFAULT_CONFIG
        self.base_url = ""
        self.api_key = ""
        self.model = ""
        self.price_per_1k = 0.0
        self.selected_model = ""
        self._load()

    def _load(self):
        if not os.path.isfile(self.config_path):
            return
        try:
            with open(self.config_path, encoding="utf-8") as f:
                cfg = json.load(f)
            self.base_url = cfg.get("base_url", "")
            self.api_key = cfg.get("api_key", "")
            self.model = cfg.get("model", "")
            self.price_per_1k = float(cfg.get("price_per_1k_tokens", 0.0))
        except (ValueError, OSError):
            raise LLMConfigError("配置文件损坏：%s" % self.config_path)

    def available_models(self):
        """已知模型 + 本地配置里已填的模型，去重。"""
        out = []
        seen = set()
        for m in KNOWN_MODELS:
            out.append({"id": m["id"], "vendor": m["vendor"],
                       "base_url": m["base_url"], "price": m["price"]})
            seen.add(m["id"])
        if self.model and self.model not in seen:
            out.append({"id": self.model, "vendor": "自定义",
                       "base_url": self.base_url, "price": self.price_per_1k})
        return out

    def set_model(self, model_id):
        """切换模型：更新本地配置（持久化），未知模型走已知表补全。"""
        known = {m["id"]: m for m in KNOWN_MODELS}
        if model_id in known:
            self.base_url = known[model_id]["base_url"]
            self.price_per_1k = known[model_id]["price"]
        elif model_id and model_id != self.model:
            return False, "未知模型：%s（请先在 profiles/llm.local.json 配置）" % model_id
        self.model = model_id
        self.selected_model = model_id
        cfg = {"base_url": self.base_url, "api_key": self.api_key,
               "model": self.model, "price_per_1k_tokens": self.price_per_1k}
        try:
            os.makedirs(os.path.dirname(self.config_path), exist_ok=True)
            with open(self.config_path, "w", encoding="utf-8") as f:
                json.dump(cfg, f, ensure_ascii=False, indent=1)
        except OSError as e:
            return False, "配置写入失败：%s" % e
        return True, ""

    def is_configured(self):
        return bool(self.base_url and self.api_key and self.model)

    def chat(self, messages, temperature=0.7, max_tokens=8000):
        """OpenAI 兼容 /chat/completions。返回 {text, thinking, prompt_chars,
        completion_chars, cost}；失败抛 LLMConfigError / LLMCallError。

        思考型模型（xing 系）reasoning_content 消耗大量 token：
        · max_tokens 默认 8000（reasoning 可能占 6000+）
        · 重试 5 次（思考型模型间歇返回空 content 是常态）
        · content < 50 字视为截断（reasoning 吃光 token），重试
        · 5 次全失败则抛 LLMCallError，绝不返回空
        """
        if not self.is_configured():
            raise LLMConfigError(
                "未配置云端大模型：请在 profiles/llm.local.json 填 "
                "base_url / api_key / model（该文件已被 gitignore）")
        url = self.base_url.rstrip("/") + "/chat/completions"
        is_xing = self.model.startswith("xing") or self.model.startswith("tele")
        body = json.dumps({
            "model": self.model,
            "messages": messages,
            "temperature": temperature,
            "max_completion_tokens" if is_xing else "max_tokens": max_tokens,
        }).encode("utf-8")

        text = ""
        thinking = ""
        last_err = None
        for attempt in range(5):
            req = urllib.request.Request(url, data=body, method="POST")
            req.add_header("Content-Type", "application/json")
            req.add_header("Authorization", "Bearer " + self.api_key)
            try:
                with urllib.request.urlopen(req, timeout=180) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                msg = data["choices"][0]["message"]
                text = (msg.get("content") or "").strip()
                thinking = ((msg.get("reasoning_content") or
                             msg.get("reasoning") or "")).strip()
                # content 太短（<50字）= reasoning 吃光 token，截断
                if len(text) >= 50:
                    break  # 有足够正文即成功
                last_err = "content 仅 %d 字（reasoning 截断）" % len(text)
            except urllib.error.HTTPError as e:
                last_err = "HTTP %d：%s" % (
                    e.code, e.read().decode("utf-8", "replace")[:200])
                if e.code in (429, 500, 502, 503):
                    import time
                    time.sleep(2.0 * (attempt + 1))  # 限流/服务端错误退避
                    continue
                raise LLMCallError(last_err)
            except urllib.error.URLError as e:
                raise LLMCallError("网络失败：%s" % e.reason)
            except (KeyError, IndexError):
                raise LLMCallError("响应格式异常：%s" % str(data)[:200])
            import time
            time.sleep(2.0 * (attempt + 1))
        if len(text) < 50:
            raise LLMCallError(
                "五次调用均无有效正文（%s）" % last_err)

        prompt_chars = sum(len(m.get("content", "")) for m in messages)
        cost = round(prompt_chars / 1000.0 * 0.3 +  # 粗估输入
                     len(text) / 1000.0 * self.price_per_1k, 4)
        return {"text": text, "thinking": thinking,
                "prompt_chars": prompt_chars,
                "completion_chars": len(text), "cost": cost}


class LLMCallError(Exception):
    """调用失败（网络/HTTP/格式）。"""


SYSTEM_PROMPT = (
    "你是 KinoFlow 视频工作台的内容助手，服务各类短视频制作"
    "（科普、剧情、教程、纪录片等不限题材，语言跟随客户提问）。"
    "客户会给你当前工件和修改要求，你直接给可用的结果："
    "改稿就给改后的全文，建议就给 2-3 条具体建议。不解释、不客套、不复述要求。"
    "【语言铁律】只用与客户提问完全相同的语言回答（客户用中文就全程纯中文，"
    "客户用英文就用英文，禁止中英夹杂、不要蹦对方不用的语言；专有名词可保留原文）。"
)


def build_messages(user_text, artifact_name, artifact_content="", extra_context=""):
    content = ("当前工件：%s\n" % artifact_name)
    if artifact_content:
        content += "当前内容：%s\n" % artifact_content[:300]
    if extra_context:
        content += extra_context + "\n"
    content += "客户要求：%s" % user_text
    return [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": content},
    ]
