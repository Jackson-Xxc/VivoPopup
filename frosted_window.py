"""Native Desktop Acrylic backdrop plus an alpha-composited content window.

The artwork and text remain sharp; Windows supplies the live blurred material.
No desktop screenshots are taken by the application.
"""
import ctypes as C
from ctypes import wintypes as W
from functools import lru_cache
from pathlib import Path
import sys
import winreg
from collections import deque
from PIL import Image, ImageDraw, ImageFont
import headset_profiles as profiles
from official_player import render_pose

user32, gdi32, dwmapi = C.windll.user32, C.windll.gdi32, C.windll.dwmapi
LRESULT = C.c_ssize_t
WNDPROC = C.WINFUNCTYPE(LRESULT, W.HWND, W.UINT, W.WPARAM, W.LPARAM)


class WNDCLASS(C.Structure):
    _fields_ = [('style', W.UINT), ('lpfnWndProc', WNDPROC), ('cbClsExtra', C.c_int),
                ('cbWndExtra', C.c_int), ('hInstance', W.HINSTANCE), ('hIcon', W.HICON),
                ('hCursor', W.HANDLE), ('hbrBackground', W.HBRUSH),
                ('lpszMenuName', W.LPCWSTR), ('lpszClassName', W.LPCWSTR)]


class BITMAPINFOHEADER(C.Structure):
    _fields_ = [('biSize', W.DWORD), ('biWidth', W.LONG), ('biHeight', W.LONG),
                ('biPlanes', W.WORD), ('biBitCount', W.WORD), ('biCompression', W.DWORD),
                ('biSizeImage', W.DWORD), ('biXPelsPerMeter', W.LONG),
                ('biYPelsPerMeter', W.LONG), ('biClrUsed', W.DWORD), ('biClrImportant', W.DWORD)]


class BLENDFUNCTION(C.Structure):
    _fields_ = [('BlendOp', W.BYTE), ('BlendFlags', W.BYTE),
                ('SourceConstantAlpha', W.BYTE), ('AlphaFormat', W.BYTE)]


class MARGINS(C.Structure):
    _fields_ = [(name, C.c_int) for name in ('left', 'right', 'top', 'bottom')]


user32.DefWindowProcW.argtypes = [W.HWND, W.UINT, W.WPARAM, W.LPARAM]
user32.DefWindowProcW.restype = LRESULT
user32.CreateWindowExW.argtypes = [W.DWORD, W.LPCWSTR, W.LPCWSTR, W.DWORD,
    C.c_int, C.c_int, C.c_int, C.c_int, W.HWND, W.HMENU, W.HINSTANCE, C.c_void_p]
user32.CreateWindowExW.restype = W.HWND
user32.SetWindowPos.argtypes = [W.HWND, W.HWND, C.c_int, C.c_int, C.c_int, C.c_int, W.UINT]
user32.ShowWindow.argtypes = [W.HWND, C.c_int]
user32.DestroyWindow.argtypes = [W.HWND]
user32.UnregisterClassW.argtypes = [W.LPCWSTR, W.HINSTANCE]
user32.RegisterClassW.argtypes = [C.POINTER(WNDCLASS)]
user32.UpdateLayeredWindow.argtypes = [W.HWND, W.HDC, C.POINTER(W.POINT),
    C.POINTER(W.SIZE), W.HDC, C.POINTER(W.POINT), W.DWORD, C.POINTER(BLENDFUNCTION), W.DWORD]
gdi32.CreateCompatibleDC.argtypes = [W.HDC]
gdi32.CreateCompatibleDC.restype = W.HDC
gdi32.CreateDIBSection.argtypes = [W.HDC, C.c_void_p, W.UINT, C.POINTER(C.c_void_p), W.HANDLE, W.DWORD]
gdi32.CreateDIBSection.restype = W.HBITMAP
gdi32.SelectObject.argtypes = [W.HDC, W.HGDIOBJ]
gdi32.SelectObject.restype = W.HGDIOBJ
gdi32.DeleteObject.argtypes = [W.HGDIOBJ]
gdi32.DeleteDC.argtypes = [W.HDC]
dwmapi.DwmSetWindowAttribute.argtypes = [W.HWND, W.DWORD, C.c_void_p, W.DWORD]
dwmapi.DwmExtendFrameIntoClientArea.argtypes = [W.HWND, C.POINTER(MARGINS)]
C.windll.kernel32.GetModuleHandleW.restype = W.HMODULE


