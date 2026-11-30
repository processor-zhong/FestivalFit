"""Run the FestivalFit web app with Member B's Retrieval Agent plugged in.

    python -B -m festivalfit.retrieval.serve            # offline fixture (default)
    python -B -m festivalfit.retrieval.serve --onemap   # fixture screenings + OneMap routes

This only wires components together; it does not change Member A's files.
The planner is still the team's ``DemoPlanning`` until Member C's planner lands.
"""
import argparse
from http.server import ThreadingHTTPServer

from ..api import handler_for
from ..demo import DemoPlanning
from ..orchestrator import Orchestrator
from ..storage import Store
from .agent import FestivalRetrieval
from .fixture import FixtureRoutes, FixtureSource


def build_retrieval(use_onemap: bool = False) -> FestivalRetrieval:
    routes = [FixtureRoutes()]
    if use_onemap:
        from .check_live import ROOT, load_dotenv
        from .onemap import OneMapRoutes
        load_dotenv(ROOT / ".env")
        routes.insert(0, OneMapRoutes())
    return FestivalRetrieval([FixtureSource()], routes)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--db", default="festivalfit.sqlite3")
    parser.add_argument("--onemap", action="store_true", help="try OneMap first for routes")
    args = parser.parse_args()
    service = Orchestrator(Store(args.db), build_retrieval(args.onemap), DemoPlanning(), mode="retrieval")
    with ThreadingHTTPServer(("127.0.0.1", args.port), handler_for(service)) as server:
        print(f"FestivalFit (Retrieval Agent: B) · http://127.0.0.1:{args.port}", flush=True)
        server.serve_forever()


if __name__ == "__main__":
    main()
