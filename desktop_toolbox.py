"""Personal desktop launcher and live TWS 4 status panel."""
import ctypes as C
from ctypes import wintypes as W
from functools import lru_cache
import hashlib
import json
import os
import queue
import threading
from pathlib import Path
import tkinter as tk
from tkinter import filedialog
from PIL import Image, ImageDraw
from frosted_window import FrostedWindow, font, BITMAPINFOHEADER, user32, gdi32
import headset_profiles as profiles
from official_player import render_pose

WIDTH, HEIGHT = 360, 618
PER_PAGE = 12
PREFERRED = ('Maya 2024', 'Adobe Photoshop', 'Adobe Illustrator', '剪映',
             '飞书', 'Google Chrome', '微信', '网易云音乐',
             'Maxon Cinema', 'ZBrush', 'KeyShot Studio.lnk', '3ds Max')


def desktop_shortcuts():
    paths = []
    for folder_id in (0x10, 0x19):
        buffer = C.create_unicode_buffer(260)
        if C.windll.shell32.SHGetFolderPathW(None, folder_id, None, 0, buffer) == 0:
            paths.extend(path for path in Path(buffer.value).iterdir()
                         if path.is_file() and path.suffix.lower() in ('.lnk', '.url', '.exe'))
    return sorted(set(paths), key=lambda path: path.name.casefold())


def initial_items():
    shortcuts, chosen = desktop_shortcuts(), []
    for prefix in PREFERRED:
        match = next((path for path in shortcuts if path.name.startswith(prefix) and path not in chosen), None)
        if match:
            chosen.append(match)
    return [{'path': str(path), 'name': display_name(path)} for path in chosen]


def display_name(path):
    name = path.stem
    for old, new in (('Adobe Photoshop 2025','Photoshop'), ('Adobe Illustrator 2025','Illustrator'),
                     ('Maxon Cinema 4D 23','Cinema 4D'), ('Google Chrome','Chrome'),
                     ('剪映专业版','剪映'), ('KeyShot Studio','KeyShot'),
                     ('ZBrush 2025.3','ZBrush'), ('3ds Max 2025','3ds Max')):
        name = name.replace(old,new)
    return name


class SHFILEINFO(C.Structure):
    _fields_ = [('hIcon', W.HICON), ('iIcon', C.c_int), ('dwAttributes', W.DWORD),
                ('szDisplayName', W.WCHAR*260), ('szTypeName', W.WCHAR*80)]


@lru_cache(maxsize=128)
def shell_icon(path):
    """Read the existing Windows shortcut icon without launching its target."""
    shell = C.windll.shell32
    shell.SHGetFileInfoW.argtypes = [W.LPCWSTR, W.DWORD, C.POINTER(SHFILEINFO), W.UINT, W.UINT]
    shell.SHGetFileInfoW.restype = C.c_size_t
    info = SHFILEINFO()
    if not shell.SHGetFileInfoW(path, 0, C.byref(info), C.sizeof(info), 0x100):
        return None
    dc, bits = gdi32.CreateCompatibleDC(None), C.c_void_p()
    header = BITMAPINFOHEADER(biSize=40, biWidth=32, biHeight=-32, biPlanes=1, biBitCount=32)
    bitmap = gdi32.CreateDIBSection(dc, C.byref(header), 0, C.byref(bits), None, 0)
    old = gdi32.SelectObject(dc, bitmap)
    user32.DrawIconEx.argtypes = [W.HDC,C.c_int,C.c_int,W.HICON,C.c_int,C.c_int,W.UINT,W.HBRUSH,W.UINT]
    user32.DestroyIcon.argtypes = [W.HICON]
    try:
        C.memset(bits, 0, 32*32*4)
        user32.DrawIconEx(dc,0,0,info.hIcon,32,32,0,None,3)
        raw = C.string_at(bits,32*32*4)
        return Image.frombytes('RGBa',(32,32),raw,'raw','BGRa').convert('RGBA')
    finally:
        user32.DestroyIcon(info.hIcon)
        gdi32.SelectObject(dc,old)
        gdi32.DeleteObject(bitmap)
        gdi32.DeleteDC(dc)


def load_config(path):
    if path.exists():
        try:
            config = json.loads(path.read_text(encoding='utf-8'))
            if isinstance(config, dict) and isinstance(config.get('items'), list):
                config['items'] = [item for item in config['items'] if
                    isinstance(item,dict) and isinstance(item.get('path'),str) and isinstance(item.get('name'),str)]
                return config
        except (ValueError, OSError):
            pass
    defaults=Path(__file__).resolve().parent/'assets'/'toolbox-defaults.json'
    items=json.loads(defaults.read_text(encoding='utf-8')) if defaults.exists() else []
    return {'items': items, 'topmost': False, 'theme': 'dark', 'sort_mode':'recent'}


