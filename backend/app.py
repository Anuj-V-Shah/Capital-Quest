import copy
import uuid
from datetime import date
from functools import wraps
from pathlib import Path
from threading import Lock

from flask import Flask, request, jsonify, send_from_directory
from flask_cors import CORS

if __package__:
    from . import ai_agent, api_client
else:
    import ai_agent
    import api_client

frontend_dir = Path(__file__).resolve().parent.parent / 'frontend'
app = Flask(__name__, static_folder=str(frontend_dir), static_url_path='')
CORS(app)

PORT = 5000
START_BALANCE = 10000
START_AGE = 16
END_AGE = 67
THEMES = ('developing a hobby or career goal', 'managing an unexpected expense',
          'education or training', 'saving for a future goal',
          'a family or relationship decision', 'weighing financial risk',
          'planning for retirement', 'a practical everyday purchase')

# These are temporary, in-memory games. A restart clears them.
game_sessions = {}
game_locks = {}


def one_request_at_a_time(fn):
    """Prevent double-clicks from sending the same Nessie transaction twice."""
    @wraps(fn)
    def wrapped(*args, **kwargs):
        data = request.get_json(silent=True)
        game_id = data.get('gameId') if isinstance(data, dict) else None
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
        'gamblingChoices': session['gambling_choices'],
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
    """Simplified annual living costs for the game's US-style setting."""
    if age < 18:
        return 0
    if age < 22:
        return 9000
    if age < 30:
        return 18000
    return 24000


def apply_year(session):
    """Advance a year and apply that year's salary and expenses."""
    session['age'] += 1
    session['currentDate'] = session['currentDate'].replace(year=session['currentDate'].year + 1)
    # A simple simulated market: annual returns alternate between gains and losses.
    if session['investments']:
        rate = 0.08 if session['age'] % 2 == 0 else -0.04
        session['investments'] = round(session['investments'] * (1 + rate))
    if session['income'] > 0:
        add_transaction(session, 'deposit', session['income'], session['jobTitle'] + ' Annual Salary')
    if session['age'] >= 18:
        age = session['age']
        expenses = annual_expenses(session['age'])
        add_transaction(session, 'withdrawal', expenses, 'Annual Living Expenses')


def sync_new_transactions(original, candidate):
    """Send each new ledger entry to Nessie once, after AI generation succeeds."""
    for tx in candidate['transactions'][len(original['transactions']):]:
        operation = api_client.make_deposit if tx['type'] == 'deposit' else api_client.make_withdrawal
        operation(candidate['accountId'], tx['transaction_date'], tx['amount'], tx['description'])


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
        if (not isinstance(goals, list) or len(goals) != 4 or
            any(not isinstance(goal, str) or not goal.strip() or len(goal.strip()) > 60 or
                any(char in goal for char in '\r\n') for goal in goals)):
            goals = []
        else:
            goals = [goal.strip() for goal in goals]
        if len({goal.casefold() for goal in goals}) != 4:
            goals = []
        return {'scenario_title': 'A dream for the future',
                'scenario_description': f'{session["name"]} is thinking about the future. What would he like to become?',
                'allow_custom_goal': True,
                'choices': [choice(f'Pursue a future as: {goal}', effect=f'goal:{goal}') for goal in goals]}
    if age in (20, 23, 27, 32, 36) and session['goal']:
        context = session['life_events'] + [f"Recent scenario titles: {session['recent_titles'][-8:]}"]
        event = ai_agent.generate_goal_scenario(session['name'], age, session['goal'],
                                                session['balance'], session['income'], context)
        if (not valid_scenario(event) or len(event['choices']) != 3 or
            any(type(item.get('advances_goal')) is not bool or
                'action' not in item['financial_impact'] for item in event['choices']) or
            not any(item['advances_goal'] for item in event['choices'])):
            return {'error': 'Could not generate a goal scenario. Please try again.'}
        for item in event['choices']:
            item['effect'] = 'goal_progress' if item.pop('advances_goal') else 'none'
        event.pop('allow_custom_goal', None)
        return event
    if age in (21, 31, 41, 51, 61):
        amount = min(1000, max(0, int(session['balance'])))
        choices = []
        if amount:
            choices.append(choice(f'Invest ${amount:,} in a simulated stock fund. (-${amount:,})', 'WITHDRAWAL', amount, 'invest'))
        if session['investments']:
            value = session['investments']
            choices.append(choice(f'Sell your fund for its current value of ${value:,}. (+${value:,})', 'DEPOSIT', value, 'sell_investments'))
        choices.append(choice('Leave your money as it is. (+$0)', effect='none'))
        return {'scenario_title': 'A chance to invest', 'scenario_description':
                'A simulated stock fund could gain or lose value. This game uses a simplified alternating return, not real stock prices. You can sell at a later investment opportunity.', 'choices': choices}
    if age == 25:
        return {'scenario_title': 'A night out', 'scenario_description':
                'Friends invite you to gamble. Repeated betting can become an expensive habit, and there is no guaranteed win.', 'choices': [
                    choice('Spend $100 gambling. (-$100)', 'WITHDRAWAL', 100, 'gamble'),
                    choice('Choose a free activity instead. (+$0)', effect='none')]}
    if age == 28:
        return {'scenario_title': 'A relationship decision', 'scenario_description':
                'Jimmy and his partner discuss marriage and the cost of a celebration. Staying unmarried is also a valid choice.', 'choices': [
                    choice('Get married with a modest $500 celebration. (-$500)', 'WITHDRAWAL', 500, 'marry'),
                    choice('Stay unmarried for now. (+$0)', effect='none')]}
    if age == 35 and session['gambling_choices']:
        return {'scenario_title': 'Reconsidering gambling', 'scenario_description':
                'Jimmy remembers his earlier gambling. He can stop or spend more; repeated losses can affect his goals.', 'choices': [
                    choice('Spend another $100 gambling. (-$100)', 'WITHDRAWAL', 100, 'gamble'),
                    choice('Stop gambling and seek support if needed. (+$0)', effect='stop_gambling')]}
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
        f"Recent scenario titles to avoid repeating: {session['recent_titles'][-8:]}",
        'Keep choices realistic, age-appropriate, and connected to past decisions. Do not invent a spouse, assets, debts, or a new job.',
    ]
    if not session['retired'] and ((age < 30 and age % 3 == 1) or (age >= 30 and age % 5 == 0)):
        event = ai_agent.generate_jo(session['name'], age, session['income'], session['jobTitle'], context)
    else:
        specifier = THEMES[(age - 17) % len(THEMES)]
        event = ai_agent.generate_mcq(session['name'], age, session['currentDate'].isoformat(), session['balance'], session['income'], context, specifier)
    # Only handwritten events may change the structured state through effects.
    if isinstance(event, dict):
        event.pop('allow_custom_goal', None)
        for choice in event.get('choices', []):
            if isinstance(choice, dict):
                choice.pop('effect', None)
    return event


