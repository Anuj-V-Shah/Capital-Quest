import copy
import os
import random
import secrets
import uuid
from datetime import date
from functools import wraps
from pathlib import Path
from threading import Lock

from flask import Flask, g, request, jsonify, send_from_directory
from flask_cors import CORS

if __package__:
    from . import ai_agent, api_client, limits, session_store
else:
    import ai_agent
    import api_client
    import limits
    import session_store

frontend_dir = Path(__file__).resolve().parent.parent / 'frontend'
app = Flask(__name__, static_folder=str(frontend_dir), static_url_path='')
CORS(app)

PORT = 5001
START_BALANCE = 10000
START_AGE = 16
END_AGE = 67
ROULETTE_NUMBERS = (32, 15, 19, 4, 21, 2, 25, 17, 34, 6, 27, 13, 36, 11, 30, 8, 23, 10, 5, 24, 16, 33, 1, 20, 14, 31, 9, 22, 18, 29, 7, 28, 12, 35, 3, 26)
THEMES = ('developing a hobby or career goal', 'managing an unexpected expense',
          'education or training', 'saving for a future goal',
          'a family or relationship decision', 'weighing financial risk',
          'planning for retirement', 'a practical everyday purchase')

# Local development uses memory; deployed Vercel instances share Redis.
game_sessions = {}
game_locks = {}


def shared_sessions_enabled():
    return bool(os.getenv('VERCEL')) and not app.config.get('TESTING', False)


@app.errorhandler(session_store.SessionStoreError)
def session_storage_error(_error):
    app.logger.error('Shared game session storage is unavailable')
    return jsonify({'error': 'Game storage is temporarily unavailable. Please try again.', 'error_code': 'session_storage_unavailable'}), 503


@app.before_request
def limit_expensive_requests():
    if request.method != 'POST' or request.path not in ('/game/start', '/game/advance-year', '/game/prepare-next', '/game/fast-forward'):
        return None
    try:
        allowed, retry_after = limits.request_budget(request.remote_addr or 'unknown', request.path == '/game/start')
    except limits.LimitStoreUnavailable:
        app.logger.error('Request blocked: usage protection unavailable')
        return jsonify({'error': 'Usage protection is temporarily unavailable. Please try again later.', 'error_code': 'protection_unavailable'}), 503
    if not allowed:
        response = jsonify({'error': 'Too many requests. Please wait before trying again.', 'error_code': 'rate_limited'})
        response.status_code = 429
        response.headers['Retry-After'] = str(retry_after)
        return response
    return None


def one_request_at_a_time(fn):
    """Prevent double-clicks from sending the same Nessie transaction twice."""
    @wraps(fn)
    def wrapped(*args, **kwargs):
        data = request.get_json(silent=True)
        game_id = data.get('gameId') if isinstance(data, dict) else None
        if shared_sessions_enabled():
            try:
                if not isinstance(game_id, str) or str(uuid.UUID(game_id)) != game_id:
                    return jsonify({'error': 'Game session not found.'}), 404
            except ValueError:
                return jsonify({'error': 'Game session not found.'}), 404
            token = session_store.acquire(game_id)
            if token is None:
                return jsonify({'error': 'Another game action is still in progress.'}), 409
            try:
                g.shared_game_id, g.shared_game_token = game_id, token
                g.shared_game_session = session_store.load(game_id)
                if g.shared_game_session is None:
                    return jsonify({'error': 'Game session not found.'}), 404
                result = fn(*args, **kwargs)
                if g.shared_game_session is None:
                    session_store.delete(game_id, token)
                else:
                    session_store.save(game_id, token, g.shared_game_session)
                return result
            finally:
                try:
                    session_store.release(game_id, token)
                except session_store.SessionStoreError:
                    app.logger.error('Could not release game lock; it will expire')
        lock = game_locks.get(game_id) if isinstance(game_id, str) else None
        if lock is None:
            return jsonify({'error': 'Game session not found.'}), 404
        if not lock.acquire(blocking=False):
            return jsonify({'error': 'Another game action is still in progress.'}), 409
        try:
            return fn(*args, **kwargs)
        finally:
            lock.release()
    return wrapped


def public_state(session):
    """Only send information the frontend needs; keep pending choices on the server."""
    return {
        'name': session['name'], 'age': session['age'],
        'currentDate': session['currentDate'].isoformat(),
        'balance': session['balance'], 'income': session['income'],
        'jobTitle': session['jobTitle'], 'life_events': session['life_events'],
        'goal': session['goal'], 'investments': session['investments'],
        'goalProgress': session['goal_progress'],
        'netWorth': session['balance'] + session['investments'],
        'relationship': session['relationship'], 'retired': session['retired'],
        'gamblingChoices': session['gambling_choices'], 'education': session.get('education', 'no college'),
        'internshipCompleted': session.get('internship_completed', False),
    }


