"""Windows classic Bluetooth transport for the paired headset's GAIA service."""
from contextlib import contextmanager
from concurrent.futures import Future
from queue import Empty, Queue
from threading import Event, Lock, Thread
import ctypes as C
import socket
import struct
import uuid
import time
import select


class Endpoint(C.Structure):
    _pack_ = 1
    _fields_ = [('family',C.c_ushort), ('address',C.c_ulonglong),
                ('service',C.c_ubyte*16), ('port',C.c_ulong)]


_control_lock = Lock()


@contextmanager
def control_channel(address, on_mode=None, on_docked=None):
    service=uuid.UUID('00000837-d102-11e1-9b23-00025b00a5a5')
    endpoint=Endpoint(socket.AF_BLUETOOTH,int.from_bytes(address,'big'),
                      (C.c_ubyte*16).from_buffer_copy(service.bytes_le),0)
    winsock=C.windll.ws2_32
    winsock.connect.argtypes=[C.c_size_t,C.c_void_p,C.c_int]
    with _control_lock, socket.socket(socket.AF_BLUETOOTH,socket.SOCK_STREAM,socket.BTPROTO_RFCOMM) as sock:
        sock.setblocking(False)
        result=winsock.connect(sock.fileno(),C.byref(endpoint),C.sizeof(endpoint))
        if result:
            code=winsock.WSAGetLastError()
            if code!=10035: raise OSError(code,'无法连接耳机控制服务')
            _,ready,_=select.select([], [sock], [sock], 5)
            if not ready or sock.getsockopt(socket.SOL_SOCKET,socket.SO_ERROR):
                raise ConnectionError('耳机控制服务未连接')
        sock.settimeout(4)
        channel = Channel(sock, on_mode, on_docked)
        channel(10, 0x0300, version=4)
        yield channel


class Channel:
    def __init__(self, sock, on_mode, on_docked=None):
        self.sock = sock
        self.on_docked = on_docked
        self.on_mode = on_mode
        self.buffer = bytearray()

    def frame(self, timeout):
        deadline = time.monotonic() + timeout
        while True:
            if len(self.buffer) >= 8:
                header = self.buffer[:8]
                if header[0] != 255 or header[2] & ~1:
                    raise ValueError('耳机返回未知数据格式')
                size = 8 + header[3] + (header[2] & 1)
                if len(self.buffer) >= size:
                    payload = bytes(self.buffer[8:8 + header[3]])
                    del self.buffer[:size]
                    return (*struct.unpack('>HH', header[4:8]), payload)
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not select.select([self.sock], [], [], remaining)[0]:
                return None
            chunk = self.sock.recv(1024)
            if not chunk:
                raise ConnectionError('耳机已断开')
            self.buffer.extend(chunk)

    def notify(self, frame):
        vendor, command, data = frame
        if (self.on_mode and vendor == 27 and command == 0x8230
                and len(data) >= 2 and data[0] == 0 and data[1] in (0, 1, 2)):
            self.on_mode(data[1])
        elif self.on_docked and vendor == 27 and command == 0x820d and data[:1] == bytes([0]):
            try:
                docked = decode_position(data[1:])
            except ValueError:
                return
            self.on_docked(docked)

    def __call__(self, vendor, command, payload=b'', version=3):
        self.sock.sendall(struct.pack('>BBBBHH', 255, version, 0, len(payload), vendor, command) + payload)
        deadline = time.monotonic() + 4
        while True:
            frame = self.frame(deadline - time.monotonic())
            if frame is None:
                raise TimeoutError('耳机查询超时')
            if frame[:2] == (vendor, command | 0x8000):
                data = frame[2]
                if not data or data[0]:
                    raise ValueError('耳机拒绝了请求')
                return data[1:]
            self.notify(frame)


class ControlSession:
    """One serial control stream for requests and unsolicited headset reports."""
    def __init__(self, address, on_mode, on_docked=None):
        self.address = address
        self.on_docked = on_docked
        self.on_mode = on_mode
        self.requests = Queue()
        self.stopped = Event()
        self.guard = Lock()
        Thread(target=self.run, daemon=True).start()

    def close(self):
        with self.guard:
            self.stopped.set()
            self.fail_pending(ConnectionError('耳机连接已结束'))

    def call(self, operation):
        result = Future()
        with self.guard:
            if self.stopped.is_set():
                raise ConnectionError('耳机连接已结束')
            self.requests.put((operation, result))
        return result.result()

    def fail_pending(self, error):
        while True:
            try:
                _, result = self.requests.get_nowait()
            except Empty:
                return
            result.set_exception(error)

    def run(self):
        backoff = 1
        while not self.stopped.is_set():
            try:
                with control_channel(self.address, self.on_mode, self.on_docked) as channel:
                    self.on_mode(read_mode(channel))
                    backoff = 1
                    next_check = time.monotonic() + 15
                    while not self.stopped.is_set():
                        try:
                            operation, result = self.requests.get_nowait()
                        except Empty:
                            frame = channel.frame(0.15)
                            if frame is not None:
                                channel.notify(frame)
                        else:
                            try:
                                result.set_result(operation(channel))
                            except Exception as exc:
                                result.set_exception(exc)
                                if isinstance(exc, OSError):
                                    raise
                        if time.monotonic() >= next_check:
                            self.on_mode(read_mode(channel))
                            next_check = time.monotonic() + 15
            except (OSError, ValueError) as exc:
                self.fail_pending(exc)
                self.stopped.wait(backoff)
                backoff = min(15, backoff * 2)


def decode_position(reply):
    if len(reply) != 1 or reply[0] > 15 or (reply[0] & (reply[0] >> 2) & 3):
        raise ValueError('入盒状态无效')
    return reply[0]


def read_position(exchange):
    return decode_position(exchange(27, 0x020d))


def read_docked(exchange):
    return read_position(exchange) & 3


def read_battery(exchange):
    reply = exchange(27, 0x0207, version=4)
    if len(reply) < 3:
        raise ValueError('电量回报不完整')
    return {name: value if value <= 100 else None
            for name, value in zip(('left', 'right', 'case'), reply)}


def read_mode(exchange, requested=None):
    if requested is not None:
        exchange(27, 0x0130, bytes((requested, 3, 1)))
    reply = exchange(27, 0x0230, b'\x00')
    if not reply or reply[0] not in (0, 1, 2):
        raise ValueError('未知模式')
    return reply[0]


def classic_mode(address, requested=None):
    with control_channel(address) as exchange:
        return read_mode(exchange, requested)
