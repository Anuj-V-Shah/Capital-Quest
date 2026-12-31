# Capital Quest — Experimental Branch

This is the `improv` branch, where new updates are developed and tested first.
For the latest finalized version, visit the [main branch](https://github.com/Anuj-V-Shah/Capital-Quest/tree/main) or [play the game](https://capital-quest-cyan.vercel.app/).

## Getting ready

Run the commands below from the project root. Install Python 3.12 or newer and
Node.js, then set up the Python dependencies:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

The automated tests below use mock services and do not need API keys. Live
simulations require the Gemini key in `.env` and may use considerable API quota.
For server-mode simulations, also configure the Nessie key and start the app.
See the [developer guide](docs/DEVELOPMENT.md) for configuration and details.

## Automated tests

The backend tests check game progression, decisions and banking, Gemini response
validation and fallback, session storage, usage limits, and the scenario-quality
checker. Run them with:

```bash
python -m unittest discover -s test -v
```

The frontend tests check browser behavior such as animations, decisions, and AI
recovery. Run them with:

```bash
node --test test/test_frontend_videos.js
```

## Simulations

Run complete playthroughs with live Gemini and simulated banking:

```bash
python -m scripts.background_playthroughs --runs 5 --output-dir simulation-runs/my-run
```

Choose a new output directory for each run. The script writes `decisions.csv`
for choices, `endings.csv` for completed games, `failures.csv` for failed runs,
and `status.json` for progress. Some files appear only when they have results.
It stops after three consecutive failures. To stop an active run, press Ctrl+C.
Existing CSV examples are in [simulation-runs](simulation-runs/); future run
outputs remain ignored by Git unless explicitly added.

To inspect scenario topics and repeated titles, run:

```bash
# Direct Gemini calls; no Flask server needed
python -m scripts.simulation --runs 1 --mode offline

# Or, with the app running in another terminal
python -m scripts.simulation --runs 1 --mode server
```

The topic classifier uses keyword heuristics; it does not establish scenario
quality or reliably calculate net worth.

## Scenario quality checks

Run an offline demonstration without API calls, or evaluate live Gemini output:

```bash
python -m scripts.scenario_quality --demo
python -m scripts.scenario_quality --live --runs 1
```

The checker writes `scenario-quality-report.json`, which is ignored by Git.
Live checks use Gemini quota, and the results still need human review.