def add_transaction(session, kind, amount, description):
    """Record simulated money once, using the same record for balance and history."""
    if amount == 0:
        return
    session['balance'] += amount if kind == 'deposit' else -amount
    session['transactions'].append({
        'type': kind, 'amount': amount, 'description': description,
        'transaction_date': session['currentDate'].isoformat(),
    })


def annual_expenses(age):
    """Illustrative recurring costs, with shared housing after leaving home."""
    if age < 18:
        return 0
    # At 18–22: contribution toward living with family. From 23: a modest
    # shared-home budget in baseline dollars: housing/utilities $14,400, food
    # $4,800, transport $3,600, health $2,400, and other essentials $1,200.
    baseline = 6000 if age <= 22 else 26400
    return round(baseline * 1.025 ** (age - 18))


def apply_year(session):
    """Advance a year and apply that year's salary and expenses."""
    session['age'] += 1
    session['currentDate'] = session['currentDate'].replace(year=session['currentDate'].year + 1)
    # A simple simulated market: annual returns alternate between gains and losses.
    if session['investments']:
        rate = 0.08 if session['age'] % 2 == 0 else -0.04
        session['investments'] = round(session['investments'] * (1 + rate))
    if session.get('college_end_age') and session['age'] == session['college_end_age']:
        session['life_events'].append('Completed the selected college program')
        session['college_end_age'] = None
        session['education'] = 'completed ' + session['education']
    if session.get('college_end_age') and session['age'] < session['college_end_age']:
        add_transaction(session, 'withdrawal', session['college_annual_tuition'], 'Annual College Tuition')
    if session['income'] > 0:
        add_transaction(session, 'deposit', session['income'], session['jobTitle'] + ' Annual Salary')
    if session.get('internship_end_age') == session['age']:
        session['internship_completed'] = True
        session['life_events'].append('Completed a one-year entry-level internship')
        session['jobTitle'], session['income'] = session['internship_previous_job']
        session['internship_end_age'] = None
        session['internship_previous_job'] = None
    if session['age'] >= 18:
        expenses = annual_expenses(session['age'])
        add_transaction(session, 'withdrawal', expenses, 'Annual Living Expenses')


def sync_new_transactions(original, candidate):
    """Send each new ledger entry to Nessie once, after AI generation succeeds."""
    transactions = candidate['transactions'][len(original['transactions']):]
    if transactions and shared_sessions_enabled():
        # Persist an uncertainty marker before any external side effect. If a
        # worker crashes, another worker must not replay a transaction batch.
        original['banking_blocked'] = True
        session_store.save(g.shared_game_id, g.shared_game_token, original)
    for tx in transactions:
        operation = api_client.make_deposit if tx['type'] == 'deposit' else api_client.make_withdrawal
        operation(candidate['accountId'], tx['transaction_date'], tx['amount'], tx['description'])
    original['banking_blocked'] = False


def banking_failure(session):
    # A timeout or partial batch may have reached Nessie. Block retries rather
    # than risk sending the same transactions a second time.
    session['banking_blocked'] = True
    return jsonify({'error': 'Nessie could not confirm a transaction. Start a new game to avoid duplicates.'}), 503


def valid_scenario(scenario):
    if not isinstance(scenario, dict) or not isinstance(scenario.get('scenario_title'), str) or not isinstance(scenario.get('scenario_description'), str):
        return False
    choices = scenario.get('choices')
    if not isinstance(choices, list):
        return False
    if not choices:
        return scenario.get('allow_custom_goal') is True
    for choice in choices:
        if not isinstance(choice, dict) or not isinstance(choice.get('description'), str):
            return False
        impact = choice.get('financial_impact')
        if not isinstance(impact, dict):
            return False
        if 'action' in impact:
            if impact['action'] not in ('DEPOSIT', 'WITHDRAWAL') or type(impact.get('amount')) is not int or impact['amount'] < 0 or not isinstance(impact.get('description'), str):
                return False
        elif type(impact.get('income')) is not int or not 0 <= impact['income'] <= 500000 or not isinstance(impact.get('title'), str):
            return False
    # A scenario should contain one kind of choice, not a mixture of jobs and transactions.
    return all(('action' in c['financial_impact']) == ('action' in choices[0]['financial_impact']) for c in choices)


