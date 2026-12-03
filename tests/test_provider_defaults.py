import unittest

from nexus_desktop import _normalize_provider


class ProviderDefaultsTests(unittest.TestCase):
    def test_missing_or_invalid_provider_defaults_to_groq(self) -> None:
        self.assertEqual(_normalize_provider(None), "groq")
        self.assertEqual(_normalize_provider("unsupported"), "groq")

    def test_explicitly_saved_local_provider_is_preserved(self) -> None:
        self.assertEqual(_normalize_provider("ollama"), "ollama")


if __name__ == "__main__":
    unittest.main()
