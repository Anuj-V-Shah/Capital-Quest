"""Backend tests use fake AI responses, so they need no API keys or network."""
import copy
import unittest
from unittest.mock import patch

from backend.app import app, first_event, game_sessions, game_locks, START_BALANCE, annual_expenses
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


def goal_scenario(name, age, goal, balance, income, events):
    return {'scenario_title': 'Goal opportunity', 'scenario_description': f'{name} wants to pursue {goal}.', 'choices': [
        {'description': 'Practice', 'financial_impact': {'action': 'DEPOSIT', 'amount': 0, 'description': 'Practice'}, 'advances_goal': True},
        {'description': 'Take a class', 'financial_impact': {'action': 'WITHDRAWAL', 'amount': 100, 'description': 'Class'}, 'advances_goal': True},
        {'description': 'Wait', 'financial_impact': {'action': 'DEPOSIT', 'amount': 0, 'description': 'Wait'}, 'advances_goal': False},
    ]}


class GameTests(unittest.TestCase):
    def setUp(self):
        app.config['TESTING'] = True
        self.enterContext(patch('backend.app.limits.request_budget', return_value=(True, 0)))
        self.client = app.test_client()
        game_sessions.clear()
        game_locks.clear()
        self.mcq = patch('backend.app.ai_agent.generate_mcq', return_value=copy.deepcopy(MCQ))
        self.job = patch('backend.app.ai_agent.generate_jo', return_value=copy.deepcopy(JOB))
        self.summary = patch('backend.app.ai_agent.generate_fs', return_value=copy.deepcopy(SUMMARY))
        self.goals = self.enterContext(patch('backend.app.ai_agent.generate_goals', return_value={
            'goals': ['singer', 'artist']}))
        self.goal_scenario = self.enterContext(patch('backend.app.ai_agent.generate_goal_scenario', side_effect=goal_scenario))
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
        # Most tests focus on later gameplay after the age-18 goal choice.
        game_sessions[self.game_id]['goal'] = 'mechanic'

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
            self.assertEqual({k: v for k, v in response.json['nextEvent'].items() if k != 'ai_generated'}, MCQ)
            self.assertTrue(response.json['nextEvent']['ai_generated'])
            self.assertEqual(response.json['playerState']['age'], 17)
            self.assertEqual(response.json['playerState']['balance'], 22000)
            self.assertEqual(generate.call_count, 1)
            self.deposit.assert_called_once()

    def test_failed_preparation_can_be_retried_on_advance(self):
        self.advance()
        self.post('/decision/job', choice=JOB['choices'][1])
        with patch('backend.app.generate_event', side_effect=[{'error': 'unavailable'}, copy.deepcopy(MCQ)]) as generate:
            self.assertEqual(self.post('/game/prepare-next').status_code, 503)
            self.assertEqual(self.post('/game/state').json['playerState']['age'], 16)
            self.assertEqual(self.advance().json['playerState']['age'], 17)
            self.assertEqual(generate.call_count, 2)

    def test_recovery_replaces_prepared_fallback_without_advancing(self):
        self.advance()
        self.post('/decision/job', choice=JOB['choices'][0])
        outage = {'error': 'unavailable', 'fallback_allowed': True}
        with patch('backend.app.ai_agent.generate_mcq', side_effect=[outage, copy.deepcopy(MCQ)]):
            self.assertEqual(self.post('/game/prepare-next').status_code, 200)
            self.assertTrue(game_sessions[self.game_id]['prepared']['content']['ai_fallback'])
            self.assertEqual(self.post('/game/prepare-next', refreshFallback=True).status_code, 200)
        self.assertTrue(game_sessions[self.game_id]['prepared']['content']['ai_generated'])
        self.assertEqual(self.post('/game/state').json['playerState']['age'], 16)
        self.deposit.assert_not_called()
        self.assertEqual(self.advance().json['nextEvent']['scenario_title'], MCQ['scenario_title'])
        self.deposit.assert_called_once()

    def test_recovery_keeps_prepared_fallback_when_still_unavailable(self):
        self.advance()
        self.post('/decision/job', choice=JOB['choices'][0])
        outage = {'error': 'unavailable', 'fallback_allowed': True}
        with patch('backend.app.ai_agent.generate_mcq', return_value=outage):
            self.assertEqual(self.post('/game/prepare-next').status_code, 200)
            self.assertEqual(self.post('/game/prepare-next', refreshFallback=True).status_code, 200)
        self.assertTrue(self.advance().json['nextEvent']['ai_fallback'])

    def test_recovery_probe_is_limited_and_does_not_change_the_game(self):
        before = copy.deepcopy(game_sessions[self.game_id])
        with patch('backend.app.limits.recovery_budget', return_value=(True, 0)), \
             patch('backend.app.ai_agent.check_availability', return_value={'available': True}):
            self.assertTrue(self.post('/game/ai-recovery').json['available'])
        self.assertEqual(game_sessions[self.game_id], before)
        with patch('backend.app.limits.recovery_budget', return_value=(False, 45)), \
             patch('backend.app.ai_agent.check_availability') as probe:
            response = self.post('/game/ai-recovery')
            self.assertEqual(response.status_code, 429)
            self.assertEqual(response.headers['Retry-After'], '45')
            probe.assert_not_called()

    def test_fast_forward_does_not_use_prepared_event_for_different_age(self):
        self.advance()
        self.post('/decision/job', choice=JOB['choices'][0])
        self.assertEqual(self.post('/game/prepare-next').status_code, 200)
        result = self.post('/game/fast-forward', targetAge=19)
        self.assertEqual(result.json['playerState']['age'], 19)
        self.assertEqual(result.json['nextEvent']['scenario_title'], 'A chance to gain experience')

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
        with patch('backend.app.generate_event', return_value={'error': 'unavailable'}):
            response = self.advance()
        self.assertEqual(response.status_code, 503)
        self.assertEqual(self.post('/game/state').json['playerState']['age'], 16)
        self.assertEqual(self.post('/game/history').json['transaction_history'], [])
        self.assertEqual(self.deposit.call_count, 0)
        self.assertEqual(self.advance().json['playerState']['age'], 17)
        self.assertEqual(len(self.post('/game/history').json['transaction_history']), 1)

    def test_outage_prepares_playable_fallback_without_changing_state(self):
        self.advance()
        self.post('/decision/job', choice=JOB['choices'][0])
        with patch('backend.app.ai_agent.generate_mcq', return_value={'error': 'secret', 'error_code': 'quota_exceeded', 'fallback_allowed': True}):
            prepared = self.post('/game/prepare-next')
        self.assertEqual(prepared.status_code, 200)
        self.assertEqual(self.post('/game/state').json['playerState']['age'], 16)
        self.deposit.assert_not_called()
        result = self.advance()
        self.assertEqual(result.status_code, 200)
        self.assertIn('quota or rate limit', result.json['nextEvent']['notice'])
        self.assertNotIn('secret', str(result.json))
        self.deposit.assert_called_once()
        selected = self.post('/decision/mcq', choice=result.json['nextEvent']['choices'][1])
        self.assertEqual(selected.status_code, 200)

    def test_malformed_regular_scenario_does_not_fallback_without_attempt_evidence(self):
        self.advance()
        self.post('/decision/job', choice=JOB['choices'][1])
        with patch('backend.app.ai_agent.generate_mcq', return_value={'choices': None}) as generate:
            result = self.advance()
        self.assertEqual(generate.call_count, 2)
        self.assertEqual(result.status_code, 503)
        self.assertEqual(self.post('/game/state').json['playerState']['age'], 16)

    def test_job_fallback_preserves_current_income(self):
        session = game_sessions[self.game_id]
        session.update(age=29, started=True, income=23000, jobTitle='Assistant')
        with patch('backend.app.ai_agent.generate_jo', return_value={'error': 'unavailable', 'error_code': 'service_unavailable', 'fallback_allowed': True}):
            result = self.advance()
        self.assertEqual(result.status_code, 200)
        self.assertIn('temporarily unavailable', result.json['nextEvent']['notice'])
        choice = result.json['nextEvent']['choices'][0]
        self.assertEqual(choice['financial_impact'], {'income': 23000, 'title': 'Assistant'})
        self.assertEqual(self.post('/decision/job', choice=choice).json['playerState']['income'], 23000)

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
        expenses = annual_expenses(18)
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
        expenses_18 = annual_expenses(18)
        expenses_19 = annual_expenses(19)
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

    def test_bad_retirement_summary_uses_basic_summary(self):
        self.advance()
        with patch('backend.app.ai_agent.generate_fs', return_value={'error': 'unavailable', 'fallback_allowed': True}):
            result = self.post('/game/fast-forward', targetAge=67)
        self.assertEqual(result.status_code, 200)
        self.assertTrue(result.json['gameOver'])
        self.assertIn('basic summary', result.json['finalSummary']['summary'])

    def test_goal_choice_and_progress_are_persistent(self):
        started = self.client.post('/game/start', json={}).json
        self.assertEqual(started['playerState']['name'], 'Jimmy')
        self.assertIsNone(started['playerState']['goal'])
        session = game_sessions[started['gameId']]
        session['age'], session['started'] = 17, True
        event = self.client.post('/game/advance-year', json={'gameId': started['gameId']}).json['nextEvent']
        self.assertEqual(event['scenario_title'], 'A dream for the future')
        self.assertEqual(len(event['choices']), 2)
        self.assertEqual([c['description'] for c in event['choices']], ['Dad’s dream: Singer', 'Mom’s dream: Artist'])
        singer = next(choice for choice in event['choices'] if choice.get('effect') == 'goal:singer')
        selected = self.client.post('/decision/mcq', json={'gameId': started['gameId'], 'choice': singer}).json['playerState']
        self.assertEqual(selected['goal'], 'singer')
        self.assertEqual(selected['balance'], START_BALANCE - annual_expenses(18))
        session = game_sessions[started['gameId']]
        session['age'], session['started'] = 19, True
        event = self.client.post('/game/advance-year', json={'gameId': started['gameId']}).json['nextEvent']
        self.assertIn('singer', event['scenario_description'])
        state = self.client.post('/decision/mcq', json={'gameId': started['gameId'], 'choice': event['choices'][0]}).json['playerState']
        self.assertEqual(state['goalProgress'], 1)

    def test_fast_forward_cannot_skip_goal_choice(self):
        game_id = self.client.post('/game/start', json={}).json['gameId']
        self.assertEqual(self.client.post('/game/fast-forward', json={'gameId': game_id, 'targetAge': 19}).status_code, 400)
        response = self.client.post('/game/fast-forward', json={'gameId': game_id, 'targetAge': 18})
        self.assertEqual(response.json['nextEvent']['scenario_title'], 'A dream for the future')
        self.assertEqual(self.client.post('/game/fast-forward', json={'gameId': game_id, 'targetAge': 19}).status_code, 400)

    def test_goal_then_college_at_age_18_charges_each_year_once(self):
        game_id = self.client.post('/game/start', json={}).json['gameId']
        self.client.post('/game/fast-forward', json={'gameId': game_id, 'targetAge': 18})
        chosen = self.client.post('/decision/mcq', json={'gameId': game_id, 'customGoal': 'pilot'})
        self.assertEqual(chosen.json['nextDecision'], 'college')
        self.assertEqual(self.client.post('/game/fast-forward', json={'gameId': game_id, 'targetAge': 19}).status_code, 400)
        before = self.client.post('/game/state', json={'gameId': game_id}).json['playerState']
        self.assertEqual(self.client.post('/game/prepare-next', json={'gameId': game_id}).status_code, 200)
        college = self.client.post('/game/advance-year', json={'gameId': game_id}).json
        self.assertEqual(college['playerState']['age'], 18)
        self.assertEqual(college['playerState']['balance'], before['balance'])
        self.assertEqual(college['nextEvent']['scenario_title'], 'A path after high school')
        choice = college['nextEvent']['choices'][0]
        result = self.client.post('/decision/mcq', json={'gameId': game_id, 'choice': choice})
        self.assertEqual(result.json['playerState']['balance'], before['balance'] - 4800)
        self.assertEqual(self.client.post('/decision/mcq', json={'gameId': game_id, 'choice': choice}).status_code, 400)
        age19 = self.client.post('/game/fast-forward', json={'gameId': game_id, 'targetAge': 19})
        self.assertEqual(age19.status_code, 200)
        self.assertEqual(age19.json['playerState']['balance'], before['balance'] - 9600 - annual_expenses(19))
        age20 = self.client.post('/game/fast-forward', json={'gameId': game_id, 'targetAge': 20})
        self.assertEqual(age20.status_code, 200)
        self.assertEqual(age20.json['playerState']['education'], 'completed community college')
        history = self.client.post('/game/history', json={'gameId': game_id}).json['transaction_history']
        self.assertEqual(sum(tx['amount'] for tx in history if 'College Tuition' in tx['description'] or 'community college for two years' in tx['description']), 9600)

    def test_skip_college_advances_without_tuition(self):
        game_id = self.client.post('/game/start', json={}).json['gameId']
        self.client.post('/game/fast-forward', json={'gameId': game_id, 'targetAge': 18})
        self.client.post('/decision/mcq', json={'gameId': game_id, 'customGoal': 'pilot'})
        event = self.client.post('/game/advance-year', json={'gameId': game_id}).json['nextEvent']
        self.client.post('/decision/mcq', json={'gameId': game_id, 'choice': event['choices'][2]})
        result = self.client.post('/game/advance-year', json={'gameId': game_id})
        self.assertEqual(result.json['playerState']['age'], 19)
        self.assertEqual(result.json['playerState']['education'], 'no college')
        history = self.client.post('/game/history', json={'gameId': game_id}).json['transaction_history']
        self.assertFalse(any('College Tuition' in tx['description'] for tx in history))

    def test_custom_goal_is_validated_and_used_in_later_ai_scenarios(self):
        game_id = self.client.post('/game/start', json={}).json['gameId']
        self.assertEqual(self.client.post('/decision/mcq', json={'gameId': game_id, 'customGoal': 'open a bakery'}).status_code, 400)
        response = self.client.post('/game/fast-forward', json={'gameId': game_id, 'targetAge': 18})
        self.assertTrue(response.json['nextEvent']['allow_custom_goal'])
        for invalid in (' ', '1' * 81, 'hello\nworld', '12345', None):
            self.assertEqual(self.client.post('/decision/mcq', json={'gameId': game_id, 'customGoal': invalid}).status_code, 400)
        chosen = self.client.post('/decision/mcq', json={'gameId': game_id, 'customGoal': ' open a bakery '})
        self.assertEqual(chosen.json['playerState']['goal'], 'open a bakery')
        self.assertEqual(self.client.post('/decision/mcq', json={'gameId': game_id, 'customGoal': 'other'}).status_code, 400)
        session = game_sessions[game_id]
        session['age'], session['started'] = 19, True
        event = self.client.post('/game/advance-year', json={'gameId': game_id}).json['nextEvent']
        self.assertIn('open a bakery', event['scenario_description'])
        self.assertEqual(self.goal_scenario.call_args.args[2], 'open a bakery')
        chosen = self.client.post('/decision/mcq', json={'gameId': game_id, 'choice': event['choices'][0]})
        self.assertEqual(chosen.json['playerState']['goalProgress'], 1)

    def test_unavailable_goal_scenario_uses_fallback(self):
        session = game_sessions[self.game_id]
        session['age'], session['started'] = 19, True
        self.goal_scenario.return_value = {'error': 'unavailable', 'fallback_allowed': True}
        self.goal_scenario.side_effect = None
        result = self.advance()
        self.assertEqual(result.status_code, 200)
        self.assertIn('prewritten', result.json['nextEvent']['notice'])
        self.assertEqual(game_sessions[self.game_id]['age'], 20)

    def test_generated_goal_options_vary_and_invalid_response_uses_fallback(self):
        first_id = self.client.post('/game/start', json={}).json['gameId']
        second_id = self.client.post('/game/start', json={}).json['gameId']
        self.goals.side_effect = [
            {'goals': ['architect', 'chef']},
            {'goals': ['teacher', 'nurse']},
            {'error': 'invalid response', 'error_code': 'invalid_response', 'fallback_allowed': True},
        ]
        first = self.client.post('/game/fast-forward', json={'gameId': first_id, 'targetAge': 18}).json['nextEvent']
        second = self.client.post('/game/fast-forward', json={'gameId': second_id, 'targetAge': 18}).json['nextEvent']
        self.assertNotEqual(first['choices'], second['choices'])
        self.assertNotIn('$0', first['choices'][0]['description'])
        third_id = self.client.post('/game/start', json={}).json['gameId']
        fallback = self.client.post('/game/fast-forward', json={'gameId': third_id, 'targetAge': 18})
        self.assertEqual(fallback.status_code, 200)
        choices = fallback.json['nextEvent']['choices']
        self.assertEqual(len(choices), 2)
        self.assertTrue(choices[0]['description'].startswith('Dad’s dream: '))
        self.assertTrue(choices[1]['description'].startswith('Mom’s dream: '))
        self.assertNotEqual(choices[0]['effect'], choices[1]['effect'])
        self.assertTrue(fallback.json['nextEvent']['allow_custom_goal'])
        self.assertEqual(self.client.post('/game/advance-year', json={'gameId': third_id}).status_code, 400)
        chosen = self.client.post('/decision/mcq', json={'gameId': third_id, 'customGoal': 'open a bakery'})
        self.assertEqual(chosen.json['playerState']['goal'], 'open a bakery')

    def test_goal_fallback_works_when_gemini_is_unavailable(self):
        self.goals.return_value = {'error': 'temporarily unavailable', 'fallback_allowed': True}
        game_id = self.client.post('/game/start', json={}).json['gameId']
        event = self.client.post('/game/fast-forward', json={'gameId': game_id, 'targetAge': 18}).json['nextEvent']
        self.assertEqual(len(event['choices']), 2)
        choice = event['choices'][0]
        result = self.client.post('/decision/mcq', json={'gameId': game_id, 'choice': choice})
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.json['playerState']['goal'], choice['effect'][5:])
        self.assertEqual(result.json['nextDecision'], 'college')

    def test_investment_buy_growth_and_sale_preserve_net_worth(self):
        session = game_sessions[self.game_id]
        session['age'], session['started'], session['balance'] = 20, True, 150000
        event = self.advance().json['nextEvent']
        before = self.post('/game/state').json['playerState']
        state = self.post('/decision/mcq', choice=event['choices'][0], amount=1000).json['playerState']
        self.assertEqual(state['investments'], 1000)
        self.assertEqual(state['netWorth'], before['netWorth'])
        session = game_sessions[self.game_id]
        session['age'] = 30
        event = self.advance().json['nextEvent']
        state = self.post('/game/state').json['playerState']
        self.assertEqual(state['investments'], 960)
        sale = next(choice for choice in event['choices'] if choice.get('effect') == 'sell_investments')
        sold = self.post('/decision/mcq', choice=sale).json['playerState']
        self.assertEqual(sold['investments'], 0)
        self.assertEqual(sold['netWorth'], state['netWorth'])

    def test_investment_event_explains_when_cash_is_unavailable(self):
        session = game_sessions[self.game_id]
        session['age'], session['started'], session['balance'] = 20, True, 0
        event = self.advance().json['nextEvent']
        self.assertIn('cash balance is zero or below', event['scenario_description'])
        self.assertFalse(any(choice.get('effect') == 'invest' for choice in event['choices']))
        self.assertEqual(len(event['choices']), 1)

    def test_internship_is_completed_only_after_a_year_and_restores_job(self):
        session = game_sessions[self.game_id]
        session['age'], session['started'] = 18, True
        session['college_decided'], session['jobTitle'], session['income'] = True, 'Store Assistant', 12000
        event = self.advance().json['nextEvent']
        self.assertEqual(event['scenario_title'], 'A chance to gain experience')
        before = self.post('/decision/job', choice=event['choices'][0]).json['playerState']
        self.assertFalse(before['internshipCompleted'])
        self.assertEqual(before['income'], 18000)
        self.assertEqual(self.post('/game/prepare-next').status_code, 200)
        self.assertFalse(self.post('/game/state').json['playerState']['internshipCompleted'])
        after = self.advance().json['playerState']
        self.assertTrue(after['internshipCompleted'])
        self.assertEqual((after['jobTitle'], after['income']), ('Store Assistant', 12000))
        self.assertEqual(sum(t['amount'] for t in self.post('/game/history').json['transaction_history']
                             if t['description'] == 'Entry-level Intern Annual Salary'), 18000)

    def test_early_job_offer_does_not_invent_qualifications(self):
        session = game_sessions[self.game_id]
        session['age'], session['started'] = 21, True
        session['jobTitle'], session['income'] = 'Campus IT Assistant', 24000
        with patch('backend.app.ai_agent.generate_jo') as generate:
            event = self.advance().json['nextEvent']
        generate.assert_not_called()
        self.assertEqual(event['scenario_title'], 'A first step in the workplace')
        self.assertNotIn('machine learning', str(event).lower())
        self.assertEqual(event['choices'][1]['financial_impact']['income'], 24000)
        self.assertFalse(self.post('/game/state').json['playerState']['internshipCompleted'])

    def test_custom_amounts_are_checked_and_applied_once(self):
        for age, effect in ((21, 'invest'), (25, 'gamble')):
            session = game_sessions[self.game_id]
            session['age'], session['started'], session['balance'] = age - 1, True, 500000
            session['pending_choices'] = []
            event = self.advance().json['nextEvent']
            choice = next(c for c in event['choices'] if c.get('effect') == effect)
            before = self.post('/game/state').json['playerState']
            for invalid in (None, 0, -1, True, 1.5, '100', int(before['balance']) + 1):
                self.assertEqual(self.post('/decision/mcq', choice=choice, amount=invalid).status_code, 400)
            self.assertEqual(self.post('/game/state').json['playerState']['balance'], before['balance'])
            with patch('backend.app.secrets.choice', return_value=15):
                after = self.post('/decision/mcq', choice=choice, amount=25000, **({'color': 'red'} if effect == 'gamble' else {})).json['playerState']
            self.assertEqual(after['balance'], before['balance'] - 25000)
            self.assertEqual(after['netWorth'], before['netWorth'] - (25000 if effect == 'gamble' else 0))
            self.assertEqual(self.post('/decision/mcq', choice=choice, amount=25000).status_code, 400)

    def test_roulette_win_loss_validation_and_no_duplicate_bet(self):
        for landed, color, delta in [(32, 'red', 5000), (15, 'black', -5000)]:
            session = game_sessions[self.game_id]
            session['age'], session['started'], session['balance'], session['pending_choices'] = 24, True, 100000, []
            event = self.advance().json['nextEvent']
            choice = next(c for c in event['choices'] if c.get('effect') == 'gamble')
            before = self.post('/game/state').json['playerState']['balance']
            for bad_color in (None, 'green', 'RED'):
                with patch('backend.app.secrets.choice') as spin:
                    self.assertEqual(self.post('/decision/mcq', choice=choice, amount=5000, color=bad_color).status_code, 400)
                    spin.assert_not_called()
            with patch('backend.app.secrets.choice', return_value=landed) as spin:
                result = self.post('/decision/mcq', choice=choice, amount=5000, color='red')
                self.assertEqual(result.json['playerState']['balance'], before + delta)
                self.assertEqual(result.json['rouletteResult']['landedNumber'], landed)
                self.assertEqual(result.json['rouletteResult']['landedColor'], color)
                self.assertEqual(result.json['rouletteResult']['won'], color == 'red')
                self.assertEqual(self.post('/decision/mcq', choice=choice, amount=5000, color='red').status_code, 400)
                spin.assert_called_once()

    def test_roulette_number_bets_validate_and_pay_35_to_one(self):
        for landed, expected in [(32, 175000), (15, -5000)]:
            session = game_sessions[self.game_id]
            session['age'], session['started'], session['balance'], session['pending_choices'] = 24, True, 100000, []
            event = self.advance().json['nextEvent']
            choice = next(c for c in event['choices'] if c.get('effect') == 'gamble')
            before = self.post('/game/state').json['playerState']['balance']
            for invalid in (0, 37, True, '32', 1.5):
                with patch('backend.app.secrets.choice') as spin:
                    self.assertEqual(self.post('/decision/mcq', choice=choice, amount=5000, number=invalid).status_code, 400)
                    spin.assert_not_called()
            self.assertEqual(self.post('/decision/mcq', choice=choice, amount=5000, number=32, color='red').status_code, 400)
            with patch('backend.app.secrets.choice', return_value=landed):
                result = self.post('/decision/mcq', choice=choice, amount=5000, number=32).json
            self.assertEqual(result['playerState']['balance'], before + expected)
            self.assertEqual(result['rouletteResult']['selectedNumber'], 32)
            self.assertEqual(result['rouletteResult']['profit'], expected)

    def test_unconfirmed_roulette_transaction_cannot_be_replayed(self):
        session = game_sessions[self.game_id]
        session['age'], session['started'], session['balance'] = 24, True, 100000
        event = self.advance().json['nextEvent']
        choice = next(c for c in event['choices'] if c.get('effect') == 'gamble')
        before = self.post('/game/state').json['playerState']['balance']
        with patch('backend.app.secrets.choice', return_value=32) as spin, \
             patch('backend.app.api_client.make_deposit', side_effect=api_client.NessieError('timeout')) as deposit:
            self.assertEqual(self.post('/decision/mcq', choice=choice, amount=5000, color='red').status_code, 503)
            self.assertEqual(self.post('/decision/mcq', choice=choice, amount=5000, color='red').status_code, 503)
            spin.assert_called_once()
            deposit.assert_called_once()
        self.assertEqual(self.post('/game/state').json['playerState']['balance'], before)

    def test_skipping_roulette_has_no_result_or_transaction(self):
        session = game_sessions[self.game_id]
        session['age'], session['started'], session['balance'] = 24, True, 100000
        event = self.advance().json['nextEvent']
        before = self.post('/game/state').json['playerState']['balance']
        with patch('backend.app.secrets.choice') as spin:
            response = self.post('/decision/mcq', choice=event['choices'][-1])
            spin.assert_not_called()
        self.assertIsNone(response.json['rouletteResult'])
        self.assertEqual(response.json['playerState']['balance'], before)

    def test_goal_scenario_retries_invalid_output_without_advancing_twice(self):
        session = game_sessions[self.game_id]
        session['age'], session['started'] = 26, True
        valid = goal_scenario('Test Player', 27, 'mechanic', 0, 0, [])
        self.goal_scenario.side_effect = [{'choices': []}, valid]
        result = self.advance()
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.json['playerState']['age'], 27)
        self.assertEqual(self.goal_scenario.call_count, 2)
        self.assertEqual(self.withdrawal.call_count, 1)

    def test_invalid_goal_responses_use_playable_fallback_and_safe_diagnostics(self):
        session = game_sessions[self.game_id]
        session['age'], session['started'] = 19, True
        invalid = goal_scenario('private player', 20, 'private goal', 0, 0, [])
        invalid['choices'][0]['advances_goal'] = 'private secret'
        invalid['choices'][1]['financial_impact']['amount'] = -1
        self.goal_scenario.side_effect = [copy.deepcopy(invalid), {'error': 'invalid response', 'error_code': 'invalid_response', 'fallback_allowed': True}]
        with self.assertLogs(app.logger, level='WARNING') as logs:
            result = self.advance()
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.json['playerState']['age'], 20)
        self.assertEqual(self.goal_scenario.call_count, 2)
        self.assertIn('invalid_advances_goal', str(logs.output))
        self.assertIn('invalid_amount', str(logs.output))
        self.assertNotIn('private', str(logs.output))
        self.assertEqual(self.withdrawal.call_count, 1)
        event = result.json['nextEvent']
        self.assertEqual(len(event['choices']), 3)
        chosen = self.post('/decision/mcq', choice=event['choices'][0])
        self.assertEqual(chosen.status_code, 200)
        self.assertEqual(chosen.json['playerState']['goalProgress'], 1)

    def test_fallback_goal_can_be_deferred(self):
        session = game_sessions[self.game_id]
        session['age'], session['started'] = 19, True
        self.goal_scenario.side_effect = [{'error': 'invalid response', 'error_code': 'invalid_response', 'fallback_allowed': True}]
        with self.assertLogs(app.logger, level='WARNING'):
            event = self.advance().json['nextEvent']
        chosen = self.post('/decision/mcq', choice=event['choices'][2])
        self.assertEqual(chosen.status_code, 200)
        self.assertEqual(chosen.json['playerState']['goalProgress'], 0)

    def test_living_expenses_use_shared_housing_and_increase_with_inflation(self):
        self.assertEqual(annual_expenses(17), 0)
        self.assertEqual(annual_expenses(18), 6000)
        self.assertEqual(annual_expenses(22), round(6000 * 1.025 ** 4))
        self.assertEqual(annual_expenses(23), round(26400 * 1.025 ** 5))
        self.assertEqual(annual_expenses(25), round(26400 * 1.025 ** 7))
        self.assertLess(annual_expenses(26), 38000)
        self.assertGreater(annual_expenses(44), annual_expenses(43))
        self.assertGreater(annual_expenses(44), 24000)

    def test_preparing_investment_year_does_not_move_money(self):
        session = game_sessions[self.game_id]
        session['age'], session['started'], session['balance'] = 20, True, 150000
        self.assertEqual(self.post('/game/prepare-next').status_code, 200)
        self.assertEqual(self.post('/game/state').json['playerState']['balance'], 150000)
        self.assertEqual(self.post('/game/state').json['playerState']['investments'], 0)
        self.withdrawal.assert_not_called()
        event = self.advance().json['nextEvent']
        self.assertEqual(event['scenario_title'], 'A chance to invest')
        self.assertEqual(self.withdrawal.call_count, 1)  # annual living expenses only
        self.post('/decision/mcq', choice=event['choices'][0], amount=1000)
        self.assertEqual(self.withdrawal.call_count, 2)  # then the chosen investment

    def test_ai_receives_goal_and_recent_scenarios(self):
        self.advance()
        self.post('/decision/job', choice=JOB['choices'][1])
        with patch('backend.app.ai_agent.generate_mcq', return_value=copy.deepcopy(MCQ)) as generate:
            self.advance()
        context = generate.call_args.args[5]
        self.assertTrue(any('mechanic' in item for item in context))
        self.assertTrue(any('Your First Job' in item for item in context))

    def test_marriage_gambling_and_early_retirement_change_state(self):
        for age, effect, field, expected in [
            (25, 'gamble', 'gamblingChoices', 1),
            (28, 'marry', 'relationship', 'married'),
            (55, 'retire', 'retired', True),
        ]:
            session = game_sessions[self.game_id]
            session['age'], session['started'], session['pending_choices'], session['balance'] = age - 1, True, [], 500000
            event = self.advance().json['nextEvent']
            choice = next(item for item in event['choices'] if item.get('effect') == effect)
            state = self.post('/decision/mcq', choice=choice, **({'amount': 5000, 'color': 'red'} if effect == 'gamble' else {})).json['playerState']
            self.assertEqual(state[field], expected)
        self.assertEqual(state['income'], 0)
        with patch('backend.app.ai_agent.generate_jo') as job_ai:
            self.assertEqual(self.advance().status_code, 200)
            job_ai.assert_not_called()


if __name__ == '__main__':
    unittest.main()