def goal_scenario_errors(event):
    """Return fixed diagnostic codes only; never include generated or player data."""
    if not isinstance(event, dict):
        return ['not_an_object']
    errors = []
    for field in ('scenario_title', 'scenario_description'):
        if not isinstance(event.get(field), str) or not event[field].strip():
            errors.append('invalid_' + field)
    choices = event.get('choices')
    if not isinstance(choices, list) or len(choices) != 3:
        errors.append('invalid_choice_count')
        return errors
    for choice in choices:
        if not isinstance(choice, dict):
            errors.append('invalid_choice')
            continue
        if not isinstance(choice.get('description'), str) or not choice['description'].strip():
            errors.append('invalid_choice_description')
        impact = choice.get('financial_impact')
        if not isinstance(impact, dict):
            errors.append('invalid_financial_impact')
        else:
            if impact.get('action') not in ('DEPOSIT', 'WITHDRAWAL'):
                errors.append('invalid_action')
            if type(impact.get('amount')) is not int or impact['amount'] < 0:
                errors.append('invalid_amount')
            if not isinstance(impact.get('description'), str) or not impact['description'].strip():
                errors.append('invalid_impact_description')
        if type(choice.get('advances_goal')) is not bool:
            errors.append('invalid_advances_goal')
    if not any(isinstance(c, dict) and c.get('advances_goal') is True for c in choices):
        errors.append('no_goal_progress_choice')
    return list(dict.fromkeys(errors))


def fallback_goal_scenario():
    """Offer a modest, playable decision when AI output fails validation."""
    return {
        'scenario_title': 'Making time for your goal',
        'scenario_description': 'You have a chance to take a small step toward your goal or focus on other priorities.',
        'choices': [
            {'description': 'Research and plan your next step using free resources. (+$0)',
             'financial_impact': {'action': 'DEPOSIT', 'amount': 0, 'description': 'Goal planning'}, 'advances_goal': True},
            {'description': 'Buy a reference book to help plan your next step. (-$30)',
             'financial_impact': {'action': 'WITHDRAWAL', 'amount': 30, 'description': 'Reference book'}, 'advances_goal': True},
            {'description': 'Put the goal aside for now. (+$0)',
             'financial_impact': {'action': 'DEPOSIT', 'amount': 0, 'description': 'Deferred goal'}, 'advances_goal': False},
        ],
    }


def fallback_notice(result):
    """Use only recognized codes in player-visible diagnostics and logs."""
    code = result.get('error_code') if isinstance(result, dict) else None
    if not isinstance(code, str) or code not in ai_agent.ERROR_MESSAGES:
        code = 'invalid_response' if not isinstance(result, dict) or not result.get('error') else 'provider_error'
    return code, ai_agent.ERROR_MESSAGES[code] + ' A prewritten alternative is being used.'


def fallback_regular_scenario(session, job):
    if job:
        income, title = session['income'], session['jobTitle']
        return {'scenario_title': 'Your current job',
                'scenario_description': 'Consider your next career move. You can keep your current job while exploring future options.',
                'choices': [{'description': f'Keep your current job. (Income: ${income:,})',
                             'financial_impact': {'income': income, 'title': title}}]}
    return {'scenario_title': 'An everyday spending decision',
            'scenario_description': 'You can spend on a small optional purchase or save your money for later.',
            'choices': [
                {'description': 'Make the purchase. (-$30)', 'financial_impact': {'action': 'WITHDRAWAL', 'amount': 30, 'description': 'Optional purchase'}},
                {'description': 'Wait and keep the money. (+$0)', 'financial_impact': {'action': 'DEPOSIT', 'amount': 0, 'description': 'Deferred purchase'}},
            ]}


def fallback_summary(session):
    return {'persona_title': 'Your financial journey',
            'summary': 'Your game is complete. The AI summary is unavailable, so this basic summary is shown instead.',
            'best_decision': 'Review your transaction history to identify choices that supported your goals.',
            'worst_decision': 'Review your transaction history for expenses or risks you would handle differently.'}


def first_event(name):
    """Give everyone the same starting decision without calling Gemini."""
    return {
        'scenario_title': 'Your First Job',
        'scenario_description': f'{name}, a local grocery store has offered you a part-time job. Would you like to accept it?',
        'choices': [
            {
                'description': 'Accept the part-time store assistant job. (Income: $12,000 per year)',
                'financial_impact': {'income': 12000, 'title': 'Store Assistant'},
            },
            {
                'description': 'Decline the offer and remain unemployed. (Income: $0 per year)',
                'financial_impact': {'income': 0, 'title': 'Unemployed'},
            },
        ],
    }


