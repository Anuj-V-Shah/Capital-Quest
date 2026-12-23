#!/usr/bin/env python3
"""
Sim Topic Counter

Iteratively runs the FinLife simulation several times and counts how many times
AI-generated scenarios (questions) fall into financial and life topics:

- Borrowing
- Saving
- Consuming
- Earning
- Go-to info sources
- Investing
- Insuring
- Comprehending risk

Usage examples:
  python -m scripts.simulation --runs 10                 # Auto-detects mode (server/offline)
  python -m scripts.simulation --runs 50 --mode server   # Uses Flask at http://localhost:5001
  python -m scripts.simulation --runs 20 --mode offline  # Calls ai_agent directly without server
  python -m scripts.simulation --base-url http://localhost:5001 --runs 5

Notes:
- Server mode expects the Flask app (python -m backend.app) to be running locally.
- Offline mode generates scenarios via ai_agent and requires the AI API.
- This is a test script; it does not change the playable game.
- Topic counts and repeated-title checks are heuristics, not guarantees of quality.
- Neither mode tracks investments and debts well enough to calculate net worth.
"""
from __future__ import annotations

import argparse
import random
import re
import sys
import time
from typing import Dict, List, Any, Optional

import requests

# Attempt to import project modules when running from repo root
try:
    from backend import ai_agent  # type: ignore
except Exception:
    ai_agent = None  # Will only be needed in offline mode


TOPICS = [
    "Borrowing",
    "Saving",
    "Consuming",
    "Earning",
    "Go-to info sources",
    "Investing",
    "Insuring",
    "Comprehending risk",
    "Marriage and relationships",
    "Retirement planning",
    "Goals and hobbies",
    "Gambling",
]

# Keyword heuristics for classifying a scenario into the 8 topics
# The classifier inspects scenario_title, scenario_description, and choice descriptions.
TOPIC_KEYWORDS = {
    "Borrowing": [
        "loan", "borrow", "mortgage", "finance", "apr", "debt", "credit card", "credit line",
    ],
    "Saving": [
        "save", "savings", "emergency fund", "set aside", "rainy day", "high-yield", "deposit $",
    ],
    "Consuming": [
        "buy", "purchase", "spend", "shopping", "vacation", "car", "appliance", "rent", "lease",
    ],
    "Earning": [
        "salary", "income", "job", "wage", "promotion", "offer", "side hustle", "overtime",
    ],
    "Go-to info sources": [
        "research", "compare", "reviews", "advisor", "consult", "learn more", "read", "source",
    ],
    "Investing": [
        "invest", "investment", "stock", "bond", "etf", "ira", "401k", "portfolio", "diversify",
    ],
    "Insuring": [
        "insurance", "insured", "premium", "deductible", "coverage", "policy",
    ],
    "Comprehending risk": [
        "risk", "risky", "volatile", "uncertain", "probability", "tolerance",
    ],
    "Marriage and relationships": ["marriage", "married", "wedding", "spouse", "partner"],
    "Retirement planning": ["retire", "retirement", "pension", "401k", "ira"],
    "Goals and hobbies": ["goal", "hobby", "singing", "singer", "artist", "mechanic", "business"],
    "Gambling": ["gambling", "gamble", "casino", "betting", "lottery"],
}


def _normalize_text(s: str) -> str:
    return (s or "").lower()


def _event_text(event: Dict[str, Any]) -> str:
    parts: List[str] = []
    parts.append(_normalize_text(event.get("scenario_title", "")))
    parts.append(_normalize_text(event.get("scenario_description", "")))
    for ch in event.get("choices", []) or []:
        parts.append(_normalize_text(ch.get("description", "")))
        fi = ch.get("financial_impact") or {}
        if isinstance(fi, dict):
            # capture both MCQ and job shapes
            for k in ("description", "title"):
                if k in fi:
                    parts.append(_normalize_text(str(fi[k])))
    return "\n".join(p for p in parts if p)


def classify_event(event: Dict[str, Any]) -> List[str]:
    """Return a list of topic labels matched for the given event.

    - Job scenarios (choices with financial_impact.income) include Earning.
    - MCQ scenarios are classified via keyword heuristics; multiple topics may match.
    - If nothing matches, returns an empty list.
    """
    topics: List[str] = []

    # Detect job scenario by shape (financial_impact has 'income' for job events)
    choices = event.get("choices") or []
    if any(isinstance(c, dict) and isinstance(c.get("financial_impact"), dict) and "income" in c["financial_impact"] for c in choices):
        topics.append("Earning")

    text = _event_text(event)

    for topic, kws in TOPIC_KEYWORDS.items():
        for kw in kws:
            if kw in text:
                topics.append(topic)
                break

    # De-duplicate while preserving order
    seen = set()
    uniq = []
    for t in topics:
        if t not in seen:
            seen.add(t)
            uniq.append(t)
    return uniq


