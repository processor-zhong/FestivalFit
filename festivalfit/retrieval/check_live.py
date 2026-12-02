"""Live smoke test for Member B's online pieces (needs internet; not part of unittest).

    python -B -m festivalfit.retrieval.check_live

Reads ONEMAP_* settings from the environment or from a local ``.env`` file in
the repository root (``.env`` is git-ignored). Secret values are never printed.
Writes the outcome to ``retrieval_live_check.txt`` (also git-ignored).
"""
import os
from pathlib import Path

from ..contracts import RetryableError
from .onemap import OneMapRoutes

ROOT = Path(__file__).resolve().parents[2]
# Two public landmarks with approximate coordinates, used only as a smoke test.
PROBE = {"ORCHARD": {"lat": 1.3005, "lon": 103.8452}, "MARINA": {"lat": 1.2834, "lon": 103.8607}}


def load_dotenv(path: Path) -> None:
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def main() -> int:
    load_dotenv(ROOT / ".env")
    lines = []
    om = OneMapRoutes()
    names = ("ONEMAP_TOKEN", "ONEMAP_EMAIL", "ONEMAP_PASSWORD")
    lines.append("OneMap settings: " + ", ".join(f"{n}={'set' if os.getenv(n) else 'missing'}" for n in names))
    ok = False
    if not om.configured:
        lines.append("RESULT: SKIPPED - OneMap is not configured.")
    else:
        try:
            for mode in ("transit", "walk"):
                minutes = om.lookup("ORCHARD", "MARINA", None, mode, venues=PROBE)
                lines.append(f"Orchard -> Marina Bay ({mode}): {minutes} min")
            ok = True
            lines.append("RESULT: PASS")
        except RetryableError as exc:
            lines.append(f"RESULT: FAIL - {exc}")
    text = "\n".join(lines)
    print(text)
    (ROOT / "retrieval_live_check.txt").write_text(text + "\n", encoding="utf-8")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