def special_event(session):
    """Handwritten choices give important life events predictable game effects."""
    age = session['age']
    def choice(description, action='DEPOSIT', amount=0, effect=None):
        result = {'description': description, 'financial_impact': {
            'action': action, 'amount': amount, 'description': description}}
        if effect:
            result['effect'] = effect
        return result

    if age == 18 and not session['goal']:
        result = ai_agent.generate_goals(session['name'], session['life_events'])
        goals = result.get('goals') if isinstance(result, dict) else None
        if (not isinstance(goals, list) or len(goals) != 2 or
            any(not isinstance(goal, str) or not goal.strip() or len(goal.strip()) > 60 or
                any(char in goal for char in '\r\n') for goal in goals)):
            goals = []
        else:
            goals = [goal.strip() for goal in goals]
        if len({goal.casefold() for goal in goals}) != 2:
            # Keep both parental suggestions available during an AI outage.
            goals = random.sample(('teacher', 'electrician', 'nurse', 'chef',
                                   'architect', 'software developer', 'mechanic', 'artist'), 2)
        return {'scenario_title': 'A dream for the future',
                'scenario_description': f'{session["name"]} is thinking about the future. His parents each have a dream for him, but he can choose his own path.',
                'allow_custom_goal': True,
                'choices': [choice(f'{parent}’s dream: {goal[0].upper() + goal[1:]}', effect=f'goal:{goal}')
                            for parent, goal in zip(('Dad', 'Mom'), goals)]}
    if age == 18 and session['goal'] and not session.get('college_decided', False):
        return {'scenario_title': 'A path after high school',
                'scenario_description': 'Jimmy lives with his parents and can choose college or another path. Tuition is charged each year, with no financial aid or loans modeled. His current job and income stay unchanged.',
                'choices': [
                    choice('Attend community college for two years: $4,800 tuition per year. (-$4,800 now)', 'WITHDRAWAL', 4800, 'college:community'),
                    choice('Attend a public four-year college: $6,930 tuition per year. (-$6,930 now)', 'WITHDRAWAL', 6930, 'college:four_year'),
                    choice('Skip college for now. (+$0)', effect='college:skip')]}
    if age == 19 and session['goal']:
        return {'scenario_title': 'A chance to gain experience',
                'scenario_description': f"{session['name']} can try a one-year entry-level internship related to his goal. It replaces his current job for that year; afterward he returns to his previous job and pay. The internship does not guarantee a future offer.",
                'choices': [
                    {'description': 'Accept the one-year internship. (Income: $18,000 for the year)',
                     'financial_impact': {'income': 18000, 'title': 'Entry-level Intern'}, 'effect': 'start_internship'},
                    {'description': f"Decline and keep your current job. (Income: ${session['income']:,} per year)",
                     'financial_impact': {'income': session['income'], 'title': session['jobTitle']}}]}
    if age == 22 and not session['retired']:
        return {'scenario_title': 'A first step in the workplace',
                'scenario_description': f"{session['name']} is offered an entry-level trainee position with on-the-job training. The role does not require prior specialist experience.",
                'choices': [
                    {'description': 'Accept the trainee position. (Income: $38,000 per year)',
                     'financial_impact': {'income': 38000, 'title': 'Entry-level Trainee'}},
                    {'description': f"Keep your current job. (Income: ${session['income']:,} per year)",
                     'financial_impact': {'income': session['income'], 'title': session['jobTitle']}}]}
    if age in (20, 23, 27, 32, 36) and session['goal']:
        context = session['life_events'] + [f"Recent scenarios (avoid repeating their situations): {session.get('recent_scenarios', [])[-12:]}"]
        # Retry one malformed response; generation has no side effects on the game.
        for attempt in range(2):
            event = ai_agent.generate_goal_scenario(session['name'], age, session['goal'],
                                                    session['balance'], session['income'], context)
            if isinstance(event, dict) and event.get('error'):
                code, notice = fallback_notice(event)
                app.logger.warning('Goal scenario AI failure: %s; using prewritten scenario', code)
                event = fallback_goal_scenario()
                event['notice'] = notice
                break
            errors = goal_scenario_errors(event)
            if not errors:
                break
            app.logger.warning('Goal scenario validation failed (attempt %d): %s',
                               attempt + 1, ', '.join(errors))
        else:
            app.logger.warning('Using prewritten goal scenario after validation failures')
            event = fallback_goal_scenario()
            event['notice'] = fallback_notice(None)[1]
        for item in event['choices']:
            item.pop('custom_amount', None)
            item['effect'] = 'goal_progress' if item.pop('advances_goal') else 'none'
        event.pop('allow_custom_goal', None)
        return event
    if age in (21, 31, 41, 51, 61):
        choices = []
        if session['balance'] >= 1:
            invest = choice('Invest an amount in a simulated stock fund.', 'WITHDRAWAL', 0, 'invest')
            invest['custom_amount'] = True
            choices.append(invest)
        if session['investments']:
            value = session['investments']
            choices.append(choice(f'Sell your fund for its current value of ${value:,}. (+${value:,})', 'DEPOSIT', value, 'sell_investments'))
        choices.append(choice('Leave your money as it is. (+$0)', effect='none'))
        description = ('Choose how much cash to invest. This simulated fund can gain or lose value; you can sell at a later opportunity.'
                       if session['balance'] >= 1 else
                       'Your cash balance is zero or below, so you have no cash available to invest. You can invest at a future opportunity when you have cash.')
        return {'scenario_title': 'A chance to invest', 'scenario_description': description, 'choices': choices}
    if age == 25 or (age == 35 and session['gambling_choices']):
        gamble = choice('Choose an amount to gamble.', 'WITHDRAWAL', 0, 'gamble')
        gamble['custom_amount'] = True
        choices = [gamble] if session['balance'] >= 1 else []
        choices.append(choice('Choose a free activity instead. (+$0)', effect='stop_gambling'))
        description = ('Friends invite you to a casino in Atlantic City. Choose a color or number in the roulette popup. The simplified wheel has 36 numbers and no green pockets. Color pays 1:1; a single number pays 35:1.'
                       if session['balance'] >= 1 else
                       'Friends invite you to a casino in Atlantic City, but your cash balance is zero or below. You have no cash available to bet.')
        return {'scenario_title': 'A gambling decision', 'scenario_description': description, 'choices': choices}
    if age == 28:
        return {'scenario_title': 'A relationship decision', 'scenario_description':
                f'{session["name"]} and his partner discuss marriage and the cost of a celebration.', 'choices': [
                    choice('Have a small wedding; your share costs $15,000. (-$15,000)', 'WITHDRAWAL', 15000, 'marry'),
                    choice('Have a larger wedding; your share costs $35,000. (-$35,000)', 'WITHDRAWAL', 35000, 'marry'),
                    choice('Stay unmarried for now. (+$0)', effect='none')]}
    if age == 55 and not session['retired']:
        return {'scenario_title': 'Consider early retirement', 'scenario_description':
                'Jimmy can retire now, but his salary will stop. Living expenses continue, so consider his savings and investments.', 'choices': [
                    choice('Retire early; annual salary becomes $0. (+$0)', effect='retire'),
                    choice('Keep working for now. (+$0)', effect='none')]}
    return None


