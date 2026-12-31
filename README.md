# Capital Quest 💵

An AI-powered financial life simulation where your choices shape a journey from age 16 to retirement.

## [Play Capital Quest →](https://capital-quest-cyan.vercel.app/)

Open the link in your browser to play. **No installation or API keys are needed.**

## The game

Guide Jimmy through financial decisions about education, work, saving, investing,
relationships, and retirement. Choose a long-term goal, weigh the tradeoffs at
each stage, and see how your decisions affect your finances over time. At the
end, the game presents a financial persona and a summary of the journey.

Gemini generates scenarios using the player's age, finances, goals, and past
choices. Capital One's Nessie sandbox records simulated banking transactions;
no real bank account or money is involved. If both Gemini keys fail, prewritten
scenarios keep the game moving while it checks for AI recovery.

## How it was built

Capital Quest combines a Python/Flask backend with a JavaScript, HTML, and CSS
frontend. It uses Gemini for scenario generation, Nessie for sandbox banking,
Upstash Redis for shared usage limits, and Vercel for hosting.

### From the original to the current app

The [`default` branch](https://github.com/Anuj-V-Shah/Capital-Quest/tree/default)
contains the earlier version. On `improv`, the project evolved through a series
of problems and improvements:

1. **Structure and banking:** Reorganized the code into backend, frontend, and
   scripts; added tests; and introduced a local ledger when Nessie sandbox
   balances did not update during testing. Unconfirmed transfers block a
   session to avoid accidentally repeating transactions.
2. **Gameplay and progression:** Added Jimmy's age-based animations, a fixed
   opening, custom goals, education, careers, investments, gambling, and
   retirement choices. Tightened progression and decision handling, and added
   background preparation for the next scenario.
3. **AI reliability:** Investigated failed playthroughs caused by quota errors,
   outages, and invalid scenarios. Added bounded retries, an optional backup
   key, response validation, safe error categories, and prewritten fallbacks.
4. **Public access and quota protection:** Added request limits and a shared
   Gemini usage budget backed by Upstash, then deployed the app to Vercel.
   Declaring Python dependencies fixed an initial deployment startup failure.
5. **Evaluation:** Added automated tests, playthrough simulations, and a
   scenario-quality checker to assess generated decisions and investigate
   failures without relying solely on manual playtesting.

## Current limitations

On Vercel, game sessions and transaction history are stored in Upstash for up
to seven days after the latest game action. A browser refresh currently starts
a new game; there is no account or save-and-resume feature. Financial outcomes
are illustrative game mechanics, not financial advice.

## For developers

See the [developer guide](docs/DEVELOPMENT.md) for local setup, API configuration,
deployment settings, and details of the game mechanics. Tests and simulation
tools are available on the [`improv` branch](https://github.com/Anuj-V-Shah/Capital-Quest/tree/improv).

## Credits

Built with Google Gemini, Capital One's Nessie sandbox, Flask, Upstash Redis,
and Vercel.
