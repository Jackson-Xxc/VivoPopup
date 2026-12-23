"""Per-connection profile and codec evidence for paired Windows headphones."""
import ctypes as C
from pathlib import Path
import queue
import sys
import threading
import time

REPORT = C.WINFUNCTYPE(None, C.c_uint64, C.c_uint64, C.c_int, C.c_int, C.c_uint, C.c_uint)
WINDOWS_EPOCH = 116444736000000000


def audio_library():
    root = Path(__file__).resolve().parent
    folder = root if getattr(sys, 'frozen', False) else root / 'build' / 'audio'
    lib = C.WinDLL(str(folder / 'audio_monitor.dll'))
    lib.audio_status.argtypes = [C.c_uint64]
    lib.start_trace.argtypes = [REPORT, C.POINTER(C.c_void_p)]
    lib.start_trace.restype = C.c_ulong
    lib.stop_trace.argtypes = [C.c_void_p]
    lib.stop_trace.restype = None
    return lib


def codec_name(standard, vendor, vendor_codec):
    if standard == 255:
        return {(0x4f, 1): 'aptX', (0xd7, 0x24): 'aptX HD',
                (0x12d, 0xaa): 'LDAC', (0x53a, 0x4c32): 'LHDC'}.get((vendor, vendor_codec))
    return {0: 'SBC', 1: 'MPEG', 2: 'AAC', 4: 'ATRAC'}.get(standard)


class Stream:
    def __init__(self):
        self.configured = None
        self.codec = None
        self.timestamp = 0

    def report(self, timestamp, kind, standard, vendor, vendor_codec):
        if timestamp < self.timestamp:
            return
        self.timestamp = timestamp
        if kind == 1:  # A new configuration still needs a source stream.
            self.configured = codec_name(standard, vendor, vendor_codec)
            self.codec = None
        elif kind == 2 and self.configured:
            self.codec = self.configured
        elif kind == 3:
            self.codec = self.configured = codec_name(standard, vendor, vendor_codec)

    def label(self, status):
        if status & 8:
            return 'HFP · 通话'
        if status & 4:
            return 'A2DP · ' + (self.codec or '立体声')
        if status & 1:
            return 'A2DP · 待播放' if status & 2 else 'A2DP · 可用'
        return ''


class AudioMonitor(threading.Thread):
    def __init__(self, messages, paired, stopping):
        super().__init__(name='headset-audio', daemon=True)
        self.messages = messages
        self.paired = {int.from_bytes(a, 'big') for a in paired}
        self.stopping = stopping
        self.changes = queue.SimpleQueue()

    def select(self, address, session):
        self.changes.put((address, session, WINDOWS_EPOCH + time.time_ns() // 100))

    def run(self):
        try:
            lib = audio_library()
        except (AttributeError, OSError):
            self.messages.put(dict(kind='audio_error', code='module_unavailable'))
            return
        reports = queue.SimpleQueue()

        @REPORT
        def receive(address, timestamp, kind, standard, vendor, vendor_codec):
            if address in self.paired:
                reports.put((address, timestamp, kind, standard, vendor, vendor_codec))

        handle = C.c_void_p()
        error = lib.start_trace(receive, C.byref(handle))
        if error:
            self.messages.put(dict(kind='audio_error', code=error))
        try:
            self.monitor(lib, reports)
        finally:
            if handle:
                lib.stop_trace(handle)

    def monitor(self, lib, reports):
        streams = {value: Stream() for value in self.paired}
        current = previous = None
        while not self.stopping.is_set():
            while not self.changes.empty():
                address, session, timestamp = self.changes.get()
                target = int.from_bytes(address, 'big') if address else None
                if current is not None and target != current:
                    # Delayed ETW summaries from the previous connection must expire.
                    streams[current] = Stream()
                    streams[current].timestamp = timestamp
                current, previous = target, None
            while not reports.empty():
                device, *event = reports.get()
                streams[device].report(*event)
            if current is not None:
                state = lib.audio_status(current)
                label = streams[current].label(state)
                if label != previous:
                    self.messages.put(dict(kind='audio_profile', address=address, session=session,
                                           label=label))
                    previous = label
            self.stopping.wait(1.5)
