"""Known device profiles, resolved from the paired names recorded by Windows."""
import re
import winreg

NAMES = {0x79: 'vivo TWS 4', 0xc0: 'vivo TWS 5'}
active = 0x79


def paired():
    result = {}
    path = r'SYSTEM\CurrentControlSet\Services\BTHPORT\Parameters\Devices'
    try:
        root_key = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path)
    except FileNotFoundError:
        return result
    with root_key as root:
        for index in range(winreg.QueryInfoKey(root)[0]):
            key = winreg.EnumKey(root, index)
            if not re.fullmatch('[0-9a-fA-F]{12}', key):
                continue
            try:
                with winreg.OpenKey(root, key) as device:
                    name = winreg.QueryValueEx(device, 'Name')[0]
                if isinstance(name, bytes):
                    name = name.rstrip(b'\0').decode('utf-8')
                for model, label in NAMES.items():
                    if name.strip().casefold() == label.casefold():
                        result[bytes.fromhex(key)] = model
            except (FileNotFoundError, UnicodeError):
                continue
    return result


def name():
    return NAMES[active]


def footer():
    return ('黑色' if active==0xc0 else '深海蓝') + ' · 点击关闭'
