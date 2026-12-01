import unittest

from festivalfit.validator import validate_plan


def snapshot():
    return {
        "version": "demo-1", "complete": True,
        "scope": "fixed demo",
        "routes": {"A:B": {"minutes": 25, "mode": "transit"}},
        "screenings": {
            "F01": {"title": "黑球", "movie_id": "M01", "genre": "剧情", "venue_id": "A", "venue": "影院 A", "date": "2026-12-05", "start": "17:30", "end": "19:05", "price_cents": 1800, "sold_out": False},
            "F07": {"title": "暗影回声", "movie_id": "M07", "genre": "悬疑", "venue_id": "B", "venue": "影院 B", "date": "2026-12-05", "start": "19:20", "end": "21:00", "price_cents": 2200, "sold_out": False},
            "F09": {"title": "午夜放映室", "movie_id": "M09", "genre": "悬疑", "venue_id": "B", "venue": "影院 B", "date": "2026-12-05", "start": "19:45", "end": "21:25", "price_cents": 2200, "sold_out": False},
            "F11": {"title": "雨后的城市", "movie_id": "M11", "genre": "剧情", "venue_id": "A", "venue": "影院 A", "date": "2026-12-05", "start": "19:30", "end": "21:10", "price_cents": 1200, "sold_out": False},
        },
    }


def constraints(**overrides):
    value = {"date_start": "2026-12-05", "date_end": "2026-12-05", "buffer_minutes": 10,
             "budget_cents": 4000, "film_count": 2, "required_titles": ["黑球"],
             "excluded_titles": [], "excluded_genres": [], "genre_mode": "prefer", "genres": []}
    value.update(overrides)
    return value