def finish_or_event(game_id, candidate, prepared=None):
    """Only save the candidate year after its scenario has been generated successfully."""
    if candidate['age'] >= END_AGE:
        summary = prepared if prepared is not None else retirement_summary(candidate)
        if not isinstance(summary, dict) or not all(isinstance(summary.get(k), str) for k in ('persona_title', 'summary', 'best_decision', 'worst_decision')):
            return jsonify({'error': 'The final summary could not be generated. Please try again.'}), 503
        try:
            sync_new_transactions(game_sessions[game_id], candidate)
        except api_client.NessieError:
            return banking_failure(game_sessions[game_id])
        state = public_state(candidate)
        del game_sessions[game_id]
        game_locks.pop(game_id, None)
        return jsonify({'gameOver': True, 'playerState': state, 'finalSummary': summary})
    scenario = prepared if prepared is not None else generate_event(candidate)
    if isinstance(scenario, dict) and scenario.get('error'):
        return jsonify({'error': scenario['error']}), 503
    if not valid_scenario(scenario):
        return jsonify({'error': 'Gemini returned an incomplete scenario. Your game has not advanced; please try again.'}), 503
    try:
        sync_new_transactions(game_sessions[game_id], candidate)
    except api_client.NessieError:
        return banking_failure(game_sessions[game_id])
    candidate['pending_choices'] = scenario['choices']
    candidate['pending_goal'] = scenario.get('allow_custom_goal') is True
    candidate['recent_titles'].append(scenario['scenario_title'])
    candidate['prepared'] = None
    game_sessions[game_id] = candidate
    return jsonify({'gameOver': False, 'playerState': public_state(candidate), 'nextEvent': scenario})


def retirement_summary(session):
    context = session['life_events'] + [
        f"Goal: {session['goal']}; steps completed: {session['goal_progress']}.",
        f"Relationship: {session['relationship']}; retired early: {session['retired']}.",
        f"Cash: ${session['balance']}; investments: ${session['investments']}; modeled net worth: ${session['balance'] + session['investments']}.",
    ]
    return ai_agent.generate_fs(session['name'], session['balance'], session['income'], context, session['transactions'])


def get_session():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return {}, None
    game_id = data.get('gameId')
    if not isinstance(game_id, str):
        return data, None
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
    game_sessions[game_id] = {
        'name': 'Jimmy' if is_jimmy else first.strip() + ' ' + last.strip(), 'age': START_AGE,
        'currentDate': date(date.today().year, 1, 1), 'balance': START_BALANCE,
        'income': 0, 'jobTitle': 'Unemployed', 'life_events': [],
        'goal': None, 'goal_progress': 0, 'investments': 0, 'relationship': 'unmarried',
        'retired': False, 'gambling_choices': 0, 'recent_titles': [],
        'transactions': [], 'started': False, 'pending_choices': [], 'pending_goal': False,
        'accountId': account_id, 'banking_blocked': False, 'prepared': None,
    }
    game_locks[game_id] = Lock()
    return jsonify({'gameId': game_id, 'playerState': public_state(game_sessions[game_id])})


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
    if candidate['started']:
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
        elif effect == 'retire':
            candidate['retired'] = True
            candidate['income'] = 0
            candidate['jobTitle'] = 'Retired'
        try:
            sync_new_transactions(session, candidate)
        except api_client.NessieError:
            return banking_failure(session)
        for key in ('transactions', 'balance', 'investments', 'relationship', 'gambling_choices', 'goal', 'goal_progress', 'retired', 'income', 'jobTitle'):
            session[key] = candidate[key]
        session['life_events'].append(impact['description'])
    else:
        session['income'] = impact['income']
        session['jobTitle'] = impact['title']
        session['life_events'].append(choice['description'])
    session['pending_choices'] = []
    session['pending_goal'] = False
    session['prepared'] = None
    return jsonify({'message': 'Decision processed.', 'playerState': public_state(session)})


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