def generate_event(session):
    age = session['age']
    specifier = 'N/A'
    if age == START_AGE:
        return first_event(session['name'])
    event = special_event(session)
    if event:
        return event
    context = session['life_events'] + [
        f"Long-term goal: {session['goal'] or 'not chosen yet'}; goal steps completed: {session['goal_progress']}. Relationship: {session['relationship']}.",
        f"Retired: {session['retired']}. Investments: ${session['investments']}. Gambling choices: {session['gambling_choices']}.",
        f"Education: {session.get('education', 'no college')}. Internship completed: {session.get('internship_completed', False)}.",
        f"Recent scenarios to avoid repeating in substance: {session.get('recent_scenarios', [])[-12:]}",
        'Keep choices realistic, age-appropriate, and connected to past decisions. Do not invent a spouse, assets, debts, or a new job.',
    ]
    job = not session['retired'] and ((age < 30 and age % 3 == 1) or (age >= 30 and age % 5 == 0))
    for attempt in range(2):
        if job:
            event = ai_agent.generate_jo(session['name'], age, session['income'], session['jobTitle'], context)
        else:
            specifier = THEMES[(age - 17) % len(THEMES)]
            event = ai_agent.generate_mcq(session['name'], age, session['currentDate'].isoformat(), session['balance'], session['income'], context, specifier)
        if isinstance(event, dict) and event.get('error'):
            break
        if valid_scenario(event) and event['choices'] and all(
            ('income' in c['financial_impact'] and 'action' not in c['financial_impact']) if job
            else ('action' in c['financial_impact'] and 'income' not in c['financial_impact'])
            for c in event['choices']
        ):
            break
        app.logger.warning('Scenario validation failed (attempt %d): invalid_scenario', attempt + 1)
    else:
        event = None
    if event is None or (isinstance(event, dict) and event.get('error')):
        code, notice = fallback_notice(event)
        app.logger.warning('Scenario AI failure: %s; using prewritten scenario', code)
        event = fallback_regular_scenario(session, job)
        event['notice'] = notice
    # Only handwritten events may change the structured state through effects.
    if isinstance(event, dict):
        event.pop('allow_custom_goal', None)
        for choice in event.get('choices', []):
            if isinstance(choice, dict):
                choice.pop('effect', None)
                choice.pop('custom_amount', None)
    return event


