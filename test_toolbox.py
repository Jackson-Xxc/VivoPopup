import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from recent_apps import merge_catalog, refresh_recency, visible_items
from desktop_toolbox import DesktopToolbox, load_config, render_toolbox
from notification_card import BatteryNotification
from official_player import render_pose


class ToolboxTests(unittest.TestCase):
    def test_recent_pins_exclusions_and_fixed_capacity(self):
        items=[{'name':f'App {i}','path':f'shell:{i}','last_opened':i} for i in range(20)]
        items[1]['pinned']=True
        items[19]['hidden']=True
        items.extend([{'name':'Rhino','path':'shell:rhino','last_opened':999},
                      {'name':'3ds Max','path':'shell:max','pinned':True}])
        selected=visible_items({'items':items})
        self.assertEqual(len(selected),12)
        self.assertEqual([entry['name'] for entry in selected[:3]],['App 1','App 18','App 17'])
        self.assertFalse(any(entry['name'] in ('Rhino','3ds Max','App 19') for entry in selected))

    def test_catalog_preserves_hidden_and_pin_preferences(self):
        old={'name':'Editor','path':'shell:old','target':'editor','hidden':True,'pinned':False}
        catalog=[{'name':'New label','path':'shell:new','target':'editor'},
                 {'name':'Player','path':'shell:player','target':'player'}]
        merged=merge_catalog([old],catalog)
        self.assertEqual(len(merged),2)
        self.assertTrue(merged[0]['hidden'])
        self.assertFalse(merged[0]['pinned'])

    def test_recency_matches_windows_timestamp_without_losing_local_launch(self):
        items=[{'name':'Editor','path':'shell:editor','target':'editor','last_opened':50},
               {'name':'Player','path':'shell:player','target':'player','last_opened':200}]
        with patch('recent_apps.windows_usage',return_value=[('editor',0,0,0,100),('player',0,0,0,150)]):
            refresh_recency(items)
        self.assertEqual([entry['last_opened'] for entry in items],[100,200])

    def test_readding_hidden_item_restores_it_without_duplicate(self):
        with tempfile.TemporaryDirectory() as temporary:
            path=Path(temporary)/'document.txt'
            path.write_text('example')
            box=DesktopToolbox.__new__(DesktopToolbox)
            box.config={'items':[{'name':'Document','path':str(path),'hidden':True}]}
            box.config_path=Path(temporary)/'toolbox.json'
            box.draw=Mock()
            with patch('shell_shortcut.resolve_shortcut',return_value={}):
                box.add_paths([str(path),str(path)])
            self.assertEqual(len(box.config['items']),1)
            item=load_config(box.config_path)['items'][0]
            self.assertTrue(item['pinned'])
            self.assertFalse(item['hidden'])
            box.pin(box.config['items'][0])
            self.assertFalse(load_config(box.config_path)['items'][0]['pinned'])

    def test_disconnected_panel_removes_entire_headset_area(self):
        config={'items':[]}
        connected=render_toolbox(config,{},'',(0,0,0),True,True,connected=True)
        disconnected=render_toolbox(config,{},'',(0,0,0),True,True,connected=False)
        self.assertEqual(connected.size,(360,618))
        self.assertEqual(disconnected.size,(360,368))
        box=DesktopToolbox.__new__(DesktopToolbox)
        box.connected=True
        box.window=Mock(position=(900,200),height=618)
        box.work_area=Mock(return_value=Mock(top=0,bottom=1080))
        box.draw=Mock()
        box.set_connected(False)
        box.window.resize.assert_called_once_with(360,368)
        box.window.move.assert_called_once_with(900,450)

    def test_product_layers_have_transparent_background(self):
        for pose in ((0,0,0),(1,0,0),(1,1,0),(1,1,1)):
            image=render_pose(pose,transparent=True)
            alpha=image.getchannel('A')
            self.assertEqual(alpha.getpixel((0,0)),0)
            self.assertEqual(alpha.getpixel((image.width-1,image.height-1)),0)
            self.assertIsNotNone(alpha.getbbox())

    def test_notification_deduplicates_respects_dismissal_and_does_not_revive_on_exit(self):
        card=BatteryNotification(Path(__file__).parent,Mock())
        card.notifier=Mock()
        card.present=True
        card.notifier.update_with_tag_and_group.return_value=0
        card.publish({'left':50},'已连接')
        card.publish({'left':50},'已连接')
        self.assertEqual(card.notifier.update_with_tag_and_group.call_count,1)
        card.notifier.update_with_tag_and_group.return_value=2
        card.publish({'left':49},'已连接')
        self.assertTrue(card.dismissed)
        card.publish({'left':48},'已连接')
        card.close()
        self.assertEqual(card.notifier.update_with_tag_and_group.call_count,2)
        card.notifier.show.assert_not_called()


if __name__=='__main__':
    unittest.main()
