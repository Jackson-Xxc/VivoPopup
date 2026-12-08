"""Local, approximate usage ranking for explicitly selected launchers only."""
import codecs
import os
from pathlib import Path
import struct
import winreg


def windows_usage():
    base=r'Software\Microsoft\Windows\CurrentVersion\Explorer\UserAssist'
    rows=[]
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,base) as root:
            for index in range(winreg.QueryInfoKey(root)[0]):
                name=winreg.EnumKey(root,index)
                try:
                    with winreg.OpenKey(root,name+r'\Count') as key:
                        for value_index in range(winreg.QueryInfoKey(key)[1]):
                            encoded,data,_=winreg.EnumValue(key,value_index)
                            if not isinstance(data,bytes) or len(data)<68: continue
                            entry=codecs.decode(encoded,'rot_13')
                            for guid,folder in (
                                ('{6D809377-6AF0-444B-8957-A3773F02200E}',os.environ.get('ProgramW6432','C:\\Program Files')),
                                ('{7C5A40EF-A0FB-4BFC-874A-C0F2E0B9FA8E}',os.environ.get('ProgramFiles(x86)','C:\\Program Files (x86)'))):
                                entry=entry.replace(guid,folder)
                            rows.append((os.path.normcase(entry),struct.unpack_from('<I',data,4)[0],
                                struct.unpack_from('<I',data,8)[0],struct.unpack_from('<I',data,12)[0],
                                struct.unpack_from('<Q',data,60)[0]))
                except FileNotFoundError: pass
    except OSError: pass
    return rows


def rank_items(items):
    rows=windows_usage()
    for item in items:
        target=os.path.normcase(item.get('target',item['path']))
        shortcut=Path(item['path']).name.casefold()
        matches=[row for row in rows if row[0]==target or row[0]==os.path.normcase(item['path'])
                 or (shortcut.endswith('.lnk') and row[0].endswith('\\'+shortcut))
                 or ('blender' in item['name'].casefold() and row[0].startswith('blender.'))]
        runs=max((row[1] for row in matches),default=0)
        focus=max((row[2] for row in matches),default=0)
        duration=max((row[3] for row in matches),default=0)
        last=max((row[4] for row in matches),default=0)
        # On modern Windows many applications have no run counter, but do have
        # focus records. Use those as an activity proxy, not an exact launch count.
        item['usage']={'recorded_runs':runs,'focus_count':focus,'focus_ms':duration,
                       'last_filetime':last,'activity_score':(runs if runs else focus)+item.get('toolbox_launches',0)}
    items.sort(key=lambda item:(-item['usage']['activity_score'],-item['usage']['focus_ms'],
                               -item['usage']['last_filetime'],item['name'].casefold()))
    return items
