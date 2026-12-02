"""检查 Gemini 连接"""

import os

from dotenv import load_dotenv
from google import genai
from google.genai import types


def main():
    load_dotenv(".env")

    api_key = os.getenv("GOOGLE_API_KEY", "").strip()
    if not api_key:
        print("未读取到 GOOGLE_API_KEY，请检查本地 .env。")
        return

    try:
        with genai.Client(
            vertexai=False,
            api_key=api_key,
            http_options=types.HttpOptions(timeout=30000),
        ) as client:
            print("支持文本生成的 Gemini 模型：")
            count = 0

            for model in client.models.list():
                actions = model.supported_actions or []
                if (
                    "generateContent" in actions
                    and "gemini" in (model.name or "").lower()
                ):
                    print(model.name)
                    count += 1

            print(f"查询完成，共找到 {count} 个模型。")

    except Exception as exc:
        print("连接未成功。")
        print("错误类型：", type(exc).__name__)
        code = getattr(exc, "code", None)
        if code is not None:
            print("错误代码：", code)
        print("未输出密钥或完整异常内容。")


if __name__ == "__main__":
    main()