class ValidatorTests(unittest.TestCase):
    def check_codes(self, req, plan, data, expected):
        result = validate_plan(req, plan, data)
        self.assertFalse(result["valid"])
        self.assertTrue(set(expected) <= {e["code"] for e in result["errors"]}, result)
        return result

    def test_validates_f01_f09_and_recomputes_price_and_margin(self):
        result = validate_plan(constraints(), {"screening_ids": ["F01", "F09"], "total_price_cents": 1}, snapshot())
        self.assertTrue(result["valid"])
        self.assertEqual(result["computed_total_cents"], 4000)
        self.assertEqual(result["schedule"][1]["slack_minutes"], 5)

    def test_reports_transfer_shortfall_with_actual_and_required_gap(self):
        result = validate_plan(constraints(), {"screening_ids": ["F01", "F07"]}, snapshot())
        self.assertFalse(result["valid"])
        error = next(error for error in result["errors"] if error["code"] == "TRANSFER_SHORTFALL")
        self.assertEqual((error["actual_gap_min"], error["required_gap_min"], error["shortfall_min"]), (15, 35, 20))

    def test_missing_transit_is_unknown_and_never_valid(self):
        data = snapshot()
        data["routes"] = {}
        result = validate_plan(constraints(), {"screening_ids": ["F01", "F07"]}, data)
        self.assertFalse(result["valid"])
        self.assertTrue(result["indeterminate"])
        self.assertEqual(result["errors"][0]["code"], "TRANSIT_UNKNOWN")

    def test_checks_hard_constraints_from_raw_records(self):
        data = snapshot()
        data["screenings"]["F09"]["sold_out"] = True
        result = validate_plan(constraints(budget_cents=3000), {"screening_ids": ["F01", "F09"]}, data)
        codes = {error["code"] for error in result["errors"]}
        self.assertEqual(codes, {"SOLD_OUT", "BUDGET_EXCEEDED"})

    def test_rejects_unknown_id_and_duplicate_movie(self):
        data = snapshot()
        data["screenings"]["F11"]["movie_id"] = "M01"
        result = validate_plan(constraints(film_count=3), {"screening_ids": ["F01", "F11", "NOPE"]}, data)
        codes = {error["code"] for error in result["errors"]}
        self.assertIn("UNKNOWN_SCREENING", codes)
        self.assertIn("DUPLICATE_MOVIE", codes)

    def test_count_must_watch_and_duplicate_screening(self):
        self.check_codes(constraints(film_count=3, required_titles=["不存在"]),
                         {"screening_ids": ["F01", "F01"]}, snapshot(),
                         ["COUNT_MISMATCH", "MUST_WATCH_MISSING", "DUPLICATE_SCREENING"])

    def test_empty_and_malformed_plans_are_rejected(self):
        for plan in ({"screening_ids": []}, {"screening_ids": "F01"}, {"screening_ids": [{}]}, None):
            with self.subTest(plan=plan):
                self.check_codes(constraints(), plan, snapshot(), ["INVALID_PLAN"])

    def test_money_time_and_transfer_equal_boundaries_pass(self):
        req = constraints(earliest_start="17:30", latest_end="21:25", buffer_minutes=15)
        self.assertTrue(validate_plan(req, {"screening_ids": ["F01", "F09"]}, snapshot())["valid"])

    def test_time_window_order_overlap_and_zero_budget(self):
        self.check_codes(constraints(earliest_start="18:00", latest_end="21:00", budget_cents=0),
                         {"screening_ids": ["F09", "F01"]}, snapshot(),
                         ["OUTSIDE_WINDOW", "ORDER_INVALID", "BUDGET_EXCEEDED"])
        self.check_codes(constraints(required_titles=[]),
                         {"screening_ids": ["F07", "F09"]}, snapshot(), ["OVERLAP"])

    def test_source_duration_is_used_instead_of_proposal_end_or_price(self):
        data = snapshot()
        data["screenings"]["F01"].update(duration_min=120, end="19:05")
        result = self.check_codes(constraints(), {"screening_ids": ["F01", "F09"], "verified": True,
                                                "total_price_cents": 0}, data, ["TRANSFER_SHORTFALL"])
        self.assertEqual(result["schedule"][0]["end_time"], "2026-12-05T19:30:00+08:00")

    def test_unknown_stock_price_and_malformed_raw_data_fail_closed(self):
        for field, value, code in (("sold_out", None, "AVAILABILITY_UNKNOWN"),
                                   ("price_cents", None, "PRICE_UNKNOWN"),
                                   ("price_cents", True, "DATA_INVALID"),
                                   ("start", "bad", "DATA_INVALID"),
                                   ("venue", None, "VENUE_UNKNOWN")):
            data = snapshot()
            if field == "venue":
                del data["screenings"]["F01"]["venue_id"]
            data["screenings"]["F01"][field] = value
            result = self.check_codes(constraints(), {"screening_ids": ["F01", "F09"]}, data, [code])
            self.assertTrue(result["indeterminate"])

    def test_available_text_is_accepted_unknown_stock_is_not(self):
        data = snapshot()
        for film in data["screenings"].values():
            del film["sold_out"]
            film["availability"] = "available"
        self.assertTrue(validate_plan(constraints(), {"screening_ids": ["F01", "F09"]}, data)["valid"])
        data["screenings"]["F01"]["availability"] = "库存未确认"
        self.check_codes(constraints(), {"screening_ids": ["F01", "F09"]}, data, ["AVAILABILITY_UNKNOWN"])

    def test_direction_mode_and_departure_time_are_required_for_real_routes(self):
        for routes in ({"B:A": 25}, {"A:B": {"minutes": 25, "mode": "taxi"}},
                       [{"from": "A", "to": "B", "mode": "transit", "minutes": 25,
                         "valid_from": "2026-12-05T20:00:00+08:00", "valid_until": "2026-12-05T22:00:00+08:00"}]):
            data = snapshot()
            data["routes"] = routes
            self.check_codes(constraints(transport="transit"), {"screening_ids": ["F01", "F09"]}, data, ["TRANSIT_UNKNOWN"])

    def test_route_window_and_explicit_mode(self):
        data = snapshot()
        data["routes"] = [{"from": "A", "to": "B", "mode": "transit", "minutes": 25,
                           "valid_from": "2026-12-05T19:00:00+08:00", "valid_until": "2026-12-05T19:10:00+08:00"}]
        self.assertTrue(validate_plan(constraints(transport="transit"), {"screening_ids": ["F01", "F09"]}, data)["valid"])

    def test_legacy_numeric_routes_require_demo_scope(self):
        data = snapshot()
        data["routes"] = {"A:B": 25}
        self.assertTrue(validate_plan(constraints(), {"screening_ids": ["F01", "F09"]}, data)["valid"])
        data["scope"] = "online sources"
        self.check_codes(constraints(), {"screening_ids": ["F01", "F09"]}, data, ["TRANSIT_UNKNOWN"])

    def test_genre_exclusions_and_preference_semantics(self):
        plan = {"screening_ids": ["F01", "F09"]}
        self.assertTrue(validate_plan(constraints(genres=["恐怖"]), plan, snapshot())["valid"])
        self.check_codes(constraints(genres=["悬疑"], genre_mode="only", excluded_titles=["黑球"],
                                     excluded_genres=["悬疑"]), plan, snapshot(), ["GENRE_MISMATCH", "EXCLUDED_TITLE", "EXCLUDED_GENRE"])

    def test_stale_versions_and_replacement_count(self):
        result = self.check_codes(constraints(request_version=2),
                                 {"request_version": 1, "data_version": "old", "screening_ids": ["F01", "F09"]},
                                 snapshot(), ["STALE_VERSION"])
        result = validate_plan(constraints(), {"screening_ids": ["F01", "F09"]}, snapshot(),
                               old_plan={"screening_ids": ["F01", "F07"]})
        self.assertEqual(result["replacement_count"], 1)

    def test_null_buffer_uses_disclosed_policy_and_zero_is_respected(self):
        result = validate_plan(constraints(buffer_minutes=None), {"screening_ids": ["F01", "F09"]}, snapshot())
        self.assertEqual(result["policy"]["buffer_minutes"], 10)
        self.assertEqual(result["policy"]["buffer_source"], "system_default")
        result = validate_plan(constraints(buffer_minutes=0), {"screening_ids": ["F01", "F09"]}, snapshot())
        self.assertEqual(result["schedule"][1]["slack_minutes"], 15)

    def test_film_identity_falls_back_to_title_without_movie_id(self):
        data = snapshot()
        for film in data["screenings"].values():
            del film["movie_id"]
        data["screenings"]["F11"]["title"] = "黑球"
        self.check_codes(constraints(), {"screening_ids": ["F01", "F11"]}, data, ["DUPLICATE_MOVIE"])

    def test_venue_display_name_can_match_route_without_heuristic_mapping(self):
        data = snapshot()
        for film in data["screenings"].values():
            del film["venue_id"]
        data["routes"] = {"影院 A:影院 B": {"minutes": 25, "mode": "transit"}}
        self.assertTrue(validate_plan(constraints(), {"screening_ids": ["F01", "F09"]}, data)["valid"])

    def test_missing_or_invalid_constraints_do_not_pass(self):
        for req in ({}, constraints(budget_cents=-1), constraints(film_count=True), constraints(notes="必须有英文字幕")):
            result = validate_plan(req, {"screening_ids": ["F01", "F09"]}, snapshot())
            self.assertFalse(result["valid"])

    def test_time_zones_and_multi_day_windows(self):
        data = snapshot()
        data["screenings"]["F09"].update(date="2026-12-06", start="2026-12-06T11:45:00Z", end="2026-12-06T13:25:00Z")
        result = validate_plan(constraints(date_end="2026-12-06", earliest_start="17:30", latest_end="21:25"),
                               {"screening_ids": ["F01", "F09"]}, data)
        self.assertTrue(result["valid"], result)

    def test_repeat_movies_allowed_only_by_explicit_policy(self):
        data = snapshot()
        data["screenings"]["F11"]["movie_id"] = "M01"
        self.assertTrue(validate_plan(constraints(allow_repeat_movie=True), {"screening_ids": ["F01", "F11"]}, data)["valid"])

    def test_incomplete_candidate_domain_does_not_invalidate_known_plan(self):
        data = snapshot()
        del data["complete"]
        self.assertTrue(validate_plan(constraints(), {"screening_ids": ["F01", "F09"]}, data)["valid"])

    def test_malformed_constraints_return_errors_without_crashing(self):
        for req in (None, constraints(date_start="bad"), constraints(genres=3), constraints(notes=None),
                    constraints(buffer_minutes="x"), constraints(budget_cents="x")):
            with self.subTest(req=req):
                result = validate_plan(req, {"screening_ids": ["F01", "F09"]}, snapshot())
                self.assertFalse(result["valid"])

    def test_invalid_duration_does_not_fall_back_to_end(self):
        for duration in (0, -1, True, "120"):
            data = snapshot()
            data["screenings"]["F01"]["duration_min"] = duration
            self.check_codes(constraints(), {"screening_ids": ["F01", "F09"]}, data, ["DATA_INVALID"])

    def test_unspecified_latest_end_still_enforces_end_date(self):
        data = snapshot()
        data["screenings"]["F09"].update(start="23:30", end="2026-12-06T01:00:00+08:00")
        self.check_codes(constraints(), {"screening_ids": ["F01", "F09"]}, data, ["OUTSIDE_WINDOW"])

    def test_seconds_are_not_rounded_into_false_transfer_failures(self):
        data = snapshot()
        data["screenings"]["F01"]["end"] = "19:05:30"
        data["screenings"]["F09"]["start"] = "19:40:30"
        result = validate_plan(constraints(), {"screening_ids": ["F01", "F09"]}, data)
        self.assertTrue(result["valid"], result)

    def test_auto_transport_reports_real_selected_mode(self):
        result = validate_plan(constraints(), {"screening_ids": ["F01", "F09"]}, snapshot())
        self.assertEqual(result["schedule"][1]["mode"], "transit")

    def test_real_routes_without_departure_validity_are_unknown(self):
        data = snapshot()
        data["scope"] = "online cinema snapshot"
        self.check_codes(constraints(), {"screening_ids": ["F01", "F09"]}, data, ["TRANSIT_UNKNOWN"])

    def test_negative_route_and_legacy_mode_mismatch_are_unknown(self):
        for value, req in ((-5, constraints()), (25, constraints(transport="taxi"))):
            data = snapshot()
            data["routes"]["A:B"] = value
            self.check_codes(req, {"screening_ids": ["F01", "F09"]}, data, ["TRANSIT_UNKNOWN"])

    def test_unknown_genre_does_not_assert_known_genre_violation(self):
        data = snapshot()
        data["screenings"]["F09"]["genre"] = None
        result = self.check_codes(constraints(genre_mode="only", genres=["悬疑"], required_titles=[]),
                                  {"screening_ids": ["F09"]}, data, ["GENRE_UNKNOWN"])
        self.assertTrue(result["indeterminate"])
        self.assertNotIn("GENRE_MISMATCH", {e["code"] for e in result["errors"]})

    def test_checks_never_claim_pass_when_source_time_is_invalid(self):
        data = snapshot()
        data["screenings"]["F01"]["start"] = "bad"
        result = validate_plan(constraints(), {"screening_ids": ["F01", "F09"]}, data)
        checks = {check["name"]: check for check in result["checks"]}
        self.assertNotEqual(checks["time_window"]["status"], "passed")
        self.assertIsNone(result["computed_total_cents"])

    def test_inconsistent_time_order_and_unrecognized_fields_fail_closed(self):
        for req in (constraints(earliest_start="22:00", latest_end="18:00"), constraints(unknown_rule=True)):
            self.assertFalse(validate_plan(req, {"screening_ids": ["F01", "F09"]}, snapshot())["valid"])

    def test_movie_ids_and_multiple_genres_are_supported(self):
        data = snapshot()
        data["screenings"]["F01"].update(genre=None, genres=["剧情", "悬疑"])
        result = validate_plan(constraints(genre_mode="only", genres=["悬疑"], must_watch_movie_ids=["M01"]),
                               {"screening_ids": ["F01", "F09"]}, data)
        self.assertTrue(result["valid"], result)

    def test_nan_and_malformed_objects_do_not_escape(self):
        for req in (constraints(transport=[]), constraints(genre_mode=[]), constraints(required_titles=[{}])):
            self.assertFalse(validate_plan(req, {"screening_ids": ["F01", "F09"]}, snapshot())["valid"])

    def test_old_plan_is_validated_and_inputs_not_mutated(self):
        from copy import deepcopy
        data, req = snapshot(), constraints()
        before = deepcopy((data, req))
        result = validate_plan(req, {"screening_ids": ["F01", "F09"]}, data, old_plan={"screening_ids": [{}]})
        self.assertFalse(result["valid"])
        self.assertEqual((data, req), before)

    def test_partial_movie_ids_do_not_let_duplicate_title_pass(self):
        data = snapshot()
        data["screenings"]["F11"]["title"] = "黑球"
        del data["screenings"]["F11"]["movie_id"]
        result = self.check_codes(constraints(), {"screening_ids": ["F01", "F11"]}, data, ["MOVIE_UNKNOWN"])
        self.assertTrue(result["indeterminate"])

    def test_timezone_bearing_daily_bound_returns_error_not_exception(self):
        self.check_codes(constraints(earliest_start="17:00+08:00", latest_end="22:00"),
                         {"screening_ids": ["F01", "F09"]}, snapshot(), ["INVALID_CONSTRAINTS"])

    def test_route_endpoints_cannot_contradict_dictionary_key(self):
        data = snapshot()
        data["scope"] = "live sources"
        data["routes"] = {"A:B": {"from": "B", "to": "A", "depart_at": "2026-12-05T19:05:00+08:00",
                                   "minutes": 25, "mode": "transit"}}
        self.check_codes(constraints(), {"screening_ids": ["F01", "F09"]}, data, ["TRANSIT_UNKNOWN"])

    def test_last_supported_date_does_not_overflow_end_of_window(self):
        data = snapshot()
        for record in data["screenings"].values():
            record["date"] = "9999-12-31"
        result = validate_plan(constraints(date_start="9999-12-31", date_end="9999-12-31"),
                               {"screening_ids": ["F01", "F09"]}, data)
        self.assertTrue(result["valid"], result)