class ServerSimulator:
    def __init__(self, base_url: str):
        self.base_url = base_url.rstrip("/")
        self.session = requests.Session()
        self.last_state: Dict[str, Any] = {}

    def health(self) -> bool:
        try:
            r = self.session.get(f"{self.base_url}/health", timeout=10)
            return r.status_code == 200 or r.status_code == 503  # degraded still okay
        except requests.RequestException:
            return False

    def start_game(self) -> str:
        first = random.choice(["Alex", "Sam", "Taylor", "Jordan", "Riley", "Morgan"]) + str(random.randint(1, 999))
        last = random.choice(["Lee", "Kim", "Patel", "Garcia", "Nguyen", "Brown"]) + str(random.randint(1, 999))
        payload = {"firstName": first, "lastName": last}
        resp = self.session.post(f"{self.base_url}/game/start", json=payload, timeout=20)
        resp.raise_for_status()
        data = resp.json()
        return data["gameId"]

    def advance_year(self, game_id: str) -> Dict[str, Any]:
        resp = self.session.post(f"{self.base_url}/game/advance-year", json={"gameId": game_id}, timeout=200)
        resp.raise_for_status()
        return resp.json()

    def choose(self, game_id: str, choice: Dict[str, Any]):
        impact = choice.get('financial_impact') or {}
        endpoint = '/decision/mcq' if 'action' in impact else '/decision/job'
        resp = self.session.post(f'{self.base_url}{endpoint}', json={'gameId': game_id, 'choice': choice}, timeout=200)
        resp.raise_for_status()

    def run_once(self, max_years: int = 80) -> List[Dict[str, Any]]:
        self.last_state = {}
        game_id = self.start_game()
        events: List[Dict[str, Any]] = []
        for _ in range(max_years):
            data = self.advance_year(game_id)
            self.last_state = data.get("playerState", self.last_state)
            if data.get("gameOver"):
                break
            # When not gameOver, a scenario should be present under nextEvent
            if "nextEvent" in data and isinstance(data["nextEvent"], dict):
                event = dict(data["nextEvent"])
                event["simulation_age"] = data.get("playerState", {}).get("age")
                events.append(event)
                choices = data['nextEvent'].get('choices') or []
                if choices:
                    self.choose(game_id, choices[0])
        return events


# These are prompts for the offline experiment, not features of the live game.
GOALS = ["become a singer", "become an artist", "become a mechanic", "start a business"]
SCENARIO_THEMES = [
    "a realistic step toward the person's long-term goal or hobby",
    "a practical saving decision, considering current income and expenses",
    "an age-appropriate education or skills opportunity",
    "a realistic investment or stock decision, with uncertainty and risk",
    "a relationship or marriage decision with realistic financial tradeoffs, without assuming marriage is mandatory",
    "a decision about gambling or another costly habit, showing risks without glamorizing it",
    "planning for retirement, including whether early retirement may be realistic",
    "an unexpected expense and an emergency fund",
]


class OfflineSimulator:
    START_AGE = 16
    END_AGE = 67

    def __init__(self):
        if ai_agent is None:
            raise RuntimeError("ai_agent module unavailable; run from project root or use server mode.")
        self.balance = 10_000
        self.income = 0
        self.job_title = "Unemployed"
        self.goal = random.choice(GOALS)
        self.life_events = [f"Long-term goal: {self.goal}"]

    @staticmethod
    def _event_type_and_specifier(age: int) -> (str, str):
        if age == 16:
            return "first", ""
        if (age < 30 and age % 3 == 1) or (age >= 30 and age % 5 == 0):
            return "job", ""
        theme = SCENARIO_THEMES[(age - 17) % len(SCENARIO_THEMES)]
        if age < 18 and ("marriage" in theme or "gambling" in theme):
            theme = "a realistic education or hobby decision for a teenager"
        return "mcq", theme

    def _apply_choice(self, choice: Dict[str, Any]):
        impact = choice["financial_impact"]
        if "income" in impact:
            self.income = impact["income"]
            self.job_title = impact["title"]
        elif impact["action"] == "WITHDRAWAL":
            self.balance -= impact["amount"]
        else:
            self.balance += impact["amount"]
        self.life_events.append(choice["description"])

    def run_once(self) -> List[Dict[str, Any]]:
        # The same first scenario and yearly cash rules as the current app.
        from backend.app import annual_expenses, first_event, valid_scenario
        from datetime import date

        events = []
        for age in range(self.START_AGE, self.END_AGE):
            if age > self.START_AGE:
                self.balance += self.income
                if age >= 18:
                    self.balance -= annual_expenses(age)
            event_type, theme = self._event_type_and_specifier(age)
            context = self.life_events + [
                "Keep the scenario realistic and age-appropriate; a 16-year-old attends school and may work part-time, not full-time.",
                "Avoid repeating earlier scenarios. Do not promise investment returns or assume the person is married.",
            ]
            try:
                if event_type == "first":
                    event = first_event("Jimmy")
                elif event_type == "job":
                    event = ai_agent.generate_jo("Jimmy", age, self.income, self.job_title, context)
                else:
                    event = ai_agent.generate_mcq(
                        "Jimmy", age, f"{date.today().year + age - self.START_AGE}-01-01",
                        self.balance, self.income, context,
                        f"{theme}. Relate this to the long-term goal: {self.goal} when appropriate.",
                    )
            except Exception as exc:
                print(f"[warn] Age {age}: scenario generation failed ({type(exc).__name__}); stopping this run.")
                break
            if not valid_scenario(event):
                print(f"[warn] Age {age}: invalid or unavailable scenario; stopping this run.")
                break
            event = dict(event)
            event["simulation_age"] = age
            events.append(event)
            # Random choices explore alternatives rather than always choosing the first one.
            self._apply_choice(random.choice(event["choices"]))
        return events