def system_theme():
    dark, transparent = False, True
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                r'Software\Microsoft\Windows\CurrentVersion\Themes\Personalize') as key:
            dark = not bool(winreg.QueryValueEx(key, 'SystemUsesLightTheme')[0])
            transparent = bool(winreg.QueryValueEx(key, 'EnableTransparency')[0])
    except FileNotFoundError:
        pass
    return dark, transparent


@lru_cache(maxsize=16)
def font(size, bold=False):
    return ImageFont.truetype(str(Path('C:/Windows/Fonts') / ('msyhbd.ttc' if bold else 'msyh.ttc')), size*2)


MODES = ((0,'降噪'),(2,'通透'),(1,'关闭'))
TRACK = (19,256,325,292)


def slider_position(x):
    left,_,right,_=TRACK
    step=(right-left)/3
    return max(0.,min(2.,(x-left)/step-.5))


@lru_cache(maxsize=4)
def panel_surface(dark, solid):
    # A soft studio light behind the product gives black earbuds a visible edge.
    w,h=688,612
    image=Image.new('RGBA',(w,h))
    draw=ImageDraw.Draw(image)
    for row in range(h):
        t=row/h
        color=tuple(round(a*(1-t)+b*t) for a,b in zip((42,47,53),(22,24,28))) if dark else (240,242,244)
        draw.line((0,row,w,row),fill=color+(255 if solid else 215,))
    if dark:
        from PIL import ImageFilter
        glow=Image.new('L',(w,h))
        ImageDraw.Draw(glow).ellipse((195,156,493,335),fill=90)
        glow=glow.filter(ImageFilter.GaussianBlur(56))
        light=Image.new('RGBA',(w,h),(108,127,139,220 if not solid else 255))
        image=Image.composite(light,image,glow)
        draw=ImageDraw.Draw(image)
    mask=Image.new('L',(w,h))
    ImageDraw.Draw(mask).rounded_rectangle((0,0,w-1,h-1),radius=44,fill=255)
    from PIL import ImageChops
    image.putalpha(ImageChops.multiply(image.getchannel('A'),mask))
    draw.rounded_rectangle((0,0,w-1,h-1),radius=44,outline=(119,126,135,145),width=2)
    return image


