"""Shared game sessions and ownership-checked locks for serverless workers."""
import json
import os
import uuid
from datetime import date

import requests


class SessionStoreError(Exception):
    pass


SESSION_TTL_SECONDS = 7 * 24 * 60 * 60
LOCK_TTL_SECONDS = 60 * 60

SAVE_IF_OWNER = """
if redis.call('GET', KEYS[1]) ~= ARGV[1] then return 0 end
redis.call('SET', KEYS[2], ARGV[2], 'EX', ARGV[3])
return 1
"""
DELETE_IF_OWNER = """
if redis.call('GET', KEYS[1]) ~= ARGV[1] then return 0 end
redis.call('DEL', KEYS[2])
return 1
"""
UNLOCK_IF_OWNER = """
if redis.call('GET', KEYS[1]) == ARGV[1] then return redis.call('DEL', KEYS[1]) end
return 0
"""


def _key(game_id, kind):
    try:
        if str(uuid.UUID(game_id)) != game_id:
            raise ValueError
    except (ValueError, TypeError, AttributeError):
        raise SessionStoreError('Invalid session identifier') from None
    return 'capitalquest:game:' + game_id + ':' + kind


def _command(*args):
    direct_url = os.getenv('UPSTASH_REDIS_REST_URL', '').strip()
    direct_token = os.getenv('UPSTASH_REDIS_REST_TOKEN', '').strip()
    if direct_url or direct_token:
        url, token = direct_url, direct_token
    else:
        url = os.getenv('KV_REST_API_URL', '').strip()
        token = os.getenv('KV_REST_API_TOKEN', '').strip()
    if not url.startswith('https://') or not token:
        raise SessionStoreError('Session storage is unavailable')
    try:
        response = requests.post(url, headers={'Authorization': 'Bearer ' + token}, json=list(args), timeout=5)
        response.raise_for_status()
        data = response.json()
        if not isinstance(data, dict) or 'error' in data or 'result' not in data:
            raise ValueError
        return data['result']
    except (requests.RequestException, ValueError, TypeError):
        raise SessionStoreError('Session storage is unavailable') from None


def _serialize(session):
    def encode(value):
        if isinstance(value, date):
            return value.isoformat()
        raise TypeError('Unsupported session value')
    return json.dumps(session, default=encode)


def create(game_id, session):
    result = _command('SET', _key(game_id, 'state'), _serialize(session), 'EX', SESSION_TTL_SECONDS, 'NX')
    if result != 'OK':
        raise SessionStoreError('Could not create session')


def load(game_id):
    raw = _command('GET', _key(game_id, 'state'))
    if raw is None:
        return None
    try:
        state = json.loads(raw)
        state['currentDate'] = date.fromisoformat(state['currentDate'])
        return state
    except (ValueError, TypeError, KeyError):
        raise SessionStoreError('Session state is invalid') from None


def acquire(game_id):
    token = uuid.uuid4().hex
    result = _command('SET', _key(game_id, 'lock'), token, 'EX', LOCK_TTL_SECONDS, 'NX')
    if result is None:
        return None
    if result != 'OK':
        raise SessionStoreError('Could not lock session')
    return token


def save(game_id, token, session):
    result = _command('EVAL', SAVE_IF_OWNER, 2, _key(game_id, 'lock'), _key(game_id, 'state'), token, _serialize(session), SESSION_TTL_SECONDS)
    if result != 1:
        raise SessionStoreError('Session lock was lost')


def delete(game_id, token):
    result = _command('EVAL', DELETE_IF_OWNER, 2, _key(game_id, 'lock'), _key(game_id, 'state'), token)
    if result != 1:
        raise SessionStoreError('Session lock was lost')


def release(game_id, token):
    _command('EVAL', UNLOCK_IF_OWNER, 1, _key(game_id, 'lock'), token)