def finish_or_event(game_id, candidate, prepared=None):
    """Only save the candidate year after its scenario has been generated successfully."""
    if candidate['age'] >= END_AGE:
        summary = prepared if prepared is not None else retirement_summary(candidate)
        if not isinstance(summary, dict) or not all(isinstance(summary.get(k), str) for k in ('persona_title', 'summary', 'best_decision', 'worst_decision')):
            return jsonify({'error': 'The final summary could not be generated. Please try again.'}), 503
        try:
            sync_new_transactions(g.shared_game_session if shared_sessions_enabled() else game_sessions[game_id], candidate)
        except api_client.NessieError:
            return banking_failure(g.shared_game_session if shared_sessions_enabled() else game_sessions[game_id])
        state = public_state(candidate)
        if shared_sessions_enabled():
            g.shared_game_session = None
        else:
            del game_sessions[game_id]
            game_locks.pop(game_id, None)
        return jsonify({'gameOver': True, 'playerState': state, 'finalSummary': summary})
    scenario = prepared if prepared is not None else generate_event(candidate)
    if isinstance(scenario, dict) and scenario.get('error'):
        return jsonify({'error': scenario['error']}), 503
    if not valid_scenario(scenario):
        return jsonify({'error': 'Gemini returned an incomplete scenario. Your game has not advanced; please try again.'}), 503
    try:
        sync_new_transactions(g.shared_game_session if shared_sessions_enabled() else game_sessions[game_id], candidate)
    except api_client.NessieError:
        return banking_failure(g.shared_game_session if shared_sessions_enabled() else game_sessions[game_id])
    candidate['pending_choices'] = scenario['choices']
    candidate['pending_goal'] = scenario.get('allow_custom_goal') is True
    candidate['recent_titles'].append(scenario['scenario_title'])
    candidate.setdefault('recent_scenarios', []).append(f"{scenario['scenario_title']}: {scenario['scenario_description']}")
    candidate['prepared'] = None
    if shared_sessions_enabled():
        g.shared_game_session = candidate
    else:
        game_sessions[game_id] = candidate
    return jsonify({'gameOver': False, 'playerState': public_state(candidate), 'nextEvent': scenario})


def retirement_summary(session):
    context = session['life_events'] + [
        f"Goal: {session['goal']}; steps completed: {session['goal_progress']}.",
        f"Relationship: {session['relationship']}; retired early: {session['retired']}.",
        f"Cash: ${session['balance']}; investments: ${session['investments']}; modeled net worth: ${session['balance'] + session['investments']}.",
    ]
    summary = ai_agent.generate_fs(session['name'], session['balance'], session['income'], context, session['transactions'])
    if not isinstance(summary, dict) or not all(isinstance(summary.get(k), str) and summary[k].strip() for k in ('persona_title', 'summary', 'best_decision', 'worst_decision')):
        code, notice = fallback_notice(summary)
        app.logger.warning('Retirement summary AI failure: %s; using basic summary', code)
        summary = fallback_summary(session)
        summary['summary'] = notice + ' ' + summary['summary']
    return summary


def get_session():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return {}, None
    game_id = data.get('gameId')
    if not isinstance(game_id, str):
        return data, None
    if shared_sessions_enabled():
        try:
            if str(uuid.UUID(game_id)) != game_id:
                return data, None
        except ValueError:
            return data, None
        if getattr(g, 'shared_game_id', None) == game_id:
            return data, g.shared_game_session
        return data, session_store.load(game_id)
    return data, game_sessions.get(game_id)


@app.route('/')
def index():
    return send_from_directory(frontend_dir, 'index.html')


@app.route('/health', methods=['GET'])
def health():
    return jsonify({'status': 'ok'})


@app.route('/game/start', methods=['POST'])
def start_game():
    data = request.get_json(silent=True)
    if data is None:
        data = {}
    if not isinstance(data, dict):
        return jsonify({'error': 'Please enter a first and last name.'}), 400
    # Nessie requires a first and last name; the game introduces him as Jimmy.
    is_jimmy = 'firstName' not in data and 'lastName' not in data
    first, last = ('Jimmy', 'Quest') if is_jimmy else (data.get('firstName'), data.get('lastName'))
    if not isinstance(first, str) or not isinstance(last, str) or not first.strip() or not last.strip() or len(first) > 100 or len(last) > 100:
        return jsonify({'error': 'Please enter a first and last name (up to 100 characters each).'}), 400
    try:
        customer_id = api_client.create_customer(first.strip(), last.strip())
        account_id = api_client.create_account(customer_id, START_BALANCE)
    except api_client.NessieError:
        return jsonify({'error': 'Could not create a Nessie sandbox account. Please check your key and try again.'}), 503
    game_id = str(uuid.uuid4())
    session = {
        'name': 'Jimmy' if is_jimmy else first.strip() + ' ' + last.strip(), 'age': START_AGE,
        'currentDate': date(date.today().year, 1, 1), 'balance': START_BALANCE,
        'income': 0, 'jobTitle': 'Unemployed', 'life_events': [],
        'goal': None, 'goal_progress': 0, 'investments': 0, 'relationship': 'unmarried',
        'college_decided': False, 'education': 'no college', 'college_end_age': None, 'college_annual_tuition': 0,
        'internship_completed': False, 'internship_end_age': None, 'internship_previous_job': None,
        'retired': False, 'gambling_choices': 0, 'recent_titles': [], 'recent_scenarios': [],
        'transactions': [], 'started': False, 'pending_choices': [], 'pending_goal': False,
        'accountId': account_id, 'banking_blocked': False, 'prepared': None,
    }
    if shared_sessions_enabled():
        session_store.create(game_id, session)
    else:
        game_sessions[game_id] = session
        game_locks[game_id] = Lock()
    return jsonify({'gameId': game_id, 'playerState': public_state(session)})


