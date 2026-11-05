import struct
import unittest
import numpy as np
from bci_py.neuracle_stream import NeuracleStreamParser, NeuracleProtocolError
from bci_py.neuracle_adapter import NeuracleTcpAdapter


def packet(values, rate=1000, trigger=0, legacy=False):
    eeg=np.asarray(values,dtype='<f4')
    if eeg.ndim==1:eeg=eeg[:,None]
    header=bytearray(26);header[:2]=b'\x5a\xa5'
    if not legacy:struct.pack_into('<II',header,14,eeg.shape[0],rate)
    zone=bytearray(30)
    if legacy:
        word=str(trigger).encode();zone[:len(word)]=word
    else:zone[0]=trigger
    return bytes(header)+eeg.tobytes()+bytes(zone)+b'\xa5\x5a'


class ParserTests(unittest.TestCase):
    def test_auto_parameters_accept_different_channel_counts_and_rates(self):
        for count in (1, 21, 22, 32, 64, 128):
            for rate in (500, 1000, 2000):
                points = max(1, rate // 1000)
                values = np.arange(count * points).reshape(count, points)
                p = NeuracleStreamParser(32, 1000, True, 'auto', auto_channels=True)
                raw = packet(values, rate, trigger=9)
                for offset in range(0, len(raw), 7):
                    p.feed(raw[offset:offset+7])
                self.assertEqual(p.channels, count)
                self.assertEqual(p.rate, rate)
                np.testing.assert_array_equal(p.take(points)[:, :count], values.T)

    def test_auto_parameters_explicit_2024_and_midstream_change(self):
        p = NeuracleStreamParser(32, 1000, False, 'heeg_2024', auto_channels=True)
        p.feed(packet(np.arange(22), 500))
        self.assertEqual(p.take(1).shape, (1, 22))
        with self.assertRaises(NeuracleProtocolError):
            p.feed(packet(np.arange(21), 500))

    def test_auto_parameters_never_guess_headerless_or_legacy_streams(self):
        with self.assertRaises(ValueError):
            NeuracleStreamParser(32, 1000, True, 'raw_float32', auto_channels=True)
        p = NeuracleStreamParser(32, 1000, False, 'auto', auto_channels=True)
        with self.assertRaises(NeuracleProtocolError):
            p.feed(np.zeros((10, 32), dtype='<f4').tobytes())

    def test_adapter_syncs_labels_rate_and_trigger_after_auto_detection(self):
        from test_neuracle_adapter import FakeSocket
        values = np.arange(22)
        fake = FakeSocket(packet(values, 500, 7))
        a = NeuracleTcpAdapter(channel_labels=[f'CH{i:02d}' for i in range(1, 33)],
            stream_format='auto', auto_detect_channels=True, socket_factory=lambda *args: fake)
        a.connect()
        eeg, _ = a.read_chunk(1)
        self.assertEqual(eeg.shape, (22, 1))
        self.assertEqual(a.sampling_rate, 500)
        self.assertEqual(a.chunk_samples, 250)
        self.assertEqual(len(a.channel_labels), 22)
        self.assertEqual(a.status_snapshot()['streamChannelCount'], 23)
        self.assertEqual(a.drain_hardware_markers()[0]['value'], 7)

    def test_2024_fragmented_32_channel_1000hz_and_edges(self):
        expected=np.arange(32*5,dtype=float).reshape(5,32)+.25
        raw=b''.join(packet(row,trigger=t) for row,t in zip(expected,[0,7,7,0,8]))
        p=NeuracleStreamParser(32,1000,True,'auto')
        for i in range(0,len(raw),13):p.feed(raw[i:i+13])
        self.assertEqual(p.selected,'heeg_2024');self.assertEqual(p.header,{'channelCount':32,'samplingRate':1000})
        data=p.take(5);np.testing.assert_allclose(data[:,:32],expected)
        np.testing.assert_array_equal(data[:,-1],[0,7,7,0,8])

    def test_2021_decimal_text_trigger_is_not_ascii_byte(self):
        p=NeuracleStreamParser(2,1000,True,'heeg_2021')
        p.feed(packet([1,2],trigger=147000,legacy=True)+packet([3,4],trigger=0,legacy=True))
        np.testing.assert_array_equal(p.take(2),[[1,2,147000],[3,4,0]])

    def test_auto_legacy_header_and_text(self):
        p=NeuracleStreamParser(2,1000,True,'auto');p.feed(packet([1,2],trigger=42,legacy=True))
        self.assertEqual(p.selected,'heeg_2021');self.assertEqual(p.take(1)[0,-1],42)

    def test_raw_compatibility_and_no_trigger(self):
        expected=np.arange(128,dtype='<f4').reshape(4,32)
        p=NeuracleStreamParser(32,1000,False,'auto');p.feed(expected.tobytes())
        self.assertEqual(p.selected,'raw_float32');np.testing.assert_array_equal(p.take(4),expected)

    def test_2000hz_channel_major_payload_and_pending_sample(self):
        p=NeuracleStreamParser(3,2000,True,'heeg_2024');p.feed(packet([[1,2],[3,4],[5,6]],2000,9))
        np.testing.assert_array_equal(p.take(1),[[1,3,5,9]])
        self.assertEqual(p.ready_samples,1);np.testing.assert_array_equal(p.take(1),[[2,4,6,0]])

    def test_2024_header_mismatch_is_rejected_before_becoming_eeg(self):
        for raw in [packet(np.ones(16)),packet(np.ones(32),500)]:
            p=NeuracleStreamParser(32,1000,True,'auto')
            with self.assertRaisesRegex(NeuracleProtocolError,'包头'):p.feed(raw)

    def test_corrupt_trailer_and_midstream_header_are_rejected(self):
        p=NeuracleStreamParser(2,1000,True,'heeg_2024')
        with self.assertRaisesRegex(NeuracleProtocolError,'包尾'):p.feed(packet([1,2])[:-2]+b'XX')
        p=NeuracleStreamParser(2,1000,True,'heeg_2024');p.feed(packet([1,2]))
        with self.assertRaisesRegex(NeuracleProtocolError,'包头错位'):p.feed(b'bad'+packet([3,4]))

    def test_initial_prefix_can_be_resynchronized_without_faking_samples(self):
        p=NeuracleStreamParser(2,1000,True,'auto');p.feed(b'partial'+packet([1,2],trigger=8))
        self.assertEqual(p.initial_discarded_bytes,7);np.testing.assert_array_equal(p.take(1),[[1,2,8]])

    def test_nonfinite_heeg_and_bad_ascii_are_rejected(self):
        p=NeuracleStreamParser(2,1000,True,'heeg_2024')
        with self.assertRaisesRegex(NeuracleProtocolError,'非有限'):p.feed(packet([np.nan,1]))
        p=NeuracleStreamParser(2,1000,True,'heeg_2021');raw=bytearray(packet([1,2],legacy=True));raw[34:37]=b'abc'
        with self.assertRaisesRegex(NeuracleProtocolError,'文本'):p.feed(raw)

    def test_adapter_reads_heeg_as_real_channel_sample_matrix_and_triggers(self):
        from test_neuracle_adapter import FakeSocket
        expected=np.arange(96,dtype=float).reshape(3,32)
        fake=FakeSocket(b''.join(packet(row,trigger=t) for row,t in zip(expected,[0,7,0])))
        a=NeuracleTcpAdapter(channel_labels=[f'CH{i:02d}' for i in range(1,33)],stream_format='auto',socket_factory=lambda *x:fake)
        a.connect();eeg,_=a.read_chunk(3)
        np.testing.assert_array_equal(eeg,expected.T)
        self.assertEqual(a.drain_hardware_markers()[0]['offsetSamples'],1)
        self.assertTrue(a.status_snapshot()['dataValidated'])
        self.assertEqual(a.status_snapshot()['streamFormat'],'heeg_2024')

if __name__=='__main__':unittest.main()
