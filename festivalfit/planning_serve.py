"""使用 B 的离线数据启动 A/B/C/D 联调网页。"""

import argparse
from http.server import ThreadingHTTPServer

from .api import handler_for
from .orchestrator import Orchestrator
from .planning import FestivalPlanning
from .retrieval import FestivalRetrieval
from .storage import Store


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--db", default="festivalfit-c.sqlite3")
    args = parser.parse_args()

    service = Orchestrator(
        Store(args.db),
        FestivalRetrieval(),
        FestivalPlanning(),
        mode="offline-integration",
    )

    with ThreadingHTTPServer(
        ("127.0.0.1", args.port),
        handler_for(service),
    ) as server:
        print(
            f"FestivalFit 离线联调：http://127.0.0.1:{args.port}",
            flush=True,
        )
        server.serve_forever()


if __name__ == "__main__":
    main()