def common_items(config):
    from recent_apps import visible_items
    return visible_items(config,PER_PAGE)


@lru_cache(maxsize=128)
def launcher_icon(path,target,resource):
    if resource and Path(resource).suffix.lower() in ('.ico','.png') and Path(resource).is_file():
        try:
            with Image.open(resource) as image:
                return image.convert('RGBA').resize((32,32),Image.Resampling.LANCZOS)
        except OSError: pass
    # Using the executable avoids stale shortcut icon caches and shortcut arrows.
    for candidate in (target,resource,path):
        if candidate and Path(candidate).is_file():
            result=shell_icon(candidate)
            if result is not None: return result
    return None


def render_toolbox(config, values, headset_state, pose, dark, acrylic, hover=None, page=0, status='',connected=True,noise_state=None,noise_hint=''):
    s = 2
    height=HEIGHT if connected else 368
    picture = Image.new('RGBA',(WIDTH*s,height*s))
    draw = ImageDraw.Draw(picture)
    def rect(coords): return tuple(round(v*s) for v in coords)
    def text(x,y,content,size=12,color=None,bold=False,anchor=None):
        draw.text(rect((x,y)),content,font=font(size,bold),fill=color or foreground,anchor=anchor)
    foreground = '#f2f4f6' if dark else '#20262f'
    muted = '#a1a7b0' if dark else '#647180'
    line = (255,255,255,25) if dark else (0,0,0,25)
    if not acrylic:
        draw.rounded_rectangle(rect((0,0,WIDTH-1,height-1)),radius=12*s,
            fill='#14161b' if dark else '#eff1f4')
    else:
        # A light neutral tint keeps desktop acrylic readable on any wallpaper.
        draw.rounded_rectangle(rect((0,0,WIDTH-1,height-1)),radius=8*s,
            fill=(3,5,8,175) if dark else (250,251,252,55))
    draw.rounded_rectangle(rect((0.5,0.5,WIDTH-1,height-1)),radius=8*s,outline=line,width=s)
    draw.rounded_rectangle(rect((20,21,26,37)),radius=3*s,fill='#72b4f2')
    text(36,15,'桌面工具箱',19,bold=True)
    # Menu button; moving the rest of the header drags the panel.
    if hover == 'menu':
        draw.rounded_rectangle(rect((312,12,347,46)),radius=7*s,fill=(255,255,255,22))
    for x in (324,330,336):
        draw.ellipse(rect((x,27,x+2,29)),fill=muted)
    draw.line(rect((20,57,340,57)),fill=line,width=s)
    text(20,72,'最近使用',12,muted,bold=True)
    text(340,73,'＋ 添加',12,'#8fc8ff' if dark else '#236ab4',anchor='ra')
    common=common_items(config)
    items = common[page*PER_PAGE:(page+1)*PER_PAGE]
    if not items:
        draw.rounded_rectangle(rect((30,114,330,312)),radius=12*s,outline=line,width=s)
        text(180,170,'＋',32,'#8fc8ff',anchor='ma')
        text(180,220,'把常用软件放在这里',13,anchor='ma')
        text(180,249,'点击添加，或拖入桌面快捷方式',10,muted,anchor='ma')
    for index, item in enumerate(items):
        row,column = divmod(index,4)
        x,y = 18+column*82,101+row*76
        if hover == index:
            draw.rounded_rectangle(rect((x,y,x+78,y+69)),radius=9*s,
                fill=(255,255,255,23) if dark else (0,0,0,14))
        icon = launcher_icon(item['path'],item.get('target',''),item.get('icon_resource',''))
        if icon is not None:
            picture.alpha_composite(icon.resize((64,64),Image.Resampling.LANCZOS),rect((x+23,y+6)))
        else:
            draw.rounded_rectangle(rect((x+23,y+6,x+55,y+38)),radius=8*s,fill='#425973')
            text(x+39,y+22,item['name'][:1].upper(),17,'#ffffff',True,'mm')
        label = item['name']
        while draw.textlength(label,font=font(10)) > 72*s:
            label = label[:-2]+'…'
        text(x+39,y+48,label,10,anchor='ma')
        if item.get('pinned'):
            draw.ellipse(rect((x+58,y+6,x+63,y+11)),fill='#8ac6ff')
            draw.line(rect((x+60,y+10,x+60,y+15)),fill='#8ac6ff',width=s)
    pages = max(1,(len(common)+PER_PAGE-1)//PER_PAGE)
    if pages > 1:
        text(20,333,'‹ 上一页',10,muted)
        text(180,333,f'{page+1} / {pages}',10,muted,anchor='ma')
        text(340,333,'下一页 ›',10,muted,anchor='ra')
    else:
        text(20,333,'右键固定 · 拖入添加',10,muted)
        pins=sum(bool(item.get('pinned')) for item in config['items'])
        if pins: text(340,333,f'已固定 {pins} 项',10,muted,anchor='ra')
    if not connected:
        return picture.resize((WIDTH,height),Image.Resampling.LANCZOS)
    draw.line(rect((20,361,340,361)),fill=line,width=s)
    text(20,378,profiles.name(),15,bold=True)
    live = any(value is not None for value in values.values())
    draw.ellipse(rect((267,385,272,390)),fill='#49d4a0' if live else muted)
    text(280,380,'电量已更新' if live else '已连接',10,muted)
    product = render_pose(pose,transparent=True).resize((546,280),Image.Resampling.LANCZOS)
    picture.alpha_composite(product,rect((43,405)))
    for name,x,label in (('left',65,'左耳'),('right',180,'右耳'),('case',295,'充电盒')):
        value=values.get(name)
        text(x,532,f'{value}%' if value is not None else '—',19,bold=True,anchor='ma')
        text(x,560,label,10,muted,anchor='ma')
        draw.rounded_rectangle(rect((x-30,579,x+30,582)),radius=1*s,
            fill='#535a61' if dark else '#cbd1d8')
        if value:
            draw.rounded_rectangle(rect((x-30,579,x-30+60*value/100,582)),radius=1*s,
                fill='#efb862' if value<=20 else '#52d6a3')
    if profiles.active == 0xc0:
        for index,(mode,label) in enumerate(((0,'降噪'),(2,'通透'),(1,'关闭'))):
            x=20+index*108
            draw.rounded_rectangle(rect((x,589,x+102,614)),radius=7*s,
                fill='#38536d' if mode==noise_state else '#383d44')
            text(x+51,601,label,11,'#ffffff',anchor='mm')
        if noise_hint:
            text(180,520,noise_hint,10,muted,anchor='ma')
    return picture.resize((WIDTH,HEIGHT),Image.Resampling.LANCZOS)


class DesktopToolbox:
    def __init__(self, app, data_root, log):
        self.app, self.root, self.log = app, app.root, log
        self.config_path = data_root / 'toolbox.json'
        self.config = load_config(self.config_path)
        from recent_apps import excluded,refresh_recency
        self.config['items']=[item for item in self.config['items'] if not excluded(item)]
        self.config['sort_mode']='recent'
        from shell_shortcut import resolve_shortcut
        for item in self.config['items']:
            if not item['path'].startswith('shell:'):
                item.update(resolve_shortcut(item['path']))
        refresh_recency(self.config['items'])
        self.values, self.pose, self.state = {}, (0,0,0), '等待耳机广播'
        self.connected=False
        self.active_menu=None
        self.hover, self.page = None, 0
        self.window = FrostedWindow(lambda: self.hide(), self.context_menu,
            WIDTH,368,'桌面工具箱',force_dark=True if self.config.get('theme','dark')=='dark' else None)
        self.window.on_click = lambda x,y: self.root.after(0,lambda: self.click(x,y))
        self.window.on_drag = self.moved
        self.window.on_hover = self.mouse_move
        self.window.on_drop = lambda paths: self.root.after(0,lambda: self.add_paths(paths))
        self.window.accept_drops()
        self.window.set_topmost(bool(self.config.get('topmost',False)))
        self.save()
        self.draw()
        self.theme_timer = self.root.after(1500,self.theme_tick)
        self.catalog_queue=queue.Queue()
        def discover():
            from recent_apps import discover_shortcuts,modern_apps
            try: self.catalog_queue.put(discover_shortcuts()+modern_apps())
            except Exception as exc: self.log('launcher_discovery_error',message=str(exc))
        threading.Thread(target=discover,daemon=True).start()
        self.recent_timer=self.root.after(700,self.refresh_recent)

    def save(self):
        temporary = self.config_path.with_suffix('.tmp')
        temporary.write_text(json.dumps(self.config,ensure_ascii=False,indent=2),encoding='utf-8')
        temporary.replace(self.config_path)

    def work_area(self):
        area=W.RECT()
        user32.SystemParametersInfoW(0x30,0,C.byref(area),0)
        return area

    def show(self):
        area=self.work_area()
        x,y=self.config.get('position',[area.right-WIDTH-24,area.bottom-self.window.height-24])
        x=max(area.left,min(int(x),area.right-WIDTH))
        y=max(area.top,min(int(y),area.bottom-self.window.height))
        self.window.show(x,y)
        self.draw()

    def hide(self):
        self.window.hide()

    def moved(self,x,y):
        area=self.work_area()
        x,y=max(area.left,min(x,area.right-WIDTH)),max(area.top,min(y,area.bottom-self.window.height))
        self.window.move(x,y)
        self.config['position']=[x,y]
        self.save()

    def draw(self):
        self.window.draw_image(render_toolbox(self.config,self.values,self.state,self.pose,
            self.window.theme[0],self.window.acrylic,self.hover,self.page,connected=self.connected,noise_state=self.app.noise_state,noise_hint=self.app.noise_hint))

    def set_connected(self,connected):
        if connected==self.connected:return
        self.connected=connected
        x,y=self.window.position
        bottom=y+self.window.height
        height=HEIGHT if connected else 368
        self.window.resize(WIDTH,height)
        area=self.work_area()
        self.window.move(x,max(area.top,min(bottom-height,area.bottom-height)))
        self.draw()

    def refresh_recent(self):
        from recent_apps import merge_catalog,refresh_recency
        prior=[(item['path'],item.get('last_opened'),item.get('pinned')) for item in common_items(self.config)]
        updated=False
        while not self.catalog_queue.empty():
            self.config['items']=merge_catalog(self.config['items'],self.catalog_queue.get_nowait())
            updated=True
        refresh_recency(self.config['items'])
        current=[(item['path'],item.get('last_opened'),item.get('pinned')) for item in common_items(self.config)]
        if updated or current!=prior:
            self.save();self.draw()
        self.recent_timer=self.root.after(5000,self.refresh_recent)

    def update(self,values,state=None,docked=None):
        changed = values != self.values
        self.values=values.copy()
        if state is not None and state!=self.state:
            self.state=state
            changed=True
        if docked is not None:
            pose=(0,0,0) if state=='closed' and docked==3 else (1,float(not(docked&1)),float(not(docked&2)))
            if pose!=self.pose:
                self.pose=pose
                changed=True
        if changed:
            self.draw()

    def target_at(self,x,y):
        if x>=308 and y<55: return 'menu'
        if x>=273 and 65<=y<95: return 'add'
        if 101<=y<328 and 18<=x<346:
            row,column=(y-101)//76,(x-18)//82
            index=row*4+column
            if index < len(common_items(self.config)[self.page*PER_PAGE:(self.page+1)*PER_PAGE]): return index
        if 328<=y<=353 and len(common_items(self.config))>PER_PAGE:
            return 'previous' if x<100 else ('next' if x>260 else None)
        return None

    def mouse_move(self,x,y):
        target=self.target_at(x,y)
        if target!=self.hover:
            self.hover=target
            self.draw()

    def click(self,x,y):
        target=self.target_at(x,y)
        if self.connected and profiles.active==0xc0 and 589<=y<=614 and 20<=x<338:
            index=(x-20)//108
            if (x-20)%108<=102:self.app.request_noise((0,2,1)[index])
            return
        if target=='menu':
            wx,wy=self.window.position
            self.context_menu(wx+x,wy+y)
        elif target=='add': self.choose_files()
        elif target in ('previous','next'):
            pages=max(1,(len(common_items(self.config))+PER_PAGE-1)//PER_PAGE)
            self.page=(self.page+(-1 if target=='previous' else 1))%pages
            self.draw()
        elif target=='more':
            wx,wy=self.window.position
            self.more_menu(wx+x,wy+y)
        elif isinstance(target,int):
            self.launch(common_items(self.config)[self.page*PER_PAGE+target])

    def launch(self,item):
        try:
            os.startfile(item['path'])
            from recent_apps import mark_opened
            mark_opened(item)
            item['toolbox_launches']=item.get('toolbox_launches',0)+1
            self.save()
            self.draw()
            self.log('launcher_opened',name=item['name'])
        except OSError as exc:
            from tkinter import messagebox
            messagebox.showerror('无法打开',f'{item["name"]}\n{exc}',parent=self.root)

    def more_menu(self,x,y):
        menu=tk.Menu(self.root,tearoff=0,bg='#292c31',fg='#f0f1f3',activebackground='#414650')
        for item in self.config['items']:
            if item.get('secondary'):
                submenu=tk.Menu(menu,tearoff=0,bg='#292c31',fg='#f0f1f3')
                submenu.add_command(label='启动',command=lambda entry=item:self.launch(entry))
                submenu.add_command(label='放回常用区',command=lambda entry=item:self.set_secondary(entry,False))
                menu.add_cascade(label=item['name'],menu=submenu)
        self.active_menu=menu
        menu.tk_popup(x,y)

    def set_secondary(self,item,value):
        item['secondary']=value
        self.page=0
        self.save();self.draw()

    def add_paths(self,paths):
        from shell_shortcut import resolve_shortcut
        from recent_apps import excluded
        for raw in paths:
            path=Path(raw)
            if not path.exists(): continue
            candidate={'path':str(path),'name':display_name(path),**resolve_shortcut(str(path))}
            if excluded(candidate): continue
            key=os.path.normcase(candidate.get('target') or candidate['path'])
            item=next((entry for entry in self.config['items'] if
                os.path.normcase(entry.get('target') or entry['path'])==key),None)
            if item is None:
                item=candidate
                self.config['items'].append(item)
            item['hidden']=False
            item['pinned']=True
            # Keep a newly added entry reachable even when all twelve slots are pinned.
            self.config['items'].remove(item)
            self.config['items'].insert(0,item)
        self.save()
        self.page=max(0,(len(common_items(self.config))-1)//PER_PAGE)
        self.draw()

    def choose_files(self):
        paths=filedialog.askopenfilenames(parent=self.root,title='添加软件或文件入口',
            filetypes=[('快捷方式和程序','*.lnk *.url *.exe'),('所有文件','*.*')])
        if paths: self.add_paths(paths)

    def context_menu(self,x,y):
        from modern_menu import ModernMenu
        if self.active_menu is not None and hasattr(self.active_menu,'close'): self.active_menu.close()
        relative_x,relative_y=x-self.window.position[0],y-self.window.position[1]
        target=self.target_at(relative_x,relative_y)
        if isinstance(target,int):
            item=common_items(self.config)[self.page*PER_PAGE+target]
            items=[('打开',lambda:self.launch(item),'↗'),
                ('取消固定' if item.get('pinned') else '固定到前面',lambda:self.pin(item),'◆'),
                None,('隐藏此入口',lambda:self.hide_entry(item),'−'),
                ('添加软件或文件…',self.choose_files,'＋')]
        else:
            def autostart():
                self.app.autostart.set(not self.app.autostart.get());self.app.toggle_startup()
            items=[('添加软件或文件…',self.choose_files,'＋'),None,
                ('取消置顶' if self.config.get('topmost') else '置顶显示',self.toggle_topmost,'◇'),
                ('跟随 Windows 主题' if self.config.get('theme','dark')=='dark' else '始终使用深色',self.toggle_theme,'◐'),
                ('开机自启动',autostart,'✓' if self.app.autostart.get() else '○'),
                ('通知中心电量卡片',self.app.restore_notification,'▤'),None,
                ('隐藏工具箱',self.hide,'−'),('退出',self.app.quit,'×')]
        self.active_menu=ModernMenu(self.root,items,x,y)

    def pin(self,item):
        item['pinned']=not item.get('pinned',False)
        if item['pinned']:
            self.config['items'].remove(item)
            self.config['items'].insert(0,item)
        self.save();self.draw()

    def hide_entry(self,item):
        item['hidden']=True
        item['pinned']=False
        self.save();self.draw()

    def remove(self,index):
        self.config['items'].pop(index)
        self.page=min(self.page,max(0,(len(common_items(self.config))-1)//PER_PAGE))
        self.save(); self.draw()

    def reorder(self,index,step):
        items=self.config['items']
        items[index],items[index+step]=items[index+step],items[index]
        self.config['sort_mode']='manual'
        self.save(); self.draw()

    def sort_by_usage(self):
        from usage_ranking import rank_items
        rank_items(self.config['items'])
        self.config['sort_mode']='frequency'
        self.page=0
        self.save(); self.draw()

    def toggle_topmost(self):
        self.config['topmost']=not self.config.get('topmost',False)
        self.window.set_topmost(self.config['topmost'])
        self.save()

    def toggle_theme(self):
        self.config['theme']='system' if self.config.get('theme','dark')=='dark' else 'dark'
        self.window.force_dark=True if self.config['theme']=='dark' else None
        self.window.theme=None
        self.window.refresh_theme()
        self.save(); self.draw()

    def theme_tick(self):
        if self.window.refresh_theme(): self.draw()
        self.theme_timer=self.root.after(1500,self.theme_tick)

    def destroy(self):
        self.root.after_cancel(self.theme_timer)
        self.root.after_cancel(self.recent_timer)
        if self.active_menu is not None and hasattr(self.active_menu,'close'):self.active_menu.close()
        self.window.destroy()
