"""Test Nessie request formatting without making network requests."""
import unittest
from unittest.mock import Mock, patch

import requests
from backend import api_client


class NessieClientTests(unittest.TestCase):
    def test_deposits_and_withdrawals_include_required_status(self):
        response = Mock(ok=True)
        response.json.return_value = {'code': 201}
        with patch.object(api_client, 'API_KEY', 'test-key'), patch.object(api_client.requests, 'request', return_value=response) as send:
            api_client.make_deposit('account', '2026-01-01', 50, 'Salary')
            api_client.make_withdrawal('account', '2026-01-01', 20, 'Food')
        self.assertEqual(send.call_count, 2)
        for call in send.call_args_list:
            self.assertEqual(call.kwargs['json']['status'], 'completed')
            self.assertEqual(call.kwargs['timeout'], 15)
            self.assertTrue(call.args[1].startswith('https://'))

    def test_network_errors_do_not_expose_key(self):
        with patch.object(api_client, 'API_KEY', 'secret-key'), patch.object(api_client.requests, 'request', side_effect=requests.Timeout('secret-key')):
            with self.assertRaises(api_client.NessieError) as error:
                api_client.make_deposit('account', '2026-01-01', 1, 'test')
        self.assertNotIn('secret-key', str(error.exception))


if __name__ == '__main__':
    unittest.main()
