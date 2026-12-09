import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

import main


class ConversationMemoryTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(main.app)

    @patch.object(main.genai, 'Client')
    @patch.dict(main.os.environ, {'GEMINI_API_KEY': 'test-key'})
    def test_follow_up_sends_ordered_conversation(self, gemini):
        sdk = gemini.return_value
        sdk.models.generate_content.return_value.text = 'Your favourite colour is blue.'
        payload = {
            'message': 'What is my favourite colour?',
            'history': [{'user': 'My favourite colour is blue.', 'assistant': 'Noted, sir.'}],
        }
        response = self.client.post('/api/chat', json=payload)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['response'], 'Your favourite colour is blue.')
        contents = sdk.models.generate_content.call_args.kwargs['contents']
        self.assertEqual([(turn.role, turn.parts[0].text) for turn in contents], [
            ('user', 'My favourite colour is blue.'),
            ('model', 'Noted, sir.'),
            ('user', 'What is my favourite colour?'),
        ])
        self.assertEqual(sdk.models.generate_content.call_args.kwargs['config']['system_instruction'], main.JARVIS_PERSONALITY)
        sdk.close.assert_called_once()

        # Backwards-compatible request and an isolated new conversation.
        fresh = self.client.post('/api/chat', json={'message': 'Hello'})
        self.assertEqual(fresh.status_code, 200)
        contents = sdk.models.generate_content.call_args.kwargs['contents']
        self.assertEqual([(turn.role, turn.parts[0].text) for turn in contents], [('user', 'Hello')])

    @patch.object(main.genai, 'Client')
    def test_history_limits(self, gemini):
        for history in (
            [{'user': 'Hello', 'assistant': 'Hi'}] * 9,
            [{'user': 'x' * 4001, 'assistant': 'Hi'}],
            [{'user': 'Hello'}],
        ):
            response = self.client.post('/api/chat', json={'message': 'Hello', 'history': history})
            self.assertEqual(response.status_code, 422)
        gemini.assert_not_called()


if __name__ == '__main__':
    unittest.main()
