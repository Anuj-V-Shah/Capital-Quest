"""Shared, fail-closed request and Gemini-call budgets.

Vercel deployments require Upstash Redis; local processes share a SQLite file.
"""
import hashlib
import os
import sqlite3
import tempfile
import time
from contextlib import closing

import requests


class LimitStoreUnavailable(Exception):
    pass


LUA = """
local now = tonumber(redis.call('TIME')[1])
local keys = {}
for i = 1, #KEYS do
  local window = tonumber(ARGV[i * 2 - 1])
  local limit = tonumber(ARGV[i * 2])
  keys[i] = KEYS[i] .. ':' .. math.floor(now / window)
  if tonumber(redis.call('GET', keys[i]) or '0') >= limit then
    return {0, window - (now % window)}
  end
end
for i = 1, #KEYS do
  local window = tonumber(ARGV[i * 2 - 1])
  redis.call('INCR', keys[i])
  redis.call('EXPIRE', keys[i], window + 1)
end
return {1, 0}
"""


def setting(name, default):
    try:
        value = int(os.getenv(name, str(default)))
        if value < 1:
            raise ValueError
        return value
    except ValueError:
        raise LimitStoreUnavailable('Invalid limit configuration') from None


def consume(rules):
    """Atomically consume all (scope, window seconds, max count) rules."""
    # The Vercel Marketplace integration supplies the KV_* names. Prefer an
    # explicitly configured Upstash pair, and never mix two credential pairs.
    direct_url = os.getenv('UPSTASH_REDIS_REST_URL', '').strip()
    direct_token = os.getenv('UPSTASH_REDIS_REST_TOKEN', '').strip()
    if direct_url or direct_token:
        url, token = direct_url, direct_token
    else:
        url = os.getenv('KV_REST_API_URL', '').strip()
        token = os.getenv('KV_REST_API_TOKEN', '').strip()
    if url or token or os.getenv('VERCEL'):
        if not url.startswith('https://') or not token:
            raise LimitStoreUnavailable('Shared limit store is not configured')
        args = ['EVAL', LUA, len(rules)]
        args.extend('capitalquest:limits:' + scope for scope, _, _ in rules)
        for _, window, maximum in rules:
            args.extend([window, maximum])
        try:
            response = requests.post(url, headers={'Authorization': 'Bearer ' + token}, json=args, timeout=3)
            response.raise_for_status()
            result = response.json()['result']
            if not isinstance(result, list) or len(result) != 2 or result[0] not in (0, 1):
                raise ValueError
            return bool(result[0]), max(0, int(result[1]))
        except (requests.RequestException, ValueError, KeyError, TypeError):
            raise LimitStoreUnavailable('Shared limit store unavailable') from None
    path = os.getenv('CAPITAL_QUEST_LIMIT_DB', os.path.join(tempfile.gettempdir(), 'capital-quest-limits.sqlite3'))
    now = int(time.time())
    try:
        with closing(sqlite3.connect(path, timeout=5)) as db, db:
            db.execute('CREATE TABLE IF NOT EXISTS limits (scope TEXT, bucket INTEGER, expires INTEGER, count INTEGER, PRIMARY KEY (scope, bucket))')
            db.execute('BEGIN IMMEDIATE')
            db.execute('DELETE FROM limits WHERE expires <= ?', (now,))
            for scope, window, maximum in rules:
                bucket = now // window
                row = db.execute('SELECT count FROM limits WHERE scope = ? AND bucket = ?', (scope, bucket)).fetchone()
                if row and row[0] >= maximum:
                    return False, window - now % window
            for scope, window, _ in rules:
                bucket = now // window
                db.execute('INSERT INTO limits VALUES (?, ?, ?, 1) ON CONFLICT(scope, bucket) DO UPDATE SET count=count+1',
                           (scope, bucket, (bucket + 1) * window))
        return True, 0
    except (sqlite3.Error, OSError):
        raise LimitStoreUnavailable('Local limit store unavailable') from None


def request_budget(address, start=False):
    client = hashlib.sha256(address.encode('utf-8')).hexdigest()
    rules = [('request:' + client, 60, setting('CAPITAL_QUEST_REQUESTS_PER_MINUTE', 30))]
    if start:
        rules.extend([('start:' + client, 3600, setting('CAPITAL_QUEST_STARTS_PER_HOUR', 5)),
                      ('starts:global', 3600, setting('CAPITAL_QUEST_GLOBAL_STARTS_PER_HOUR', 50))])
    return consume(rules)


def ai_budget():
    return consume([('ai:minute', 60, setting('CAPITAL_QUEST_AI_CALLS_PER_MINUTE', 30)),
                    ('ai:day', 86400, setting('CAPITAL_QUEST_AI_CALLS_PER_DAY', 300))])


def recovery_budget(game_id):
    identifier = hashlib.sha256(game_id.encode('utf-8')).hexdigest()
    return consume([('ai-recovery:' + identifier, 60, 1)])
