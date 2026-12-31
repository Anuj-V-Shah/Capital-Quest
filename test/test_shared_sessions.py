"""Exercise shared session handling across independent request snapshots."""
import copy
import unittest
from unittest.mock import patch

from backend.app import app, game_sessions, game_locks
from backend import session_store


class FakeSharedStore:
    def __init__(self):
        self.states = {}
        self.locks = {}

    def create(self, game_id, state):
        self.states[game_id] = copy.deepcopy(state)

    def acquire(self, game_id):
        if game_id in self.locks:
            return None
        self.locks[game_id] = 'owner'
        return 'owner'

    def load(self, game_id):
        return copy.deepcopy(self.states.get(game_id))

    def save(self, game_id, token, state):
        if self.locks.get(game_id) != token:
            raise session_store.SessionStoreError('Lost lock')
        self.states[game_id] = copy.deepcopy(state)

    def delete(self, game_id, token):
        if self.locks.get(game_id) != token:
            raise session_store.SessionStoreError('Lost lock')
        del self.states[game_id]

    def release(self, game_id, token):
        if self.locks.get(game_id) == token:
            del self.locks[game_id]


class SharedGameTests(unittest.TestCase):
    def setUp(self):
        app.config['TESTING'] = True
        self.client = app.test_client()
        self.store = FakeSharedStore()
        self.enterContext(patch('backend.app.shared_sessions_enabled', return_value=True))
        self.enterContext(patch('backend.app.limits.request_budget', return_value=(True, 0)))
        for name in ('create', 'acquire', 'load', 'save', 'delete', 'release'):
            self.enterContext(patch.object(session_store, name, side_effect=getattr(self.store, name)))
        self.enterContext(patch('backend.app.api_client.create_customer', return_value='customer'))
        self.enterContext(patch('backend.app.api_client.create_account', return_value='account'))
        self.deposit = self.enterContext(patch('backend.app.api_client.make_deposit'))
        self.enterContext(patch('backend.app.api_client.make_withdrawal'))
        self.addCleanup(game_sessions.clear)
        self.addCleanup(game_locks.clear)

    def test_game_survives_local_worker_state_loss(self):
        game_id = self.client.post('/game/start', json={}).json['gameId']
        game_sessions.clear()
        first = self.client.post('/game/advance-year', json={'gameId': game_id})
        self.assertEqual(first.status_code, 200)
        choice = first.json['nextEvent']['choices'][0]
        game_sessions.clear()
        decision = self.client.post('/decision/job', json={'gameId': game_id, 'choice': choice})
        self.assertEqual(decision.status_code, 200)
        self.store.states[game_id].update(age=31, goal='artist', started=True)
        goal = {'scenario_title': 'Goal', 'scenario_description': 'A step', 'choices': [
            {'description': 'Practice', 'financial_impact': {'action': 'DEPOSIT', 'amount': 0, 'description': 'Practice'}, 'advances_goal': True},
            {'description': 'Plan', 'financial_impact': {'action': 'DEPOSIT', 'amount': 0, 'description': 'Plan'}, 'advances_goal': True},
            {'description': 'Wait', 'financial_impact': {'action': 'DEPOSIT', 'amount': 0, 'description': 'Wait'}, 'advances_goal': False},
        ]}
        with patch('backend.app.ai_agent.generate_goal_scenario', return_value=goal):
            result = self.client.post('/game/advance-year', json={'gameId': game_id})
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.json['playerState']['age'], 32)
        self.assertEqual(self.client.post('/game/state', json={'gameId': game_id}).json['playerState']['age'], 32)

    def test_crash_during_transfer_blocks_replay_on_another_worker(self):
        game_id = self.client.post('/game/start', json={}).json['gameId']
        event = self.client.post('/game/advance-year', json={'gameId': game_id}).json['nextEvent']
        self.client.post('/decision/job', json={'gameId': game_id, 'choice': event['choices'][0]})
        with patch('backend.app.ai_agent.generate_mcq', return_value={'error': 'outage', 'fallback_allowed': True}), \
             patch('backend.app.api_client.make_deposit', side_effect=SystemExit) as send:
            with self.assertRaises(SystemExit):
                self.client.post('/game/advance-year', json={'gameId': game_id})
        self.assertTrue(self.store.states[game_id]['banking_blocked'])
        retry = self.client.post('/game/advance-year', json={'gameId': game_id})
        self.assertEqual(retry.status_code, 503)
        send.assert_called_once()

    def test_existing_lock_prevents_simultaneous_action(self):
        game_id = self.client.post('/game/start', json={}).json['gameId']
        self.store.acquire(game_id)
        result = self.client.post('/game/advance-year', json={'gameId': game_id})
        self.assertEqual(result.status_code, 409)

    def test_save_failure_after_transfer_keeps_uncertainty_marker(self):
        game_id = self.client.post('/game/start', json={}).json['gameId']
        event = self.client.post('/game/advance-year', json={'gameId': game_id}).json['nextEvent']
        self.client.post('/decision/job', json={'gameId': game_id, 'choice': event['choices'][0]})
        actual_save = self.store.save
        calls = []
        def fail_final_save(*args):
            calls.append(1)
            if len(calls) == 2:
                raise session_store.SessionStoreError('Storage unavailable')
            actual_save(*args)
        with patch('backend.app.ai_agent.generate_mcq', return_value={'error': 'outage', 'fallback_allowed': True}), \
             patch.object(session_store, 'save', side_effect=fail_final_save):
            result = self.client.post('/game/advance-year', json={'gameId': game_id})
        self.assertEqual(result.status_code, 503)
        self.deposit.assert_called_once()
        self.assertTrue(self.store.states[game_id]['banking_blocked'])
        self.assertEqual(self.client.post('/game/advance-year', json={'gameId': game_id}).status_code, 503)


if __name__ == '__main__':
    unittest.main()
