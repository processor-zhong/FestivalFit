import unittest

from festivalfit.reference_solver import enumerate_reference
from tests.test_validator import constraints, snapshot


class ReferenceSolverTests(unittest.TestCase):
    def test_finds_feasible_plan_and_minimum_replacement(self):
        result = enumerate_reference(constraints(), snapshot(), old_plan={"screening_ids": ["F01", "F07"]})
        self.assertEqual(result["status"], "feasible")
        self.assertTrue(result["search_complete"])
        self.assertGreaterEqual(result["feasible_count"], 1)
        self.assertEqual(result["min_replacements"], 1)

    def test_proves_infeasible_when_required_movie_is_unavailable(self):
        data = snapshot()
        for screening in data["screenings"].values():
            screening["sold_out"] = True
        result = enumerate_reference(constraints(), data)
        self.assertEqual(result["status"], "proven_infeasible")
        self.assertEqual(result["feasible_count"], 0)

    def test_returns_indeterminate_for_incomplete_candidate_scope(self):
        data = snapshot()
        data["complete"] = False
        result = enumerate_reference(constraints(), data)
        self.assertEqual(result["status"], "indeterminate")
        self.assertFalse(result["search_complete"])

    def test_missing_completeness_is_not_a_global_proof(self):
        data = snapshot()
        del data["complete"]
        result = enumerate_reference(constraints(), data)
        self.assertEqual(result["status"], "indeterminate")

    def test_missing_route_can_hide_solution(self):
        data = snapshot()
        data["routes"] = {}
        result = enumerate_reference(constraints(budget_cents=4000, genres=["悬疑"], genre_mode="only", required_titles=[]), data)
        self.assertEqual(result["status"], "proven_infeasible")
        del data["screenings"]["F11"]
        result = enumerate_reference(constraints(), data)
        self.assertEqual(result["status"], "indeterminate")

    def test_bounded_search_never_proves_infeasible(self):
        result = enumerate_reference(constraints(), snapshot(), max_combinations=1)
        self.assertEqual(result["status"], "indeterminate")
        self.assertFalse(result["search_complete"])

    def test_reference_ranking_and_input_are_deterministic(self):
        from copy import deepcopy
        data = snapshot()
        before = deepcopy(data)
        result = enumerate_reference(constraints(preferred_genres=["悬疑"], genres=["悬疑"]), data)
        self.assertEqual(result["reference_plan"]["screening_ids"], ["F01", "F09"])
        self.assertEqual(data, before)
        result = enumerate_reference(constraints(), data, old_plan={"screening_ids": ["F01", "F11"]})
        self.assertEqual(result["min_replacements"], 0)
        self.assertEqual(result["reference_plan"]["screening_ids"], ["F01", "F11"])

    def test_null_count_searches_nonempty_sizes_without_claiming_user_count(self):
        result = enumerate_reference(constraints(film_count=None), snapshot())
        self.assertEqual(result["status"], "feasible")
        self.assertTrue(result["search_complete"])

    def test_invalid_record_may_hide_solution(self):
        data = snapshot()
        data["screenings"]["F01"]["start"] = None
        result = enumerate_reference(constraints(), data)
        self.assertEqual(result["status"], "indeterminate")

    def test_ids_are_sorted_by_time_instead_of_lexical_order(self):
        data = snapshot()
        data["screenings"]["Z01"] = data["screenings"].pop("F01")
        result = enumerate_reference(constraints(), data)
        self.assertEqual(result["status"], "feasible")
        self.assertEqual(result["feasible_count"], 2)
        self.assertEqual(result["reference_plan"]["screening_ids"][0], "Z01")

    def test_empty_incomplete_or_invalid_inputs_never_prove_infeasible(self):
        for data in (None, {"complete": True}, {"complete": False, "screenings": {}}):
            result = enumerate_reference(constraints(), data)
            self.assertEqual(result["status"], "indeterminate")
        result = enumerate_reference(constraints(film_count=-1), snapshot())
        self.assertEqual(result["status"], "indeterminate")

    def test_time_bound_and_empty_complete_domain(self):
        result = enumerate_reference(constraints(), snapshot(), timeout_seconds=0)
        self.assertEqual(result["status"], "indeterminate")
        data = snapshot()
        data["screenings"] = {}
        self.assertEqual(enumerate_reference(constraints(), data)["status"], "proven_infeasible")

    def test_feasible_witness_with_unknown_other_candidates_has_no_optimum_claim(self):
        data = snapshot()
        data["routes"] = {}
        result = enumerate_reference(constraints(), data, old_plan={"screening_ids": ["F01", "F09"]})
        self.assertEqual(result["status"], "feasible")
        self.assertFalse(result["ranking_complete"])
        self.assertIsNone(result["min_replacements"])

    def test_unknown_genre_never_proves_global_infeasibility(self):
        data = snapshot()
        data["screenings"]["F01"]["genre"] = None
        result = enumerate_reference(constraints(genre_mode="only", genres=["悬疑"]), data)
        self.assertEqual(result["status"], "indeterminate")

    def test_search_limits_validate_options(self):
        for options in ({"max_combinations": -1}, {"max_combinations": True}, {"timeout_seconds": float("nan")}):
            with self.assertRaises(ValueError):
                enumerate_reference(constraints(), snapshot(), **options)

    def test_full_fixture_matches_hand_calculated_reference(self):
        import json
        from pathlib import Path
        root = Path(__file__).resolve().parent.parent / "data" / "evaluation"
        data = json.loads((root / "snapshot.json").read_text(encoding="utf-8"))
        result = enumerate_reference(constraints(), data)
        # Ten two-film combinations. Only F01+F09, F01+F11, F01+F12
        # include the required movie and satisfy overlap/transfer/budget.
        self.assertEqual(result["searched_count"], 10)
        self.assertEqual(result["feasible_count"], 3)
        self.assertEqual(result["reference_plan"]["screening_ids"], ["F01", "F11"])

    def test_huge_count_has_empty_domain_without_overflow(self):
        result = enumerate_reference(constraints(film_count=10 ** 100), snapshot())
        self.assertEqual(result["status"], "proven_infeasible")
        self.assertEqual(result["searched_count"], 0)
