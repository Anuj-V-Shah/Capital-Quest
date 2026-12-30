"""Run full game playthroughs with real AI and simulated banking.

Each decision and final result is appended to a separate CSV file. The banking
client is replaced only in this process; the running app is not changed.
"""
import argparse
import csv
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import random
import sys
import time
from unittest.mock import patch

from dotenv import load_dotenv
from backend import app as game


def now():
    return datetime.now(timezone.utc).isoformat()


def append_csv(path, record):
    exists = path.exists()
    with path.open('a', encoding='utf-8', newline='') as output:
        writer = csv.DictWriter(output, fieldnames=list(record))
        if not exists:
            writer.writeheader()
        writer.writerow(record)


def update_status(path, status):
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(status, indent=2) + '\n', encoding='utf-8')
    tmp.replace(path)


def simulate(client, run_number, rng, folder, status, status_path, delay=0):
    response = client.post('/game/start', json={'firstName': 'Player', 'lastName': str(run_number)})
    if response.status_code != 200:
        raise RuntimeError(f'Game start returned HTTP {response.status_code}')
    game_id = response.get_json()['gameId']
    decisions = 0
    while decisions < 60:
        status.update(current_run=run_number, current_decisions=decisions, updated_at=now())
        update_status(status_path, status)
        # Pace calls to reduce quota pressure; failed generations do not advance.
        if delay:
            time.sleep(delay)
        for attempt in range(3):
            response = client.post('/game/advance-year', json={'gameId': game_id})
            if response.status_code != 503:
                break
            if attempt < 2:
                time.sleep(30 * (attempt + 1))
        data = response.get_json() or {}
        if response.status_code != 200:
            raise RuntimeError(f'Advance failed at age {game.game_sessions[game_id]["age"]}: HTTP {response.status_code}; {data.get("error", "unknown error")}')
        state = data['playerState']
        status.update(current_age=state['age'], updated_at=now())
        update_status(status_path, status)
        if data.get('gameOver'):
            summary = data['finalSummary']
            append_csv(folder / 'endings.csv', {
                'run': run_number, 'completed_at_utc': now(), 'age': state['age'],
                'goal': state['goal'], 'goal_progress': state['goalProgress'],
                'education': state['education'], 'relationship': state['relationship'],
                'retired_early': state['retired'], 'job_title': state['jobTitle'],
                'annual_income': state['income'], 'cash_balance': state['balance'],
                'investments': state['investments'], 'net_worth': state['netWorth'],
                'decision_count': decisions, 'persona': summary['persona_title'],
                'summary': summary['summary'], 'best_decision': summary['best_decision'],
                'worst_decision': summary['worst_decision']})
            return state
        event = data['nextEvent']
        choices = event.get('choices', [])
        if not choices:
            raise RuntimeError('Scenario contained no selectable choices')
        index = rng.randrange(len(choices))
        selected = choices[index]
        impact = selected['financial_impact']
        endpoint = '/decision/mcq' if 'action' in impact else '/decision/job'
        payload = {'gameId': game_id, 'choice': selected}
        if selected.get('custom_amount'):
            cash = int(state['balance'])
            if cash < 1:
                raise RuntimeError('Custom amount selected without available cash')
            payload['amount'] = min(cash, max(1, int(cash * rng.choice((0.05, 0.15, 0.3)))))
            if selected.get('effect') == 'gamble':
                payload['color'] = rng.choice(('red', 'black'))
        response = client.post(endpoint, json=payload)
        result = response.get_json() or {}
        if response.status_code != 200:
            raise RuntimeError(f'Decision failed at age {state["age"]}: HTTP {response.status_code}; {result.get("error", "unknown error")}')
        after = result['playerState']
        append_csv(folder / 'decisions.csv', {
            'run': run_number, 'at_utc': now(), 'age': state['age'],
            'scenario_title': event.get('scenario_title', ''),
            'scenario_description': event.get('scenario_description', ''),
            'available_choices_json': json.dumps(choices, ensure_ascii=False),
            'choice_number': index + 1, 'choice_description': selected.get('description', ''),
            'choice_effect': selected.get('effect', ''),
            'financial_impact_json': json.dumps(impact, ensure_ascii=False),
            'custom_amount': payload.get('amount', ''), 'roulette_color': payload.get('color', ''),
            'roulette_result_json': json.dumps(result.get('rouletteResult'), ensure_ascii=False),
            'balance_after': after['balance'], 'income_after': after['income'],
            'investments_after': after['investments'], 'net_worth_after': after['netWorth']})
        decisions += 1
    raise RuntimeError('Decision limit reached before retirement')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--runs', type=int, default=20)
    parser.add_argument('--seed', type=int, default=20261229)
    parser.add_argument('--output-dir', required=True)
    parser.add_argument('--resume', action='store_true')
    parser.add_argument('--target-completed', type=int)
    parser.add_argument('--delay', type=float, default=0, help='Seconds between game advances')
    args = parser.parse_args()
    if args.runs < 1 or (args.target_completed is not None and args.target_completed < 1) or args.delay < 0:
        parser.error('--runs and --target-completed must be positive and --delay nonnegative')
    load_dotenv()
    if not os.getenv('GEMINI_API_KEY'):
        parser.error('GEMINI_API_KEY is required')
    folder = Path(args.output_dir)
    folder.mkdir(parents=True, exist_ok=True)
    status_path = folder / 'status.json'
    if args.resume:
        if not status_path.exists():
            parser.error('no previous status to resume')
        status = json.loads(status_path.read_text(encoding='utf-8'))
        if status.get('state') == 'running':
            parser.error('the previous run is still marked running; check it before resuming')
        if args.target_completed is not None and status['completed'] >= args.target_completed:
            print('Target already reached; no new runs started.')
            return 0
        start_run = status['completed'] + status['failed'] + 1
        status.update(state='running', requested=args.runs, target_completed=args.target_completed,
                      resumed_at=now(), updated_at=now(), current_run=None)
    else:
        if status_path.exists() or any((folder / name).exists() for name in ('decisions.csv', 'endings.csv', 'failures.csv')):
            parser.error('output directory already contains a run; choose a new directory')
        start_run = 1
        status = {'state': 'running', 'started_at': now(), 'updated_at': now(),
                  'requested': args.runs, 'target_completed': args.target_completed,
                  'completed': 0, 'failed': 0, 'seed': args.seed,
                  'banking': 'simulated in this process', 'ai': 'live Gemini', 'current_run': None}
    update_status(status_path, status)
    consecutive_failures = 0
    rng = random.Random(args.seed + start_run)
    try:
        with patch.object(game.api_client, 'create_customer', return_value='simulated-customer'), \
             patch.object(game.api_client, 'create_account', return_value='simulated-account'), \
             patch.object(game.api_client, 'make_deposit'), \
             patch.object(game.api_client, 'make_withdrawal'):
            client = game.app.test_client()
            for run in range(start_run, args.runs + 1):
                print(f'Run {run}/{args.runs}: starting', flush=True)
                try:
                    final = simulate(client, run, rng, folder, status, status_path, args.delay)
                    status['completed'] += 1
                    consecutive_failures = 0
                    print(f'Run {run}: finished at age {final["age"]}, net worth ${final["netWorth"]:,.2f}', flush=True)
                except Exception as exc:
                    status['failed'] += 1
                    consecutive_failures += 1
                    # Never include arbitrary exception text; it could contain secrets.
                    message = str(exc) if isinstance(exc, RuntimeError) else type(exc).__name__
                    append_csv(folder / 'failures.csv', {'run': run, 'at_utc': now(), 'error': message})
                    print(f'Run {run}: failed: {message}', flush=True)
                finally:
                    game.game_sessions.clear()
                    game.game_locks.clear()
                    status['updated_at'] = now()
                    update_status(status_path, status)
                if args.target_completed is not None and status['completed'] >= args.target_completed:
                    status['state'] = 'stopped_at_target'
                    break
                if consecutive_failures >= 3:
                    status['state'] = 'stopped_after_repeated_failures'
                    break
            else:
                status['state'] = 'finished'
    except BaseException:
        status['state'] = 'interrupted'
        raise
    finally:
        status['updated_at'] = now()
        status['current_run'] = None
        update_status(status_path, status)
    print(f'Finished: {status["completed"]} completed, {status["failed"]} failed.', flush=True)
    return 0 if status['completed'] >= (args.target_completed or args.runs) else 1


if __name__ == '__main__':
    sys.exit(main())
