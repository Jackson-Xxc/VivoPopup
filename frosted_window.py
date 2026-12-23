"""Native Desktop Acrylic backdrop plus an alpha-composited content window.

The artwork and text remain sharp; Windows supplies the live blurred material.
No desktop screenshots are taken by the application.
"""
import ctypes as C
import math
from ctypes import wintypes as W
from functools import lru_cache
from pathlib import Path
import sys
import winreg
from collections import deque
from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont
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


class TRACKMOUSEEVENT(C.Structure):
    _fields_ = [('cbSize', W.DWORD), ('dwFlags', W.DWORD),
                ('hwndTrack', W.HWND), ('dwHoverTime', W.DWORD)]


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
TRACK = (16,250,328,292)


def slider_position(x):
    left,_,right,_=TRACK
    step=(right-left)/3
    return max(0.,min(2.,(x-left)/step-.5))


@lru_cache(maxsize=12)
def latin(size, semibold=False):
    face = 'seguisb.ttf' if semibold else 'segoeui.ttf'
    return ImageFont.truetype(str(Path('C:/Windows/Fonts') / face), size*2)


def scaled(coords):
    return tuple(round(v*2) for v in coords)


@lru_cache(maxsize=4)
def panel_surface(dark, solid):
    # Cache the full-resolution backdrop so the lid animation only composites artwork.
    w, h = 688, 612
    top, bottom = ((34,43,50), (15,21,27)) if dark else ((239,245,248), (219,229,234))
    alpha = 255 if solid else 233
    image = Image.new('RGBA', (w,h))
    draw = ImageDraw.Draw(image)
    for row in range(h):
        t = min(1, row / 470)
        rgb = tuple(round(a + (b-a)*t) for a,b in zip(top,bottom))
        draw.line((0,row,w,row), fill=rgb+(alpha,))

    # Broad, offset studio highlights give the black earbuds a contrasting silhouette.
    for bounds, color, strength, blur in (
            ((-36,65,278,159), (87,147,151) if dark else (255,255,255), 120, 37),
            ((173,69,348,156), (126,154,181) if dark else (182,205,219), 114, 32)):
        mask = Image.new('L',image.size)
        ImageDraw.Draw(mask).ellipse(scaled(bounds),fill=strength)
        mask = mask.filter(ImageFilter.GaussianBlur(blur*2))
        image = Image.composite(Image.new('RGBA',image.size,color+(alpha,)),image,mask)

    clip = Image.new('L', image.size)
    ImageDraw.Draw(clip).rounded_rectangle((0,0,w-1,h-1),radius=48,fill=255)
    image.putalpha(ImageChops.multiply(image.getchannel('A'),clip))
    border = (160,188,199,102) if dark else (255,255,255,215)
    ImageDraw.Draw(image).rounded_rectangle((0,0,w-1,h-1),radius=48,outline=border,width=2)
    return image


def draw_signal(draw, rssi, stale, dark, fg, muted, accent):
    levels = 0 if rssi is None else 1 + sum(rssi >= t for t in (-80,-70,-60))
    label = '— dBm' if rssi is None else f'−{abs(rssi)} dBm'
    face = latin(12, True)
    draw.text(scaled((279,27)),label,anchor='rm',font=face,fill=muted if stale or not levels else fg)
    x = 279 - draw.textlength(label,font=face)/2
    if stale and levels:
        draw.text(scaled((x-5,27)), '上次',anchor='rm',font=font(10),fill=muted)
        x -= 25
    inactive = '#50616a' if dark else '#b0bec6'
    if levels == 1:
        accent = '#f2bd78' if dark else '#905513'
    for index in range(4):
        left = x-24+index*4.5
        color = (muted if stale else accent) if index < levels else inactive
        draw.rounded_rectangle(scaled((left,29-index*2.5,left+2.5,33)),radius=2,fill=color)


def draw_gauge(draw, x, y, label, value, previous, dark, fg, muted, accent):
    # The open bottom of the gauge leaves room for the component name.
    radius = 26
    bounds = scaled((x-radius,y-radius,x+radius,y+radius))
    rail = '#394750' if dark else '#c0cdd4'
    start, sweep = 137, 266
    def stroke(end, color):
        draw.arc(bounds, start, end, fill=color, width=6)
        for angle in (start,end):
            theta = math.radians(angle)
            cx = x + (radius-1.25)*math.cos(theta)
            cy = y + (radius-1.25)*math.sin(theta)
            draw.ellipse(scaled((cx-1.25,cy-1.25,cx+1.25,cy+1.25)),fill=color)
    stroke(start+sweep, rail)
    if value is not None:
        if value <= 20:
            accent = '#ffbf76' if dark else '#945017'
        if value:
            stroke(start+sweep*value/100, muted if previous else accent)
        digits = str(value)
        face = latin(17 if value == 100 else 19,True)
        percent = latin(11,True)
        width = draw.textlength(digits,font=face)/2
        left = x - (width+draw.textlength('%',font=percent)/2+1)/2
        ink = muted if previous else fg
        draw.text(scaled((left,y+6)),digits,font=face,anchor='ls',fill=ink)
        draw.text(scaled((left+width+1,y+6)),'%',font=percent,anchor='ls',fill=ink)
    else:
        draw.text(scaled((x,y)),'—',font=latin(16),anchor='mm',fill=muted)
    draw.text(scaled((x,y+29)),label+(' · 上次' if previous else ''),font=font(11),anchor='mm',fill=muted)


