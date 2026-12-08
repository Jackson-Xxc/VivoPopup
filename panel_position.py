"""Remember the headset window on the nearest available monitor."""
import ctypes as C
from ctypes import wintypes as W
import json


class MonitorInfo(C.Structure):
    _fields_ = [('size',W.DWORD),('monitor',W.RECT),('work',W.RECT),('flags',W.DWORD)]


def position(path, width, height, proposed=None):
    user = C.windll.user32
    if proposed is None:
        try:
            x,y=json.loads(path.read_text(encoding='utf-8'))
            if not all(type(n) is int and abs(n)<100000 for n in (x,y)):
                raise ValueError()
        except (ValueError,TypeError,OSError):
            area=W.RECT()
            user.SystemParametersInfoW(0x30,0,C.byref(area),0)
            x,y=area.right-width-24,area.bottom-height-24
    else:
        x,y=proposed
    bounds=W.RECT(x,y,x+width,y+height)
    user.MonitorFromRect.argtypes=[C.POINTER(W.RECT),W.DWORD]
    user.MonitorFromRect.restype=W.HANDLE
    user.GetMonitorInfoW.argtypes=[W.HANDLE,C.POINTER(MonitorInfo)]
    info=MonitorInfo(size=C.sizeof(MonitorInfo))
    monitor=user.MonitorFromRect(C.byref(bounds),2)
    if user.GetMonitorInfoW(monitor,C.byref(info)):
        area=info.work
        x=max(area.left,min(x,area.right-width))
        y=max(area.top,min(y,area.bottom-height))
    return x,y


def save(path, point):
    tmp=path.with_suffix('.tmp')
    tmp.write_text(json.dumps(point),encoding='utf-8')
    tmp.replace(path)
