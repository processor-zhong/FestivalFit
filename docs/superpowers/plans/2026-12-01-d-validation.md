# D validation implementation plan

Goal: complete independent D modules against the current FestivalFit handoff,
without modifying A's source files or moving any other branch.

Architecture: pure Python validation over screenings/routes dictionaries; bounded
exhaustive combinations as the reference; hand-calculated fixtures; metadata-only
JSONL logs; a reproducible CLI for CSV and JSON evaluation reports. Python standard
library only. The already authorized work is implemented inline in this session.

- [x] Create and switch to `d-validation` from `main` after verifying a clean worktree.
- [x] Write tests for F01/F07 shortfall, F01/F09 margin, unknown fields, constraints,
  versions, chronological ordering, search completeness, replacement ranking and logging.
- [x] Run the new tests and confirm missing D modules produce failures.
- [x] Implement `festivalfit/validator.py`; compare source facts only, return errors
  and unknowns, disclose buffer/transport policies, retain existing A contract.
- [x] Implement bounded `festivalfit/reference_solver.py`; enumerate ordered
  combinations, preserve existence versus proof/optimum distinctions.
- [x] Implement `festivalfit/logging_tools.py` and `festivalfit/evaluation.py` with
  reproducible fixtures, CSV/JSON/JSONL output and null for unmeasured telemetry.
- [x] Test malicious source text, forged planner facts, and immutability.
- [x] Add module contract, known limitations, fixture calculations and run commands.
- [x] Complete read-only code review and fix material findings with regression tests.
- [x] Run full unittest suite, evaluation CLI, JS syntax check and Git scope checks.
- [x] Prepare the verified D-only changes for a commit on `d-validation`; preserve main and other branch tips.

Verification evidence: 76 tests passed (69 D plus 7 original orchestration tests);
30 evaluation cases matched validity and reference labels; JS syntax passed.
Read-only review findings were fixed and confirmed by a follow-up review.

Validation commands:

```sh
python3 -B -m unittest discover -s tests -v
python3 -B -m festivalfit.evaluation --output-dir outputs/d-evaluation
node --check web/app.js
git diff --check
git status --short --branch
```
