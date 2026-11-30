# Retrieval Agent (Member B)

This document describes the Retrieval Agent in `festivalfit/retrieval/`: what it does, how to run it, the data it returns, and what is still open. It follows the team contract in [AGENT_CONTRACTS.md](AGENT_CONTRACTS.md) and the retrieval section of [FESTIVALFIT_HANDOFF.md](../FESTIVALFIT_HANDOFF.md). Member A's files are not modified.

## 1. Status at a glance

| Part | Status |
|---|---|
| `retrieve(context, *, previous, needs)` adapter | Done. First search and follow-up needs, merged and versioned snapshots. |
| Offline fixture (reproducible data) | Done. Keeps the demo IDs F01/F07/F09/F11/F12 unchanged, adds edge cases. |
| Route supplement (`kind: "route"`) | Done with fixture routes. OneMap provider written, **not yet tested live**. |
| Availability refresh (`kind: "refresh"`) | Done for the fixture (sell-out can be simulated). |
| Live screening source (Shaw / Filmhouse) | **Not implemented.** Waiting for a team decision, see section 7. |
| Tests | 22 new unittest cases in `tests/test_retrieval.py`, including an end-to-end run with the team Orchestrator and `DemoPlanning`. No network needed. |

Standard library only, Python 3.9+, same as the rest of the repository.

## 2. Run it

```bash
# all tests (the team's 7 + Retrieval's 22)
python -B -m unittest discover -s tests -v

# web app with the real Retrieval Agent plugged in (offline fixture)
python -B -m festivalfit.retrieval.serve            # http://127.0.0.1:8765

# same, but ask OneMap first for routes (needs OneMap settings, see section 6)
python -B -m festivalfit.retrieval.serve --onemap

# live smoke test of OneMap only; writes retrieval_live_check.txt
python -B -m festivalfit.retrieval.check_live
```

`serve` reuses `api.handler_for` and swaps `DemoRetrieval` for `FestivalRetrieval`. The planner is still `DemoPlanning` until Member C's planner is ready.

To use it from other code:

```python
from festivalfit.retrieval import FestivalRetrieval
service = Orchestrator(store, FestivalRetrieval(), planning)
```

## 3. Files

| File | Purpose |
|---|---|
| `festivalfit/retrieval/agent.py` | `FestivalRetrieval`: contract entry point, record checks, safe pre-filters, title warnings, need handling, merging and versions. |
| `festivalfit/retrieval/fixture.py` + `fixture.json` | Offline screening source and route table (synthetic data). |
| `festivalfit/retrieval/onemap.py` | Route provider for Singapore's official OneMap API (stdlib `urllib`). |
| `festivalfit/retrieval/serve.py` | Starts the web app with this agent. |
| `festivalfit/retrieval/check_live.py` | Manual live check for online parts. |
| `tests/test_retrieval.py` | Offline tests. |
| `.env.example` | Template for local settings. The real `.env` is git-ignored. |

## 4. Snapshot format

The required keys are the ones the Orchestrator checks (`version`, `screenings`) and the ones the demo planner and web page read (`routes`, `scope`, `queried_at`). Everything else is extra and can be ignored safely.

```jsonc
{
  "schema": "retrieval-1",
  "version": "ret-1",                 // ret-2, ret-3 ... after each follow-up call
  "screenings": {
    "F01": {
      "title": "黑球", "genre": "剧情", "genres": ["剧情"],
      "date": "2026-12-05", "start": "17:30", "end": "19:05", "duration_minutes": 95,
      "venue": "影院 A（离线样例）", "venue_id": "A", "address": "…",
      "price_cents": 1800,             // integer SGD cents, or null if unknown
      "poster_url": null, "source_url": null,
      "availability_code": "available", // available | selling_fast | sold_out | unknown
      "availability": "有座（离线样例）",   // display text for the web page
      "source": "offline-fixture"
    }
  },
  "routes": {"A:B": 25},              // minutes; key "FROM:TO" (transit/auto) or "FROM:TO@mode"
  "route_details": {"A:B": {"from": "A", "to": "B", "mode": "transit", "depart_at": "…",
                            "minutes": 25, "status": "ok", "source": "offline-fixture-routes",
                            "queried_at": "…"}},
  "venues": {"A": {"name": "…", "address": "…"}},
  "scope": "固定离线样例（合成数据）",   // shown to the user; "（覆盖不完整）" is appended when incomplete
  "queried_at": "2026-12-01T10:00:00+00:00",
  "coverage": {"dates": ["2026-12-05"], "sources": ["offline-fixture"], "complete": true,
               "screenings_found": 14, "screenings_kept": 9},
  "filters": {"applied": […], "not_applied": […], "excluded": [{"screening_id": "F13", "reason": "ENDS_AFTER_WINDOW"}]},
  "warnings": [{"code": "REQUIRED_TITLE_SIMILAR_TITLES", …}],
  "needs_log": [{"need": {…}, "status": "ok", "key": "A:B"}]
}
```

Rules:

