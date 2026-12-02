import csv
import json
import tempfile
import unittest
from pathlib import Path

from festivalfit.evaluation import evaluate_cases, write_evaluation_csv
from festivalfit.logging_tools import EventLogger
from tests.test_validator import constraints, snapshot


class LoggingEvaluationTests(unittest.TestCase):
    def test_event_logger_writes_json_lines_without_secrets(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "run.jsonl"
            logger = EventLogger(path, request_id="req-1", data_version="demo-1")
            logger.record("validation", status="ok", api_key="should-not-be-written")
            payload = json.loads(path.read_text(encoding="utf-8").strip())
            self.assertEqual(payload["request_id"], "req-1")
            self.assertNotIn("api_key", payload)

    def test_evaluation_records_expected_validity_and_writes_csv(self):
        cases = [{"case_id": "valid", "constraints": constraints(), "plan": {"screening_ids": ["F01", "F09"]}, "expected_valid": True}]
        records = evaluate_cases(cases, snapshot())
        self.assertEqual(records[0]["actual_valid"], True)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "results.csv"
            write_evaluation_csv(records, path)
            with path.open(newline="") as handle:
                self.assertEqual(next(csv.DictReader(handle))["case_id"], "valid")

    def test_nested_secrets_and_exception_text_do_not_reach_logs(self):
        from festivalfit.logging_tools import read_jsonl
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "events.jsonl"
            logger = EventLogger(path, request_id="r")
            logger.record("tool", payload={"GOOGLE_API_KEY": "sensitive", "normal": "visible"},
                          message="Authorization: Bearer sensitive")
            with self.assertRaises(ValueError):
                with logger.timed("tool"):
                    raise ValueError("secret-from-remote")
            text = path.read_text(encoding="utf-8")
            self.assertNotIn("sensitive", text)
            self.assertNotIn("secret-from-remote", text)
            self.assertEqual(len(read_jsonl(path)), 2)

    def test_evaluation_detects_wrong_infeasibility_and_replanning_gap(self):
        from festivalfit.evaluation import summarize
        cases = [{"case_id": "false_no_solution", "constraints": constraints(),
                  "plan": {"screening_ids": ["F01", "F07"]}, "planner_status": "INFEASIBLE",
                  "expected_valid": False, "expected_reference_status": "feasible", "calls": 2,
                  "old_plan": {"screening_ids": ["F01", "F11"]}},
                 {"case_id": "valid", "constraints": constraints(), "plan": {"screening_ids": ["F01", "F09"]},
                  "expected_valid": True, "expected_reference_status": "feasible"}]
        rows = evaluate_cases(cases, snapshot())
        summary = summarize(rows)
        self.assertEqual(summary["false_infeasible_count"], 1)
        self.assertEqual(summary["feasible_case_count"], 2)
        self.assertEqual(summary["hard_constraint_pass_rate"], 0.5)
        self.assertIsNone(summary["mean_tokens"])

    def test_logger_concurrency_and_reserved_fields(self):
        from concurrent.futures import ThreadPoolExecutor
        from festivalfit.logging_tools import read_jsonl
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "events.jsonl"
            logger = EventLogger(path, request_id="original")
            with ThreadPoolExecutor(max_workers=4) as executor:
                list(executor.map(lambda _: logger.record("validation", request_id="overwrite", calls=1), range(40)))
            records = read_jsonl(path)
            self.assertEqual(len(records), 40)
            self.assertTrue(all(record["request_id"] == "original" for record in records))

    def test_allowed_fields_cannot_carry_nested_secret_objects(self):
        with tempfile.TemporaryDirectory() as directory:
            logger = EventLogger(Path(directory) / "events.jsonl", request_id="r")
            event = logger.record("validation", error_codes={"api_key": "sensitive"}, cost_sgd="sensitive")
            self.assertNotIn("sensitive", json.dumps(event))

    def test_cli_writes_evaluation_artifacts_and_returns_failure_for_bad_expectation(self):
        from festivalfit.evaluation import main
        from contextlib import redirect_stdout
        from io import StringIO
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "snapshot.json").write_text(json.dumps(snapshot()))
            (root / "cases.json").write_text(json.dumps([{"case_id": "bad_label", "constraints": constraints(),
                                                          "plan": {"screening_ids": ["F01", "F09"]}, "expected_valid": False}]))
            with redirect_stdout(StringIO()):
                code = main(["--snapshot", str(root / "snapshot.json"), "--cases", str(root / "cases.json"),
                             "--output-dir", str(root / "out")])
            self.assertEqual(code, 1)
            self.assertTrue((root / "out" / "run_log.jsonl").exists())
            self.assertTrue((root / "out" / "evaluation_results.csv").exists())

    def test_bundled_evaluation_labels_are_reproducible(self):
        from festivalfit.evaluation import summarize
        root = Path(__file__).resolve().parent.parent / "data" / "evaluation"
        rows = evaluate_cases(json.loads((root / "cases.json").read_text(encoding="utf-8")), json.loads((root / "snapshot.json").read_text(encoding="utf-8")))
        self.assertGreaterEqual(len(rows), 20)
        self.assertTrue(summarize(rows)["expectations_passed"], [row for row in rows if not row["valid_match"] or not row["reference_match"]])
