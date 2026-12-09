import unittest
from unittest.mock import patch

from fastapi import HTTPException, Request

from smart_actions import ActionRequest, launch_app, run_action, validate_website


def local_request(origin=b'http://localhost:5173', host='127.0.0.1'):
    return Request({'type': 'http', 'client': (host, 50000), 'headers': [(b'origin', origin)]})


class SmartActionTests(unittest.TestCase):
    def test_public_website_validation(self):
        self.assertEqual(validate_website('https://example.com/path'), 'https://example.com/path')
        for target in ('file:///C:/Windows', 'javascript:alert(1)', 'https://localhost', 'https://127.0.0.1', 'https://user:pw@example.com', 'https://example.com:8080', 'https://example.com\\bad', 'https://host.local'):
            with self.subTest(target=target), self.assertRaises(ValueError):
                validate_website(target)

    def test_local_origin_and_explicit_web_action(self):
        with patch('smart_actions.os.startfile') as launcher:
            command = ActionRequest(action='open_website', target='https://example.com/')
            self.assertEqual(run_action(command, local_request()), {'status': 'opened'})
            launcher.assert_called_once_with('https://example.com/')
            for request in (local_request(b'https://bad.example'), local_request(host='192.0.2.5')):
                with self.assertRaises(HTTPException) as error:
                    run_action(command, request)
                self.assertEqual(error.exception.status_code, 403)
            launcher.assert_called_once()

    def test_unknown_app_never_runs(self):
        with patch('smart_actions.os.startfile') as launcher:
            with self.assertRaises(ValueError):
                launch_app('cmd.exe /c anything')
            launcher.assert_not_called()


if __name__ == '__main__':
    unittest.main()
