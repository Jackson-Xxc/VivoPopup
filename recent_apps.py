"""Discover launcher entries and show recent applications, with persistent pins."""
import json
import os
from pathlib import Path
import subprocess
import time
from shell_shortcut import resolve_shortcut
from usage_ranking import windows_usage

EXCLUDED=('3ds max','3dsmax','rhino','犀牛')


def excluded(item):
    text=(item.get('name','')+' '+item.get('target','')+' '+item.get('path','')).casefold()
    return any(word in text for word in EXCLUDED)


def discover_shortcuts():
    import ctypes as C
    folders=[]
    for folder_id in (0x10,0x19,0x0b,0x16):
        buffer=C.create_unicode_buffer(260)
        if C.windll.shell32.SHGetFolderPathW(None,folder_id,None,0,buffer)==0:
            folders.append(Path(buffer.value))
    paths=[]
    for i,folder in enumerate(folders):
        paths.extend(folder.rglob('*.lnk') if i>=2 else folder.glob('*.lnk'))
        if i<2: paths.extend(folder.glob('*.exe'))
    result=[]; seen=set()
    for path in paths:
        name=path.stem
        if any(token in name.casefold() for token in ('uninstall','卸载','安全模式','readme','help','帮助','resources','graphics mode','crash')): continue
        item={'path':str(path),'name':name,**resolve_shortcut(str(path))}
        target=item.get('target','')
        if not target or not Path(target).is_file(): continue
        key=os.path.normcase(target)
        if key in seen or excluded(item): continue
        seen.add(key);result.append(item)
    return result


def modern_apps():
    # Read app display names/icons registered by Windows. No apps are launched.
    script=r'''
$packages=Get-AppxPackage
$result=@(Get-StartApps | Where-Object { $_.AppID -like '*!*' } | ForEach-Object {
  $app=$_; $family=$app.AppID.Split('!')[0]; $id=$app.AppID.Split('!')[1]
  $package=$packages | Where-Object { $_.PackageFamilyName -eq $family } | Select-Object -First 1
  $icon=''
  if ($package -and $package.InstallLocation) {
    try {
      [xml]$manifest=Get-Content -LiteralPath (Join-Path $package.InstallLocation 'AppxManifest.xml') -Raw
      $entry=$manifest.Package.Applications.Application | Where-Object { $_.Id -eq $id } | Select-Object -First 1
      $logo=$entry.VisualElements.Square44x44Logo
      if ($logo) {
        $exact=Join-Path $package.InstallLocation $logo
        if (Test-Path -LiteralPath $exact) { $icon=$exact }
        else { $icon=(Get-ChildItem -LiteralPath (Split-Path $exact) -Filter (([IO.Path]::GetFileNameWithoutExtension($exact))+'*.png') -ErrorAction SilentlyContinue | Sort-Object Name | Select-Object -First 1).FullName }
      }
    } catch {}
  }
  [PSCustomObject]@{name=$app.Name;path=('shell:AppsFolder\'+$app.AppID);target=$app.AppID;icon_resource=$icon}
})
ConvertTo-Json -InputObject $result -Depth 3 -Compress
'''
    try:
        completed=subprocess.run(['powershell.exe','-NoProfile','-NonInteractive','-Command',
            '[Console]::OutputEncoding=[System.Text.UTF8Encoding]::new();'+script],
            capture_output=True,encoding='utf-8',errors='replace',timeout=20,
            creationflags=subprocess.CREATE_NO_WINDOW)
        rows=json.loads(completed.stdout)
        return rows if isinstance(rows,list) else []
    except (OSError,ValueError,subprocess.TimeoutExpired): return []


def merge_catalog(existing,catalog):
    items=[];seen=set()
    for source in [*existing,*catalog]:
        item=source.copy()
        key=os.path.normcase(item.get('target') or item['path'])
        if key in seen or excluded(item): continue
        if not item['path'].startswith('shell:') and not Path(item['path']).exists(): continue
        seen.add(key);items.append(item)
    return items


def refresh_recency(items):
    rows=windows_usage()
    for item in items:
        target=os.path.normcase(item.get('target') or item['path'])
        path=os.path.normcase(item['path'])
        shortcut=Path(item['path']).name.casefold()
        times=[row[4] for row in rows if row[0] in (target,path)
               or (shortcut.endswith('.lnk') and row[0].endswith('\\'+shortcut))]
        latest=max(times,default=0)
        item['last_opened']=max(item.get('last_opened',0),latest)
    return items


def visible_items(config,limit=12):
    items=[item for item in config['items'] if not excluded(item) and not item.get('hidden')]
    pinned=[item for item in items if item.get('pinned')]
    recent=sorted((item for item in items if not item.get('pinned') and item.get('last_opened',0)>0),
                  key=lambda item:item['last_opened'],reverse=True)
    return (pinned+recent)[:limit]


def mark_opened(item):
    item['last_opened']=int((time.time()+11644473600)*10000000)
