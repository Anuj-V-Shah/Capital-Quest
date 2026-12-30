"""Quota enforcement tests; no real Redis, Gemini or banking calls."""
from concurrent.futures import ThreadPoolExecutor
import os
import tempfile
import unittest
from unittest.mock import Mock, patch

from backend import ai_agent, limits
from backend.app import app
from google.api_core.exceptions import ServiceUnavailable


class LimitTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, {'CAPITAL_QUEST_LIMIT_DB': directory + '/limits.db'}, clear=True))

    def test_shared_local_budget_is_atomic(self):
        with ThreadPoolExecutor(max_workers=12) as pool:
            results = list(pool.map(lambda _: limits.consume([('test', 60, 5)])[0], range(25)))
        self.assertEqual(sum(results), 5)

    def test_denied_multi_rule_request_does_not_consume_other_bucket(self):
        self.assertEqual(limits.consume([('small', 60, 1)])[0], True)
        self.assertEqual(limits.consume([('other', 60, 1), ('small', 60, 1)])[0], False)
        self.assertEqual(limits.consume([('other', 60, 1)])[0], True)

    def test_vercel_without_shared_store_fails_closed(self):
        with patch.dict(os.environ, {'VERCEL': '1'}):
            with self.assertRaises(limits.LimitStoreUnavailable):
                limits.ai_budget()
            with app.test_client() as client:
                response = client.post('/game/start', json={})
            self.assertEqual(response.status_code, 503)
            self.assertEqual(response.json['error_code'], 'protection_unavailable')

    def test_shared_store_failure_is_closed_and_secrets_not_logged(self):
        with patch.dict(os.environ, {'UPSTASH_REDIS_REST_URL': 'https://example.test', 'UPSTASH_REDIS_REST_TOKEN': 'private-token'}), \
             patch('backend.limits.requests.post', side_effect=limits.requests.ConnectionError('private-token')):
            with self.assertRaises(limits.LimitStoreUnavailable) as failure:
                limits.ai_budget()
            self.assertNotIn('private-token', str(failure.exception))

    def test_shared_store_uses_atomic_eval(self):
        response = Mock()
        response.json.return_value = {'result': [1, 0]}
        with patch.dict(os.environ, {'UPSTASH_REDIS_REST_URL': 'https://example.test', 'UPSTASH_REDIS_REST_TOKEN': 'private-token'}), \
             patch('backend.limits.requests.post', return_value=response) as post:
            self.assertEqual(limits.ai_budget(), (True, 0))
        self.assertEqual(post.call_args.kwargs['json'][0], 'EVAL')
        self.assertEqual(post.call_args.kwargs['json'][2], 2)

    def test_vercel_marketplace_credentials_are_supported(self):
        response = Mock()
        response.json.return_value = {'result': [1, 0]}
        with patch.dict(os.environ, {'VERCEL': '1', 'KV_REST_API_URL': 'https://example.test', 'KV_REST_API_TOKEN': 'marketplace-token'}), \
             patch('backend.limits.requests.post', return_value=response) as post:
            self.assertEqual(limits.ai_budget(), (True, 0))
        self.assertEqual(post.call_args.kwargs['headers']['Authorization'], 'Bearer marketplace-token')

    def test_incomplete_direct_credentials_do_not_mix_with_marketplace(self):
        with patch.dict(os.environ, {'UPSTASH_REDIS_REST_URL': 'https://example.test', 'KV_REST_API_TOKEN': 'other-token'}):
            with self.assertRaises(limits.LimitStoreUnavailable):
                limits.ai_budget()

    def test_rate_limit_blocks_before_banking_and_ignores_spoofed_header(self):
        with patch.dict(os.environ, {'CAPITAL_QUEST_STARTS_PER_HOUR': '1'}), \
             patch('backend.app.api_client.create_customer', return_value='customer') as create, \
             patch('backend.app.api_client.create_account', return_value='account'), \
             app.test_client() as client:
            self.assertEqual(client.post('/game/start', json={}, headers={'X-Forwarded-For': '1.2.3.4'}).status_code, 200)
            blocked = client.post('/game/start', json={}, headers={'X-Forwarded-For': '8.8.8.8'})
        self.assertEqual(blocked.status_code, 429)
        self.assertEqual(blocked.json['error_code'], 'rate_limited')
        self.assertGreater(int(blocked.headers['Retry-After']), 0)
        create.assert_called_once()

    def test_each_retry_is_counted_and_stops_when_budget_runs_out(self):
        model = Mock()
        model.generate_content.side_effect = ServiceUnavailable('temporary')
        with patch('backend.ai_agent.genai.GenerativeModel', return_value=model), \
             patch('backend.ai_agent.limits.ai_budget', side_effect=[(True, 0), (False, 30)]), \
             patch('backend.ai_agent.time.sleep'):
            result = ai_agent._call_generative_model('private prompt')
        self.assertEqual(result['error_code'], 'budget_exceeded')
        model.generate_content.assert_called_once()

    def test_fallback_key_cannot_bypass_global_budget(self):
        model = Mock()
        model.generate_content.side_effect = ValueError('provider failed')
        with patch.dict(os.environ, {'GEMINI_API_KEY_FALLBACK': 'private'}), \
             patch('backend.ai_agent.genai.GenerativeModel', return_value=model), \
             patch('backend.ai_agent.limits.ai_budget', side_effect=[(True, 0), (False, 30)]), \
             patch('backend.ai_agent.requests.post') as post:
            result = ai_agent._call_generative_model('private prompt')
        self.assertEqual(result['error_code'], 'budget_exceeded')
        post.assert_not_called()

    def test_protection_store_outage_never_calls_gemini(self):
        with patch('backend.ai_agent.limits.ai_budget', side_effect=limits.LimitStoreUnavailable), \
             patch('backend.ai_agent.genai.GenerativeModel') as model:
            result = ai_agent._call_generative_model('private prompt')
        self.assertEqual(result['error_code'], 'protection_unavailable')
        model.return_value.generate_content.assert_not_called()


if __name__ == '__main__':
    unittest.main()
