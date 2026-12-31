# Developer Guide

This guide covers running, testing, and deploying Capital Quest. To play the live game, visit [Capital Quest](https://capital-quest-cyan.vercel.app/).

## Project Structure

```
Capital-Quest/
├── backend/
│   ├── app.py              # Flask application and game logic
│   ├── ai_agent.py         # AI scenario and summary generation
│   └── api_client.py       # Nessie sandbox API client
├── frontend/
│   ├── index.html          # Game UI
│   ├── script.js           # Frontend game controller
│   ├── style.css           # Styling
│   └── assets/
│       ├── images/         # Game logo
│       └── videos/         # Character animations
├── scripts/
│   ├── simulation.py       # Automated simulation and topic classifier
│   ├── background_playthroughs.py # Full games with simulated banking
│   └── scenario_quality.py # Scenario evaluation for fictional profiles
├── test/                   # Backend unit tests
├── requirements.txt
└── .env                    # Local API keys (not committed)
```

## Setup Instructions

### 1. Prerequisites
- Python 3.12+
- Google Gemini API key ([Get one here](https://aistudio.google.com/apikey))
- Capital One Nessie API key ([Nessie getting started](https://prod.nessieisreal.com/getting-started))

### 2. Installation

```bash
# Clone the repository
git clone --branch improv https://github.com/Anuj-V-Shah/Capital-Quest.git
cd Capital-Quest

# Create and activate a virtual environment, then install dependencies
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

### 3. Environment Configuration

Create a `.env` file in the project root:

```env
GEMINI_API_KEY=your_gemini_api_key_here
CAPITAL_ONE_API_KEY=your_nessie_api_key_here
# Required for automatic prewritten fallbacks: a second Gemini key
GEMINI_API_KEY_FALLBACK=your_second_gemini_api_key_here
```

The backup key is tried if the primary Gemini request fails or returns invalid
content. Both keys must be tried before the app uses a prewritten fallback.
If the backup key is missing, the request fails and the player can retry. Keys in the same Google Cloud project
share rate limits; a different project may have separate quota. Both keys use
the same Gemini model, so a service-wide outage can affect both. Restart the
app and any simulations after changing `.env`.
The older `GEMINI_BACKUP_API_KEY` name is also supported; if both are set,
`GEMINI_API_KEY_FALLBACK` takes precedence.

### Usage limits for a public deployment

The server defaults to 30 protected requests per client per minute, 5 game
starts per client per hour, 50 starts globally per hour, and 30 Gemini calls
per minute / 300 per UTC day globally. Each actual Gemini call counts, including
retries and the fallback key. These are fixed windows. Adjust the positive
integer environment variables `CAPITAL_QUEST_REQUESTS_PER_MINUTE`,
`CAPITAL_QUEST_STARTS_PER_HOUR`, `CAPITAL_QUEST_GLOBAL_STARTS_PER_HOUR`,
`CAPITAL_QUEST_AI_CALLS_PER_MINUTE`, and `CAPITAL_QUEST_AI_CALLS_PER_DAY` to
match your quota. If the budget prevents either key from being tried, the
request fails and the player can retry after the limit resets.

Locally, processes on the same machine share a SQLite counter in the system
temporary directory; set `CAPITAL_QUEST_LIMIT_DB` to a shared writable path to
change it. The file must persist and be shared by all workers. For Vercel,
connect an Upstash Redis database through the Vercel Marketplace, which provides
`KV_REST_API_URL` and `KV_REST_API_TOKEN`. A separately configured Upstash
database can instead use `UPSTASH_REDIS_REST_URL` and
`UPSTASH_REDIS_REST_TOKEN`. Do not put the
token in frontend code. With no shared store, or if it is unavailable, protected
requests fail closed and Gemini calls are blocked. Set the variables before
deploying; local SQLite counters do not protect multiple serverless instances.

The per-client limit uses the connection address, not client-supplied forwarded
headers. Behind a proxy, multiple players may share one limit; use a trusted
platform firewall for reliable per-client enforcement. The global cap is shared
by everyone and can be exhausted by an attacker, so also configure provider
quotas and platform bot/rate protection. A separate deployment or application
using the same Gemini key can consume quota outside this app's cap.

The game retries a temporary Gemini outage or timeout once and tries the backup
key when configured. If both keys are tried and generation still fails, it can
use a prewritten scenario or a basic retirement summary. While a fallback is in
use and the game remains open, the browser checks Gemini in the background,
starting after 30 seconds and increasing the interval up to five minutes. These
checks count toward the same AI budget. Normal generation also tries Gemini
again, and a recovered connection can refresh an already-prepared fallback
without replacing the player's current decision.
The game displays a short reason, and the server logs a category such as
`quota_exceeded`, `authentication_failed`, `timeout`, `service_unavailable`,
`connection_failed`, or `invalid_response`. These diagnostics do not include
keys, prompts, or generated text. A prewritten job decision keeps the current
job and income; it does not create a new offer.

### 4. Run the Application

```bash
# Activate the virtual environment if it is not already active
source .venv/bin/activate

# Start the Flask server from the project root
python -m backend.app

# Server will run on http://localhost:5001
```

### 5. Open the Game

Open `frontend/index.html` in a web browser or serve the frontend via a local web server:

```bash
# Option 1: Direct file open
# Just double-click index.html

# Option 2: Simple HTTP server
python -m http.server 8000 --directory frontend
# Then navigate to http://localhost:8000
```

## API Endpoints

### Game Management
- `POST /game/start` - Initialize a new game session
- `POST /game/state` - Get current player state
- `POST /game/advance-year` - Progress to the next year
- `POST /game/prepare-next` - Generate the next scenario without advancing the game
- `POST /game/fast-forward` - Internal simulation endpoint (not shown in the game UI)
- `POST /game/history` - Retrieve transaction history

### Decision Handling
- `POST /decision/mcq` - Process multiple-choice scenario decision
- `POST /decision/job` - Process job offer decision

## Game Mechanics

### Age Progression
- **Start**: Age 16 with $10,000 starting balance
- **Adult Life** (18-66): While Jimmy lives with his parents through age 22, his living contribution begins at $6,000 at age 18 and rises by 2.5% annually. From age 23, recurring essentials use an illustrative shared-housing budget, increased by the same inflation assumption
- **Retirement**: Age 67 triggers game over and final analysis

### Event Types

**Job Offers** (`event_type: "job"`)
- Triggered periodically based on age
- Income scales with age and career progression
- Connected to past life events

**Multiple-Choice Scenarios** (`event_type: "mcq"`)
- Handwritten goal, education, investment, gambling, and relationship events
- AI-generated financial dilemmas throughout life, with prewritten fallbacks
- Choices with varying financial impacts

### Financial System
- Each new game creates a Nessie sandbox customer and checking account. Deposits and withdrawals are sent to Nessie over HTTPS.
- The application also keeps a session ledger for the displayed balance and transaction log, including negative balances. Nessie account balances did not update during testing, so the game calculates the balance from its recorded transactions.
- If a transaction cannot be confirmed, the game stops that session rather than automatically repeating a potentially successful transaction.
- Balance updated after each decision
- Annual salary deposits (if employed)
- Age-based living expenses deductions

## Running tests

From the project root, run `python -m unittest discover -s test -v`. The tests use mocked AI responses and do not call Gemini or Nessie.

## Simulation & Analysis

In the playable game, choose a suggested long-term goal for Jimmy or enter your
own when he turns 18. Gemini uses that goal to generate later decisions. His
choices can build goal steps, and later years include investment, gambling,
relationship, and early-retirement decisions. Early retirement stops salary
but the game continues to age 67. After choosing a goal, continue to the college decision without advancing a year. At 19, Jimmy can choose a one-year internship that temporarily replaces his current job; it is only recorded as completed after that year. At 22, a general trainee position is offered without assuming specialist credentials. Community college costs $4,800 annually for two years; a four-year college costs $6,930 annually for four years. These simplified tuition amounts exclude fees, aid, loans, and changes to work hours; completion is recorded after the modeled years, without an automatic salary increase.

Annual income and modeled net worth are displayed; available cash is shown when entering an investment or gambling amount.
The simulated fund alternates between +8% and -4% per year; these are fixed
game rules, not real stock returns. Net worth is cash plus the simulated fund:
the game does not separately model property, loans, or other assets and debts.
Nessie records the cash transfers; fund values are stored in the game session.
Locally, sessions are in memory. On Vercel, sessions are stored in Upstash Redis
and expire seven days after the last saved action; each game action uses a
shared lock. An uncertainty marker is saved before Nessie transactions so a
worker crash does not automatically replay a potentially completed transfer.
The browser does not yet resume a session after a page refresh.

The `scripts/simulation.py` script enables automated gameplay for research purposes:

```bash
# Run 10 simulations (auto-detects mode)
python -m scripts.simulation --runs 10

# Server mode (requires Flask app running)
python -m scripts.simulation --runs 20 --mode server

# Offline mode (direct AI agent calls)
python -m scripts.simulation --runs 15 --mode offline
```

**Topic Classification**: Scenarios are categorized into 8 financial literacy topics:
- Borrowing
- Saving
- Consuming
- Earning
- Go-to info sources
- Investing
- Insuring
- Comprehending risk

## AI Scenario Quality Checker

The checker generates scenarios for four **fictional** player profiles and
checks everyday decisions, goal decisions, and job offers. It checks required
fields, choice counts, distinct choice text, financial amounts and signs,
goal flags, and whether one job choice retains the current income. A few
keyword rules flag possible invented background details for human review.

Try it without calling any APIs:

```bash
python -m scripts.scenario_quality --demo
```

To evaluate live Gemini responses, first configure `GEMINI_API_KEY` in `.env`:

```bash
python -m scripts.scenario_quality --live --runs 2
```

This makes one Gemini generation per profile per run (8 calls in this example),
plus any retry by the AI client, and can use API quota or incur charges. It does
not start a game or call Nessie. The checker prints a summary and writes
`scenario-quality-report.json`; use `--output path/to/report.json` to change the
location. The default report is ignored by Git. Reports include synthetic
profiles and complete model responses, so review them before sharing. Exit status
is 0 when all deterministic checks pass, 1 for failed checks or generation
errors, and 2 for command or report-writing errors.

Warnings are heuristic review prompts, not proven errors. Passing the checks
does not establish factual accuracy, age appropriateness, scenario variety, or
sound financial advice. Review generated scenarios manually as well. The demo
uses hand-written examples; its results do not measure Gemini's performance.

## AI Prompt Engineering

### Scenario Generation (`ai_agent.generate_mcq`)
- Context-aware: Uses player's age, balance, income, and life events
- Topic-focused: Can target specific life events (college, car, house)
- Structured output: Returns JSON with scenario title, description, and 3 choices

### Job Offers (`ai_agent.generate_jo`)
- Career progression logic
- Income scaling with age (max $500k)
- Connected to player's past decisions

### Final Summary (`ai_agent.generate_fs`)
- Analyzes complete transaction history
- Generates financial persona (e.g., "The Cautious Saver")
- Identifies best and worst financial decisions

## Configuration Constants

```python
PORT = 5001              # Flask server port
START_BALANCE = 10000    # Initial checking balance
START_AGE = 16          # Game start age
END_AGE = 67            # Retirement age
```

From age 23, the game assumes a shared home and an illustrative baseline of $26,400 per year for recurring essentials: $14,400 for housing and utilities, $4,800 for food, $3,600 for transportation, $2,400 for health, and $1,200 for other essentials. These are game assumptions, not local survey estimates. They do not adjust to income, household size, or actual housing choices; they exclude taxes and may overlap with some scenario spending. The game applies an assumed 2.5% inflation per year from age 18; this is a projection, not a forecast. Actual costs can be higher; the [MIT living wage calculator for Nassau County](https://livingwage.mit.edu/counties/36059) estimates basic costs for an adult supporting themselves. Before age 18, living expenses are assumed to be covered by family. Ages 18–22 use an illustrative $6,000 annual family contribution at age 18, increasing 2.5% per year; this amount is a game assumption, not a survey estimate. The college tuition examples use [CUNY resident tuition](https://www.cuny.edu/admissions/undergraduate/tuition/).

Wedding choices use illustrative player shares of $15,000 and $35,000; actual costs vary. [The Knot's NYC estimate](https://www.theknot.com/content/average-wedding-cost-nyc) is a benchmark for a full wedding, not a required price. The Atlantic City roulette popup uses a simplified 36-number wheel with no green zero. A red or black bet has a 50% chance and pays 1:1; a single-number bet has a 1-in-36 chance and pays 35:1. Winnings are net profits. Real roulette has green pockets and a house edge. Investments are limited to available cash and use the simulated returns described above.

## Known Issues & Considerations

- The browser does not save its session ID, so refreshing the page starts a new game
- No player authentication system
- API rate limits may affect rapid gameplay
- Character videos are stored in `frontend/assets/videos/`

## Future Enhancements

- Persistent database for game state
- Multiplayer/leaderboard features
- More sophisticated investment mechanics
- Loan and debt management systems
- Insurance and risk modeling
- Expanded AI scenario variety
