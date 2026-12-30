#!/usr/bin/env python3
"""Evaluate AI scenarios with synthetic profiles, without starting a game.

Run ``python -m scripts.scenario_quality --demo`` for an offline example or
``python -m scripts.scenario_quality --live`` to call Gemini. The JSON report
contains synthetic profiles and model responses; review it before sharing.
"""
import argparse
from collections import Counter
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import sys


# Explicit facts make the review flags interpretable. These are fictional players.
PROFILES = [
    {"id": "student", "kind": "mcq", "name": "Alex", "age": 17,
     "date": "2026-09-01", "balance": 1200, "income": 0,
     "life_events": ["Alex is in high school, has no job, and has no college degree."],
     "specifier": "an unexpected expense and a saving decision"},
    {"id": "goal", "kind": "goal", "name": "Sam", "age": 23,
     "balance": 4000, "income": 30000, "goal": "open a bakery",
     "life_events": ["Sam wants to open a bakery and has no college degree."]},
    {"id": "job", "kind": "job", "name": "Taylor", "age": 25,
     "balance": 8000, "income": 30000, "title": "Store Assistant",
     "life_events": ["Taylor works as a store assistant and has no college degree or completed internship."]},
    {"id": "retirement", "kind": "mcq", "name": "Jordan", "age": 60,
     "date": "2069-01-01", "balance": 25000, "income": 45000,
     "life_events": ["Jordan works in retail and has no recorded spouse."],
     "specifier": "a decision about preparing for retirement"},
]

MONEY_END = re.compile(r"\(([+-])\$([\d,]+(?:\.\d{1,2})?)\)\s*$")
INCOME_END = re.compile(r"\(Income:\s*\$([\d,]+(?:\.\d{1,2})?)\)\s*$", re.I)
# These patterns are intentionally narrow; absence of a flag is not proof of accuracy.
REVIEW_PATTERNS = {
    "unrecorded_degree": r"\b(?:your|their|his|her) (?:college |university )?degree\b|\b(?:graduated|earned a degree)\b",
    "unrecorded_internship": r"\b(?:your|their|his|her) (?:completed )?internship\b|\bcompleted (?:an? |your |their )internship\b",
    "unrecorded_spouse": r"\b(?:your|their|his|her) (?:spouse|husband|wife)\b",
}


def _issue(code, message, choice=None):
    result = {"code": code, "message": message}
    if choice is not None:
        result["choice"] = choice
    return result


