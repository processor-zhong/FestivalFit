"""验证 ADK Agent 能否调用本地工具。"""

import asyncio
import os

from dotenv import load_dotenv
from google.adk.agents import Agent
from google.adk.agents.run_config import RunConfig
from google.adk.runners import InMemoryRunner
from google.genai import types


async def main():
    load_dotenv(".env")

    if not os.getenv("GOOGLE_API_KEY", "").strip():
        print("没有读取到 API Key。")
        return

    model = os.getenv("GEMINI_MODEL", "").strip()
    if not model:
        print("没有配置 GEMINI_MODEL。")
        return

    tool_calls = []

    def calculate_ticket_total(prices_cents: list[int]) -> dict:
        """计算电影票总价，输入和输出的金额单位均为整数分。

        Args:
            prices_cents: 每张电影票的价格，使用非负整数分。
        """
        if not prices_cents or any(
            type(price) is not int or price < 0
            for price in prices_cents
        ):
            return {"status": "error", "message": "票价必须为非负整数分。"}

        total = sum(prices_cents)
        tool_calls.append(total)
        print(f"本地工具实际执行：票价合计 {total} 分")

        return {
            "status": "ok",
            "total_price_cents": total,
            "currency": "SGD",
        }

    agent = Agent(
        name="festivalfit_tool_check",
        model=model,
        instruction=(
            "你是电影规划工具测试助手。"
            "涉及票价合计时必须调用 calculate_ticket_total，"
            "不得自行计算代替工具。金额使用 SGD 整数分。"
            "工具返回后用中文简短回答，不得编造工具结果。"
        ),
        tools=[calculate_ticket_total],
        generate_content_config=types.GenerateContentConfig(
            temperature=0,
            max_output_tokens=256,
        ),
    )

    runner = InMemoryRunner(
        agent=agent,
        app_name="festivalfit_tool_check",
    )

    session = await runner.session_service.create_session(
        app_name="festivalfit_tool_check",
        user_id="local_test",
    )

    message = types.Content(
        role="user",
        parts=[
            types.Part(
                text="两张电影票分别为1800分和2200分，请使用工具计算总价。"
            )
        ],
    )

    async for event in runner.run_async(
        user_id="local_test",
        session_id=session.id,
        new_message=message,
        run_config=RunConfig(max_llm_calls=3),
    ):
        if event.is_final_response() and event.content:
            for part in event.content.parts or []:
                if part.text:
                    print("Agent 回复：", part.text)

    if tool_calls and all(total == 4000 for total in tool_calls):
        print("ADK 工具调用验证通过。")
    else:
        print("验证未通过：没有观察到预期的工具执行结果。")


if __name__ == "__main__":
    try:
        asyncio.run(asyncio.wait_for(main(), timeout=60))
    except Exception as exc:
        print("ADK 测试失败。")
        print("错误类型：", type(exc).__name__)
        code = getattr(exc, "code", None)
        if code is not None:
            print("错误代码：", code)