"""A single silent, data-bound Windows Notification Center battery card."""
import ctypes
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
import time
import winreg
import queue
import threading
from xml.sax.saxutils import escape, quoteattr

APP_ID = 'VivoPopup.TWS4'
ACTIVATOR_ID = '{B464241B-F868-4235-969C-E45C6A75F715}'
TAG = 'battery'
GROUP = 'headset'


def register_identity(root):
    """Desktop identity and protocol activation; never changes OS preferences."""
    icon = root / 'assets' / 'app-icon' / 'vivopopup.png'
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, rf'Software\Classes\AppUserModelId\{APP_ID}') as key:
        for name, value in {'DisplayName': 'vivo TWS 耳机', 'IconUri': str(icon),
                            'CustomActivator': ACTIVATOR_ID}.items():
            winreg.SetValueEx(key, name, 0, winreg.REG_SZ, value)
    executable = Path(sys.executable)
    if getattr(sys, 'frozen', False):
        command = f'"{executable}" --show-panel "%1"'
    else:
        pythonw = executable.with_name('pythonw.exe')
        command = f'"{pythonw}" "{root / "popup.py"}" --show-panel "%1"'
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, r'Software\Classes\vivopopup') as key:
        winreg.SetValueEx(key, '', 0, winreg.REG_SZ, 'URL:VivoPopup')
        winreg.SetValueEx(key, 'URL Protocol', 0, winreg.REG_SZ, '')
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, r'Software\Classes\vivopopup\shell\open\command') as key:
        winreg.SetValueEx(key, '', 0, winreg.REG_SZ, command)
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)


def battery_line(values):
    def number(key):
        value = values.get(key)
        return f'{value}%' if isinstance(value, int) and 0 <= value <= 100 else '—'
    return f'左耳 {number("left")}    右耳 {number("right")}    充电盒 {number("case")}'


def toast_xml(icon):
    return ('<toast activationType="protocol" launch="vivopopup://show">'
            '<visual><binding template="ToastGeneric">'
            '<text>{model}</text><text>{battery}</text><text>{status}</text>'
            f'<image placement="appLogoOverride" src={quoteattr(icon.as_uri())}/>'
            '</binding></visual><audio silent="true"/></toast>')


class BatteryNotification:
    def __init__(self, root, log):
        self.root, self.log = root, log
        self.notifier = None
        self.last_content = None
        self.last_attempt = -60.0
        self.present = False
        self.dismissed = False
        self.failed_token = None
        self.toast = None

    def start(self,show_initial=True):
        try:
            from winrt.windows.ui.notifications import ToastNotificationManager
            register_identity(self.root)
            self.notifier = ToastNotificationManager.create_toast_notifier_with_id(APP_ID)
            self.log('notification_ready')
            if show_initial:self.publish({}, '正在监听耳机 · 等待电量广播', force=True)
        except Exception as exc:
            self.log('notification_error', message=str(exc))

    def publish(self, values, status, force=False):
        if self.notifier is None or (self.dismissed and not force):
            return
        from headset_profiles import name
        content = (battery_line(values), status, name())
        if content == self.last_content and not force:
            return
        now = time.monotonic()
        # A disabled/broken notification service must not flood logs or the UI loop.
        if not force and self.last_content is None and now-self.last_attempt < 30:
            return
        self.last_attempt = now
        try:
            from winrt.windows.data.xml.dom import XmlDocument
            from winrt.windows.ui.notifications import NotificationData, ToastNotification
            data = NotificationData()
            data.sequence_number = 0  # Latest update wins across app restarts.
            data.values['battery'], data.values['status'], data.values['model'] = content
            if self.present and not force:
                result = self.notifier.update_with_tag_and_group(data, TAG, GROUP)
                if int(result) == 2:  # NOTIFICATION_NOT_FOUND: respect manual dismissal.
                    self.dismissed = True
                    self.present = False
                    self.log('notification_dismissed')
                    return
                if int(result) != 0:
                    raise RuntimeError(f'Windows notification update result: {result}')
            else:
                document = XmlDocument()
                document.load_xml(toast_xml(self.root / 'assets' / 'app-icon' / 'vivopopup.png'))
                toast = ToastNotification(document)
                toast.tag, toast.group = TAG, GROUP
                toast.data = data
                toast.suppress_popup = True
                toast.expires_on_reboot = True
                toast.expiration_time = datetime.now(timezone.utc) + timedelta(days=7)
                self.failed_token = toast.add_failed(lambda _, args: self.log(
                    'notification_failed', error=int(args.error_code)))
                self.toast = toast  # Keep the callback and notification alive.
                self.notifier.show(toast)
                self.present, self.dismissed = True, False
                self.log('notification_card_shown')
            self.last_content = content
        except Exception as exc:
            self.last_content = None
            self.log('notification_error', message=str(exc))

    def close(self):
        if self.present:
            self.publish({}, '程序已退出 · 电量待更新')


def clear_notifications():
    from winrt.windows.ui.notifications import ToastNotificationManager
    ToastNotificationManager.history.clear_with_id(APP_ID)


class AsyncBatteryNotification:
    """Keep WinRT/COM notification calls off the Tk UI thread."""
    def __init__(self,root,log):
        self.root,self.log=root,log
        self.queue=queue.Queue()
        self.thread=threading.Thread(target=self.work,daemon=True)

    def start(self):
        self.thread.start()

    def work(self):
        card=BatteryNotification(self.root,self.log)
        card.start(show_initial=False)
        while True:
            command=self.queue.get()
            if command is None:
                card.close()
                return
            if command=='clear':
                try:
                    clear_notifications()
                    card.present=False;card.dismissed=False;card.last_content=None
                except Exception as exc:self.log('notification_error',message=str(exc))
                continue
            values,status,force=command
            card.publish(values,status,force)

    def publish(self,values,status,force=False):
        self.queue.put((values.copy(),status,force))

    def close(self):
        self.queue.put(None)
        self.thread.join(timeout=2)

    def clear(self):
        self.queue.put('clear')