def render_content(pose, values, subtitle, dark, solid=False, connected=True, mode=None, known=True,
                   thumb=None, previous_readings=(), nearby=False, audio_label='',
                   signal_rssi=None, signal_stale=False):
    image=panel_surface(dark,solid).copy()
    draw=ImageDraw.Draw(image)
    def box(coords):
        return tuple(round(v*2) for v in coords)
    def text(x,y,label,size,color,bold=False,anchor='lm'):
        draw.text(box((x,y)),label,anchor=anchor,font=font(size,bold),fill=color)
    fg='#f0f3f6' if dark else '#17212a'
    muted='#aab3bc' if dark else '#586571'
    text(22,27,profiles.name() if known else 'vivo 耳机',20,fg,True)
    if known:
        # Four approximate signal bands. No reading is different from a weak signal.
        levels = 0 if signal_rssi is None else 1 + sum(signal_rssi >= t for t in (-80, -70, -60))
        signal_text = '— dBm' if signal_rssi is None else f'{signal_rssi} dBm'
        if signal_stale and signal_rssi is not None:
            signal_text = '上次 ' + signal_text
        inactive = '#59636d' if dark else '#bec7ce'
        accent = '#89d8bc' if dark else '#23785e'
        if levels <= 1:
            accent = '#f4bf77' if dark else '#905513'
        if signal_stale:
            accent = muted
        bars_x = 284 - draw.textlength(signal_text, font=font(11))/2 - 24
        for index in range(4):
            x = bars_x + index*4.5
            draw.rounded_rectangle(box((x, 30-index*2.5, x+2.5, 34)), radius=2,
                                   fill=accent if index < levels else inactive)
        text(284,27,signal_text,11,muted if signal_stale or not levels else fg,anchor='rm')
    status_color = '#7bd4b4' if connected else '#91bcdf' if nearby else muted
    draw.ellipse(box((23,48,29,54)),fill=status_color)
    text(36,51,subtitle,10,muted)
    if connected and audio_label:
        text(320,51,audio_label,11,muted,anchor='rm')
    for x in (306,312,318):
        draw.ellipse(box((x,24,x+2.6,26.6)),fill=muted)
    artwork=render_pose(pose,transparent=True)
    product=artwork.resize((526,270),Image.Resampling.LANCZOS)
    image.alpha_composite(product,(81,101))
    for index,(name,label) in enumerate((('left','左耳'),('right','右耳'),('case','充电盒'))):
        x=70+102*index
        text(x,188,label + (' · 上次' if name in previous_readings else ''),11,muted,anchor='mm')
        value=values.get(name)
        text(x,213,f'{value}%' if value is not None else '—',19,fg,True,'mm')
        draw.rounded_rectangle(box((x-28,232,x+28,235)),radius=3,fill='#50585f')
        if value:
            draw.rounded_rectangle(box((x-28,232,x-28+56*value/100,235)),radius=3,
                                   fill='#f4bf77' if value<=20 else '#89d8bc')
    if profiles.active==0xc0 and known:
        left,top,right,bottom=TRACK
        step=(right-left)/3
        draw.rounded_rectangle(box(TRACK),radius=36,fill='#16191e',outline='#393f46',width=2)
        if thumb is None:
            thumb=next((i for i,(code,_) in enumerate(MODES) if code==mode),None)
        if connected and thumb is not None:
            x=left+thumb*step
            draw.rounded_rectangle(box((x+3,top+3,x+step-3,bottom-3)),radius=30,
                                   fill='#d8e3ea',outline='#edf2f5',width=2)
        for i,(_,label) in enumerate(MODES):
            selected=connected and thumb is not None and abs(i-thumb)<.5
            text(left+(i+.5)*step,(top+bottom)/2,label,12,
                 '#18232d' if selected else (muted if connected else '#747b83'),selected,'mm')
    return image.resize((344,306),Image.Resampling.LANCZOS)


