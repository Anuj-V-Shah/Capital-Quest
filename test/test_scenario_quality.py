"""Tests for the scenario checker; no real AI or banking requests."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scripts import scenario_quality as quality


class ScenarioQualityTests(unittest.TestCase):
    def setUp(self):
        self.student, self.goal, self.job, self.retirement = quality.PROFILES

    def codes(self, result, field="failures"):
        return {issue["code"] for issue in result[field]}

    def test_demo_examples_pass_all_structural_checks(self):
        for profile in quality.PROFILES:
            with self.subTest(profile=profile["id"]):
                self.assertEqual(quality.evaluate_scenario(profile, quality.demo_scenario(profile))["failures"], [])

    def test_malformed_responses_do_not_crash(self):
        for value in (None, [], {"choices": [None, {"financial_impact": []}]}, {"error": "unavailable"}):
            with self.subTest(value=value):
                self.assertTrue(quality.evaluate_scenario(self.student, value)["failures"])

    def test_amount_and_sign_mismatch_and_invalid_boolean_amount(self):
        scenario = quality.demo_scenario(self.student)
        scenario["choices"][0]["description"] = "Pay for supplies. (+$100)"
        scenario["choices"][1]["financial_impact"]["amount"] = True
        codes = self.codes(quality.evaluate_scenario(self.student, scenario))
        self.assertIn("amount_mismatch", codes)
        self.assertIn("amount", codes)

    def test_missing_choices_and_duplicate_descriptions(self):
        scenario = quality.demo_scenario(self.student)
        scenario["choices"][1]["description"] = scenario["choices"][0]["description"]
        scenario["choices"].pop()
        codes = self.codes(quality.evaluate_scenario(self.student, scenario))
        self.assertIn("choice_count", codes)
        self.assertIn("duplicate_choices", codes)

    def test_goal_flags_and_decline_income(self):
        scenario = quality.demo_scenario(self.goal)
        for choice in scenario["choices"]:
            choice["advances_goal"] = True
        self.assertIn("goal_options", self.codes(quality.evaluate_scenario(self.goal, scenario)))
        scenario["choices"][0]["advances_goal"] = "true"
        self.assertIn("goal_flag", self.codes(quality.evaluate_scenario(self.goal, scenario)))
        job = quality.demo_scenario(self.job)
        job["choices"][1]["financial_impact"]["income"] = 40000
        codes = self.codes(quality.evaluate_scenario(self.job, job))
        self.assertIn("decline_income", codes)
        self.assertIn("income_mismatch", codes)

    def test_background_flags_are_warnings_and_require_relevant_profile(self):
        scenario = quality.demo_scenario(self.student)
        scenario["scenario_description"] = "Your college degree qualifies you for a full-time job."
        result = quality.evaluate_scenario(self.student, scenario)
        self.assertEqual(result["failures"], [])
        self.assertEqual(self.codes(result, "warnings"), {"unrecorded_degree", "underage_full_time"})
        result = quality.evaluate_scenario(self.retirement, scenario)
        self.assertEqual(result["warnings"], [])

    def test_report_counts_generation_errors_and_keeps_running(self):
        calls = iter([{"error": "unavailable"}, quality.demo_scenario(self.goal)])
        report = quality.run_evaluation([self.student, self.goal], lambda _: next(calls), 1)
        self.assertEqual(report["summary"]["total"], 2)
        self.assertEqual(report["summary"]["failed"], 1)
        self.assertEqual(report["summary"]["passed"], 1)
        self.assertEqual(report["summary"]["failures_by_code"], {"generation_error": 1})

    def test_demo_cli_writes_json_and_rejects_bad_runs(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "report.json"
            with patch("scripts.scenario_quality.generate_live", side_effect=AssertionError("unexpected API call")):
                self.assertEqual(quality.main(["--demo", "--runs", "2", "--output", str(path)]), 0)
            data = json.loads(path.read_text())
            self.assertEqual(data["mode"], "demo")
            self.assertEqual(data["summary"]["total"], 8)
            self.assertEqual(len(data["results"]), 8)
            with self.assertRaises(SystemExit):
                quality.main(["--demo", "--runs", "0"])

    def test_exceptions_do_not_leak_secret_into_report(self):
        def broken(_):
            raise RuntimeError("secret-value")
        report = quality.run_evaluation([self.student], broken, 1)
        self.assertNotIn("secret-value", json.dumps(report))
        self.assertIn("RuntimeError", json.dumps(report))


if __name__ == "__main__":
    unittest.main()
