import unittest

import numpy as np

from bci_py.preview_filter import PreviewFilter


class PreviewFilterTests(unittest.TestCase):
    def test_50_hz_notch_is_applied_at_source_rate_without_mutating_raw(self):
        rate = 1000
        t = np.arange(rate * 4) / rate
        raw = np.stack([100 * np.sin(2 * np.pi * 50 * t) + 10 * np.sin(2 * np.pi * 10 * t)])
        original = raw.copy()
        preview = PreviewFilter()
        preview.configure('raw', 50, rate)
        shown = np.concatenate([preview.process(raw[:, i:i + 250], rate) for i in range(0, raw.shape[1], 250)], axis=1)
        basis = np.sin(2 * np.pi * 50 * t)
        before = abs(np.dot(raw[0, rate:], basis[rate:]))
        after = abs(np.dot(shown[0, rate:], basis[rate:]))
        self.assertLess(after, before * .1)
        np.testing.assert_array_equal(raw, original)

    def test_configuration_validates_source_nyquist_and_resets_state(self):
        preview = PreviewFilter()
        with self.assertRaisesRegex(ValueError, '60 Hz'):
            preview.configure('raw', 60, 120)
        preview.configure('8-30', 0, 1000)
        first = preview.process(np.ones((2, 100)), 1000)
        preview.configure('raw', 0, 1000)
        second = preview.process(np.ones((2, 100)), 1000)
        self.assertFalse(np.allclose(first, second))
        np.testing.assert_allclose(second, 1)


if __name__ == '__main__':
    unittest.main()
