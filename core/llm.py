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


class LLMAdapter:
    def __init__(self, config_path=None):
        self.config_path = config_path or DEFAULT_CONFIG
        self.base_url = ""
        self.api_key = ""
        self.model = ""
        self.price_per_1k = 0.0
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

    def is_configured(self):
        return bool(self.base_url and self.api_key and self.model)

    def chat(self, messages, temperature=0.7, max_tokens=800):
        """OpenAI 兼容 /chat/completions。返回 {text, prompt_chars,
        completion_chars, cost}；失败抛 LLMConfigError / LLMCallError。"""
        if not self.is_configured():
            raise LLMConfigError(
                "未配置云端大模型：请在 profiles/llm.local.json 填 "
                "base_url / api_key / model（该文件已被 gitignore）")
        url = self.base_url.rstrip("/") + "/chat/completions"
        body = json.dumps({
            "model": self.model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }).encode("utf-8")
        req = urllib.request.Request(url, data=body, method="POST")
        req.add_header("Content-Type", "application/json")
        req.add_header("Authorization", "Bearer " + self.api_key)
        try:
            with urllib.request.urlopen(req, timeout=120) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            raise LLMCallError("HTTP %d：%s" % (
                e.code, e.read().decode("utf-8", "replace")[:200]))
        except urllib.error.URLError as e:
            raise LLMCallError("网络失败：%s" % e.reason)

        try:
            text = data["choices"][0]["message"]["content"].strip()
        except (KeyError, IndexError):
            raise LLMCallError("响应格式异常：%s" % str(data)[:200])

        prompt_chars = sum(len(m.get("content", "")) for m in messages)
        cost = round(prompt_chars / 1000.0 * 0.3 +  # 粗估输入
                     len(text) / 1000.0 * self.price_per_1k, 4)
        return {"text": text, "prompt_chars": prompt_chars,
                "completion_chars": len(text), "cost": cost}


class LLMCallError(Exception):
    """调用失败（网络/HTTP/格式）。"""


SYSTEM_PROMPT = (
    "你是 KinoFlow 视频工作台的内容助手，服务中文科普短视频制作。"
    "客户会给你当前工件和修改要求，你直接给可用的结果："
    "改稿就给改后的全文，建议就给 2-3 条具体建议。不解释、不客套、不复述要求。"
)


def build_messages(user_text, artifact_name, artifact_content=""):
    content = ("当前工件：%s\n" % artifact_name)
    if artifact_content:
        content += "当前内容：%s\n" % artifact_content[:300]
    content += "客户要求：%s" % user_text
    return [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": content},
    ]
