"""Check Gemini response handling without making live API calls."""
import unittest
from unittest.mock import Mock, patch

from google.api_core.exceptions import ServiceUnavailable
from backend import ai_agent


class GeminiResponseTests(unittest.TestCase):
    @patch('backend.ai_agent.genai.GenerativeModel')
    def test_requests_json_and_parses_response(self, model_class):
        model_class.return_value.generate_content.return_value = Mock(text='{"scenario_title": "Test"}')
        result = ai_agent._call_generative_model('A prompt')
        self.assertEqual(result['scenario_title'], 'Test')
        config = model_class.return_value.generate_content.call_args.kwargs['generation_config']
        self.assertEqual(config['response_mime_type'], 'application/json')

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


if __name__ == '__main__':
    unittest.main()