def audit_events(events: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Flag possible issues for review; keyword matches are not a quality guarantee."""
    titles = set()
    repeated = []
    underage_full_time = []
    for event in events:
        title = re.sub(r"[^a-z0-9]+", " ", event.get("scenario_title", "").lower()).strip()
        if title and title in titles:
            repeated.append(event.get("scenario_title"))
        titles.add(title)
        if event.get("simulation_age") == 16 and re.search(r"\bfull[ -]time\b", _event_text(event)):
            underage_full_time.append(event.get("scenario_title"))
    return {"repeated_titles": repeated, "underage_full_time": underage_full_time}


def report_finances(income: float, balance: float) -> None:
    print(f"  Annual income: ${income:,.2f}; cash balance: ${balance:,.2f}; "
          "net worth: unavailable (assets and debts are not tracked).")


def aggregate_counts(all_events: List[Dict[str, Any]]) -> Dict[str, int]:
    counts = {t: 0 for t in TOPICS}
    for ev in all_events:
        topics = classify_event(ev)
        for t in topics:
            if t in counts:
                counts[t] += 1
    return counts


def main():
    parser = argparse.ArgumentParser(description="Run FinLife simulations and count AI question topics.")
    parser.add_argument("--runs", type=int, default=10, help="Number of simulation runs")
    parser.add_argument("--base-url", type=str, default="http://localhost:5001", help="FinLife server base URL")
    parser.add_argument("--mode", choices=["auto", "server", "offline"], default="auto", help="Run mode")
    args = parser.parse_args()
    if args.runs < 1:
        parser.error("--runs must be at least 1")

    all_events: List[Dict[str, Any]] = []

    mode = args.mode
    server = ServerSimulator(args.base_url)

    if mode == "auto":
        mode = "server" if server.health() else "offline"
        print(f"[info] Auto-selected mode: {mode}")

    if mode == "server":
        if not server.health():
            print("[error] Server not reachable at /health. Start the app (python -m backend.app) or use --mode offline.")
            sys.exit(2)
        for i in range(args.runs):
            try:
                events = server.run_once()
                all_events.extend(events)
                audit = audit_events(events)
                print(f"[run {i+1}/{args.runs}] collected {len(events)} events; repeated titles: {len(audit['repeated_titles'])}; possible full-time work at 16: {len(audit['underage_full_time'])}")
                if 'income' in server.last_state and 'balance' in server.last_state:
                    report_finances(server.last_state['income'], server.last_state['balance'])
                time.sleep(0.2)  # gentle pacing
            except Exception as e:
                print(f"[warn] Run {i+1} failed: {e}")
    else:
        if ai_agent is None:
            print("[error] Offline mode requires running from repo root (ai_agent import failed).")
            sys.exit(3)
        for i in range(args.runs):
            try:
                sim = OfflineSimulator()
                events = sim.run_once()
                all_events.extend(events)
                audit = audit_events(events)
                print(f"[run {i+1}/{args.runs}] goal: {sim.goal}; collected {len(events)} events; repeated titles: {len(audit['repeated_titles'])}; possible full-time work at 16: {len(audit['underage_full_time'])}")
                report_finances(sim.income, sim.balance)
            except Exception as e:
                print(f"[warn] Offline run {i+1} failed: {e}")

    counts = aggregate_counts(all_events)

    total_events = len(all_events)
    print("\n=== Topic Counts ===")
    for t in TOPICS:
        print(f"{t}: {counts[t]}")
    print(f"Total events: {total_events}")

    # Also show coverage ratio per topic
    print("\n=== Topic Coverage (percent of events matching topic) ===")
    if total_events == 0:
        print("No events collected.")
    else:
        for t in TOPICS:
            pct = 100.0 * counts[t] / total_events
            print(f"{t}: {pct:.1f}%")


if __name__ == "__main__":
    main()
