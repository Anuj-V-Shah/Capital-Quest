"""Check Gemini response handling without making live API calls."""
import unittest
from unittest.mock import Mock, patch

from google.api_core.exceptions import ServiceUnavailable
from backend import ai_agent


class GeminiResponseTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch('backend.ai_agent.limits.ai_budget', return_value=(True, 0)))

    @patch.dict('os.environ', {'GEMINI_API_KEY_FALLBACK': '', 'GEMINI_BACKUP_API_KEY': ''})
    @patch('backend.ai_agent.genai.GenerativeModel')
    def test_quota_error_is_classified_without_leaking_details(self, model_class):
        from google.api_core.exceptions import ResourceExhausted
        model_class.return_value.generate_content.side_effect = ResourceExhausted('secret value')
        with patch('builtins.print') as output:
            result = ai_agent._call_generative_model('private prompt')
        self.assertEqual(result['error_code'], 'quota_exceeded')
        self.assertNotIn('secret value', str(result) + str(output.call_args_list))
        self.assertNotIn('private prompt', str(output.call_args_list))

    @patch.dict('os.environ', {'GEMINI_API_KEY_FALLBACK': '', 'GEMINI_BACKUP_API_KEY': ''})
    @patch('backend.ai_agent.time.sleep')
    @patch('backend.ai_agent.genai.GenerativeModel')
    def test_timeout_retries_once_and_reports_timeout(self, model_class, sleep):
        from google.api_core.exceptions import DeadlineExceeded
        model_class.return_value.generate_content.side_effect = DeadlineExceeded('private detail')
        result = ai_agent._call_generative_model('test')
        self.assertEqual(result['error_code'], 'timeout')
        self.assertEqual(model_class.return_value.generate_content.call_count, 2)
        sleep.assert_called_once_with(1)

    def test_fallback_http_failures_are_classified(self):
        import requests
        response = requests.Response()
        response.status_code = 429
        self.assertEqual(ai_agent._error_code(requests.HTTPError(response=response)), 'quota_exceeded')
        self.assertEqual(ai_agent._error_code(requests.ConnectionError('private')), 'connection_failed')

    @patch('backend.ai_agent.genai.GenerativeModel')
    def test_requests_json_and_parses_response(self, model_class):
        model_class.return_value.generate_content.return_value = Mock(text='{"scenario_title": "Test"}')
        result = ai_agent._call_generative_model('A prompt')
        self.assertEqual(result['scenario_title'], 'Test')
        config = model_class.return_value.generate_content.call_args.kwargs['generation_config']
        self.assertEqual(config['response_mime_type'], 'application/json')

    @patch.dict('os.environ', {'GEMINI_API_KEY_FALLBACK': '', 'GEMINI_BACKUP_API_KEY': ''})
    @patch('backend.ai_agent.genai.GenerativeModel')
    def test_invalid_json_returns_clear_error(self, model_class):
        model_class.return_value.generate_content.return_value = Mock(text='not JSON')
        result = ai_agent._call_generative_model('A prompt')
        self.assertIn('invalid response', result['error'])

    @patch('backend.ai_agent.time.sleep')
    @patch('backend.ai_agent.genai.GenerativeModel')
    def test_temporary_unavailability_retries_once(self, model_class, sleep):
        model_class.return_value.generate_content.side_effect = [ServiceUnavailable('temporary'), Mock(text='{"ok": true}')]
        self.assertEqual(ai_agent._call_generative_model('A prompt'), {'ok': True})
        self.assertEqual(model_class.return_value.generate_content.call_count, 2)
        sleep.assert_called_once_with(1)

    @patch.dict('os.environ', {'GEMINI_BACKUP_API_KEY': 'backup-secret', 'GEMINI_API_KEY_FALLBACK': ''})
    @patch('backend.ai_agent.requests.post')
    @patch('backend.ai_agent.genai.GenerativeModel')
    def test_quota_error_uses_backup_key(self, model_class, post):
        from google.api_core.exceptions import ResourceExhausted
        model_class.return_value.generate_content.side_effect = ResourceExhausted('quota')
        post.return_value.json.return_value = {'candidates': [{'content': {'parts': [{'text': '{"ok": true}'}]}}]}
        self.assertEqual(ai_agent._call_generative_model('test prompt'), {'ok': True})
        self.assertEqual(post.call_args.kwargs['headers']['x-goog-api-key'], 'backup-secret')
        self.assertEqual(post.call_args.kwargs['json']['contents'][0]['parts'][0]['text'], 'test prompt')
        post.return_value.raise_for_status.assert_called_once()

    @patch.dict('os.environ', {'GEMINI_API_KEY_FALLBACK': 'fallback-secret', 'GEMINI_BACKUP_API_KEY': 'backup-secret'})
    @patch('backend.ai_agent.requests.post')
    @patch('backend.ai_agent.genai.GenerativeModel')
    def test_fallback_key_takes_precedence(self, model_class, post):
        from google.api_core.exceptions import ResourceExhausted
        model_class.return_value.generate_content.side_effect = ResourceExhausted('quota')
        post.return_value.json.return_value = {'candidates': [{'content': {'parts': [{'text': '{"ok": true}'}]}}]}
        self.assertEqual(ai_agent._call_generative_model('test'), {'ok': True})
        self.assertEqual(post.call_args.kwargs['headers']['x-goog-api-key'], 'fallback-secret')

    @patch.dict('os.environ', {'GEMINI_API_KEY_FALLBACK': 'fallback-secret'})
    @patch('backend.ai_agent.requests.post')
    @patch('backend.ai_agent.genai.GenerativeModel')
    def test_authentication_failure_uses_fallback(self, model_class, post):
        from google.api_core.exceptions import PermissionDenied
        model_class.return_value.generate_content.side_effect = PermissionDenied('invalid key')
        post.return_value.json.return_value = {'candidates': [{'content': {'parts': [{'text': '{"ok": true}'}]}}]}
        self.assertEqual(ai_agent._call_generative_model('test'), {'ok': True})
        self.assertEqual(post.call_args.kwargs['headers']['x-goog-api-key'], 'fallback-secret')

    @patch.dict('os.environ', {'GEMINI_BACKUP_API_KEY': 'backup-secret', 'GEMINI_API_KEY_FALLBACK': ''})
    @patch('backend.ai_agent.requests.post')
    @patch('backend.ai_agent.genai.GenerativeModel')
    def test_success_does_not_call_backup(self, model_class, post):
        model_class.return_value.generate_content.return_value = Mock(text='{"ok": true}')
        self.assertEqual(ai_agent._call_generative_model('test'), {'ok': True})
        post.assert_not_called()

    @patch.dict('os.environ', {'GEMINI_BACKUP_API_KEY': 'backup-secret', 'GEMINI_API_KEY_FALLBACK': ''})
    @patch('backend.ai_agent.requests.post')
    @patch('backend.ai_agent.genai.GenerativeModel')
    def test_backup_failure_returns_generic_error(self, model_class, post):
        from google.api_core.exceptions import DeadlineExceeded
        model_class.return_value.generate_content.side_effect = DeadlineExceeded('timeout')
        post.side_effect = RuntimeError('backup-secret')
        with patch('builtins.print') as output:
            result = ai_agent._call_generative_model('test')
        self.assertIn('error', result)
        self.assertNotIn('backup-secret', str(result))
        self.assertNotIn('backup-secret', str(output.call_args_list))

    @patch.dict('os.environ', {'GEMINI_BACKUP_API_KEY': '', 'GEMINI_API_KEY_FALLBACK': ''})
    @patch('backend.ai_agent.requests.post')
    @patch('backend.ai_agent.genai.GenerativeModel')
    def test_missing_backup_preserves_error_response(self, model_class, post):
        from google.api_core.exceptions import ResourceExhausted
        model_class.return_value.generate_content.side_effect = ResourceExhausted('quota')
        self.assertIn('error', ai_agent._call_generative_model('test'))
        post.assert_not_called()

    @patch.dict('os.environ', {'GEMINI_API_KEY_FALLBACK': 'second-key'})
    @patch('backend.ai_agent.requests.post')
    @patch('backend.ai_agent.genai.GenerativeModel')
    def test_invalid_primary_schema_tries_second_key(self, model_class, post):
        model_class.return_value.generate_content.return_value = Mock(text='{"goals": ["chef", "chef"]}')
        post.return_value.json.return_value = {'candidates': [{'content': {'parts': [{'text': '{"goals": ["chef", "nurse"]}'}]}}]}
        self.assertEqual(ai_agent.generate_goals('Player', []), {'goals': ['chef', 'nurse']})
        post.assert_called_once()

    @patch.dict('os.environ', {'GEMINI_API_KEY_FALLBACK': 'second-key'})
    @patch('backend.ai_agent.requests.post')
    @patch('backend.ai_agent.genai.GenerativeModel')
    def test_both_invalid_responses_allow_prewritten_fallback(self, model_class, post):
        model_class.return_value.generate_content.return_value = Mock(text='{"goals": []}')
        post.return_value.json.return_value = {'candidates': [{'content': {'parts': [{'text': '{"goals": []}'}]}}]}
        result = ai_agent.generate_goals('Player', [])
        self.assertEqual(result['error_code'], 'invalid_response')
        self.assertTrue(result['fallback_allowed'])

    @patch.dict('os.environ', {'GEMINI_API_KEY_FALLBACK': '', 'GEMINI_BACKUP_API_KEY': ''})
    @patch('backend.ai_agent.genai.GenerativeModel')
    def test_missing_second_key_does_not_allow_fallback(self, model_class):
        model_class.return_value.generate_content.return_value = Mock(text='invalid')
        self.assertFalse(ai_agent.generate_goals('Player', [])['fallback_allowed'])

    @patch.dict('os.environ', {'GEMINI_API_KEY_FALLBACK': 'second-key'})
    @patch('backend.ai_agent.requests.post')
    @patch('backend.ai_agent.genai.GenerativeModel')
    def test_exhausted_budget_before_second_key_does_not_allow_fallback(self, model_class, post):
        model_class.return_value.generate_content.return_value = Mock(text='invalid')
        with patch('backend.ai_agent.limits.ai_budget', side_effect=[(True, 0), (False, 10)]):
            result = ai_agent.generate_goals('Player', [])
        self.assertFalse(result['fallback_allowed'])
        post.assert_not_called()


if __name__ == '__main__':
    unittest.main()
