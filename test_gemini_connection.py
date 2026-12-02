"""单次 Gemini 生成测试"""

import os

from dotenv import load_dotenv
from google import genai
from google.genai import types


def main():
    load_dotenv(".env")

    api_key = os.getenv("GOOGLE_API_KEY", "").strip()
    model = os.getenv("GEMINI_MODEL", "").strip()

    if not api_key or not model:
        print("请检查 .env 中的 GOOGLE_API_KEY 和 GEMINI_MODEL。")
        return

    try:
        with genai.Client(
            vertexai=False,
            api_key=api_key,
            http_options=types.HttpOptions(
                timeout=30000,
                retry_options=types.HttpRetryOptions(attempts=1),
            ),
        ) as client:
            response = client.models.generate_content(
                model=model,
                contents="请只回复：FestivalFit 连接成功",
                config=types.GenerateContentConfig(
                    temperature=0,
                    max_output_tokens=64,
                ),
            )

        print("模型：", model)
        print("回复：", response.text or "未返回文本")

        usage = response.usage_metadata
        if usage:
            print("输入 Token：", usage.prompt_token_count)
            print("输出 Token：", usage.candidates_token_count)
            print("总 Token：", usage.total_token_count)

    except Exception as exc:
        print("生成测试失败。")
        print("错误类型：", type(exc).__name__)
        code = getattr(exc, "code", None)
        if code is not None:
            print("错误代码：", code)
        print("未输出密钥或完整异常内容。")


if __name__ == "__main__":
    main()