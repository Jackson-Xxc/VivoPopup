"""Windows packaging, startup and clean shutdown helpers."""
import ctypes
import os
from pathlib import Path
import sys
import time
import winreg

FROZEN = getattr(sys, 'frozen', False)
MUTEX_NAME = 'Local\\VivoPopupTWS4'
RUN_KEY = r'Software\Microsoft\Windows\CurrentVersion\Run'
RUN_VALUE = 'VivoPopupTWS4'


def control_directory():
    directory = Path(os.environ['LOCALAPPDATA']) / 'VivoPopup' / 'control'
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def data_directory(source_root):
    directory = (Path(os.environ['LOCALAPPDATA']) / 'VivoPopup' / 'data'
                 if FROZEN else source_root)
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def startup_enabled():
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            return winreg.QueryValueEx(key, RUN_VALUE)[0] == startup_command()
    except FileNotFoundError:
        return False


def startup_command():
    if FROZEN:
        return f'"{sys.executable}"'
    return f'"{Path(sys.executable).with_name("pythonw.exe")}" "{Path(__file__).resolve().parent / "popup.py"}"'


def set_startup(enabled):
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
        if enabled:
            winreg.SetValueEx(key, RUN_VALUE, 0, winreg.REG_SZ, startup_command())
        else:
            try:
                winreg.DeleteValue(key, RUN_VALUE)
            except FileNotFoundError:
                pass


def is_running():
    kernel = ctypes.windll.kernel32
    kernel.OpenMutexW.restype = ctypes.c_void_p
    kernel.CloseHandle.argtypes = [ctypes.c_void_p]
    handle = kernel.OpenMutexW(0x00100000, False, MUTEX_NAME)
    if handle:
        kernel.CloseHandle(handle)
        return True
    return False


def stop_running(stop_file):
    if not is_running():
        return 0
    stop_file.write_text('stop', encoding='utf-8')
    deadline = time.monotonic() + 12
    while is_running() and time.monotonic() < deadline:
        time.sleep(0.1)
    return 2 if is_running() else 0
