import os
import tempfile
import unittest

from bci_py.logging_config import current_log_file_path, truncate_payload


class LoggingConfigTests(unittest.TestCase):
    def test_current_log_file_path_uses_dot_separated_minute_timestamp(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            path = current_log_file_path(tmpdir, 'bci-py')

        self.assertTrue(path.startswith(tmpdir))
        self.assertRegex(
            os.path.basename(path),
            r'^bci-py\.\d{4}-\d{2}-\d{2}-\d{2}-\d{2}\.log$',
        )

    def test_truncate_payload_preserves_structure_and_summarizes_large_fields(self) -> None:
        payload = {
            'path': '/bci/eeg/push',
            'data': list(range(20)),
            'text': 'x' * 300,
        }

        result = truncate_payload(payload, max_len=1000, max_string_len=40, max_items=4)

        self.assertIn('"path": "/bci/eeg/push"', result)
        self.assertIn('"... (16 more items)"', result)
        self.assertIn('... (300 chars)', result)
        self.assertNotIn('0, 1, 2, 3, 4, 5, 6, 7, 8, 9', result)


if __name__ == '__main__':
    unittest.main()