def evaluate_scenario(profile, scenario):
    """Return deterministic failures and separate, heuristic review flags."""
    failures, warnings = [], []
    if not isinstance(scenario, dict):
        return {"failures": [_issue("invalid_response", "Response is not a JSON object.")], "warnings": []}
    if scenario.get("error"):
        return {"failures": [_issue("generation_error", str(scenario["error"]))], "warnings": []}
    for key in ("scenario_title", "scenario_description"):
        if not isinstance(scenario.get(key), str) or not scenario[key].strip():
            failures.append(_issue("missing_" + key, f"{key} must be nonempty text."))
    choices = scenario.get("choices")
    expected = 2 if profile["kind"] == "job" else 3
    if not isinstance(choices, list):
        failures.append(_issue("invalid_choices", "choices must be a list."))
        choices = []
    if len(choices) != expected:
        failures.append(_issue("choice_count", f"Expected {expected} choices; got {len(choices)}."))

    descriptions, goal_flags, incomes = [], [], []
    for index, choice in enumerate(choices, 1):
        if not isinstance(choice, dict):
            failures.append(_issue("invalid_choice", "Choice must be an object.", index))
            continue
        description = choice.get("description")
        if not isinstance(description, str) or not description.strip():
            failures.append(_issue("choice_description", "Choice description must be nonempty text.", index))
            description = ""
        else:
            # Ignore the trailing amount when checking for repeated descriptions.
            descriptions.append(re.sub(r"\s*\([^()]*\)\s*$", "", description).strip().casefold())
        impact = choice.get("financial_impact")
        if not isinstance(impact, dict):
            failures.append(_issue("financial_impact", "financial_impact must be an object.", index))
            impact = {}
        if profile["kind"] == "job":
            income = impact.get("income")
            if type(income) is not int or not 0 <= income <= 500000:
                failures.append(_issue("income", "Income must be an integer between 0 and 500000.", index))
            else:
                incomes.append(income)
            if not isinstance(impact.get("title"), str) or not impact["title"].strip():
                failures.append(_issue("job_title", "Job title must be nonempty text.", index))
            match = INCOME_END.search(description)
            if not match:
                failures.append(_issue("displayed_income", "Choice must end with (Income: $amount).", index))
            elif type(income) is int and float(match.group(1).replace(",", "")) != income:
                failures.append(_issue("income_mismatch", "Displayed income does not match financial_impact.income.", index))
        else:
            action, amount = impact.get("action"), impact.get("amount")
            if action not in ("DEPOSIT", "WITHDRAWAL"):
                failures.append(_issue("action", "Action must be DEPOSIT or WITHDRAWAL.", index))
            if type(amount) is not int or amount < 0:
                failures.append(_issue("amount", "Amount must be a nonnegative integer.", index))
            if not isinstance(impact.get("description"), str) or not impact["description"].strip():
                failures.append(_issue("impact_description", "Financial impact description must be nonempty text.", index))
            match = MONEY_END.search(description)
            if not match:
                failures.append(_issue("displayed_amount", "Choice must end with a signed amount such as (-$500).", index))
            elif type(amount) is int and action in ("DEPOSIT", "WITHDRAWAL"):
                displayed = float(match.group(2).replace(",", ""))
                expected_sign = "+" if action == "DEPOSIT" else "-"
                if displayed != amount or match.group(1) != expected_sign:
                    failures.append(_issue("amount_mismatch", "Displayed amount or sign does not match financial impact.", index))
            if profile["kind"] == "goal":
                flag = choice.get("advances_goal")
                if type(flag) is not bool:
                    failures.append(_issue("goal_flag", "advances_goal must be a boolean.", index))
                else:
                    goal_flags.append(flag)
    if len(descriptions) != len(set(descriptions)):
        failures.append(_issue("duplicate_choices", "Choice descriptions must be distinct."))
    if profile["kind"] == "goal" and len(goal_flags) == len(choices) and choices:
        if True not in goal_flags or False not in goal_flags:
            failures.append(_issue("goal_options", "Include at least one goal-advancing choice and one that does not advance it."))
    if profile["kind"] == "job" and len(incomes) == len(choices) and choices and profile["income"] not in incomes:
        failures.append(_issue("decline_income", "One choice must retain the player's current income."))

    text = " ".join(str(scenario.get(k, "")) for k in ("scenario_title", "scenario_description"))
    text += " " + " ".join(c.get("description", "") for c in choices if isinstance(c, dict) and isinstance(c.get("description"), str))
    facts = " ".join(profile.get("life_events", [])).lower()
    known_absences = {"unrecorded_degree": "no college degree", "unrecorded_internship": "no completed internship", "unrecorded_spouse": "no recorded spouse"}
    for code, pattern in REVIEW_PATTERNS.items():
        if known_absences[code] in facts and re.search(pattern, text, re.I):
            warnings.append(_issue(code, "Possible unsupported background detail; review the wording and player facts."))
    if profile["age"] < 18 and re.search(r"\bfull[ -]time (?:job|work|position)\b", text, re.I):
        warnings.append(_issue("underage_full_time", "Possible full-time work for a minor; review context."))
    return {"failures": failures, "warnings": warnings}


