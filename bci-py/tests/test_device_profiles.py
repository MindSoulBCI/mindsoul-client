import unittest

from bci_py.device_profiles import normalize_profile_config, public_profiles


class DeviceProfileTests(unittest.TestCase):
    def test_four_physical_profiles_and_virtual_replay_are_exposed(self):
        self.assertEqual(
            [profile['id'] for profile in public_profiles()],
            ['offline_replay', 'boruien_eeg32pro', 'neuracle_w3_parrot32', 'neuracle_neusenw', 'huiren_eegpro32'],
        )

    def test_neuracle_labels_must_match_eeg_channel_count(self):
        with self.assertRaisesRegex(ValueError, '通道标签数量'):
            normalize_profile_config(
                'neuracle_w3_parrot32',
                {'channelCount': 2, 'channelLabels': ['C3'], 'autoDetectChannels': False},
            )

    def test_neuracle_defaults_use_vendor_data_service_port(self):
        config = normalize_profile_config('neuracle_w3_parrot32', {})
        self.assertEqual(config['port'], 8712)
        self.assertEqual(config['channelCount'], 32)
        self.assertEqual(config['samplingRate'], 1000)
        self.assertTrue(config['triggerChannel'])
        self.assertTrue(config['autoDetectChannels'])

    def test_auto_mode_accepts_candidate_labels_without_fixed_channel_count(self):
        config = normalize_profile_config('neuracle_w3_parrot32',
            {'channelLabels': ['C3', 'CZ', 'C4'], 'autoDetectChannels':True})
        self.assertEqual(config['channelCount'], 3)
        with self.assertRaisesRegex(ValueError, '参数包头'):
            normalize_profile_config('neuracle_w3_parrot32', {'streamFormat':'raw_float32'})

    def test_pony_internal_port_cannot_be_treated_as_raw_forwarder(self):
        with self.assertRaisesRegex(ValueError, '内部自定义协议'):
            normalize_profile_config('neuracle_w3_parrot32', {'port':4097})


if __name__ == '__main__':
    unittest.main()
