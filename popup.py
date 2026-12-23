"""Local vivo TWS 4 lid popup, calibrated against this headset's BLE captures.

The V1 manufacturer payload excludes the 2-byte company ID. Observed:
byte 8 = 0x17 with both earbuds docked/lid closed, 0x13 docked/lid open.
Bits 0/1 are dock indications; bit 2 is the observed closed-lid indication.
This is a device-specific interpretation, not a universal vivo protocol claim.
"""
import asyncio
import ctypes
import datetime
import json
import pathlib
import queue
import sys
import threading
import time
import tkinter as tk

import headset_profiles as profiles
from bleak import BleakScanner
from audio_protocol import AudioMonitor, audio_library
from official_player import OfficialPlayer, motion_layout
from runtime_support import (FROZEN, MUTEX_NAME, data_directory, control_directory,
                             set_startup, startup_enabled, stop_running)

ROOT = pathlib.Path(__file__).resolve().parent
DATA_ROOT = data_directory(ROOT)
MODEL = 0x79
PAIRED = profiles.paired()
CONTROL_ROOT = control_directory()
STOP = CONTROL_ROOT / "stop-popup"
EVENTS = DATA_ROOT / "popup-events.jsonl"
STATUS = DATA_ROOT / "popup-status.json"
SHOW_REQUEST = CONTROL_ROOT / 'show-panel'
DISPLAY_MS = 20000
REMOVAL_CONFIRM_SECONDS = 0.20
WINDOW_HEIGHT = 306
BATTERY_MAX_AGE = 120
BATTERY_QUERY_INTERVAL = 90
SIGNAL_STALE_AFTER = 30
SIGNAL_EXPIRES_AFTER = 120


def valid_rssi(value):
    # Windows can use -127 as an out-of-range indication.
    return isinstance(value, int) and -126 <= value < 0


def parse_battery(data):
    """Vivo official TwsParserV1: case/right/left at payload 9/10/11."""
    if classify(data) is None:
        return None
    return {name: data[index] if data[index] <= 100 else None
            for name, index in (("left", 11), ("right", 10), ("case", 9))}


def classify(data):
    if len(data) < 18 or data[:2] not in (b"\x08\x01", b"\x08\x02"):
        return None
    profile = PAIRED.get(bytes(data[2:8]))
    model = int.from_bytes(data[16:18],'little') if data[1]==2 and data[13]==255 else data[13]
    if profile is None or model not in ((0xc0,0xc1) if profile==0xc0 else (profile,)):
        return None
    flags = data[8]
    if flags & 4:
        return "closed"
    if flags & 3 == 3:
        return "open"
    return "undocked"


class LidTrigger:
    def __init__(self):
        self.state = None
        self.docked = None
        self.pending_removal = None
        self.opened_at = None

    def update(self, data, now=None):
        now = time.monotonic() if now is None else now
        state = classify(data)
        if state is None:
            return None
        previous = self.state
        old_docked = self.docked
        docked = data[8] & 3
        self.state = state
        self.docked = docked
        if docked != old_docked:
            self.pending_removal = None
            if old_docked is not None and old_docked & ~docked:
                deadline = now + REMOVAL_CONFIRM_SECONDS
                if self.opened_at is not None:
                    deadline = max(deadline, self.opened_at+0.5)
                self.pending_removal = (deadline, docked)
        if state == "closed" and docked == 3:
            self.pending_removal = None
            return {"kind": "close", "docked": docked} if previous != state else None
        if state != "closed" and previous == "closed":
            self.opened_at = now
            return {"kind": "open", "docked": docked}
        if old_docked is not None and docked != old_docked and docked & ~old_docked:
            return {"kind": "returned", "docked": docked}
        return None

    def tick(self, now=None):
        now = time.monotonic() if now is None else now
        if self.pending_removal and now >= self.pending_removal[0]:
            docked = self.pending_removal[1]
            self.pending_removal = None
            return {"kind": "removed", "docked": docked}
        return None


def record(kind, **fields):
    with EVENTS.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps({"time": datetime.datetime.now().astimezone().isoformat(),
                                 "event": kind, **fields}, ensure_ascii=False) + "\n")


class PanelMessages(queue.Queue):
    wake = None

    def put(self, item, block=True, timeout=None):
        super().put(item, block, timeout)
        if self.wake is not None:
            try:
                self.wake()
            except (tk.TclError, RuntimeError):
                # The application can close while a Bluetooth callback is pending.
                pass


def current_payload(adv):
    # Bleak merges the last advertisement and scan response. Inspect the newer
    # event so a previous response cannot hide a fresh lid transition.
    platform = adv.platform_data
    if len(platform) == 2 and hasattr(platform[1], 'scan'):
        events = [event for event in platform[1] if event is not None]
        if events:
            newest = max(events, key=lambda event: event.timestamp)
            for entry in newest.advertisement.manufacturer_data:
                if entry.company_id == 0x0837:
                    return bytes(entry.data)
            return b''
    return adv.manufacturer_data.get(0x0837, b'')


