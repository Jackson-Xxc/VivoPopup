"""Read shortcut targets and their real icon resources with Windows Shell COM."""
import ctypes as C
from ctypes import wintypes as W
from pathlib import Path
import uuid


def guid(value):
    return (C.c_ubyte*16).from_buffer_copy(uuid.UUID(value).bytes_le)


def method(pointer,index,result,*arguments):
    table=C.cast(pointer,C.POINTER(C.POINTER(C.c_void_p))).contents
    return C.WINFUNCTYPE(result,C.c_void_p,*arguments)(table[index])


def resolve_shortcut(path):
    if Path(path).suffix.lower()!='.lnk': return {'target':str(path)}
    ole=C.windll.ole32
    ole.CoInitializeEx(None,2)
    shell,persist=C.c_void_p(),C.c_void_p()
    clsid=guid('00021401-0000-0000-C000-000000000046')
    iid=guid('000214F9-0000-0000-C000-000000000046')
    ole.CoCreateInstance.argtypes=[C.c_void_p,C.c_void_p,W.DWORD,C.c_void_p,C.POINTER(C.c_void_p)]
    if ole.CoCreateInstance(clsid,None,1,iid,C.byref(shell))<0: return {}
    try:
        iid_file=guid('0000010b-0000-0000-C000-000000000046')
        if method(shell,0,C.c_long,C.c_void_p,C.POINTER(C.c_void_p))(shell,iid_file,C.byref(persist))<0: return {}
        if method(persist,5,C.c_long,W.LPCWSTR,W.DWORD)(persist,str(path),0)<0: return {}
        target,icon=C.create_unicode_buffer(2048),C.create_unicode_buffer(2048)
        index=C.c_int()
        method(shell,3,C.c_long,W.LPWSTR,C.c_int,C.c_void_p,W.DWORD)(shell,target,2048,None,4)
        method(shell,16,C.c_long,W.LPWSTR,C.c_int,C.POINTER(C.c_int))(shell,icon,2048,C.byref(index))
        return {'target':target.value,'icon_resource':icon.value,'icon_index':index.value}
    finally:
        if persist: method(persist,2,W.ULONG)(persist)
        method(shell,2,W.ULONG)(shell)
