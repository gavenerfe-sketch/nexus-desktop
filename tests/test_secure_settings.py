import os
import unittest
from unittest.mock import patch

from secure_settings import get_provider_api_key


class SecureSettingsTests(unittest.TestCase):
    def test_environment_key_takes_precedence_over_windows_vault(self) -> None:
        with patch.dict(os.environ, {"GROQ_API_KEY": "test-key"}, clear=True):
            self.assertEqual(get_provider_api_key("groq"), "test-key")

    def test_unsupported_provider_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            get_provider_api_key("unknown")


if __name__ == "__main__":
    unittest.main()
