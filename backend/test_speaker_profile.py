import unittest
from unittest.mock import patch

import speaker_profile as speaker


class SpeakerProfileTests(unittest.TestCase):
    def test_owner_matches_multiple_enrollment_samples(self):
        owner = [1.] + [0.] * 127
        stranger = [0., 1.] + [0.] * 126
        self.assertTrue(speaker.matches(owner, [owner] * 3))
        self.assertFalse(speaker.matches(stranger, [owner] * 3))
        self.assertFalse(speaker.matches(owner, [owner, stranger, stranger]))

    def test_corrupt_embedding_rejected(self):
        self.assertIsNone(speaker.normalize([float('nan')] * 128))
        self.assertIsNone(speaker.normalize([0.] * 128))
        self.assertFalse(speaker.matches(None, []))

    def test_profile_is_opt_in(self):
        with patch.object(speaker, 'profile_enabled', return_value=False):
            self.assertTrue(speaker.is_owner(b'', 16000, None))
        with patch.object(speaker, 'profile_enabled', return_value=True), patch.object(speaker, 'embedding', side_effect=RuntimeError):
            self.assertFalse(speaker.is_owner(b'', 16000, None))
