"""Compact native acrylic context menu, driven from the Tk event loop."""
import ctypes as C
from ctypes import wintypes as W
from PIL import Image,ImageDraw
from frosted_window import FrostedWindow,font,user32


class ModernMenu:
    def __init__(self,root,items,x,y,checked=None):
        self.checked=checked
        self.root,self.items=root,items
        self.rows=[];top=8
        for item in items:
            height=9 if item is None else 40
            self.rows.append((top,top+height,item));top+=height
        self.height=top+8;self.width=212;self.hover=None;self.closed=False
        self.window=FrostedWindow(self.close,lambda *_:self.close(),self.width,self.height,
                                  '耳机设置',force_dark=True,alpha_panel=True)
        self.window.draggable=False
        self.window.on_click=self.click
        self.window.on_hover=self.mouse_move
        from panel_position import position
        x,y=position(None,self.width,self.height,(x,y))
        self.window.show(x,y);self.draw()
        self.timer=root.after(25,self.poll)

    def draw(self):
        image=Image.new('RGBA',(self.width*2,self.height*2))
        d=ImageDraw.Draw(image)
        d.rounded_rectangle((0,0,self.width*2-1,self.height*2-1),radius=31,
            fill=(32,36,42,248),outline='#525961',width=2)
        for index,(top,bottom,item) in enumerate(self.rows):
            cy=top+20
            if item is None:
                d.line((32,(top+4)*2,(self.width-16)*2,(top+4)*2),fill='#41464d',width=2)
                continue
            label,callback,symbol=item
            if self.hover==index:
                d.rounded_rectangle((12,top*2,(self.width-6)*2,bottom*2),radius=19,fill='#383e45')
            ink='#c6cdd2'
            def points(*xy):
                return tuple(round((v+(24 if i%2==0 else cy))*2) for i,v in enumerate(xy))
            if symbol=='startup':
                d.arc(points(-7,-7,7,7),-62,242,fill=ink,width=3)
                d.line(points(0,-9,0,0),fill=ink,width=3)
                enabled=bool(self.checked())
                sx=self.width-50
                d.rounded_rectangle((sx*2,(cy-9)*2,(sx+32)*2,(cy+9)*2),radius=18,
                                    fill='#8bd7bc' if enabled else '#535b64')
                knob=sx+(23 if enabled else 9)
                d.ellipse(((knob-6)*2,(cy-6)*2,(knob+6)*2,(cy+6)*2),
                          fill='#20352f' if enabled else '#edf1f3')
            elif symbol=='exit':
                d.line(points(1,-7,-7,-7,-7,7,1,7),fill=ink,width=3)
                d.line(points(-2,0,8,0),fill=ink,width=3)
                d.line(points(4,-4,8,0,4,4),fill=ink,width=3)
            else:
                d.text(points(0,0),symbol,anchor='mm',font=font(12),fill=ink)
            d.text((43*2,cy*2),label,anchor='lm',font=font(12),fill='#edf1f4')
        self.window.draw_image(image.resize((self.width,self.height),Image.Resampling.LANCZOS))

    def mouse_move(self,x,y):
        index=next((i for i,(top,bottom,item) in enumerate(self.rows) if top<=y<bottom and item),None)
        if self.hover!=index: self.hover=index;self.draw()

    def click(self,x,y):
        for top,bottom,item in self.rows:
            if top<=y<bottom and item:
                callback=item[1]
                if item[2]=="startup" and self.checked is not None:
                    callback()
                    self.draw()
                    return
                self.close()
                self.root.after(0,callback)
                return

    def poll(self):
        if self.closed:return
        self.window.drain_events()
        if self.closed:return
        point=W.POINT();user32.GetCursorPos(C.byref(point))
        x,y=self.window.position
        outside=not(x<=point.x<x+self.width and y<=point.y<y+self.height)
        if user32.GetAsyncKeyState(0x1b)&0x8000 or (outside and (user32.GetAsyncKeyState(1)&0x8000 or user32.GetAsyncKeyState(2)&0x8000)):
            self.close();return
        self.timer=self.root.after(25,self.poll)

    def close(self):
        if self.closed:return
        self.closed=True
        if hasattr(self,'timer'): self.root.after_cancel(self.timer)
        self.window.destroy()
