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


def apply_year(session):
    """Advance a year and apply that year's salary and expenses."""
    session['age'] += 1
    session['currentDate'] = session['currentDate'].replace(year=session['currentDate'].year + 1)
    if session['income'] > 0:
        add_transaction(session, 'deposit', session['income'], session['jobTitle'] + ' Annual Salary')
    if session['age'] >= 18:
        age = session['age']
        expenses = max(0, -45 * age * age + 4000 * age - 30000)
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
    if not isinstance(choices, list) or not choices:
        return False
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


def generate_event(session):
    age = session['age']
    specifier = 'N/A'
    if age == START_AGE:
        return first_event(session['name'])
    if age == 18:
        specifier = 'paying the entire 4-year tuition of a private university'
    elif age == 21:
        specifier = 'paying for a car'
    elif age == 38:
        specifier = 'paying for a house'
    elif (age < 30 and age % 3 == 1) or (age >= 30 and age % 5 == 0):
        return ai_agent.generate_jo(session['name'], age, session['income'], session['jobTitle'], session['life_events'])
    return ai_agent.generate_mcq(session['name'], age, session['currentDate'].isoformat(), session['balance'], session['income'], session['life_events'], specifier)


def finish_or_event(game_id, candidate, prepared=None):
    """Only save the candidate year after its scenario has been generated successfully."""
    if candidate['age'] >= END_AGE:
        summary = prepared if prepared is not None else ai_agent.generate_fs(candidate['name'], candidate['balance'], candidate['income'], candidate['life_events'], candidate['transactions'])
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
    candidate['prepared'] = None
    game_sessions[game_id] = candidate
    return jsonify({'gameOver': False, 'playerState': public_state(candidate), 'nextEvent': scenario})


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
    is_jimmy = not data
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
        'transactions': [], 'started': False, 'pending_choices': [],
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
    if session['pending_choices']:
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
    if not session['started'] or session['pending_choices']:
        return jsonify({'error': 'Make the current decision first.'}), 400
    if session['prepared'] is not None:
        return jsonify({'ready': True})

    candidate = copy.deepcopy(session)
    candidate['prepared'] = None
    apply_year(candidate)
    if candidate['age'] >= END_AGE:
        content = ai_agent.generate_fs(candidate['name'], candidate['balance'], candidate['income'], candidate['life_events'], candidate['transactions'])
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
    # Never trust a financial impact supplied by the browser unless it matches a choice we generated.
    if choice not in session['pending_choices']:
        return jsonify({'error': 'This choice is not available or has already been used.'}), 400
    impact = choice['financial_impact']
    is_mcq = 'action' in impact
    if (request.path == '/decision/mcq') != is_mcq:
        return jsonify({'error': 'Wrong decision type.'}), 400
    if is_mcq:
        kind = 'deposit' if impact['action'] == 'DEPOSIT' else 'withdrawal'
        candidate = copy.deepcopy(session)
        add_transaction(candidate, kind, impact['amount'], impact['description'])
        try:
            sync_new_transactions(session, candidate)
        except api_client.NessieError:
            return banking_failure(session)
        session['transactions'] = candidate['transactions']
        session['balance'] = candidate['balance']
        session['life_events'].append(impact['description'])
    else:
        session['income'] = impact['income']
        session['jobTitle'] = impact['title']
        session['life_events'].append(choice['description'])
    session['pending_choices'] = []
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
    candidate = copy.deepcopy(session)
    candidate['prepared'] = None
    candidate['pending_choices'] = []  # Fast-forward intentionally skips the current event.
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
