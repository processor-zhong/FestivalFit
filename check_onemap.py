"""OneMap smoke test. Credentials stay in .env; never printed."""
import argparse
from datetime import datetime

from dotenv import load_dotenv
from festivalfit.retrieval.onemap import OneMapRoutes


def main():
    load_dotenv()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--depart", required=True, help="Singapore departure, e.g. 2026-12-05T15:40:00+08:00")
    args = parser.parse_args()
    try:
        when = datetime.fromisoformat(args.depart)
        if when.tzinfo is None:
            raise ValueError
    except ValueError:
        raise SystemExit("请提供含时区的ISO出发时间。")
    provider = OneMapRoutes()
    if not provider.configured:
        print("OneMap尚未配置。请在本地.env设置ONEMAP_TOKEN，或ONEMAP_EMAIL和ONEMAP_PASSWORD。")
        return
    venues = {
        "filmhouse-golden-mile": {"postal_code": "199589"},
        "shaw-plq": {"postal_code": "409057"},
    }
    try:
        minutes = provider.lookup("filmhouse-golden-mile", "shaw-plq", args.depart,
                                  "transit", venues)
        if minutes is None:
            print("未取得可用路线，不能作为已验证跨影院通勤。")
        else:
            print("OneMap公共交通查询成功：Filmhouse → Shaw PLQ")
            print("出发时间：", args.depart)
            print("预计分钟数（向上取整）：", minutes)
            print("规划时还需加用户缓冲；不保证实际到达时间。")
    except Exception as exc:
        print("OneMap测试失败。错误类型：", type(exc).__name__)
        cause = getattr(exc, "__cause__", None)
        code = getattr(cause, "code", None)
        if code is not None:
            print("HTTP状态：", code)
        print("未输出凭据或完整异常。")


if __name__ == "__main__":
    main()