- **Stable IDs.** Venue IDs identify one specific branch, so two branches of the same brand never share an ID. In a date range, the first day keeps the plain ID (`F01`) and later days get a suffix (`F01-D2`), so IDs stay unique.
- **Unknown stays unknown.** A missing price is `null`, not 0. Unknown ticket status is `availability_code: "unknown"`, shown as 「库存未确认」.
- **Invalid records** (missing fields, end before start, negative price, bad URL) are dropped and reported as `INVALID_RECORD_DROPPED`. They never reach the planner.
- **`previous` is never changed.** Each call returns a new dict.

## 5. What the agent decides and what it leaves to planning

Retrieval only removes screenings that can never be part of a valid plan. Everything that depends on combinations is left to planning and validation.

| Applied in retrieval | Left to planning |
|---|---|
| Date range | Total budget of a plan |
| Whole film inside `earliest_start` / `latest_end` | Film count |
| `excluded_titles`, `excluded_genres` | Transfers, buffers, overlaps |
| `genres` when `genre_mode == "only"` | Genre preference (`prefer`) |
| A single ticket already above the total budget | Sold-out screenings: **kept and marked**, so planning can explain why they were skipped |

`required_titles` are never replaced by a different film. The agent reports:

- `REQUIRED_TITLE_NOT_FOUND`, with any IDs that existed but were filtered out (for example, outside the time window).
- `REQUIRED_TITLE_AMBIGUOUS`: no exact match, but similar titles exist. Planning or the Orchestrator should ask the user.
- `REQUIRED_TITLE_SIMILAR_TITLES`: exact match used; similar titles were not substituted.

### Follow-up needs

| `kind` | Fields | Result |
|---|---|---|
| `route` | `from`, `to`, `depart_at`, `mode` | Minutes in `routes[key]` when found, and a full record in `route_details[key]`. |
| `refresh` | `screening_ids` | Re-reads those screenings; changed records are replaced and listed in `needs_log`. |
| anything else | — | Logged as `unsupported`, snapshot unchanged except the version. |

Route statuses in `route_details`:

- `ok`: minutes found.
- `not_found`: the source has no route. This is a fact, not a failure; nothing is guessed.
- `error`: a temporary provider failure. The next provider is tried first.
- `no_provider`: no route provider is configured.
- `invalid_need`: the need was malformed.

`mode: "auto"` is treated as `transit` for now; the team has not fixed the auto rule yet.

**Note for the planner (Member C).** If a route need comes back as `not_found` or `error`, `routes` still has no entry for it. Check `route_details[key]["status"]` before asking for the same route again. A repeated identical need makes the Orchestrator stop the round.

## 6. Configuration and secrets

Only OneMap needs settings. Create a free account at <https://www.onemap.gov.sg/apidocs/register>, copy `.env.example` to `.env` and fill in either `ONEMAP_EMAIL` + `ONEMAP_PASSWORD`, or `ONEMAP_TOKEN`.

- `.env`, `.venv/` and `retrieval_live_check.txt` are in `.gitignore`. Never commit or share them. Each member uses their own account.
- `check_live` prints only "set" or "missing" for each setting, never the values.
- `serve --onemap` and `check_live` read `.env` from the repository root; variables already set in the shell take priority.

OneMap request use is small: one geocode per venue (cached), and one routing call per directed pair, mode and hour (cached). A typical run with one transfer makes 1–3 requests.

## 7. Open items and decisions needed

1. **Live screening source.**
   - Shaw's showtimes page loads its data from an internal JSON endpoint used by its own website. That data has title, runtime, poster, branch, time and seat status, but **no price**.
   - Using an undocumented internal endpoint is a terms-of-use and course-ethics question, so it has not been probed further or implemented.
   - Options for the team or lecturer:
     - (a) Allow polite, low-volume use of the endpoint with clear disclosure.
     - (b) Use only the public HTML pages.
     - (c) Keep the fixture as the official data and present live data as future work.
   - Filmhouse has not been checked yet.
2. **OneMap** is written from the public documentation but was not run against the live service, because the development environment cannot reach it. Run `check_live` on a normal network to confirm.
3. **Fixture venues are synthetic** (no coordinates). With `--onemap` they fall back to the fixture route table. Real venues will carry an address or `lat`/`lon`.
4. **Team rules still to confirm:**
   - The `auto` transport rule.
   - Same-venue transfer time (currently 0 minutes).
   - Cross-midnight screenings (`ends_next_day` is supported but not produced by the fixture).
   - The maximum date range (currently 7 days; longer ranges are cut and marked incomplete).

## 8. Handoff acceptance checklist

| Acceptance item (handoff) | Where it is covered |
|---|---|
| A query can be traced back to its source | `source`, `source_url`, `scope`, `queried_at` on every record. Fixture records are marked as synthetic. |
| Branches of the same brand are distinct | `venue_id` per branch, plus `venues` details. |
| One route need returns data for that direction and time | `test_route_is_merged_with_new_version`, `route_details[*].depart_at`, `mode`. |
| Failed fields are visible to planning | `route_details[*].status`, `warnings`, `coverage.complete`, `null` prices. |
| Follow-up calls keep valid screenings | `test_route_is_merged_with_new_version`, `test_refresh_detects_sell_out`. |
| F01→F07 is 20 minutes short; F01→F09 has a 5-minute margin | `test_transfer_margins_from_handbook`. |
| Reproducible fixed data | `fixture.json`. |
| Minimal real-run sample | Pending the live-source decision (section 7). |
