import unittest

from nexus_desktop import NexusDesktop


class DesktopActionPolicyTests(unittest.TestCase):
    def test_requires_confirmation_for_risky_desktop_actions_and_file_writes(self) -> None:
        self.assertTrue(NexusDesktop._requires_action_confirmation("close_app"))
        self.assertTrue(
            NexusDesktop._requires_action_confirmation("type_or_press_keys")
        )
        self.assertTrue(NexusDesktop._requires_action_confirmation("write_file"))
        self.assertTrue(NexusDesktop._requires_action_confirmation("run_powershell"))
        self.assertFalse(NexusDesktop._requires_action_confirmation("open_app"))

    def test_shortcut_parser_limits_sequences_to_valid_key_combinations(self) -> None:
        self.assertEqual(
            NexusDesktop._shortcut_sequence("Ctrl+Shift+N"),
            "<Control-Shift-n>",
        )
        with self.assertRaises(ValueError):
            NexusDesktop._shortcut_sequence("N")
        with self.assertRaises(ValueError):
            NexusDesktop._shortcut_sequence("Ctrl+Ctrl+N")


if __name__ == "__main__":
    unittest.main()