class FrostedWindow:
    def __init__(self, close, menu, width=344, height=306, title='vivo TWS 耳机', force_dark=None, alpha_panel=False):
        self.close_callback, self.menu_callback = close, menu
        self.width, self.height = width, height
        self.force_dark = force_dark
        self.alpha_panel = alpha_panel
        self.on_click = self.on_drag = self.on_hover = self.on_drop = None
        self.events = deque()
        self.slide_region = None
        self.on_slide = None
        self.sliding = False
        self.drag_start = None
        self.draggable = True
        self.drag_region = lambda x,y: y < 57 and x < self.width-55
        self.mouse_down = None
        self.visible = False
        self.topmost = True
        self.position = (0,0)
        self.theme = None
        self.acrylic = False
        self.proc = WNDPROC(self._dispatch)
        self.instance = C.windll.kernel32.GetModuleHandleW(None)
        self.class_name = f'VivoPopupAcrylic_{id(self)}'
        self.wc = WNDCLASS(lpfnWndProc=self.proc, hInstance=self.instance, lpszClassName=self.class_name)
        if not user32.RegisterClassW(C.byref(self.wc)):
            raise C.WinError()
        # An ordinary DWM surface renders acrylic. The owned layered surface
        # supplies premultiplied-alpha art without Tk's color-key edge fringes.
        flags = 0x08000000 | 0x80 | 0x8  # NOACTIVATE | TOOLWINDOW | TOPMOST
        self.back = user32.CreateWindowExW(flags, self.class_name, title,
            0x80000000, 0,0,width,height, None,None,self.instance,None)
        self.front = user32.CreateWindowExW(flags | 0x80000, self.class_name, title,
            0x80000000, 0,0,width,height, None if alpha_panel else self.back,None,self.instance,None)
        if not self.back or not self.front:
            raise C.WinError()
        self.dc = gdi32.CreateCompatibleDC(None)
        self.bits = C.c_void_p()
        header = BITMAPINFOHEADER(biSize=40, biWidth=width, biHeight=-height, biPlanes=1, biBitCount=32)
        self.bitmap = gdi32.CreateDIBSection(self.dc, C.byref(header), 0, C.byref(self.bits), None, 0)
        if not self.bitmap:
            raise C.WinError()
        self.old_bitmap = gdi32.SelectObject(self.dc, self.bitmap)
        self.refresh_theme()

    def _dispatch(self, hwnd, msg, wp, lp):
        if msg == 0x21:  # WM_MOUSEACTIVATE
            return 3  # MA_NOACTIVATE
        x, y = C.c_short(lp & 0xffff).value, C.c_short((lp >> 16) & 0xffff).value
        if msg == 0x201 and self.on_click:  # WM_LBUTTONDOWN
            self.mouse_down = (x,y)
            if self.slide_region and self.slide_region(x,y):
                self.sliding=True
                user32.SetCapture.argtypes=[W.HWND]
                user32.SetCapture(hwnd)
                self.events.append(('slide','start',x))
            elif self.draggable and self.drag_region(x,y):
                point = W.POINT()
                user32.GetCursorPos(C.byref(point))
                self.drag_start = (point.x, point.y, *self.position)
                user32.SetCapture.argtypes = [W.HWND]
                user32.SetCapture(hwnd)
            return 0
        if msg == 0x200 and self.on_click:  # WM_MOUSEMOVE
            if self.sliding and wp & 1:
                if self.events and self.events[-1][:2]==('slide','move'):
                    self.events.pop()
                self.events.append(('slide','move',x))
            elif self.drag_start and wp & 1:
                point = W.POINT()
                user32.GetCursorPos(C.byref(point))
                sx,sy,wx,wy = self.drag_start
                self.move(wx+point.x-sx, wy+point.y-sy)
            elif self.on_hover:
                # Never enter Tk from a native WNDPROC: Tk may have released
                # its interpreter lock while dispatching this Windows message.
                if self.events and self.events[-1][0]=='hover': self.events.pop()
                self.events.append(('hover',x,y))
            return 0
        if msg == 0x202:  # WM_LBUTTONUP
            if self.sliding:
                self.sliding=False
                user32.ReleaseCapture()
                self.events.append(('slide','end',x))
                return 0
            was_dragging = self.drag_start is not None
            self.drag_start = None
            user32.ReleaseCapture()
            if was_dragging:
                if self.on_drag:
                    self.events.append(('drag',*self.position))
            elif self.on_click:
                self.events.append(('click',x,y))
            else:
                self.events.append(('close',))
            return 0
        if msg == 0x215 and self.sliding:  # WM_CAPTURECHANGED
            self.sliding=False
            self.events.append(('slide','cancel',0))
        if msg == 0x205:  # WM_RBUTTONUP
            point = W.POINT()
            user32.GetCursorPos(C.byref(point))
            self.events.append(('menu',point.x,point.y))
            return 0
        if msg == 0x233 and self.on_drop:  # WM_DROPFILES
            shell = C.windll.shell32
            shell.DragQueryFileW.argtypes = [W.HANDLE, W.UINT, W.LPWSTR, W.UINT]
            shell.DragFinish.argtypes = [W.HANDLE]
            count = shell.DragQueryFileW(wp, 0xffffffff, None, 0)
            paths = []
            for index in range(count):
                length = shell.DragQueryFileW(wp, index, None, 0)
                path = C.create_unicode_buffer(length+1)
                shell.DragQueryFileW(wp, index, path, length+1)
                paths.append(path.value)
            shell.DragFinish(wp)
            self.events.append(('drop',paths))
            return 0
        return user32.DefWindowProcW(hwnd, msg, wp, lp)

    def drain_events(self):
        handlers={'slide':self.on_slide,'hover':self.on_hover,'click':self.on_click,'drag':self.on_drag,
                  'drop':self.on_drop,'close':self.close_callback,'menu':self.menu_callback}
        while self.events:
            event=self.events.popleft()
            callback=handlers[event[0]]
            if callback: callback(*event[1:])

    def refresh_theme(self):
        theme = system_theme()
        if self.force_dark is not None:
            theme = (self.force_dark, theme[1])
        if theme == self.theme:
            return False
        self.theme = theme
        dark, transparent = theme
        if self.alpha_panel:
            # The per-pixel window supplies the full rounded surface. A visible
            # DWM system backdrop would paint into its transparent corners.
            return True
        mode, corners = C.c_int(int(dark)), C.c_int(2)
        dwmapi.DwmSetWindowAttribute(self.back, 20, C.byref(mode), 4)
        dwmapi.DwmSetWindowAttribute(self.back, 33, C.byref(corners), 4)
        use_acrylic = transparent and sys.getwindowsversion().build >= 22621
        kind = C.c_int(3 if use_acrylic else 1)
        result = dwmapi.DwmSetWindowAttribute(self.back, 38, C.byref(kind), 4)
        margins = MARGINS(-1,-1,-1,-1)
        extension = dwmapi.DwmExtendFrameIntoClientArea(self.back, C.byref(margins))
        self.acrylic = use_acrylic and result == 0 and extension == 0
        return True

    def draw(self, pose, values, subtitle):
        image = render_content(pose, values, subtitle, self.theme[0], solid=not self.acrylic)
        self.draw_image(image)

    def draw_image(self, image):
        data = image.convert('RGBa').tobytes('raw', 'BGRa')
        C.memmove(self.bits, data, len(data))
        dest, source = W.POINT(*self.position), W.POINT(0,0)
        size, blend = W.SIZE(self.width,self.height), BLENDFUNCTION(0,0,255,1)
        if not user32.UpdateLayeredWindow(self.front, None, C.byref(dest), C.byref(size),
                self.dc, C.byref(source), 0, C.byref(blend), 2):
            raise C.WinError()

    def show(self, x, y):
        self.move(x,y)
        if not self.alpha_panel:
            user32.ShowWindow(self.back, 4)
        user32.ShowWindow(self.front, 4)
        self.visible = True

    def move(self, x, y):
        self.position = x,y
        insert = W.HWND(-1 if self.topmost else -2)
        user32.SetWindowPos(self.back, insert, x,y,self.width,self.height, 0x10)
        user32.SetWindowPos(self.front, insert, x,y,self.width,self.height, 0x10)

    def accept_drops(self):
        C.windll.shell32.DragAcceptFiles.argtypes = [W.HWND, W.BOOL]
        C.windll.shell32.DragAcceptFiles(self.back, True)
        C.windll.shell32.DragAcceptFiles(self.front, True)

    def resize(self,width,height):
        if (width,height)==(self.width,self.height): return
        gdi32.SelectObject(self.dc,self.old_bitmap)
        gdi32.DeleteObject(self.bitmap)
        self.width,self.height=width,height
        header=BITMAPINFOHEADER(biSize=40,biWidth=width,biHeight=-height,biPlanes=1,biBitCount=32)
        self.bitmap=gdi32.CreateDIBSection(self.dc,C.byref(header),0,C.byref(self.bits),None,0)
        if not self.bitmap: raise C.WinError()
        self.old_bitmap=gdi32.SelectObject(self.dc,self.bitmap)
        self.move(*self.position)

    def set_topmost(self, enabled):
        self.topmost = enabled
        insert = W.HWND(-1 if enabled else -2)
        user32.SetWindowPos(self.back, insert, 0,0,0,0, 0x13)
        user32.SetWindowPos(self.front, insert, 0,0,0,0, 0x13)

    def hide(self):
        user32.ShowWindow(self.front, 0)
        user32.ShowWindow(self.back, 0)
        self.visible = False

    def destroy(self):
        self.hide()
        user32.DestroyWindow(self.front)
        user32.DestroyWindow(self.back)
        gdi32.SelectObject(self.dc, self.old_bitmap)
        gdi32.DeleteObject(self.bitmap)
        gdi32.DeleteDC(self.dc)
        user32.UnregisterClassW(self.class_name, self.instance)
