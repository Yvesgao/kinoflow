# profiles/

系列级共享 profile（品牌 / 画风 / 版式 / 平台）。

**本地密钥配置**（gitignore，绝不入库）：
`profiles/llm.local.json` —— 云端大模型连接配置（OpenAI 兼容）：

```json
{
  "base_url": "https://api-maas.teleai.com.cn/v1",
  "api_key": "在此填写你的密钥",
  "model": "xing4.1-preview",
  "price_per_1k_tokens": 0.5
}
```

工作台「⚙ 系统设置」界面可直接编辑保存；换厂商只改 base_url 与 model。