@app.route('/game/state', methods=['POST'])
def get_game_state():
    _, session = get_session()
    if session is None:
        return jsonify({'error': 'Game session not found.'}), 404
    return jsonify({'playerState': public_state(session)})


@app.route('/game/advance-year', methods=['POST'])
@one_request_at_a_time
def advance_year():
    data, session = get_session()
    if session is None:
        return jsonify({'error': 'Game session not found.'}), 404
    if session['banking_blocked']:
        return banking_failure(session)
    if session['pending_choices'] or session['pending_goal']:
        return jsonify({'error': 'Choose an option before advancing.'}), 400
    candidate = copy.deepcopy(session)
    prepared = candidate.pop('prepared', None)
    college_next = candidate['age'] == 18 and candidate['goal'] is not None and not candidate.get('college_decided', False)
    if candidate['started'] and not college_next:
        apply_year(candidate)
    candidate['started'] = True
    if prepared is not None and prepared['age'] == candidate['age']:
        return finish_or_event(data['gameId'], candidate, prepared['content'])
    return finish_or_event(data['gameId'], candidate)


@app.route('/game/prepare-next', methods=['POST'])
@one_request_at_a_time
def prepare_next():
    """Generate the next event without changing the player's age or moving money."""
    _, session = get_session()
    if session is None:
        return jsonify({'error': 'Game session not found.'}), 404
    if session['banking_blocked']:
        return banking_failure(session)
    if not session['started'] or session['pending_choices'] or session['pending_goal']:
        return jsonify({'error': 'Make the current decision first.'}), 400
    if session['prepared'] is not None:
        return jsonify({'ready': True})

    candidate = copy.deepcopy(session)
    candidate['prepared'] = None
    college_next = candidate['age'] == 18 and candidate['goal'] is not None and not candidate.get('college_decided', False)
    if not college_next:
        apply_year(candidate)
    if candidate['age'] >= END_AGE:
        content = retirement_summary(candidate)
        if not isinstance(content, dict) or not all(isinstance(content.get(k), str) for k in ('persona_title', 'summary', 'best_decision', 'worst_decision')):
            return jsonify({'error': 'Could not prepare the final summary.'}), 503
    else:
        content = generate_event(candidate)
        if not valid_scenario(content):
            return jsonify({'error': 'Could not prepare the next scenario.'}), 503
    session['prepared'] = {'age': candidate['age'], 'content': content}
    return jsonify({'ready': True})


