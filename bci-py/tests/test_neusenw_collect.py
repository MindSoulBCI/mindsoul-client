"""Exercise the documented vendor TCP protocol without physical hardware."""

import socketserver
import struct
import threading

import numpy as np
import pytest

from bci_py.device_profiles import create_adapter, NEUSENW_ID
from bci_py.neusenw_adapter import META, DATA, META_ACK
from bci_py.neuracle_stream import NeuracleProtocolError


def packet(token, header, fields, modules):
    start = header + 4 * len(modules)
    offsets = []
    for body in modules:
        offsets.append(start)
        start += len(body)
    return (struct.pack("<2sII", token, header, start+2)+struct.pack(f"<{len(fields)}I", *fields)
            +struct.pack(f"<{len(offsets)}I", *offsets)+b"".join(modules)+token[::-1])


def meta_module(serial, names, types, rates, points):
    pack = lambda seq: b"".join(s.encode().ljust(10, b"\0") for s in seq)
    count = len(names)
    return (bytes(90)+struct.pack("<II", serial, count)+pack(names)+pack(types)
            +struct.pack(f"<{2*count}I", *rates, *points)+bytes(17*count))


def data_module(serial, rows):
    return struct.pack("<I", serial)+bytes([1]*len(rows))+np.concatenate(rows).astype("<f4").tobytes()


@pytest.mark.parametrize("split", [False, True])
def test_collect_handshake_eeg_labels_live_samples_and_gap(split):
    eeg = [[1,2,3,4], [5,6,7,8]]
    names = ["Oz", "C3"]
    types = ["EEG", "EEG"]
    rows = eeg if split else eeg+[[0, 7, 0, 0]]
    if not split:
        names = names+["TRG"]
        types = types+["Trigger"]
    modules = [meta_module(123, names, types, [1000]*len(rows), [4]*len(rows))]
    if split:
        modules.append(meta_module(0,["TRG"],["Trigger"],[1000],[1]))
    meta = packet(META,18,(int(split),len(modules)),modules)
    data = lambda t, serial, rows: packet(DATA,30,(t,4,0,int(split),1),[data_module(serial,rows)])
    seen = []

    class Handler(socketserver.BaseRequestHandler):
        def handle(self):
            self.request.sendall(meta[:1])
            self.request.sendall(meta[1:])
            seen.append(self.request.recv(4))
            if split:
                self.request.sendall(data(100,0,[[7]]))
            self.request.sendall(data(100,123,rows)+data(108,123,rows))

    with socketserver.ThreadingTCPServer(("127.0.0.1",0),Handler) as server:
        server.daemon_threads=True
        worker=threading.Thread(target=server.serve_forever,daemon=True)
        worker.start()
        adapter=create_adapter(NEUSENW_ID,{"port":server.server_address[1]},lambda *_:None)
        try:
            adapter.start_stream()
            assert seen==[META_ACK] or not seen
            assert adapter.channel_labels==["Oz","C3"] and adapter.sampling_rate==1000
            first,_=adapter.read_chunk(2)
            second,_=adapter.read_chunk(2)
            assert seen==[META_ACK]
            np.testing.assert_equal(np.concatenate([first,second],axis=1),eeg)
            markers=adapter.drain_hardware_markers()
            assert [v["value"] for v in markers]==([] if split else [7])
            with pytest.raises(NeuracleProtocolError,match="不连续"):
                adapter.read_chunk(4)
        finally:
            adapter.disconnect()
            server.shutdown()
            worker.join()