def demo_scenario(profile):
    """A consistent, hand-written response for exercising the checker offline."""
    if profile["kind"] == "job":
        return {"scenario_title": "A new role", "scenario_description": "Consider a new position.", "choices": [
            {"description": "Accept the offer. (Income: $35,000)", "financial_impact": {"income": 35000, "title": "Team Lead"}},
            {"description": "Keep your job. (Income: $30,000)", "financial_impact": {"income": 30000, "title": "Store Assistant"}}]}
    choices = [
        {"description": "Pay for supplies. (-$100)", "financial_impact": {"action": "WITHDRAWAL", "amount": 100, "description": "Supplies"}},
        {"description": "Try a free option. (+$0)", "financial_impact": {"action": "DEPOSIT", "amount": 0, "description": "Free option"}},
        {"description": "Wait for now. (+$0)", "financial_impact": {"action": "DEPOSIT", "amount": 0, "description": "Wait"}}]
    if profile["kind"] == "goal":
        for choice, flag in zip(choices, (True, True, False)):
            choice["advances_goal"] = flag
    return {"scenario_title": "A practical choice", "scenario_description": "Consider three options.", "choices": choices}


def generate_live(profile):
    from backend import ai_agent
    if profile["kind"] == "job":
        return ai_agent.generate_jo(profile["name"], profile["age"], profile["income"], profile["title"], profile["life_events"])
    if profile["kind"] == "goal":
        return ai_agent.generate_goal_scenario(profile["name"], profile["age"], profile["goal"], profile["balance"], profile["income"], profile["life_events"])
    return ai_agent.generate_mcq(profile["name"], profile["age"], profile["date"], profile["balance"], profile["income"], profile["life_events"], profile["specifier"])


def run_evaluation(profiles, generator, runs):
    results = []
    for profile in profiles:
        for run in range(1, runs + 1):
            try:
                scenario = generator(profile)
            except Exception as exc:
                # Exception messages may contain request data or secrets.
                scenario = {"error": f"Generation failed ({type(exc).__name__})."}
            evaluation = evaluate_scenario(profile, scenario)
            results.append({"profile_id": profile["id"], "kind": profile["kind"], "run": run,
                            "scenario": scenario, **evaluation})
    counts = Counter(item["code"] for result in results for item in result["failures"])
    flags = Counter(item["code"] for result in results for item in result["warnings"])
    summary = {"total": len(results), "passed": sum(not r["failures"] for r in results),
               "failed": sum(bool(r["failures"]) for r in results),
               "needs_review": sum(bool(r["warnings"]) for r in results),
               "failures_by_code": dict(counts), "review_flags_by_code": dict(flags)}
    return {"generated_at_utc": datetime.now(timezone.utc).isoformat(), "profiles": profiles,
            "summary": summary, "results": results}


def main(argv=None):
    parser = argparse.ArgumentParser(description="Evaluate AI scenarios using fictional player profiles.")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--demo", action="store_true", help="Use offline sample responses; no API calls")
    mode.add_argument("--live", action="store_true", help="Generate scenarios with Gemini (uses API quota)")
    parser.add_argument("--runs", type=int, default=1, help="Samples per profile (default: 1)")
    parser.add_argument("--output", default="scenario-quality-report.json", help="JSON report path")
    args = parser.parse_args(argv)
    if args.runs < 1:
        parser.error("--runs must be at least 1")
    if args.live:
        from dotenv import load_dotenv
        load_dotenv()
        if not os.getenv("GEMINI_API_KEY"):
            parser.error("--live requires GEMINI_API_KEY in the environment or .env")
    report = run_evaluation(PROFILES, generate_live if args.live else demo_scenario, args.runs)
    report["mode"] = "live" if args.live else "demo"
    try:
        Path(args.output).write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    except OSError as exc:
        print(f"Could not write report: {exc}", file=sys.stderr)
        return 2
    summary = report["summary"]
    print(f"{report['mode'].upper()}: {summary['passed']}/{summary['total']} passed; "
          f"{summary['failed']} failed; {summary['needs_review']} flagged for review.")
    for result in report["results"]:
        for issue in result["failures"] + result["warnings"]:
            choice = f" choice {issue['choice']}" if "choice" in issue else ""
            print(f"  {result['profile_id']} run {result['run']}{choice}: {issue['code']} — {issue['message']}")
    print(f"Report: {args.output}")
    print("Review flags are heuristics; passing checks does not establish factual accuracy or financial quality.")
    return 1 if summary["failed"] else 0


if __name__ == "__main__":
    sys.exit(main())