@app.route('/decision/mcq', methods=['POST'])
@app.route('/decision/job', methods=['POST'])
@one_request_at_a_time
def make_decision():
    data, session = get_session()
    if session is None:
        return jsonify({'error': 'Game session not found.'}), 404
    if session['banking_blocked']:
        return banking_failure(session)
    choice = data.get('choice')
    if 'customGoal' in data:
        goal = data['customGoal']
        is_goal_question = session['age'] == 18 and session['goal'] is None and session['pending_goal']
        if (request.path != '/decision/mcq' or not is_goal_question or not isinstance(goal, str) or
            not goal.strip() or len(goal.strip()) > 80 or not goal.strip().isprintable() or
            not any(char.isalpha() for char in goal)):
            return jsonify({'error': 'Enter a goal of up to 80 characters while choosing a goal at age 18.'}), 400
        goal = goal.strip()
        description = f'Pursue a future as: {goal}'
        # Construct the financial effect on the server; the player supplies only the goal text.
        choice = {'description': description, 'financial_impact': {'action': 'DEPOSIT', 'amount': 0,
                  'description': description}, 'effect': f'goal:{goal}'}
    # All other choices must exactly match a choice generated by the server.
    elif choice not in session['pending_choices']:
        return jsonify({'error': 'This choice is not available or has already been used.'}), 400
    roulette_result = None
    if choice.get('custom_amount'):
        amount = data.get('amount')
        if (request.path != '/decision/mcq' or type(amount) is not int or
                amount < 1 or amount > max(0, int(session['balance']))):
            return jsonify({'error': 'Enter a whole-dollar amount between $1 and your available cash.'}), 400
        choice = copy.deepcopy(choice)
        effect = choice['effect']
        if effect == 'gamble':
            selected_color = data.get('color')
            selected_number = data.get('number')
            color_bet = selected_color in ('red', 'black') and selected_number is None
            number_bet = selected_color is None and type(selected_number) is int and 1 <= selected_number <= 36
            if not (color_bet or number_bet):
                return jsonify({'error': 'Choose red, black, or one number from 1 to 36.'}), 400
            landed_number = secrets.choice(ROULETTE_NUMBERS)
            landed_index = ROULETTE_NUMBERS.index(landed_number)
            landed_color = 'red' if landed_index % 2 == 0 else 'black'
            won = selected_color == landed_color if color_bet else selected_number == landed_number
            profit = amount * (35 if number_bet else 1) if won else -amount
            roulette_result = {'bet': amount, 'selectedColor': selected_color, 'selectedNumber': selected_number,
                               'landedNumber': landed_number, 'landedColor': landed_color, 'won': won, 'profit': profit}
            choice['financial_impact']['action'] = 'DEPOSIT' if won else 'WITHDRAWAL'
            selection = selected_color if color_bet else f'number {selected_number}'
            description = f"{'Won' if won else 'Lost'} ${abs(profit):,} on roulette (bet {selection}, landed {landed_number} {landed_color})"
        else:
            description = f'Invested ${amount:,}'
        choice['description'] = description
        choice['financial_impact']['amount'] = abs(profit) if effect == 'gamble' else amount
        choice['financial_impact']['description'] = description
    impact = choice['financial_impact']
    is_mcq = 'action' in impact
    if (request.path == '/decision/mcq') != is_mcq:
        return jsonify({'error': 'Wrong decision type.'}), 400
    if is_mcq:
        kind = 'deposit' if impact['action'] == 'DEPOSIT' else 'withdrawal'
        candidate = copy.deepcopy(session)
        add_transaction(candidate, kind, impact['amount'], impact['description'])
        effect = choice.get('effect')
        if effect == 'invest':
            candidate['investments'] += impact['amount']
        elif effect == 'sell_investments':
            candidate['investments'] = 0
        elif effect == 'marry':
            candidate['relationship'] = 'married'
        elif effect == 'gamble':
            candidate['gambling_choices'] += 1
        elif effect == 'stop_gambling':
            candidate['gambling_choices'] = 0
        elif effect == 'goal_progress':
            candidate['goal_progress'] += 1
        # The choice must match a server-generated pending choice above.
        elif isinstance(effect, str) and effect.startswith('goal:'):
            candidate['goal'] = effect[5:]
        elif isinstance(effect, str) and effect.startswith('college:'):
            candidate['college_decided'] = True
            program = effect.split(':', 1)[1]
            if program != 'skip':
                candidate['education'] = 'community college' if program == 'community' else 'four-year college'
                candidate['college_end_age'] = 20 if program == 'community' else 22
                candidate['college_annual_tuition'] = impact['amount']
        elif effect == 'retire':
            candidate['retired'] = True
            candidate['income'] = 0
            candidate['jobTitle'] = 'Retired'
        try:
            sync_new_transactions(session, candidate)
        except api_client.NessieError:
            return banking_failure(session)
        for key in ('transactions', 'balance', 'investments', 'relationship', 'gambling_choices', 'goal', 'goal_progress', 'retired', 'income', 'jobTitle', 'college_decided', 'education', 'college_end_age', 'college_annual_tuition'):
            session[key] = candidate[key]
        session['life_events'].append(impact['description'])
    else:
        if choice.get('effect') == 'start_internship':
            session['internship_previous_job'] = (session['jobTitle'], session['income'])
            session['internship_end_age'] = session['age'] + 1
        session['income'] = impact['income']
        session['jobTitle'] = impact['title']
        session['life_events'].append(choice['description'])
    session['pending_choices'] = []
    session['pending_goal'] = False
    session['prepared'] = None
    return jsonify({'message': 'Decision processed.', 'playerState': public_state(session),
                    'rouletteResult': roulette_result,
                    'nextDecision': 'college' if session['age'] == 18 and session['goal'] and not session.get('college_decided', False) else None})


@app.route('/game/fast-forward', methods=['POST'])
@one_request_at_a_time
def fast_forward():
    data, session = get_session()
    if session is None:
        return jsonify({'error': 'Game session not found.'}), 404
    if session['banking_blocked']:
        return banking_failure(session)
    target_age = data.get('targetAge')
    if type(target_age) is not int or not session['age'] < target_age <= END_AGE:
        return jsonify({'error': f"Target age must be between {session['age'] + 1} and {END_AGE}."}), 400
    if session['goal'] is None and target_age > 18:
        return jsonify({'error': 'Choose Jimmy’s goal at age 18 before jumping further ahead.'}), 400
    if session['age'] == 18 and session['goal'] and not session.get('college_decided', False):
        return jsonify({'error': 'Choose a college path at age 18 before jumping ahead.'}), 400
    candidate = copy.deepcopy(session)
    candidate['prepared'] = None
    candidate['pending_choices'] = []  # Fast-forward intentionally skips the current event.
    candidate['pending_goal'] = False
    candidate['started'] = True
    while candidate['age'] < target_age:
        apply_year(candidate)
    return finish_or_event(data['gameId'], candidate)


@app.route('/game/history', methods=['POST'])
def get_history():
    _, session = get_session()
    if session is None:
        return jsonify({'error': 'Game session not found.'}), 404
    return jsonify({'transaction_history': list(reversed(session['transactions']))})


if __name__ == '__main__':
    app.run(port=PORT, debug=True)