def mode_icon(draw, index, x, y, color):
    if index == 0:
        for i, height in enumerate((4,9,14,9,4)):
            cx = x+(i-2)*3
            draw.rounded_rectangle(scaled((cx-.65,y-height/2,cx+.65,y+height/2)),radius=2,fill=color)
    elif index == 1:
        draw.ellipse(scaled((x-1.5,y-1.5,x+1.5,y+1.5)),fill=color)
        for radius in (4.5,7.5):
            box = scaled((x-radius,y-radius,x+radius,y+radius))
            for start in (-45,135):
                draw.arc(box,start,start+90,fill=color,width=3)
    else:
        draw.arc(scaled((x-6,y-6,x+6,y+6)),-55,235,fill=color,width=3)
        draw.rounded_rectangle(scaled((x-.75,y-7,x+.75,y)),radius=2,fill=color)


def draw_modes(draw, connected, mode, thumb, dark, fg, muted, hover):
    left,top,right,bottom = TRACK
    step = (right-left)/3
    cy = (top+bottom)/2
    base = '#0a1016' if dark else '#cad5db'
    edge = '#303d46' if dark else '#bbc8d0'
    draw.rounded_rectangle(scaled(TRACK),radius=32,fill=base,outline=edge,width=2)
    if thumb is None:
        thumb = next((i for i,(code,_) in enumerate(MODES) if code==mode),None)
    def segment(position, fill):
        x = left+position*step
        draw.rounded_rectangle(scaled((x+3,top+3,x+step-3,bottom-3)),radius=26,fill=fill)
    if connected and isinstance(hover,int):
        segment(hover,'#26353d' if dark else '#e2ebef')
    if connected and thumb is not None:
        segment(thumb,'#a4eed7' if dark else '#19705f')
    for i,(_,label) in enumerate(MODES):
        selected = connected and thumb is not None and abs(i-thumb)<.5
        color = fg if connected else muted
        if selected:
            color = '#102f2c' if dark else '#f5fffc'
        cx = left+(i+.5)*step
        mode_icon(draw,i,cx-16,cy,color)
        draw.text(scaled((cx+10,cy)),label,font=font(12,selected),anchor='mm',fill=color)


def render_content(pose, values, subtitle, dark, solid=False, connected=True, mode=None, known=True,
                   thumb=None, previous_readings=(), nearby=False, audio_label='',
                   signal_rssi=None, signal_stale=False, hover=None):
    image = panel_surface(dark,solid).copy()
    draw = ImageDraw.Draw(image)
    fg = '#f3f7fa' if dark else '#152530'
    muted = '#aebdc6' if dark else '#4d636e'
    accent = '#90e9ca' if dark else '#197561'
    title = profiles.name() if known else 'vivo 耳机'
    draw.text(scaled((20,26)),title,font=latin(21,True) if known else font(19,True),anchor='lm',fill=fg)
    if known:
        draw_signal(draw,signal_rssi,signal_stale,dark,fg,muted,accent)
    menu_fill = '#303d46' if dark else '#e1eaef'
    if hover == 'menu':
        menu_fill = '#42535e' if dark else '#d3e1e7'
    draw.ellipse(scaled((294,13,322,41)),fill=menu_fill)
    for x in (302.5,308,313.5):
        draw.ellipse(scaled((x-1,26,x+1,28)),fill=fg)
    dot = accent if connected else '#8bbde5' if nearby else muted
    draw.ellipse(scaled((21,46,27,52)),fill=dot)
    draw.text(scaled((33,49)),subtitle,anchor='lm',font=font(11),fill=muted)
    if connected and audio_label:
        x = 33 + draw.textlength(subtitle,font=font(11))/2 + 10
        draw.line(scaled((x,44,x,54)),fill='#60717a' if dark else '#9aaeb8',width=2)
        face = latin(12,True) if audio_label.replace('·','').isascii() else font(11)
        draw.text(scaled((x+10,49)),audio_label,font=face,anchor='lm',fill=muted)

    has_modes = profiles.active == 0xc0 and known
    artwork = render_pose(pose,transparent=True)
    product = artwork.resize((568,292),Image.Resampling.LANCZOS)
    image.alpha_composite(product,(60,83 if has_modes else 105))
    for index,(name,label) in enumerate((('left','左耳'),('right','右耳'),('case','充电盒'))):
        draw_gauge(draw,70+index*102,201 if has_modes else 239,label,values.get(name),
                   name in previous_readings,dark,fg,muted,accent)
    if has_modes:
        draw_modes(draw,connected,mode,thumb,dark,fg,muted,hover)
    return image.resize((344,306),Image.Resampling.LANCZOS)


class FrostedWindow:
    def __init__(self, close, menu, width=344, height=306, title='vivo TWS 耳机', force_dark=None, alpha_panel=False):
        self.close_callback, self.menu_callback = close, menu
        self.width, self.height = width, height
        self.force_dark = force_dark
        self.alpha_panel = alpha_panel
        self.on_click = self.on_drag = self.on_hover = self.on_drop = None
        self.tracking_leave = False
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
        if msg == 0x2A3 and self.on_hover:  # WM_MOUSELEAVE
            self.tracking_leave = False
            self.events.append(('hover',-1,-1))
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
                if not self.tracking_leave:
                    track = TRACKMOUSEEVENT(C.sizeof(TRACKMOUSEEVENT), 2, hwnd, 0)
                    self.tracking_leave = bool(user32.TrackMouseEvent(C.byref(track)))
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
