"""Small client for Capital One's simulated Nessie banking API."""
import os

import requests
from dotenv import load_dotenv

load_dotenv()
API_KEY = os.getenv('CAPITAL_ONE_API_KEY')
BASE_URL = 'https://api.nessieisreal.com'
TIMEOUT_SECONDS = 15


class NessieError(Exception):
    """An operation failed or its outcome is unknown; never include the API key."""


def _request(method, path, payload=None):
    if not API_KEY:
        raise NessieError('The Nessie API key is missing.')
    try:
        response = requests.request(method, BASE_URL + path, params={'key': API_KEY},
                                    json=payload, timeout=TIMEOUT_SECONDS)
    except requests.RequestException:
        # A timeout can occur after Nessie has processed a write: do not retry it blindly.
        raise NessieError('Nessie did not respond; the operation may have been processed.') from None
    if not response.ok:
        raise NessieError(f'Nessie returned HTTP {response.status_code}.')
    try:
        return response.json()
    except ValueError:
        raise NessieError('Nessie returned an invalid response.') from None


def create_customer(first_name, last_name):
    payload = {
        'first_name': first_name, 'last_name': last_name,
        'address': {'street_number': '2920', 'street_name': 'Broadway', 'city': 'New York', 'state': 'NY', 'zip': '10027'},
    }
    try:
        return _request('POST', '/customers', payload)['objectCreated']['_id']
    except (KeyError, TypeError):
        raise NessieError('Nessie returned an invalid customer response.') from None


def create_account(customer_id, balance):
    payload = {'type': 'Checking', 'nickname': 'checking', 'balance': balance, 'rewards': 0}
    try:
        return _request('POST', f'/customers/{customer_id}/accounts', payload)['objectCreated']['_id']
    except (KeyError, TypeError):
        raise NessieError('Nessie returned an invalid account response.') from None


def _transaction(account_id, kind, date, amount, description):
    payload = {'medium': 'balance', 'transaction_date': date, 'status': 'completed',
               'amount': amount, 'description': description}
    return _request('POST', f'/accounts/{account_id}/{kind}', payload)


def make_deposit(account_id, date, amount, description):
    return _transaction(account_id, 'deposits', date, amount, description)


def make_withdrawal(account_id, date, amount, description):
    return _transaction(account_id, 'withdrawals', date, amount, description)


def get_account_balance(account_id):
    return _request('GET', f'/accounts/{account_id}')['balance']


def get_all_transactions_for_account(account_id):
    deposits = _request('GET', f'/accounts/{account_id}/deposits')
    withdrawals = _request('GET', f'/accounts/{account_id}/withdrawals')
    if not isinstance(deposits, list) or not isinstance(withdrawals, list):
        raise NessieError('Nessie returned invalid transaction history.')
    transactions = []
    for kind, items in (('deposit', deposits), ('withdrawal', withdrawals)):
        for item in items:
            if not isinstance(item, dict):
                raise NessieError('Nessie returned an invalid transaction.')
            transactions.append({**item, 'type': kind})
    return sorted(transactions, key=lambda t: t.get('transaction_date', ''), reverse=True)
