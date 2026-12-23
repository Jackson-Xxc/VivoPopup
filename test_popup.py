import unittest
from unittest.mock import patch
from popup import PAIRED, LidTrigger, Popup, DISPLAY_MS, parse_battery


class AudioProtocolTests(unittest.TestCase):
    def test_active_stream_and_idle_labels(self):
        from audio_protocol import Stream
        stream = Stream()
        self.assertEqual(stream.label(0), '')
        self.assertEqual(stream.label(3), 'A2DP · 待播放')
        stream.report(10, 1, 2, 0, 0)
        self.assertEqual(stream.label(7), 'A2DP · 立体声')
        stream.report(11, 2, 0, 0, 0)
        self.assertEqual(stream.label(7), 'A2DP · AAC')
        self.assertEqual(stream.label(15), 'HFP · 通话')
        stream.report(12, 3, 0, 0, 0)
        stream.report(8, 3, 2, 0, 0)
        self.assertEqual(stream.label(7), 'A2DP · SBC')
        stream.report(13, 3, 255, 777, 42)
        self.assertEqual(stream.label(7), 'A2DP · 立体声')

    def test_audio_events_are_scoped_to_the_current_connection(self):
        from audio_protocol import AudioMonitor
        import queue
        from unittest.mock import Mock
        address = bytes.fromhex('020000000002')
        device = int.from_bytes(address, 'big')
        reports, messages = queue.SimpleQueue(), queue.SimpleQueue()
        stopping, library = Mock(), Mock()
        library.audio_status.return_value = 7
        monitor = AudioMonitor(messages, [address], stopping)
        monitor.select(address, 1)
        reports.put((device, 1, 3, 2, 0, 0))
        stopping.is_set.side_effect = [False, False, True]
        def reconnect(_):
            monitor.select(None, 2)
            monitor.select(address, 3)
            reports.put((device, 2, 3, 0, 0, 0))
        stopping.wait.side_effect = reconnect
        monitor.monitor(library, reports)
        self.assertEqual(messages.get_nowait()['label'], 'A2DP · AAC')
        latest = messages.get_nowait()
        self.assertEqual((latest['session'], latest['label']), (3, 'A2DP · 立体声'))


def packet(flags):
    # Synthetic TWS 4 payload with a locally administered test address.
    value = bytearray.fromhex('08010200000000011361353500797f000000')
    value[8] = flags
    return bytes(value)


