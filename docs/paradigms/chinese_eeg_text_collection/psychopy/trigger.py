"""Configurable trigger backends for PsychoPy."""

from __future__ import annotations


class TriggerController:
    def __init__(self, config: dict, core_module):
        self.backend = config.get("backend", "none")
        self.pulse_width_seconds = float(config.get("pulse_width_seconds", 0.01))
        self.core = core_module
        self.device = None
        if self.backend == "none":
            return
        if self.backend == "parallel":
            from psychopy import parallel

            address = config["parallel_address"]
            if isinstance(address, str) and address.lower().startswith("0x"):
                address = int(address, 16)
            self.device = parallel.ParallelPort(address=address)
            self.device.setData(0)
        elif self.backend == "serial":
            import serial

            self.device = serial.Serial(
                port=config["serial_port"],
                baudrate=int(config.get("serial_baudrate", 115200)),
                timeout=0,
            )
        elif self.backend == "lsl":
            from pylsl import StreamInfo, StreamOutlet

            info = StreamInfo("EEGTextMarkers", "Markers", 1, 0, "int32", "eeg-text-markers-v1")
            self.device = StreamOutlet(info)
        else:
            raise ValueError(f"unsupported trigger backend: {self.backend}")

    def send(self, code: int) -> None:
        if not 0 <= int(code) <= 255:
            raise ValueError(f"trigger code outside 8-bit range: {code}")
        if self.backend == "none":
            return
        if self.backend == "parallel":
            self.device.setData(int(code))
            # The callback runs immediately after the display flip. A short pulse below
            # one 60-Hz frame keeps the marker aligned while avoiding an unknown async API.
            self.core.wait(self.pulse_width_seconds, hogCPUperiod=0)
            self.device.setData(0)
        elif self.backend == "serial":
            self.device.write(bytes([int(code)]))
        elif self.backend == "lsl":
            self.device.push_sample([int(code)])

    def close(self) -> None:
        if self.backend == "parallel" and self.device is not None:
            self.device.setData(0)
        if self.backend == "serial" and self.device is not None:
            self.device.close()

