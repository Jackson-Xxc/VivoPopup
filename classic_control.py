"""Windows classic Bluetooth transport for the paired headset's GAIA service."""
from contextlib import contextmanager
from threading import Lock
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
def control_channel(address):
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
        buffer=bytearray()
        def exchange(vendor,command,payload=b'',version=3):
            sock.sendall(struct.pack('>BBBBHH',255,version,0,len(payload),vendor,command)+payload)
            deadline=time.monotonic()+4
            while True:
                while len(buffer)>=8:
                    if buffer[0]!=255 or buffer[2]&~1:
                        raise ValueError('耳机返回未知数据格式')
                    size=8+buffer[3]+(buffer[2]&1)
                    if len(buffer)<size: break
                    frame=bytes(buffer[:size]);del buffer[:size]
                    if frame[4:8]==struct.pack('>HH',vendor,command|0x8000):
                        if not frame[3] or frame[8]: raise ConnectionError('耳机拒绝了请求')
                        return frame[9:8+frame[3]]
                left=deadline-time.monotonic()
                if left<=0: raise TimeoutError('耳机查询超时')
                sock.settimeout(left)
                chunk=sock.recv(1024)
                if not chunk:raise ConnectionError('耳机已断开')
                buffer.extend(chunk)
        exchange(10,0x0300,version=4)
        yield exchange


def read_docked(exchange):
    reply = exchange(27, 0x020d)
    if len(reply) != 1 or reply[0] > 15 or (reply[0] & (reply[0] >> 2) & 3):
        raise ValueError('入盒状态无效')
    return reply[0] & 3


def read_battery(exchange):
    reply = exchange(27, 0x0207, version=4)
    if len(reply) < 3:
        raise ValueError('电量回报不完整')
    return {name: value if value <= 100 else None
            for name, value in zip(('left', 'right', 'case'), reply)}


def classic_mode(address, requested=None):
    with control_channel(address) as exchange:
        if requested is not None:
            exchange(27,0x0130,bytes((requested,3,1)))
        reply=exchange(27,0x0230,b'\x00')
        if not reply or reply[0] not in (0,1,2): raise ValueError('未知模式')
        return reply[0]