@patch.dict(PAIRED, {bytes.fromhex('020000000001'): 0x79}, clear=True)
class TriggerTests(unittest.TestCase):
    def test_open_then_remove_each_earbud(self):
        trigger = LidTrigger()
        trigger.update(packet(0x17), 0)
        self.assertEqual(trigger.update(packet(0x13), 10)['kind'], 'open')
        self.assertIsNone(trigger.update(packet(0x12), 15))
        self.assertIsNone(trigger.tick(15.1))
        self.assertEqual(trigger.tick(15.25), {'kind': 'removed', 'docked': 2})
        self.assertIsNone(trigger.update(packet(0x12), 18))
        self.assertIsNone(trigger.tick(19))
        trigger.update(packet(0x10), 20)
        self.assertEqual(trigger.tick(21.1), {'kind': 'removed', 'docked': 0})
        self.assertIsNone(trigger.tick(22))

    def test_transient_radio_state_does_not_show_removal(self):
        trigger = LidTrigger()
        trigger.update(packet(0x13), 0)
        trigger.update(packet(0x12), 1)
        trigger.update(packet(0x13), 1.1)
        self.assertIsNone(trigger.tick(3))

    def test_opening_fluctuation_keeps_short_grace_period(self):
        trigger = LidTrigger()
        trigger.update(packet(0x17), 0)
        trigger.update(packet(0x13), 1)
        trigger.update(packet(0x12), 1.05)
        self.assertIsNone(trigger.tick(1.30))
        trigger.update(packet(0x13), 1.4)
        self.assertIsNone(trigger.tick(1.6))

    def test_putting_back_cancels_pending_removal(self):
        trigger = LidTrigger()
        trigger.update(packet(0x13), 0)
        trigger.update(packet(0x12), 1)
        self.assertEqual(trigger.update(packet(0x13), 1.4)['kind'], 'returned')
        trigger.update(packet(0x17), 1.5)
        self.assertIsNone(trigger.tick(3))

    def test_starting_with_removed_earbuds_does_not_popup(self):
        trigger = LidTrigger()
        self.assertIsNone(trigger.update(packet(0x10), 0))
        self.assertIsNone(trigger.tick(10))

    def test_close_empty_case_does_not_hide_removed_popup(self):
        trigger = LidTrigger()
        trigger.update(packet(0x10), 0)
        self.assertIsNone(trigger.update(packet(0x14), 2))

    def test_ignore_unrelated_packets(self):
        trigger = LidTrigger()
        trigger.update(packet(0x13), 0)
        foreign = bytearray(packet(0x10))
        foreign[2] = 0xAA
        self.assertIsNone(trigger.update(bytes(foreign), 2))
        self.assertIsNone(trigger.update(b'\x08\xfe', 3))
        self.assertIsNone(trigger.tick(5))

    def test_tws5_v2_extended_model_and_battery(self):
        from unittest.mock import patch
        from popup import classify, PAIRED
        sample=bytes.fromhex('0802020000000002135c5b5904ff7f00c100')
        with patch.dict(PAIRED,{sample[2:8]:0xc0}):
            self.assertEqual(classify(sample),'open')
            self.assertEqual(parse_battery(sample),{'left':89,'right':91,'case':92})
            self.assertIsNone(classify(sample[:-2]))
            self.assertIsNone(classify(sample[:-2]+bytes((255,255))))

    def test_battery_fields_and_invalid_values(self):
        # Native vivo TwsParserV1 defines case/right/left at offsets 9/10/11.
        data = bytearray(packet(0x13))
        data[9:12] = bytes([86, 72, 93])
        self.assertEqual(parse_battery(data), {'left': 93, 'right': 72, 'case': 86})
        data[9:12] = bytes([255, 0, 101])
        self.assertEqual(parse_battery(data), {'left': None, 'right': 0, 'case': None})
        self.assertIsNone(parse_battery(b'\x08\x01'))

    def test_case_stays_visible_and_other_ear_stays_docked(self):
        from official_player import render_pose, motion_layout
        for pose in [(1,0,0), (1,.25,0), (1,.5,0), (1,1,0), (1,1,1)]:
            layout = motion_layout(pose)
            x,y,scale = layout['case']
            self.assertGreaterEqual(x, 0)
            self.assertLessEqual(x+round(134*scale), 312)
            self.assertLessEqual(y+round(114*scale), 160)
            picture = render_pose(pose)
            self.assertEqual(picture.size, (312,160))
            self.assertLess(max(picture.getpixel((x+round(67*scale), y+round(75*scale)))[:3]), 180)
            for ex,ey,ew,eh in layout['ears'].values():
                self.assertGreaterEqual(ex, 0)
                self.assertGreaterEqual(ey, 0)
                self.assertLessEqual(ex+ew, 312)
                self.assertLessEqual(ey+eh, 160)
        one = motion_layout((1,1,0))
        x,y,scale = one['case']
        self.assertAlmostEqual((one['ears']['right'][0]-x)/scale, 67, delta=1)
        self.assertAlmostEqual((one['ears']['right'][1]-y)/scale, 6, delta=1)
        both = motion_layout((1,1,1))
        self.assertEqual(both['ears']['left'][1], both['ears']['right'][1])
        self.assertLess(both['ears']['left'][0]+54, both['ears']['right'][0])
        self.assertLess(both['ears']['right'][0]+54, both['case'][0])

    def test_tws5_side_by_side_and_remaining_ear(self):
        from official_player import render_tws5,tws5_layer
        rest=tws5_layer('frame-51')
        self.assertEqual(render_tws5((1,0,0),True).tobytes(),rest.tobytes())
        for left,right in ((1,0),(0,1),(1,1)):
            frame=render_tws5((1,left,right),True)
            # The complete lower case is on the right and never disappears.
            self.assertEqual(frame.crop((188,83,278,115)).tobytes(),rest.crop((110,83,200,115)).tobytes())
            for amount,column in ((left,(18,30,74,125)),(right,(89,25,149,125))):
                self.assertEqual(bool(frame.crop(column).getbbox()),bool(amount))
            if not right:
                self.assertEqual(frame.crop((239,55,273,75)).tobytes(),rest.crop((161,55,195,75)).tobytes())

    def test_tws5_lid_center_stays_intact_during_one_ear_lift(self):
        from official_player import render_tws5,tws5_layer
        rim=(150,37,162,48)
        expected=tws5_layer('frame-51').crop(rim).tobytes()
        for amount in (.08,.2,.34,.41,.42,.421):
            for ears in ((amount,0),(0,amount)):
                self.assertEqual(render_tws5((1,*ears),True).crop(rim).tobytes(),expected)

    def test_compact_layout_and_fixed_battery_row(self):
        from official_player import motion_layout
        start = motion_layout((1, 0, 0))
        middle = motion_layout((1, .25, 0))
        end = motion_layout((1, 1, 1))
        self.assertEqual(start['height'], 306)
        self.assertEqual(end['height'], 306)
        # In screen coordinates the case stays fixed while the panel expands.
        self.assertEqual(start['batteries']['case'][1]-start['height'],
                         middle['batteries']['case'][1]-middle['height'])
        for name in ('left', 'right', 'case'):
            for layout in (middle, end):
                self.assertEqual(layout['batteries'][name][1]-layout['height'],
                                 start['batteries'][name][1]-start['height'])
                self.assertEqual(layout['batteries'][name][0], start['batteries'][name][0])
        self.assertEqual([end['batteries'][n][0] for n in ('left','right','case')], [60,145,260])
        # No late position jump around the old 95% threshold.
        a, b = motion_layout((1, .94, 0)), motion_layout((1, .96, 0))
        self.assertLess(abs(a['batteries']['left'][1]-b['batteries']['left'][1]), 8)

    def test_battery_query_skips_fresh_earbuds_and_stops_when_disconnected(self):
        panel = Popup.__new__(Popup)
        panel.address = bytes.fromhex('020000000002')
        panel.headset_connected = True
        panel.noise_busy = panel.query_pending = False
        panel.control = object()
        panel.last_docked = 0
        panel.next_pose_check = 580
        panel.position_observed = 490
        panel.next_battery_check = panel.battery_session = 0
        panel.battery_readings = {'left': [60, 990], 'right': [63, 990]}
        with patch('popup.profiles.active', 0xc0), patch('popup.threading.Thread') as thread:
            with patch('popup.time.time', return_value=1000), patch('popup.time.monotonic', return_value=500):
                panel.check_connected_status()
                thread.assert_not_called()
                self.assertEqual(panel.next_battery_check, 580)
            with patch('popup.time.time', return_value=1080), patch('popup.time.monotonic', return_value=580):
                panel.check_connected_status()
                panel.check_connected_status()
                thread.return_value.start.assert_called_once()
            panel.query_pending = panel.headset_connected = False
            panel.next_battery_check = 0
            panel.check_connected_status()
            thread.return_value.start.assert_called_once()

    def test_external_mode_reports_share_stream_with_battery_query(self):
        import socket
        from unittest.mock import Mock
        from classic_control import Channel
        panel = Popup.__new__(Popup)
        panel.headset_connected = True
        panel.address = b'test'
        panel.battery_session = 1
        panel.noise_state = 2
        panel.noise_hint = ''
        panel.noise_busy = False
        panel.draw_native = Mock()
        def notify(mode):
            panel.apply_mode_report(dict(address=b'test', session=1, mode=mode))
        client, peer = socket.socketpair()
        with client, peer, patch('popup.record'):
            channel = Channel(client, notify)
            peer.sendall(bytes.fromhex('ff030002001b82300000 ff040004001b820700403fff'))
            self.assertEqual(channel(27, 0x0207, version=4), bytes.fromhex('403fff'))
            self.assertEqual(panel.noise_state, 0)
            self.assertEqual(peer.recv(1024), bytes.fromhex('ff040000001b0207'))
            peer.sendall(bytes.fromhex('ff030002001b82300001'))
            channel.notify(channel.frame(1))
            self.assertEqual(panel.noise_state, 1)
            panel.battery_session += 1
            notify(2)
            self.assertEqual(panel.noise_state, 1)

    def test_query_recovers_both_earbuds_out_and_respects_newer_advertisement(self):
        from unittest.mock import Mock
        from classic_control import read_docked
        panel = Popup.__new__(Popup)
        panel.worn_mask = 0
        panel.position_observed = panel.headset_state = None
        panel.last_docked = 3
        panel.player = Mock()
        panel.draw_native = Mock()
        exchange = Mock(return_value=bytes([12]))
        with patch('popup.time.monotonic', return_value=110):
            panel.apply_docked_report(read_docked(exchange), 100)
            panel.player.play.assert_called_once_with({'kind': 'open', 'docked': 0})
            self.assertEqual(panel.headset_state, 'undocked')
            panel.apply_docked_report(3, 99)
            self.assertEqual(panel.last_docked, 0)
            for flags, expected in [(1, 1), (2, 2), (3, 3)]:
                exchange.return_value = bytes([flags])
                self.assertEqual(read_docked(exchange), expected)

    def test_second_ear_report_interrupts_single_ear_animation(self):
        from unittest.mock import Mock
        from classic_control import Channel
        panel = Popup()
        try:
            panel.apply_docked_report(1, 100)
            self.assertEqual(panel.next_pose_check, 102)
            panel.apply_docked_report(1, 101)
            self.assertEqual(panel.next_pose_check, 102)
            channel = Channel(Mock(), None, lambda mask: panel.apply_docked_report(mask, 101.5))
            channel.notify((27, 0x820d, bytes([0, 12])))
            panel.apply_docked_report(1, 101)
            self.assertEqual(panel.last_docked, 0)
            panel.root.after(850, panel.root.quit)
            panel.root.mainloop()
            self.assertEqual(panel.player.pose, (1, 1, 1))
            self.assertEqual(panel.worn_mask, 3)
            channel.notify((27, 0x820d, bytes([0, 8])))
            self.assertEqual(panel.worn_mask, 2)
            panel.apply_docked_report(4, 100)
            self.assertEqual(panel.worn_mask, 2)
            channel.notify((27, 0x820d, bytes([0, 5])))
            self.assertEqual(panel.last_docked, 0)
        finally:
            panel.player.cancel()
            panel.root.destroy()

    def test_single_ear_recheck_only_reads_position(self):
        from unittest.mock import Mock
        panel = Popup.__new__(Popup)
        panel.address = bytes.fromhex('020000000002')
        panel.headset_connected = True
        panel.query_pending = panel.noise_busy = False
        panel.last_docked = 1
        panel.battery_session = 1
        panel.next_battery_check = 180
        panel.next_pose_check = 102
        panel.battery_readings = {}
        panel.messages = Mock()
        channel = Mock(return_value=bytes([12]))
        panel.control = Mock()
        panel.control.call.side_effect = lambda operation: operation(channel)
        with patch('popup.time.monotonic', return_value=102), patch('popup.profiles.active', 0xc0), patch('popup.threading.Thread') as thread:
            panel.check_connected_status()
            thread.call_args.kwargs['target']()
        channel.assert_called_once_with(27, 0x020d)
        self.assertEqual(panel.messages.put.call_args.args[0]['docked'], 0)
        self.assertEqual(panel.next_pose_check, 117)

    def test_active_battery_ignores_missing_case_and_accepts_zero(self):
        from classic_control import read_battery
        with patch('classic_control.control_channel') as channel:
            exchange = channel.return_value.__enter__.return_value
            exchange.return_value = bytes([0, 63, 255, 0])
            self.assertEqual(read_battery(exchange), {'left': 0, 'right': 63, 'case': None})
            exchange.assert_called_once_with(27, 0x0207, version=4)
            exchange.return_value = bytes([90, 72])
            with self.assertRaises(ValueError):
                read_battery(exchange)

    def test_silent_connected_headset_retains_readings_and_refreshes_each_component(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import Mock
        with tempfile.TemporaryDirectory() as folder, patch('popup.DATA_ROOT', Path(folder)):
            panel = Popup.__new__(Popup)
            panel.address = bytes.fromhex('020000000001')
            panel.battery_items = dict.fromkeys(('left', 'right', 'case'))
            panel.update_battery = Mock()
            panel.headset_connected = True
            with patch('popup.time.time', return_value=1000):
                panel.load_battery()
                panel.receive_battery({'left': 69, 'right': 72, 'case': 100})
            with patch('popup.time.time', return_value=1121):
                panel.load_battery()
                panel.update_battery.assert_called_with({'left': 69, 'right': 72, 'case': 100})
                self.assertEqual(panel.previous_readings, {'left', 'right', 'case'})
                panel.headset_connected = False
                panel.receive_battery({'left': 0, 'right': None, 'case': None})
                panel.update_battery.assert_called_with({'left': 0, 'right': 72, 'case': 100})
                self.assertEqual(panel.previous_readings, {'right', 'case'})
                panel.address = bytes.fromhex('020000000002')
                panel.load_battery()
                panel.update_battery.assert_called_with({})

    def test_signal_follows_advertisements_and_expires(self):
        from unittest.mock import Mock
        panel = Popup()
        try:
            panel.address = bytes.fromhex('020000000001')
            panel.receive_battery = Mock()
            panel.play_known_pose = Mock()
            panel.draw_native = Mock()
            event = dict(kind='battery', address=panel.address, values={}, state='open',
                         docked=3, observed=100, rssi=-52)
            panel.messages.put(event)
            panel.messages.put(dict(event, address=b'other', rssi=-95, observed=102))
            panel.drain_messages()
            for invalid in (0, None, -127, 127):
                panel.update_signal(invalid, 110)
            panel.update_signal(-70, 99)
            self.assertEqual(panel.signal_rssi, -52)
            panel.age_signal(129)
            self.assertFalse(panel.signal_stale)
            panel.age_signal(130)
            self.assertTrue(panel.signal_stale)
            panel.update_signal(-47, 150)
            self.assertFalse(panel.signal_stale)
            panel.age_signal(270)
            self.assertIsNone(panel.signal_rssi)
        finally:
            panel.player.cancel()
            panel.root.destroy()

    def test_open_advertisement_without_classic_connection(self):
        from unittest.mock import Mock
        panel = Popup()
        try:
            panel.frost = Mock()
            panel.frost.theme = (True, False)
            panel.headset_connected = False
            panel.headset_state = 'open'
            panel.position_observed = 100
            panel.last_docked = 3
            with patch('frosted_window.render_content') as render:
                panel.draw_native()
                self.assertEqual(render.call_args.args[2], '充电盒已打开')
                self.assertFalse(render.call_args.args[5])
                self.assertTrue(render.call_args.kwargs['nearby'])
                panel.position_observed = None
                panel.draw_native()
                self.assertEqual(render.call_args.args[2], '等待耳机信号')
        finally:
            panel.root.destroy()

    def test_battery_readings_remain_visible_during_removal(self):
        popup = Popup()
        try:
            popup.player.display('full', 42)
            popup.update_battery({'left': 93, 'right': 72, 'case': 84})
            popup.player.play({'kind': 'removed', 'docked': 2})
            self.assertEqual(popup.canvas.itemcget(popup.battery_items['left']['number'], 'state'), 'normal')
            # Incoming battery updates keep all three readings visible mid-animation.
            popup.update_battery({'left': 92, 'right': 72, 'case': 84})
            for canvas_item in popup.canvas.find_withtag('battery_left'):
                self.assertEqual(popup.canvas.itemcget(canvas_item, 'state'), 'normal')
            self.assertEqual(popup.canvas.itemcget(popup.battery_items['right']['number'], 'state'), 'normal')
            self.assertEqual(popup.canvas.itemcget(popup.battery_items['case']['number'], 'state'), 'normal')
            popup.root.after(650, popup.root.quit)
            popup.root.mainloop()
            self.assertEqual(popup.canvas.itemcget(popup.battery_items['left']['number'], 'state'), 'normal')
            self.assertEqual(popup.canvas.itemcget(popup.battery_items['left']['number'], 'text'), '92%')
        finally:
            popup.player.cancel()
            popup.root.destroy()

    def test_lid_payload_prefers_new_packet_over_cached_scan_response(self):
        from collections import namedtuple
        from types import SimpleNamespace as NS
        from popup import current_payload
        Pair = namedtuple('Pair', 'adv scan')
        def event(stamp, *values):
            return NS(timestamp=stamp, advertisement=NS(manufacturer_data=[
                NS(company_id=0x0837, data=value) for value in values]))
        opened, closed = packet(0x13), packet(0x17)
        adv = NS(platform_data=(None, Pair(event(2, opened), event(1, closed))),
                 manufacturer_data={0x0837: closed})
        self.assertEqual(current_payload(adv), opened)
        adv.platform_data = (None, Pair(event(2, opened), event(3, closed)))
        self.assertEqual(current_payload(adv), closed)
        adv.platform_data = (None, Pair(event(4), event(3, closed)))
        self.assertEqual(current_payload(adv), b'')

    def test_repeated_lid_event_keeps_progress_and_reversal_starts_at_current_pose(self):
        from unittest.mock import Mock
        panel = Popup()
        try:
            with patch('headset_profiles.active', 0xc0), patch('official_player.time.monotonic', return_value=10) as clock:
                root = Mock()
                panel.player.root = root
                panel.player.draw = Mock()
                panel.player.play({'kind':'open', 'docked':3})
                self.assertGreater(panel.player.pose[0], 0)
                tick = root.after.call_args.args[1]
                clock.return_value = 10.10
                tick()
                halfway = panel.player.pose
                self.assertAlmostEqual(halfway[0], .5)
                generation = panel.player.generation
                panel.player.play({'kind':'open', 'docked':3})
                self.assertEqual(panel.player.generation, generation)
                panel.player.play({'kind':'close', 'docked':3})
                self.assertEqual(panel.player.pose, halfway)
                clock.return_value = 10.28
                root.after.call_args.args[1]()
                self.assertEqual(panel.player.pose, (0,0,0))
        finally:
            panel.player.cancel()
            panel.root.destroy()

    def test_reconnect_animates_before_control_handshake_and_accepts_real_dock_report(self):
        from unittest.mock import Mock
        panel = Popup.__new__(Popup)
        panel.player, panel.draw_native = Mock(), Mock()
        panel.worn_mask = 0
        panel.position_observed = panel.last_lid_report = 10
        panel.last_docked, panel.headset_state = 3, 'closed'
        with patch('headset_profiles.active', 0xc0), patch('popup.record'), patch('popup.time.monotonic', return_value=20):
            panel.preview_case_connection(True)
            panel.player.play.assert_called_once_with({'kind':'open', 'docked':3})
            self.assertIsNone(panel.headset_state)
            panel.preview_case_connection(False)
            panel.player.play.assert_called_with({'kind':'close', 'docked':3})
            panel.apply_docked_report(2, 21)
            panel.player.play.assert_called_with({'kind':'open', 'docked':2})
            panel.player.reset_mock()
            for mask in (None, 0, 1, 2):
                panel.last_docked = mask
                panel.preview_case_connection(True)
            panel.last_docked, panel.last_lid_report = 3, 19.9
            panel.preview_case_connection(False)
            panel.player.play.assert_not_called()

    def test_windows_notification_wakes_connection_watcher(self):
        import asyncio
        from queue import Queue
        from threading import Event
        from unittest.mock import Mock, AsyncMock
        from popup import watch_connection
        address = bytes.fromhex('020000000001')

        async def replay():
            messages, stopping = Queue(), Event()
            device = Mock(connection_status=0)
            registered = asyncio.Event()
            def subscribe(handler):
                device.handler = handler
                registered.set()
                return 42
            device.add_connection_status_changed.side_effect = subscribe
            with patch('winrt.windows.devices.bluetooth.BluetoothDevice') as api, patch('popup.record'):
                api.from_bluetooth_address_async = AsyncMock(return_value=device)
                task = asyncio.create_task(watch_connection(messages, stopping, dict(address=None, connected=False)))
                try:
                    await asyncio.wait_for(registered.wait(), 1)
                    for state in (1, 0):
                        device.connection_status = state
                        device.handler(device, None)
                        async with asyncio.timeout(.5):
                            while True:
                                await asyncio.sleep(.005)
                                if not messages.empty() and messages.get() == dict(kind='connection', connected=bool(state)):
                                    break
                finally:
                    stopping.set()
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)
            device.remove_connection_status_changed.assert_called_once_with(42)
            device.close.assert_called_once()
        asyncio.run(replay())

    def test_official_animation_finishes_and_interrupts(self):
        self.assertEqual(DISPLAY_MS, 20000)
        popup = Popup()
        try:
            popup.player.play({"kind": "removed", "docked": 0})
            popup.root.after(700, popup.root.quit)
            popup.root.mainloop()
            self.assertEqual(popup.player.pose, (1.0, 1.0, 1.0))
            self.assertIsNone(popup.player.timer)
            popup.player.play({"kind": "returned", "docked": 3})
            popup.root.after(70, lambda: popup.player.play({"kind": "close", "docked": 3}))
            popup.root.after(750, popup.root.quit)
            popup.root.mainloop()
            self.assertEqual(popup.player.pose, (0.0, 0.0, 0.0))
            self.assertIsNone(popup.player.timer)
            popup.player.play({"kind": "removed", "docked": 2})
            popup.root.after(700, popup.root.quit)
            popup.root.mainloop()
            self.assertEqual(popup.player.pose, (1.0, 1.0, 0.0))
            left_y = popup.canvas.coords(popup.battery_items['left']['number'])[1]
            right_y = popup.canvas.coords(popup.battery_items['right']['number'])[1]
            case_y = popup.canvas.coords(popup.battery_items['case']['number'])[1]
            self.assertEqual(left_y, 244)
            self.assertEqual(right_y, 244)
            self.assertEqual(case_y, 244)
        finally:
            popup.player.cancel()
            popup.root.destroy()


if __name__ == '__main__':
    unittest.main()
