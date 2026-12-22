"""Backend tests use fake AI responses, so they need no API keys or network."""
import copy
import unittest
from unittest.mock import patch

from backend.app import app, first_event, game_sessions, game_locks, START_BALANCE
from backend import api_client

MCQ = {
    'scenario_title': 'A decision', 'scenario_description': 'Choose one option.',
    'choices': [
        {'description': 'Buy it', 'financial_impact': {'action': 'WITHDRAWAL', 'amount': 500, 'description': 'Purchase'}},
        {'description': 'Save', 'financial_impact': {'action': 'DEPOSIT', 'amount': 0, 'description': 'Saved'}},
    ],
}
JOB = first_event('Test Player')
SUMMARY = {'persona_title': 'Saver', 'summary': 'A journey.', 'best_decision': 'Saving', 'worst_decision': 'Spending'}


class GameTests(unittest.TestCase):
    def setUp(self):
        app.config['TESTING'] = True
        self.client = app.test_client()
        game_sessions.clear()
        game_locks.clear()
        self.mcq = patch('backend.app.ai_agent.generate_mcq', return_value=copy.deepcopy(MCQ))
        self.job = patch('backend.app.ai_agent.generate_jo', return_value=copy.deepcopy(JOB))
        self.summary = patch('backend.app.ai_agent.generate_fs', return_value=copy.deepcopy(SUMMARY))
        self.mcq.start()
        self.job.start()
        self.summary.start()
        self.customer = self.enterContext(patch('backend.app.api_client.create_customer', return_value='customer'))
        self.account = self.enterContext(patch('backend.app.api_client.create_account', return_value='account'))
        self.deposit = self.enterContext(patch('backend.app.api_client.make_deposit'))
        self.withdrawal = self.enterContext(patch('backend.app.api_client.make_withdrawal'))
        self.addCleanup(self.mcq.stop)
        self.addCleanup(self.job.stop)
        self.addCleanup(self.summary.stop)
        self.addCleanup(game_sessions.clear)
        self.addCleanup(game_locks.clear)
        self.game_id = self.client.post('/game/start', json={'firstName': 'Test', 'lastName': 'Player'}).get_json()['gameId']

    def post(self, path, **data):
        return self.client.post(path, json={'gameId': self.game_id, **data})

    def advance(self):
        return self.post('/game/advance-year')

    def test_start_and_first_event_begin_at_16(self):
        self.customer.assert_called_once_with('Test', 'Player')
        self.account.assert_called_once_with('customer', START_BALANCE)
        response = self.advance()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json['playerState']['age'], 16)
        self.assertEqual(response.json['playerState']['balance'], START_BALANCE)
        self.assertEqual(response.json['nextEvent'], JOB)

    def test_default_game_starts_with_jimmy(self):
        response = self.client.post('/game/start', json={})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json['playerState']['name'], 'Jimmy')
        self.assertEqual(response.json['playerState']['age'], 16)
        self.customer.assert_called_with('Jimmy', 'Quest')
        first_year = self.client.post('/game/advance-year', json={'gameId': response.json['gameId']})
        self.assertIn('Jimmy', first_year.json['nextEvent']['scenario_description'])

    def test_first_scenario_is_fixed_except_for_name_and_uses_no_ai(self):
        with patch('backend.app.ai_agent.generate_jo') as job_ai, patch('backend.app.ai_agent.generate_mcq') as mcq_ai:
            first = self.advance().json['nextEvent']
            second_game = self.client.post('/game/start', json={'firstName': 'Alex', 'lastName': 'Lee'}).json['gameId']
            second = self.client.post('/game/advance-year', json={'gameId': second_game}).json['nextEvent']
            job_ai.assert_not_called()
            mcq_ai.assert_not_called()
        self.assertIn('Test Player', first['scenario_description'])
        self.assertIn('Alex Lee', second['scenario_description'])
        self.assertEqual(first['scenario_title'], second['scenario_title'])
        self.assertEqual(first['choices'], second['choices'])
        self.assertEqual(first['scenario_description'].replace('Test Player', 'Alex Lee'), second['scenario_description'])

    def test_player_must_choose_once_before_advancing(self):
        self.advance()
        self.assertEqual(self.advance().status_code, 400)
        choice = JOB['choices'][0]
        result = self.post('/decision/job', choice=choice)
        self.assertEqual(result.json['playerState']['income'], 12000)
        self.assertEqual(self.post('/decision/job', choice=choice).status_code, 400)
        self.assertEqual(self.advance().json['playerState']['age'], 17)

    def test_prepare_next_waits_for_choice_and_does_not_advance_or_move_money(self):
        self.advance()
        self.assertEqual(self.post('/game/prepare-next').status_code, 400)
        self.post('/decision/job', choice=JOB['choices'][0])
        with patch('backend.app.ai_agent.generate_mcq', return_value=copy.deepcopy(MCQ)) as generate:
            self.assertEqual(self.post('/game/prepare-next').status_code, 200)
            self.assertEqual(self.post('/game/prepare-next').status_code, 200)
            self.assertEqual(generate.call_count, 1)
            self.assertEqual(generate.call_args.args[1], 17)
            self.assertEqual(generate.call_args.args[3], 22000)
            state = self.post('/game/state').json['playerState']
            self.assertEqual((state['age'], state['balance']), (16, START_BALANCE))
            self.deposit.assert_not_called()
            response = self.advance()
            self.assertEqual(response.json['nextEvent'], MCQ)
            self.assertEqual(response.json['playerState']['age'], 17)
            self.assertEqual(response.json['playerState']['balance'], 22000)
            self.assertEqual(generate.call_count, 1)
            self.deposit.assert_called_once()

    def test_failed_preparation_can_be_retried_on_advance(self):
        self.advance()
        self.post('/decision/job', choice=JOB['choices'][1])
        with patch('backend.app.ai_agent.generate_mcq', side_effect=[{'error': 'unavailable'}, copy.deepcopy(MCQ)]) as generate:
            self.assertEqual(self.post('/game/prepare-next').status_code, 503)
            self.assertEqual(self.post('/game/state').json['playerState']['age'], 16)
            self.assertEqual(self.advance().json['playerState']['age'], 17)
            self.assertEqual(generate.call_count, 2)

    def test_fast_forward_does_not_use_prepared_event_for_different_age(self):
        self.advance()
        self.post('/decision/job', choice=JOB['choices'][0])
        self.assertEqual(self.post('/game/prepare-next').status_code, 200)
        result = self.post('/game/fast-forward', targetAge=19)
        self.assertEqual(result.json['playerState']['age'], 19)
        self.assertEqual(result.json['nextEvent'], JOB)

    def test_prepare_retirement_does_not_end_game_until_advance(self):
        session = game_sessions[self.game_id]
        session['age'] = 66
        session['started'] = True
        self.assertEqual(self.post('/game/prepare-next').status_code, 200)
        self.assertEqual(self.post('/game/state').json['playerState']['age'], 66)
        self.withdrawal.assert_not_called()
        result = self.advance()
        self.assertTrue(result.json['gameOver'])
        self.assertEqual(result.json['playerState']['age'], 67)
        self.withdrawal.assert_called_once()

    def test_choice_cannot_be_forged(self):
        self.advance()
        fake = copy.deepcopy(JOB['choices'][0])
        fake['financial_impact']['income'] = 500000
        self.assertEqual(self.post('/decision/job', choice=fake).status_code, 400)
        self.assertEqual(self.post('/game/state').json['playerState']['income'], 0)

    def test_history_and_balance_match_after_decision(self):
        self.advance()
        self.post('/decision/job', choice=JOB['choices'][1])
        self.advance()
        result = self.post('/decision/mcq', choice=MCQ['choices'][0])
        self.assertEqual(result.json['playerState']['balance'], 9500)
        history = self.post('/game/history').json['transaction_history']
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0]['type'], 'withdrawal')
        self.assertEqual(history[0]['amount'], 500)
        self.withdrawal.assert_called_once()

    def test_failed_scenario_does_not_advance_or_duplicate_money(self):
        self.advance()
        self.post('/decision/job', choice=JOB['choices'][0])
        with patch('backend.app.ai_agent.generate_mcq', return_value={'error': 'unavailable'}):
            response = self.advance()
        self.assertEqual(response.status_code, 503)
        self.assertEqual(self.post('/game/state').json['playerState']['age'], 16)
        self.assertEqual(self.post('/game/history').json['transaction_history'], [])
        self.assertEqual(self.deposit.call_count, 0)
        self.assertEqual(self.advance().json['playerState']['age'], 17)
        self.assertEqual(len(self.post('/game/history').json['transaction_history']), 1)

    def test_invalid_ai_output_does_not_start_game_year(self):
        broken = copy.deepcopy(JOB)
        broken['choices'][0]['financial_impact']['income'] = -1
        with patch('backend.app.generate_event', return_value=broken):
            self.assertEqual(self.advance().status_code, 503)
        self.assertFalse(game_sessions[self.game_id]['started'])
        self.assertEqual(self.post('/game/state').json['playerState']['age'], 16)

    def test_expenses_can_produce_negative_balance(self):
        self.advance()
        result = self.post('/game/fast-forward', targetAge=18)
        expenses = -45 * 18 ** 2 + 4000 * 18 - 30000
        self.assertEqual(result.json['playerState']['balance'], START_BALANCE - expenses)
        history = self.post('/game/history').json['transaction_history']
        self.assertEqual(history[0]['description'], 'Annual Living Expenses')

    def test_fast_forward_applies_every_year(self):
        self.advance()
        self.post('/decision/job', choice=JOB['choices'][0])
        response = self.post('/game/fast-forward', targetAge=19)
        self.assertEqual(response.status_code, 200)
        state = response.json['playerState']
        self.assertEqual(state['age'], 19)
        expenses_18 = -45 * 18 ** 2 + 4000 * 18 - 30000
        expenses_19 = -45 * 19 ** 2 + 4000 * 19 - 30000
        self.assertEqual(state['balance'], START_BALANCE + 3 * 12000 - expenses_18 - expenses_19)
        self.assertEqual(len(self.post('/game/history').json['transaction_history']), 5)
        self.assertEqual(self.deposit.call_count, 3)
        self.assertEqual(self.withdrawal.call_count, 2)

    def test_nessie_failure_blocks_retries_to_avoid_duplicate_transactions(self):
        self.advance()
        self.post('/decision/job', choice=JOB['choices'][0])
        with patch('backend.app.api_client.make_deposit', side_effect=api_client.NessieError('timeout')) as send:
            self.assertEqual(self.advance().status_code, 503)
            self.assertEqual(self.advance().status_code, 503)
            self.assertEqual(send.call_count, 1)
        self.assertEqual(self.post('/game/state').json['playerState']['age'], 16)

    def test_partial_fast_forward_failure_does_not_repeat_completed_deposits(self):
        self.advance()
        self.post('/decision/job', choice=JOB['choices'][0])
        with patch('backend.app.api_client.make_withdrawal', side_effect=api_client.NessieError('unavailable')) as withdraw:
            self.assertEqual(self.post('/game/fast-forward', targetAge=18).status_code, 503)
            self.assertEqual(self.post('/game/fast-forward', targetAge=18).status_code, 503)
            self.assertEqual(self.deposit.call_count, 2)
            self.assertEqual(withdraw.call_count, 1)

    def test_invalid_targets_and_request_body(self):
        for target in (16, 68, True, '20'):
            self.assertEqual(self.post('/game/fast-forward', targetAge=target).status_code, 400)
        self.assertEqual(self.client.post('/game/start', json=[]).status_code, 400)

    def test_retirement_summary(self):
        self.advance()
        response = self.post('/game/fast-forward', targetAge=67)
        self.assertTrue(response.json['gameOver'])
        self.assertEqual(response.json['playerState']['age'], 67)
        self.assertEqual(response.json['finalSummary'], SUMMARY)
        self.assertEqual(self.post('/game/state').status_code, 404)

    def test_bad_retirement_summary_does_not_end_game(self):
        self.advance()
        with patch('backend.app.ai_agent.generate_fs', return_value={'error': 'unavailable'}):
            result = self.post('/game/fast-forward', targetAge=67)
        self.assertEqual(result.status_code, 503)
        self.assertEqual(self.post('/game/state').json['playerState']['age'], 16)


if __name__ == '__main__':
    unittest.main()