async def scan(messages, stopping, selected):
    trigger = LidTrigger()
    previous_address = None
    seen = 0
    last_seen = None
    last_rssi = None
    last_payload = None
    last_battery = None
    last_battery_sent = 0
    last_pose_report = None

    def receive(device, adv):
        nonlocal seen, last_seen, last_payload, last_battery, last_battery_sent, trigger, previous_address
        nonlocal last_pose_report, last_rssi
        data = current_payload(adv)
        state = classify(data)
        if state is None:
            return
        address = bytes(data[2:8])
        if selected['connected'] and selected['address'] != address:
            return
        if address != previous_address or selected['address'] != address:
            previous_address = selected['address'] = address
            trigger = LidTrigger()
            last_battery = None
            messages.put({'kind':'profile','address':address})
        seen += 1
        last_seen = datetime.datetime.now().astimezone().isoformat()
        last_rssi = adv.rssi if valid_rssi(adv.rssi) else None
        battery = parse_battery(data)
        now = time.monotonic()
        pose_report=(address,state,data[8] & 3)
        if pose_report!=last_pose_report or battery != last_battery or now - last_battery_sent >= 1:
            last_pose_report=pose_report
            last_battery, last_battery_sent = battery, now
            messages.put({"kind": "battery", "address": address, "values": battery, "observed": now,
                          "state": state, "docked": data[8] & 3, "rssi": last_rssi})
        if data.hex() != last_payload:
            last_payload = data.hex()
            record("state_changed", payload=last_payload, docked=data[8] & 3, state=state)
        action = trigger.update(data)
        if action:
            record(action["kind"], payload=data.hex(), rssi=adv.rssi, docked=action["docked"])
            messages.put(dict(action, address=previous_address))

    while not stopping.is_set():
        try:
            async with BleakScanner(detection_callback=receive, scanning_mode="active"):
                record("scanner_ready")
                last_status = 0
                while not stopping.is_set():
                    if STOP.exists():
                        messages.put({"kind": "quit"})
                        stopping.set()
                        break
                    action = trigger.tick()
                    if action:
                        record(action["kind"], docked=action["docked"], payload=last_payload)
                        messages.put(dict(action, address=previous_address))
                    if time.monotonic() - last_status >= 1:
                        STATUS.write_text(json.dumps({"running": True, "state": trigger.state,
                            "docked": trigger.docked, "target_packets": seen, "last_seen": last_seen,
                            "model": profiles.NAMES.get(PAIRED.get(selected["address"])), "display_seconds": DISPLAY_MS // 1000,
                            "battery": last_battery,
                            "ble_rssi": last_rssi if previous_address == selected["address"] else None}),
                            encoding="utf-8")
                        last_status = time.monotonic()
                    await asyncio.sleep(0.025)
        except Exception as exc:
            record("scanner_error", message=str(exc))
            STATUS.write_text(json.dumps({"running": False, "error": str(exc)}), encoding="utf-8")
            # Wait for Bluetooth to return without presenting a fake lid event.
            trigger = LidTrigger()
            for _ in range(10):
                if stopping.is_set():
                    break
                await asyncio.sleep(1)


async def watch_connection(messages, stopping, selected):
    from winrt.windows.devices.bluetooth import BluetoothDevice
    loop = asyncio.get_running_loop()
    changed = asyncio.Event()
    devices = {}
    ordered = sorted(PAIRED, key=PAIRED.get, reverse=True)
    previous = None

    def wake(sender, args):
        if not stopping.is_set() and not loop.is_closed():
            loop.call_soon_threadsafe(changed.set)

    def release(address):
        device, token = devices.pop(address)
        try:
            if token is not None:
                device.remove_connection_status_changed(token)
        finally:
            device.close()

    async def attach(address):
        device = await asyncio.wait_for(BluetoothDevice.from_bluetooth_address_async(
            int.from_bytes(address, 'big')), 3)
        if device is not None:
            devices[address] = (device, None)
            changed.set()
            try:
                token = device.add_connection_status_changed(wake)
            except OSError:
                return  # Periodic readback still works for this device.
            devices[address] = (device, token)

    pending = {}
    try:
        while not stopping.is_set():
            changed.clear()
            connected = []
            for address in ordered:
                if address in pending and pending[address].done():
                    try:
                        pending.pop(address).result()
                    except (OSError, TimeoutError):
                        pass
                if address not in devices:
                    if address not in pending:
                        pending[address] = asyncio.create_task(attach(address))
                    continue
                try:
                    if int(devices[address][0].connection_status) == 1:
                        connected.append(address)
                except OSError:
                    release(address)
            address = connected[0] if connected else selected['address']
            current = (address, bool(connected))
            selected.update(address=address, connected=bool(connected))
            if current != previous:
                if address is not None:
                    messages.put({'kind': 'profile', 'address': address})
                messages.put({'kind': 'connection', 'connected': bool(connected)})
                record('headset_connection', connected=bool(connected), model=profiles.NAMES.get(PAIRED.get(address)))
                previous = current
            try:
                await asyncio.wait_for(changed.wait(), 2)
            except TimeoutError:
                pass
    finally:
        for task in pending.values():
            task.cancel()
        await asyncio.gather(*pending.values(), return_exceptions=True)
        for address in list(devices):
            release(address)


async def bluetooth_workers(messages,stopping):
    selected={'address':None,'connected':False}
    await asyncio.gather(scan(messages,stopping,selected),watch_connection(messages,stopping,selected))


class Popup:
    def __init__(self):
        self.frost = None
        self.active_menu = None
        self.position_file = DATA_ROOT / "headset-position.json"
        self.address = None
        self.control = None
        self.noise_state = None
        self.noise_busy = False
        self.noise_hint = ""
        self.thumb = None
        self.panel_hover = None
        self.slide_origin = None
        self.slide_timer = None
        self.headset_state = None
        self.headset_connected = False
        self.worn_mask = 0
        self.last_docked = None
        self.last_lid_report = None
        self.messages = PanelMessages()
        self.stopping = threading.Event()
        self.audio_label = ''
        self.signal_rssi = None
        self.signal_observed = None
        self.signal_stale = False
        self.audio_monitor = AudioMonitor(self.messages, PAIRED, self.stopping)
        self.root = tk.Tk()
        self.root.withdraw()
        self.root.title("vivo TWS 耳机弹窗")
        icon = ROOT / 'assets' / 'app-icon' / 'vivopopup.ico'
        if icon.exists():
            self.root.iconbitmap(str(icon))
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        self.root.configure(bg="#ff00fe")
        self.root.wm_attributes("-transparentcolor", "#ff00fe")
        self.canvas = tk.Canvas(self.root, width=344, height=WINDOW_HEIGHT, bg="#ff00fe", highlightthickness=0)
        self.canvas.pack()
        self.timer = None
        self.position_from_query = False
        self.position_observed = None
        self.cached_readings = set()
        self.battery_readings = {}
        self.battery_saved = 0
        self.next_battery_check = self.next_pose_check = 0
        self.battery_session = 0
        self.query_pending = False
        self.previous_readings = set()
        self.panel_height = WINDOW_HEIGHT
        self.work_area = None
        self.paint()
        self.position_batteries(self.player.pose)
        self.autostart = tk.BooleanVar(value=startup_enabled())
        self.worker = threading.Thread(target=lambda: asyncio.run(bluetooth_workers(self.messages, self.stopping)), daemon=True)

    def rounded(self, x1, y1, x2, y2, radius, color, outline=""):
        return self.canvas.create_polygon(x1+radius,y1,x2-radius,y1,x2,y1,x2,y1+radius,
            x2,y2-radius,x2,y2,x2-radius,y2,x1+radius,y2,x1,y2,x1,y2-radius,
            x1,y1+radius,x1,y1, smooth=True, fill=color, outline=outline)

    def paint(self):
        c = self.canvas
        self.panel = self.rounded(2, 2, 342, WINDOW_HEIGHT-2, 24, "#fcfcfc", "#dce2ec")
        self.heading = c.create_text(25, 28, anchor="w", text=profiles.name(), fill="#152337", font=("Segoe UI", 17, "bold"))
        c.create_text(317, 28, text="×", fill="#8691a2", font=("Segoe UI", 19))
        self.subtitle = c.create_text(25, 59, anchor="w", text="充电盒已打开", fill="#65748a", font=("Microsoft YaHei UI", 10))
        self.player = OfficialPlayer(self.root, c, lambda action: record(
            "official_animation_finished", reason=action["kind"], docked=action["docked"]))
        self.battery_items = {}
        for name, label, x in (("left", "左耳", 60), ("right", "右耳", 145), ("case", "充电盒", 260)):
            tag = f"battery_{name}"
            if name == 'case':
                # TWS 4 closed-case silhouette: domed upper corners, a broad
                # lid seam and a rounded bowl-shaped base, rather than a box.
                c.create_polygon(-31,-8, -23,-8, -20,-5, -19,0,
                    -19,7, -21,11, -25,14, -31,14, -37,14,
                    -41,11, -43,7, -43,0, -42,-5, -39,-8,
                    smooth=True, splinesteps=24, fill='#dedede', outline='', tags=(tag,))
                c.create_line(-42, 0, -20, 0, fill='#4b4b4b', width=1, tags=(tag,))
                c.create_oval(-32, 5, -30, 7, fill='#4b4b4b', outline='', tags=(tag,))
            else:
                c.create_oval(-42, -7, -20, 15, fill='#dedede', outline='', tags=(tag,))
                c.create_text(-31, 4, text='L' if name == 'left' else 'R',
                              fill='#4b4b4b', font=('Segoe UI', 11, 'bold'), tags=(tag,))
            number = c.create_text(-15, -3, anchor='w', text='—', fill='#152337',
                                   font=('Segoe UI', 12, 'bold'), tags=(tag,))
            track = c.create_line(-15, 12, 37, 12, fill='#dfe5ea', width=4,
                                  capstyle=tk.ROUND, tags=(tag,))
            bar = c.create_line(-15, 12, -15, 12, fill='#08c981', width=4,
                                capstyle=tk.ROUND, tags=(tag,), state='hidden')
            self.battery_items[name] = {"number": number, "bar": bar, "track": track,
                                        "label": label, "tag": tag, "x": 0, "y": 0, "value": None}
        self.player.on_pose = self.position_batteries
        self.footer = c.create_text(172, WINDOW_HEIGHT-18, text="深海蓝 · 点击关闭", fill="#718096", font=("Microsoft YaHei UI", 9))

    def load_battery(self):
        path = DATA_ROOT / f'battery-{self.address.hex()}.json'
        try:
            saved = json.loads(path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            saved = {}
        self.battery_readings = {
            name: entry for name, entry in (saved.items() if isinstance(saved, dict) else ())
            if name in self.battery_items and isinstance(entry, list) and len(entry) == 2
            and type(entry[0]) is int and 0 <= entry[0] <= 100
            and type(entry[1]) in (int, float) and 0 < entry[1] <= time.time()
        }
        self.cached_readings = set(self.battery_readings)
        self.battery_saved = 0
        self.refresh_battery()

    def receive_battery(self, values):
        now = time.time()
        changed = False
        received = False
        for name in self.battery_items:
            value = values.get(name)
            if value is None:
                continue
            received = True
            self.cached_readings.discard(name)
            changed |= self.battery_readings.get(name, [None])[0] != value
            self.battery_readings[name] = [value, now]
        if received and (changed or now - self.battery_saved >= 60):
            path = DATA_ROOT / f'battery-{self.address.hex()}.json'
            temp = path.with_suffix('.tmp')
            try:
                temp.write_text(json.dumps(self.battery_readings), encoding='utf-8')
                temp.replace(path)
            except OSError:
                pass
            self.battery_saved = now
        self.refresh_battery()

    def refresh_battery(self):
        self.previous_readings = self.stale_battery()
        self.update_battery({name: entry[0] for name, entry in self.battery_readings.items()})

    def stale_battery(self):
        now = time.time()
        return {name for name, (_, observed) in self.battery_readings.items()
                if name in self.cached_readings or now - observed > BATTERY_MAX_AGE}

    def update_battery(self, values):
        for name, item in self.battery_items.items():
            value = values.get(name)
            item["value"] = value
            amount = f"{value}%" if value is not None else "—"
            self.canvas.itemconfigure(item["number"], text=amount)
            self.canvas.itemconfigure(item["bar"],
                                      fill="#d58d38" if value is not None and value <= 20 else "#08c981")
        self.position_batteries(self.player.pose)

    def current_battery(self):
        return {name:item['value'] for name,item in self.battery_items.items()}

    def check_connected_status(self):
        if not self.headset_connected or self.control is None or profiles.active != 0xc0 or self.address is None:
            return
        now = time.monotonic()
        if self.query_pending or self.noise_busy or now < min(self.next_battery_check, self.next_pose_check):
            return
        # Fresh reports from both earbuds already supply the readings we need.
        # The closed case can be unreachable for the whole listening session.
        last_ear_update = min(self.battery_readings.get(side, [None, 0])[1]
                              for side in ('left', 'right'))
        remaining = BATTERY_QUERY_INTERVAL - (time.time() - last_ear_update)
        need_battery = remaining <= 0 and now >= self.next_battery_check
        need_pose = now >= self.next_pose_check
        if now >= self.next_battery_check:
            self.next_battery_check = now + (BATTERY_QUERY_INTERVAL if need_battery
                                             else min(remaining, BATTERY_QUERY_INTERVAL))
        if not need_battery and not need_pose:
            return
        if need_pose:
            self.next_pose_check = now + (15 if self.last_docked in (1, 2) else BATTERY_QUERY_INTERVAL)
        self.query_pending = True
        address, session = self.address, self.battery_session

        control = self.control

        def read():
            from classic_control import read_battery, read_position
            values = {}
            docked = None
            pose_started = now

            def query(exchange):
                nonlocal values, docked, pose_started
                if need_pose:
                    pose_started = time.monotonic()
                    try:
                        position = read_position(exchange)
                        docked = position & 3
                    except (OSError, ValueError) as exc:
                        record('pose_query_error', message=str(exc))
                    else:
                        self.messages.put(dict(kind='docked_report', address=address, session=session,
                                               docked=position, observed=pose_started))
                if need_battery:
                    try:
                        values = read_battery(exchange)
                    except (OSError, ValueError) as exc:
                        record('battery_query_error', message=str(exc))
            try:
                control.call(query)
            except (OSError, ValueError) as exc:
                record('status_query_error', message=str(exc))
            finally:
                self.messages.put(dict(kind='status_query', address=address, session=session,
                                       started=pose_started, values=values, docked=docked))

        threading.Thread(target=read, daemon=True).start()

    def request_noise(self, requested=None):
        if self.noise_busy or not self.headset_connected or profiles.active != 0xc0:
            return
        control = self.control
        if control is None:
            return
        address, session = self.address, self.battery_session
        self.noise_busy=True
        self.noise_hint='正在读取模式' if requested is None else '正在切换'
        self.draw_native()
        def work():
            from classic_control import read_mode
            try:
                mode=control.call(lambda channel: read_mode(channel, requested))
                record('noise_confirmed',mode=mode,requested=requested)
                hint='' if requested is None or requested==mode else '耳机未切换'
            except Exception as exc:
                mode=None
                hint='未收到确认 · 点击重试'
                record('noise_error',message=str(exc))
            self.messages.put(dict(kind='noise',address=address,session=session,mode=mode,hint=hint))
        threading.Thread(target=work,daemon=True).start()

    def close_control(self):
        if self.control is not None:
            self.control.close()
            self.control = None
        self.noise_busy = False

    def start_control(self):
        from classic_control import ControlSession
        address, session = self.address, self.battery_session

        def on_mode(mode):
            self.messages.put(dict(kind='mode_report', address=address, session=session, mode=mode))

        def on_docked(docked):
            self.messages.put(dict(kind='docked_report', address=address, session=session,
                                   observed=time.monotonic(), docked=docked))

        self.control = ControlSession(address, on_mode, on_docked)

    def apply_mode_report(self, action):
        if (not self.headset_connected or action['session'] != self.battery_session
                or action['address'] != self.address or self.noise_busy):
            return
        if self.noise_state != action['mode'] or self.noise_hint:
            self.noise_state = action['mode']
            self.noise_hint = ''
            self.draw_native()
            record('headset_mode', mode=self.noise_state)

    def toggle_startup(self):
        set_startup(self.autostart.get())

    def reveal(self):
        if self.frost:
            from panel_position import position
            self.frost.show(*position(self.position_file,self.frost.width,self.frost.height))
            self.draw_native()

    def moved(self,x,y):
        from panel_position import position,save
        point=position(self.position_file,self.frost.width,self.frost.height,(x,y))
        self.frost.move(*point)
        save(self.position_file,point)

    def panel_click(self,x,y):
        if x>=289 and y<50:
            px,py=self.frost.position
            self.context_menu(px+self.frost.width-228,py+42)

    def hover_panel(self, x, y):
        from frosted_window import slider_position
        target = None
        if x >= 289 and 0 <= y < 50:
            target = 'menu'
        elif self.headset_connected and self.frost.slide_region(x, y):
            target = int(slider_position(x) + .5)
        if target != self.panel_hover:
            self.panel_hover = target
            self.draw_native()

    def cancel_slide(self):
        if self.slide_timer is not None:
            self.root.after_cancel(self.slide_timer)
            self.slide_timer=None
        self.slide_origin=None
        self.thumb=None

    def slide(self, phase, x):
        from frosted_window import MODES,slider_position
        if self.noise_busy or not self.headset_connected or profiles.active!=0xc0:
            return
        pos=slider_position(x)
        if phase=='start':
            self.cancel_slide()
            self.slide_origin=x
            return
        if phase=='cancel':
            self.cancel_slide()
            self.draw_native()
            return
        if self.slide_origin is None:
            return
        if phase=='move':
            if abs(x-self.slide_origin)>=3 or self.thumb is not None:
                self.thumb=pos
                self.draw_native()
            return
        self.slide_origin=None
        target=int(pos+.5)
        start=self.thumb
        if start is None:
            start=next((i for i,(code,_) in enumerate(MODES) if code==self.noise_state),target)
        started=time.monotonic()
        def tick():
            t=min(1.,(time.monotonic()-started)/.15)
            self.thumb=target+(start-target)*(1-t)**3
            self.draw_native()
            if t<1:
                self.slide_timer=self.root.after(16,tick)
            else:
                self.slide_timer=None
                if self.noise_state!=MODES[target][0]:
                    self.request_noise(MODES[target][0])
                else:
                    self.thumb=None
        tick()

    def context_menu(self,x,y):
        from modern_menu import ModernMenu
        if self.active_menu: self.active_menu.close()
        def startup():
            self.autostart.set(not self.autostart.get())
            self.toggle_startup()
        self.autostart.set(startup_enabled())
        self.active_menu=ModernMenu(self.root,[
            ('开机自启动',startup,'startup'),None,
            ('退出耳机窗口',self.quit,'exit')],x,y,checked=self.autostart.get)

    def update_signal(self, rssi, observed):
        if not valid_rssi(rssi) or (self.signal_observed is not None and observed < self.signal_observed):
            return
        self.signal_rssi = rssi
        self.signal_observed = observed
        self.signal_stale = False

    def age_signal(self, now):
        if self.signal_observed is None:
            return
        age = now - self.signal_observed
        if age >= SIGNAL_EXPIRES_AFTER:
            self.signal_observed = self.signal_rssi = None
            self.signal_stale = False
        elif age >= SIGNAL_STALE_AFTER and not self.signal_stale:
            self.signal_stale = True
        else:
            return
        self.draw_native()

    def draw_native(self):
        if self.frost:
            from frosted_window import render_content
            removed = {0: '双耳已取出', 1: '右耳已取出', 2: '左耳已取出'}
            state={'closed':removed.get(self.last_docked, '充电盒已合上'),'open':'充电盒已打开','docked':'双耳已入盒',
                   'undocked':removed.get(self.last_docked, '耳机已取出')}
            nearby = self.position_observed is not None and not self.position_from_query and self.headset_state in state
            if self.headset_connected:
                subtitle = self.noise_hint or state.get(self.headset_state, '已连接')
            elif nearby:
                subtitle = state[self.headset_state]
            else:
                subtitle = '等待耳机信号'
            if self.headset_connected and self.worn_mask and not self.noise_hint:
                subtitle = {1: '左耳已佩戴', 2: '右耳已佩戴', 3: '双耳已佩戴'}[self.worn_mask]
            self.frost.draw_image(render_content(self.player.pose,self.current_battery(),subtitle,
                True,not self.frost.theme[1],self.headset_connected,self.noise_state,self.address is not None,self.thumb,
                previous_readings=self.previous_readings, nearby=nearby, audio_label=self.audio_label,
                signal_rssi=self.signal_rssi, signal_stale=self.signal_stale, hover=self.panel_hover))

    def is_visible(self):
        return self.frost.visible if self.frost else self.root.state() == 'normal'

    def position_batteries(self, pose):
        layout = motion_layout(pose)
        height = layout['height']
        if height != self.panel_height:
            self.panel_height = height
            self.canvas.configure(height=height)
            # Move the existing panel's bottom vertices without covering text.
            self.canvas.coords(self.panel, 26,2,318,2,342,2,342,26,
                342,height-26,342,height-2,318,height-2,26,height-2,
                2,height-2,2,height-26,2,26,2,2)
            self.canvas.coords(self.footer, 172, height-18)
        for name, item in self.battery_items.items():
            x, y = layout['batteries'][name]
            self.canvas.move(item['tag'], x-item['x'], y-item['y'])
            item['x'], item['y'] = x, y
            self.canvas.itemconfigure(item['tag'], state='normal')
            self.canvas.coords(item["bar"], x-15, y+12,
                               x-15+52*(item["value"] or 0)/100, y+12)
            if not item['value']:
                self.canvas.itemconfigure(item['bar'], state='hidden')
        if self.frost and self.frost.visible:
            self.draw_native()

    def play_known_pose(self):
        if self.headset_state is None:
            return
        kind='close' if self.headset_state=='closed' and self.last_docked==3 else 'open'
        self.player.play({'kind':kind,'docked':self.last_docked})

    def schedule_pose_check(self, docked, observed):
        if docked in (1, 2):
            if self.headset_state is None or docked != self.last_docked:
                self.next_pose_check = observed + 2
        else:
            self.next_pose_check = observed + BATTERY_QUERY_INTERVAL

    def apply_docked_report(self, position, started):
        if position is None or (self.position_observed is not None and self.position_observed > started):
            return
        docked = position & 3
        worn = position >> 2
        wear_changed = self.worn_mask != worn
        self.worn_mask = worn
        self.position_observed = started
        self.schedule_pose_check(docked, self.position_observed)
        self.position_from_query = True
        if self.headset_state is not None and self.last_docked == docked:
            if wear_changed:
                self.draw_native()
            return
        self.headset_state = 'docked' if docked == 3 else 'undocked'
        self.last_docked = docked
        self.play_known_pose()
        self.draw_native()

    def preview_case_connection(self, connected):
        # A link change is only a visual hint. Never assign a measured lid state
        # from it, and let a recent lid advertisement take precedence.
        if profiles.active != 0xc0 or self.last_docked != 3:
            return
        if self.last_lid_report is not None and time.monotonic() - self.last_lid_report < 1:
            return
        self.headset_state = None
        kind = 'open' if connected else 'close'
        self.player.play({'kind': kind, 'docked': 3})
        record('case_connection_preview', reason=kind)

    def close_case(self):
        self.player.play({'kind':'close','docked':3})

    def show(self,action):
        self.player.play(action)
        record('headset_animation',reason=action['kind'],docked=action['docked'])

    def poll(self):
        if STOP.exists():
            self.quit()
            return
        if SHOW_REQUEST.exists():
            SHOW_REQUEST.unlink(missing_ok=True)
            self.reveal()
        if self.frost:
            self.frost.drain_events()
        self.drain_messages()
        if self.stopping.is_set():
            return
        self.age_signal(time.monotonic())
        if self.position_observed is not None and time.monotonic() - self.position_observed > BATTERY_MAX_AGE:
            if not self.headset_connected:
                self.headset_state=None
                self.player.cancel()
                self.player.display('full',0)
                self.position_observed = None
                self.draw_native()
        if self.stale_battery() != self.previous_readings:
            self.refresh_battery()
        self.check_connected_status()
        self.root.after(20, self.poll)

    def drain_messages(self, event=None):
        while not self.messages.empty():
            action = self.messages.get_nowait()
            if action['kind'] in ('open', 'removed', 'returned', 'close'):
                if action['address'] != self.address or action['docked'] != self.last_docked:
                    continue
            if action["kind"] in ("open", "removed"):
                self.show(action)
            elif action["kind"] == "returned" and self.is_visible():
                self.show(action)
            elif action["kind"] == "close":
                self.close_case()
            elif action["kind"] == "battery":
                if action['address'] != self.address:
                    continue
                self.update_signal(action.get('rssi'), action['observed'])
                if self.position_observed is not None and action['observed'] < self.position_observed:
                    self.receive_battery(action["values"])
                    continue
                lid_changed = (action['docked'] == 3 and self.headset_state != action['state']
                               and action['state'] in ('open', 'closed'))
                first_state = (lid_changed or self.headset_state is None or
                               (self.position_from_query and (self.last_docked != action['docked']
                                or self.headset_state != action['state'])))
                if action['state'] in ('open', 'closed'):
                    self.last_lid_report = action['observed']
                self.position_from_query = False
                self.schedule_pose_check(action['docked'], action['observed'])
                self.position_observed = action['observed']
                self.headset_state = action['state']
                self.last_docked = action['docked']
                self.worn_mask &= ~self.last_docked
                if first_state:
                    self.play_known_pose()
                self.receive_battery(action["values"])
            elif action['kind'] == 'status_query':
                self.query_pending = False
                if (self.headset_connected and action['session'] == self.battery_session
                        and action['address'] == self.address):
                    if action['values']:
                        self.receive_battery(action['values'])
                    if action['docked'] is None and self.headset_state is None:
                        self.next_pose_check = min(self.next_pose_check, time.monotonic() + 2)
                    record('status_query', values=action['values'], docked=action['docked'])
            elif action['kind']=='profile':
                if self.address != action['address']:
                    self.cancel_slide()
                    self.close_control()
                    self.audio_label = ''
                    self.signal_observed = self.signal_rssi = None
                    self.signal_stale = False
                    self.audio_monitor.select(None, self.battery_session)
                    self.address=action['address']
                    self.battery_session += 1
                    self.next_battery_check = self.next_pose_check = 0
                    profiles.active=PAIRED[self.address]
                    self.player.cancel()
                    self.player.display('full',0)
                    self.canvas.itemconfigure(self.heading,text=profiles.name())
                    self.canvas.itemconfigure(self.footer,text=profiles.footer())
                    self.headset_state=None
                    self.noise_state=None
                    self.noise_busy=False
                    self.noise_hint=''
                    self.worn_mask=0
                    self.last_docked=None
                    self.last_lid_report=None
                    self.position_from_query = False
                    self.position_observed = None
                    self.load_battery()
                    self.draw_native()
            elif action['kind']=='docked_report':
                if (self.headset_connected and action['session'] == self.battery_session
                        and action['address'] == self.address):
                    self.apply_docked_report(action['docked'], action['observed'])
            elif action['kind']=='mode_report':
                self.apply_mode_report(action)
            elif action['kind']=='noise':
                if action['address']==self.address and action['session']==self.battery_session:
                    self.noise_busy=False
                    self.cancel_slide()
                    if self.headset_connected:
                        self.noise_state=action['mode']
                        self.noise_hint=action['hint']
                        self.draw_native()
            elif action['kind'] == 'audio_error':
                record('audio_monitor_error', code=action['code'])
            elif action['kind'] == 'audio_profile':
                if (self.headset_connected and self.address == action['address']
                        and self.battery_session == action['session']):
                    self.audio_label = action['label']
                    record('audio_profile', model=profiles.name(), profile=self.audio_label)
                    self.draw_native()
            elif action['kind']=='connection':
                self.close_control()
                self.battery_session += 1
                self.next_battery_check = self.next_pose_check = 0
                was_connected = self.headset_connected
                self.headset_connected=action['connected']
                self.audio_label = ''
                self.audio_monitor.select(self.address if self.headset_connected else None,
                                          self.battery_session)
                if was_connected != self.headset_connected:
                    self.preview_case_connection(self.headset_connected)
                self.draw_native()
                if action['connected'] and profiles.active==0xc0:
                    self.start_control()
                if not action['connected']:
                    self.worn_mask = 0
                    if self.position_from_query:
                        self.position_from_query = False
                        self.position_observed = None
                        self.headset_state = None
                        if self.last_docked != 3:
                            self.player.cancel()
                            self.player.display('full',0)
                    self.cancel_slide()
                    self.noise_state=None
                    self.noise_hint=''
                    self.draw_native()
            elif action["kind"] == "quit":
                self.quit()
                return

    def quit(self):
        self.player.cancel()
        self.cancel_slide()
        self.messages.wake = None
        self.stopping.set()
        self.close_control()
        STATUS.write_text(json.dumps({"running": False}), encoding="utf-8")
        record("stopped")
        if self.active_menu:
            self.active_menu.close()
        if self.frost:
            self.frost.destroy()
            self.frost=None
        self.root.destroy()

    def run(self):
        from frosted_window import FrostedWindow
        if 0xc0 in PAIRED.values():
            profiles.active=0xc0
        self.frost=FrostedWindow(self.quit,self.context_menu,title='vivo 耳机窗口',force_dark=True,alpha_panel=True)
        self.player.native_only=True
        self.frost.set_topmost(False)
        from frosted_window import TRACK
        self.frost.on_slide=self.slide
        self.frost.slide_region=lambda x,y: profiles.active==0xc0 and TRACK[0]<=x<=TRACK[2] and TRACK[1]<=y<=TRACK[3]
        self.frost.on_click=self.panel_click
        self.frost.on_drag=self.moved
        self.frost.on_hover=self.hover_panel
        self.frost.drag_region=lambda x,y: y<TRACK[1] and not (x>=289 and y<50)
        self.reveal()
        record('headset_panel_ready',position=self.frost.position)
        self.root.bind('<<HeadsetReport>>', self.drain_messages)
        self.messages.wake = lambda: self.root.event_generate('<<HeadsetReport>>', when='tail')
        self.audio_monitor.start()
        self.root.after(0, self.worker.start)
        self.root.after(20, self.poll)
        try:
            self.root.mainloop()
        finally:
            self.stopping.set()
            self.audio_monitor.join()


def main():
    if '--stop' in sys.argv:
        return stop_running(STOP)
    if '--clear-notifications' in sys.argv:
        from notification_card import clear_notifications
        clear_notifications()
        return 0
    if '--startup-on' in sys.argv or '--startup-off' in sys.argv:
        enabled = '--startup-on' in sys.argv
        set_startup(enabled)
        if '--quiet' not in sys.argv:
            ctypes.windll.user32.MessageBoxW(None,
                '已开启开机自启动。' if enabled else '已关闭开机自启动。',
                'vivo TWS 4 开盖弹窗', 0x40)
        return 0
    if '--self-test' in sys.argv:
        # Exercise bundled Tk/Pillow and all artwork without showing a window.
        output = pathlib.Path(sys.argv[sys.argv.index('--self-test') + 1])
        from official_player import ASSETS, asset
        from bleak.backends.winrt.scanner import BleakScannerWinRT
        app = Popup()
        try:
            for path in ASSETS.glob('*.png'):
                asset(path.name)
            for pose in ((0, 0, 0), (0.5, 0, 0), (1, 0, 0), (1, 1, 0), (1, 0, 1), (1, 1, 1)):
                app.player.pose = pose
                app.player.draw()
                app.root.update_idletasks()
            from frosted_window import render_content
            from frosted_window import FrostedWindow
            from winrt.windows.ui.notifications import NotificationData
            from winrt.windows.data.xml.dom import XmlDocument
            native=FrostedWindow(lambda:None,lambda *_:None,title='耳机窗口自检',force_dark=True,alpha_panel=True)
            try:
                for model in profiles.NAMES:
                    profiles.active=model
                    native.draw_image(render_content((1,1,1),{},'已连接',True,not native.acrylic,
                                                     signal_rssi=-54, audio_label='A2DP · AAC'))
                app.root.update_idletasks()
            finally:
                native.destroy()
            assert (ROOT/'assets'/'app-icon'/'vivopopup.png').is_file()
            if FROZEN:
                audio_library()
            output.write_text(json.dumps({'ok': True, 'frozen': FROZEN, 'audio_module': FROZEN,
                'headset_panel_render': True, 'notification_dependencies': True,
                'assets': len(list(ASSETS.glob('*.png'))), 'data_directory': str(DATA_ROOT),
                'startup_enabled': startup_enabled(), 'bluetooth_backend': BleakScannerWinRT.__name__}),
                encoding='utf-8')
        finally:
            app.player.cancel()
            app.root.destroy()
        return 0
    kernel = ctypes.windll.kernel32
    kernel.CreateMutexW.restype = ctypes.c_void_p
    kernel.CloseHandle.argtypes = [ctypes.c_void_p]
    mutex = kernel.CreateMutexW(None, False, MUTEX_NAME)
    if not mutex:
        raise ctypes.WinError()
    if kernel.GetLastError() == 183:
        SHOW_REQUEST.touch()
        kernel.CloseHandle(mutex)
        return 0
    STOP.unlink(missing_ok=True)
    SHOW_REQUEST.unlink(missing_ok=True)
    try:
        Popup().run()
    finally:
        kernel.CloseHandle(mutex)
    return 0


if __name__ == "__main__":
    sys.exit(main())
