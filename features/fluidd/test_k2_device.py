"""Exercise native protocol and movement guards without connecting to a printer."""
import asyncio
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import time
import types
import unittest
from unittest.mock import AsyncMock, Mock, patch

HERE = Path(__file__).parent


def load_bridge():
    common = types.ModuleType('bridge_test.common')
    common.RequestType = types.SimpleNamespace(GET=1, POST=2)
    websocket = types.ModuleType('tornado.websocket')
    websocket.websocket_connect = AsyncMock()
    modules = {'bridge_test.common': common, 'tornado.websocket': websocket}
    spec = importlib.util.spec_from_file_location('bridge_test.components.k2_device', HERE / 'k2_device.py')
    module = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, modules):
        spec.loader.exec_module(module)
    return module


bridge = load_bridge()


def slot_info():
    return {'materialBoxs': [
        {'id': 0, 'type': 1, 'materials': [
            {'id': 0, 'state': 1, 'type': 'PLA', 'color': '#ff0000'}]},
        {'id': 1, 'type': 0, 'state': 1, 'humidity': 23, 'materials': [
            {'id': 0, 'state': 2, 'type': 'PETG', 'name': 'Green', 'color': 'FF00FF00', 'percent': 75},
            {'id': 1, 'state': 0, 'type': '', 'color': 'invalid'}]},
    ]}


class Request:
    def __init__(self, **params):
        self.params = params

    def get_str(self, key, *default):
        return self.params.get(key, *default) if default else self.params[key]

    def get_int(self, key):
        return self.params[key]


class ProtocolTests(unittest.TestCase):
    def test_source_comes_from_state_even_when_profile_id_is_retained(self):
        info = slot_info()
        manual = info['materialBoxs'][0]['materials'][0]
        manual.update(rfid='91003', vendor='Creality', minTemp=240, maxTemp=280, pressure='0.04')
        holder, tagged, empty = bridge.slots_from_info(info)
        self.assertEqual([s['source'] for s in (holder, tagged, empty)], ['manual', 'rfid', None])
        self.assertNotIn('rfid', holder)
        self.assertEqual(holder['brand'], 'Creality')
        self.assertEqual(holder['pressure'], 0.04)
        self.assertEqual(holder['min_temp'], 240)
        manual['percent'] = 15
        self.assertEqual(bridge.slots_from_info(info)[0]['revision'], holder['revision'])
        manual['state'] = 2
        self.assertNotEqual(bridge.slots_from_info(info)[0]['revision'], holder['revision'])

    def test_snapshots_support_external_and_cfs_without_treating_rfid_as_active(self):
        slots = bridge.slots_from_info(slot_info())
        self.assertEqual([s['label'] for s in slots], ['Spool Holder', '1A', '1B'])
        self.assertEqual(slots[1]['color'], '#00FF00')
        self.assertEqual(slots[1]['humidity'], 23)
        self.assertFalse(slots[2]['occupied'])
        self.assertIsNone(slots[2]['percent'])
        self.assertNotIn('active', slots[1])
        self.assertEqual(bridge.slots_from_info({'materialBoxs': []}), [])

    def test_invalid_ids_colors_percentages_and_disconnected_boxes(self):
        info = slot_info()
        info['materialBoxs'][1]['state'] = 0
        self.assertEqual(len(bridge.slots_from_info(info)), 1)
        for value in (None, True, '50', -1, 101, float('nan'), float('inf')):
            self.assertIsNone(bridge.percentage(value))
        for value in (None, [], {'materialBoxs': 'bad'}, {'materialBoxs': [None, {}]}):
            self.assertEqual(bridge.slots_from_info(value), [])

    def test_rc1_native_seven_digit_colors(self):
        for reported, expected in [('#0000000', '#000000'), ('#000ff7f', '#00ff7f'),
                                   ('#0ff0000', '#ff0000')]:
            info = slot_info()
            info['materialBoxs'][1]['materials'][0]['color'] = reported
            self.assertEqual(bridge.slots_from_info(info)[1]['color'], expected)


class CommandTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.api = types.SimpleNamespace(run_gcode=AsyncMock(), query_objects=AsyncMock(
            return_value={'print_stats': {'state': 'standby'}}))
        self.connection = types.SimpleNamespace(is_ready=lambda: True)
        self.server = Mock()
        self.server.lookup_component.side_effect = lambda name: {
            'klippy_connection': self.connection, 'klippy_apis': self.api}[name]
        self.server.error.side_effect = lambda message, code: RuntimeError(message)
        config = Mock()
        config.get_server.return_value = self.server
        self.device = bridge.K2Device(config)
        self.ws = types.SimpleNamespace(write_message=AsyncMock(), close=Mock())
        self.device.ws = self.ws
        self.device.raw = dict(state=0, feedState=0, boxsInfo=slot_info(),
                               modelFanPct=0, caseFanPct=50, auxiliaryFanPct=100)
        self.device.seen = {key: time.monotonic() for key in self.device.raw}
        self.device.last_message = time.monotonic()

    def setup_scan(self):
        self.device.raw['materialDetector1'] = 1
        self.device.seen['materialDetector1'] = time.monotonic()
        for box in self.device.raw['boxsInfo']['materialBoxs']:
            for slot in box['materials']:
                slot['selected'] = 0
        return Request(action='scan', box_id=1, slot_id=0,
                       revision=self.device.status()['slots'][1]['revision'])

    async def test_rfid_refresh_is_separate_from_loading_and_never_repeated(self):
        req = self.setup_scan()
        self.assertTrue(self.device.status()['can_scan'])
        await self.device._filament_request(req)
        self.assertEqual(json.loads(self.ws.write_message.call_args.args[0]), {
            'method': 'set', 'params': {'refreshBox': {'boxId': 1, 'materialId': 0}}})
        with self.assertRaises(RuntimeError):
            await self.device._filament_request(req)
        self.ws.write_message.assert_awaited_once()

    async def test_scan_rejects_holder_empty_busy_unknown_path_and_changed_slot(self):
        req = self.setup_scan()
        for slot in self.device.status()['slots'][::2]:
            with self.assertRaises(RuntimeError):
                await self.device._filament_request(Request(
                    action='scan', box_id=slot['box_id'], slot_id=slot['slot_id'], revision=slot['revision']))
        for detector in (0, None):
            self.device.raw['materialDetector1'] = detector
            with self.assertRaises(RuntimeError):
                await self.device._filament_request(req)
        self.device.raw['materialDetector1'] = 1
        for box in self.device.raw['boxsInfo']['materialBoxs']:
            material = box['materials'][0]
            for selected in (1, None):
                material['selected'] = selected
                with self.assertRaises(RuntimeError):
                    await self.device._filament_request(req)
            material['selected'] = 0
        self.api.query_objects.return_value = {'print_stats': {'state': 'paused'}}
        with self.assertRaises(RuntimeError):
            await self.device._filament_request(req)

        async def replace(*args):
            material['color'] = '#112233'
            return {'print_stats': {'state': 'standby'}}
        self.api.query_objects.side_effect = replace
        with self.assertRaises(RuntimeError):
            await self.device._filament_request(req)
        self.ws.write_message.assert_not_awaited()

    async def test_clear_only_resets_the_manual_slot_and_blocks_repeat_requests(self):
        holder, tagged, empty = self.device.status()['slots']
        self.assertTrue(holder['can_clear'])
        for slot in (tagged, empty):
            self.assertFalse(slot['can_clear'])
            with self.assertRaises(RuntimeError):
                await self.device._filament_request(Request(
                    action='clear', box_id=slot['box_id'], slot_id=slot['slot_id'], revision=slot['revision']))
        req = Request(action='clear', box_id=0, slot_id=0, revision=holder['revision'])
        self.api.query_objects.return_value = {'print_stats': {'state': 'printing'}}
        with self.assertRaises(RuntimeError):
            await self.device._filament_request(req)
        self.ws.write_message.assert_not_awaited()
        self.api.query_objects.return_value = {'print_stats': {'state': 'standby'}}
        await self.device._filament_request(req)
        self.assertEqual(json.loads(self.ws.write_message.call_args.args[0]), {
            'method': 'set', 'params': {'modifyMaterial': dict(
                boxId=0, id=0, rfid='', vendor='', name='', type='', color='',
                minTemp=0, maxTemp=0, pressure=0)}})
        with self.assertRaises(RuntimeError):
            await self.device._filament_request(req)
        self.ws.write_message.assert_awaited_once()

    async def test_clear_refuses_a_replaced_assignment(self):
        req = Request(action='clear', box_id=0, slot_id=0,
                      revision=self.device.status()['slots'][0]['revision'])
        material = self.device.raw['boxsInfo']['materialBoxs'][0]['materials'][0]
        material['type'] = 'PETG-GF'
        with self.assertRaises(RuntimeError):
            await self.device._filament_request(req)
        req.params['revision'] = self.device.status()['slots'][0]['revision']

        async def tag_arrives(*args):
            material['state'] = 2
            return {'print_stats': {'state': 'standby'}}
        self.api.query_objects.side_effect = tag_arrives
        with self.assertRaises(RuntimeError):
            await self.device._filament_request(req)
        self.ws.write_message.assert_not_awaited()

    async def test_manual_profile_from_disk_is_revalidated_before_saving(self):
        with tempfile.TemporaryDirectory() as home, patch.object(bridge, 'DATABASE', Path(home) / 'db.json'):
            row = {'base': dict(brand='Creality', meterialType='CR-ABS', name='Creality CR-ABS User',
                                minTemp=240, maxTemp=280), 'kvParam': {'pressure_advance': '0.04'}}
            data = {'result': {'list': [row, {'base': {'colors': ['#ffaa00', 'junk']}}]}}
            bridge.DATABASE.write_text(json.dumps(data))
            catalog = await self.device._catalog_request(None)
            self.assertIn('#FFAA00', catalog['colors'])
            self.assertIn('#FF0000', catalog['colors'])
            self.assertNotIn('junk', catalog['colors'])
            profile = catalog['profiles'][0]
            slot = self.device.status()['slots'][0]
            req = Request(action='edit', box_id=0, slot_id=0, revision=slot['revision'],
                          profile=profile['key'], color='#FFAA00')
            tagged = self.device.status()['slots'][1]
            for change in (dict(color='#123456'), dict(profile='bad'), dict(revision='old'),
                           dict(box_id=1, revision=tagged['revision'])):
                with self.assertRaises(RuntimeError):
                    await self.device._filament_request(Request(**{**req.params, **change}))
            row['base']['maxTemp'] = 260
            bridge.DATABASE.write_text(json.dumps(data))
            with self.assertRaises(RuntimeError):
                await self.device._filament_request(req)
            self.ws.write_message.assert_not_awaited()
            row['base']['maxTemp'] = 280
            bridge.DATABASE.write_text(json.dumps(data))
            await self.device._filament_request(req)
            self.assertEqual(json.loads(self.ws.write_message.call_args.args[0])['params'], {
                'modifyMaterial': dict(boxId=0, id=0, rfid='', vendor='Creality', type='CR-ABS',
                                       name='Creality CR-ABS User', color='#0FFAA00',
                                       minTemp=240 + 1e-8, maxTemp=280 + 1e-8, pressure=0.04)})

    def test_notification_name_matches_the_fluidd_socket_handler(self):
        self.server.register_notification.assert_called_once_with(
            'k2_device:status_changed', 'k2_device_status_changed')

    def viewer(self, uid):
        client = types.SimpleNamespace(uid=uid, is_closed=False)
        return types.SimpleNamespace(get_client_connection=lambda: client)

    def native(self):
        self.device._disconnect()
        queue = asyncio.Queue()
        socket = types.SimpleNamespace(write_message=AsyncMock(), read_message=queue.get,
                                       close=Mock())
        self.addAsyncCleanup(self.device.close)
        return socket, queue

    async def test_only_status_viewers_start_and_share_the_bridge(self):
        native, messages = self.native()
        self.server.register_event_handler.assert_called_once_with(
            'websockets:client_removed', self.device._client_removed)
        self.server.websocket_manager.get_count.return_value = 4
        first, second = self.viewer(1), self.viewer(2)
        polled = asyncio.Event()
        native.write_message.side_effect = lambda _: polled.set()
        with patch.object(bridge, 'websocket_connect', AsyncMock(return_value=native)) as connect:
            self.device._notify()
            self.server.send_event.assert_not_called()
            self.assertIsNone(self.device.task)
            self.assertFalse((await self.device._status_request(first))['connected'])
            await self.device._status_request(first)
            await self.device._status_request(second)
            await asyncio.wait_for(polled.wait(), 1)
            connect.assert_awaited_once()
            native.write_message.assert_awaited_once()
            self.assertEqual(json.loads(native.write_message.call_args.args[0]),
                             {'method': 'get', 'params': {'boxsInfo': 1, 'boxConfig': 1}})
            messages.put_nowait(json.dumps(dict(state=0, feedState=0, materialDetector1=1,
                                               modelFanPct=0, caseFanPct=50, auxiliaryFanPct=100)))
            messages.put_nowait(json.dumps({'params': {'boxsInfo': slot_info()}}))
            messages.put_nowait(json.dumps({'params': {'boxConfig': {'autoRefill': 1},
                                                       'caseFanPct': 25, 'other': 123}}))
            await asyncio.wait_for(self.device.snapshot_ready.wait(), 1)
            current = self.device.status()
            self.assertEqual(current['fans'], {'model': 0, 'case': 25, 'side': 100})
            self.assertTrue(current['can_feed'])
            self.assertTrue(current['auto_refill'])
            self.assertEqual(self.device.raw['materialDetector1'], 1)
            self.assertNotIn('other', self.device.raw)
            self.server.send_event.assert_called_with('k2_device:status_changed', current)
            self.device._client_removed(self.viewer(9).get_client_connection())
            self.device._client_removed(first.get_client_connection())
            native.close.assert_not_called()
            task = self.device.task
            self.device._client_removed(second.get_client_connection())
            await asyncio.wait_for(asyncio.gather(task, return_exceptions=True), 1)
            self.assertIsNone(self.device.task)
            native.close.assert_called_once()
            self.assertFalse(self.device.status()['connected'])
            self.assertFalse(self.device.status()['can_feed'])
            self.assertEqual(self.device.status()['slots'], [])
            self.assertEqual(self.device.seen, {})
            self.assertFalse(self.device.snapshot_ready.is_set())
            with self.assertRaisesRegex(RuntimeError, 'disconnected'):
                await self.device._fan_request(Request(fan='model', speed=10))
            self.api.run_gcode.assert_not_awaited()

    async def test_rapid_reopen_cannot_reuse_old_snapshot_or_commands(self):
        old, first_messages = self.native()
        new, second_messages = self.native()
        self.device.pending_until = time.monotonic() + 15
        first_messages.put_nowait(json.dumps(dict(state=0, feedState=0, boxsInfo=slot_info(),
                                                  boxConfig={}, modelFanPct=40)))
        polled = asyncio.Event()
        new.write_message.side_effect = lambda _: polled.set()
        with patch.object(bridge, 'websocket_connect', AsyncMock(side_effect=[old, new])) as connect:
            first = self.viewer(1)
            await self.device._status_request(first)
            await asyncio.wait_for(self.device.snapshot_ready.wait(), 1)
            self.device._client_removed(first.get_client_connection())
            current = await self.device._status_request(self.viewer(2))
            self.assertIsNone(current['fans']['model'])
            self.assertTrue(current['pending'])
            await asyncio.wait_for(polled.wait(), 1)
            self.assertEqual(connect.await_count, 2)
            self.assertFalse(self.device.status()['can_feed'])
            self.assertEqual(self.device.raw, {})
            old.close.assert_called_once()
            self.assertEqual(json.loads(new.write_message.call_args.args[0])['method'], 'get')
            await self.device.close()
            new.close.assert_called_once()
            self.assertIsNone(self.device.task)

    async def test_http_snapshot_expires_without_a_viewer(self):
        native, messages = self.native()
        messages.put_nowait(json.dumps(dict(state=0, feedState=0, boxsInfo=slot_info(),
                                            boxConfig={'autoRefill': 0})))
        request = types.SimpleNamespace(get_client_connection=lambda: None)
        with patch.object(bridge, 'websocket_connect', AsyncMock(return_value=native)) as connect:
            status = await asyncio.wait_for(self.device._status_request(request), 1)
            self.assertEqual(status['bridge_version'], 13)
            self.assertTrue(status['can_feed'])
            self.server.send_event.assert_not_called()
            old_timer = self.device.http_timer
            await self.device._status_request(request)
            self.assertTrue(old_timer.cancelled())
            self.device.http_timer.cancel()
            task = self.device.task
            self.device._expire_http()
            await asyncio.wait_for(asyncio.gather(task, return_exceptions=True), 1)
            self.assertIsNone(self.device.task)
            connect.assert_awaited_once()
            native.close.assert_called_once()

    async def test_closed_viewer_and_interrupted_connect_leave_no_work(self):
        self.device._disconnect()
        closed = self.viewer(1)
        closed.get_client_connection().is_closed = True
        await self.device._status_request(closed)
        self.assertIsNone(self.device.task)
        started = asyncio.Event()

        async def connecting(*args, **kwargs):
            started.set()
            await asyncio.Event().wait()

        with patch.object(bridge, 'websocket_connect', connecting):
            first = self.viewer(2)
            await self.device._status_request(first)
            await asyncio.wait_for(started.wait(), 1)
            task = self.device.task
            self.device._client_removed(first.get_client_connection())
            await asyncio.wait_for(asyncio.gather(task, return_exceptions=True), 1)
            self.assertIsNone(self.device.task)
            self.assertIsNone(self.device.ws)

    def test_native_deltas_keep_unchanged_zero_fans_and_idle_flags_valid(self):
        for key in ('state', 'feedState', 'modelFanPct', 'caseFanPct', 'auxiliaryFanPct'):
            self.device.seen[key] = time.monotonic() - 60
        self.assertEqual(self.device.status()['fans']['model'], 0)
        self.assertTrue(self.device.status()['can_feed'])
        self.device.last_message = time.monotonic() - 11
        self.assertIsNone(self.device.status()['fans']['model'])
        self.assertFalse(self.device.status()['can_feed'])

    async def test_move_refuses_replacement_before_receiving_command(self):
        slot = self.device.status()['slots'][1]
        material = self.device.raw['boxsInfo']['materialBoxs'][1]['materials'][0]
        material['rfid'] = 'different-tag'
        for action in ('feed', 'retract'):
            with self.subTest(action=action), self.assertRaisesRegex(RuntimeError, 'Slot changed'):
                await self.device._filament_request(Request(
                    box_id=1, slot_id=0, action=action, revision=slot['revision']))
        self.api.query_objects.assert_not_awaited()
        self.ws.write_message.assert_not_awaited()

    async def test_move_accepts_quantity_change_without_forwarding_revision(self):
        slot = self.device.status()['slots'][1]
        self.device.raw['boxsInfo']['materialBoxs'][1]['materials'][0]['percent'] = 74
        await self.device._filament_request(Request(
            box_id=1, slot_id=0, action='feed', revision=slot['revision']))
        self.assertEqual(json.loads(self.ws.write_message.call_args.args[0])['params'], {
            'feedInOrOut': {'boxId': 1, 'materialId': 0, 'isFeed': 1}})

    async def test_all_filament_commands_refused_while_printing_or_paused(self):
        scan = self.setup_scan()
        holder = self.device.status()['slots'][0]
        manual = dict(box_id=0, slot_id=0, revision=holder['revision'])
        catalog = dict(profiles=[dict(key='pla', brand='Generic', material='PLA',
                       name='PLA', min_temp=190, max_temp=220, pressure=0.04)], colors=['#FF0000'])
        with patch.object(self.device, '_catalog_request', return_value=catalog):
            for state in ('printing', 'paused'):
                self.api.query_objects.return_value = {'print_stats': {'state': state}}
                for req in (scan, Request(action='feed', **manual), Request(action='retract', **manual),
                            Request(action='clear', **manual),
                            Request(action='edit', profile='pla', color='#FF0000', **manual)):
                    with self.subTest(state=state, action=req.params['action']):
                        with self.assertRaisesRegex(RuntimeError, 'idle printer'):
                            await self.device._filament_request(req)
        self.ws.write_message.assert_not_awaited()

    async def test_exact_native_filament_payload_and_no_repeat(self):
        request = Request(box_id=1, slot_id=0, action='feed')
        self.assertEqual(await self.device._filament_request(request), {'sent': True})
        sent = json.loads(self.ws.write_message.call_args.args[0])
        self.assertEqual(sent, {'method': 'set', 'params': {
            'feedInOrOut': {'boxId': 1, 'materialId': 0, 'isFeed': 1}}})
        with self.assertRaises(RuntimeError):
            await self.device._filament_request(request)
        self.ws.write_message.assert_awaited_once()

    async def test_retract_external_payload(self):
        await self.device._filament_request(Request(box_id=0, slot_id=0, action='retract'))
        self.assertEqual(json.loads(self.ws.write_message.call_args.args[0])['params'], {
            'feedInOrOut': {'boxId': 0, 'materialId': 0, 'isFeed': 0}})

    async def test_fan_indexes_match_creality_print(self):
        for fan, index in [('model', 0), ('case', 1), ('side', 2)]:
            await self.device._fan_request(Request(fan=fan, speed=50))
            self.api.run_gcode.assert_awaited_with(f'M106 P{index} S128')
        for fan, speed in [('unknown', 50), ('model', -1), ('model', 101)]:
            with self.assertRaises(RuntimeError):
                await self.device._fan_request(Request(fan=fan, speed=speed))

    async def test_print_pause_native_busy_stale_and_empty_slot_refuse_movement(self):
        request = Request(box_id=1, slot_id=0, action='feed')
        for state in ('printing', 'paused', 'unknown'):
            self.api.query_objects.return_value = {'print_stats': {'state': state}}
            with self.assertRaises(RuntimeError):
                await self.device._filament_request(request)
        self.api.query_objects.return_value = {'print_stats': {'state': 'standby'}}
        for field, value in [('state', 1), ('feedState', 1)]:
            old = self.device.raw[field]
            self.device.raw[field] = value
            with self.assertRaises(RuntimeError):
                await self.device._filament_request(request)
            self.device.raw[field] = old
        with self.assertRaises(RuntimeError):
            await self.device._filament_request(Request(box_id=1, slot_id=1, action='feed'))
        self.device.seen['boxsInfo'] = time.monotonic() - 11
        self.assertFalse(self.device.status()['can_feed'])
        self.assertEqual(self.device.status()['slots'], [])
        with self.assertRaises(RuntimeError):
            await self.device._filament_request(request)
        self.ws.write_message.assert_not_awaited()

    async def test_disconnect_and_firmware_restart_disable_controls(self):
        self.connection.is_ready = lambda: False
        with self.assertRaises(RuntimeError):
            await self.device._fan_request(Request(fan='model', speed=100))
        self.device.ws = None
        status = self.device.status()
        self.assertFalse(status['connected'])
        self.assertFalse(status['can_feed'])
        self.assertEqual(status['slots'], [])
        self.assertIsNone(status['fans']['model'])

    async def test_disconnect_during_query_does_not_send(self):
        async def disconnect(*args):
            self.device.ws = None
            return {'print_stats': {'state': 'standby'}}
        self.api.query_objects.side_effect = disconnect
        with self.assertRaises(RuntimeError):
            await self.device._filament_request(Request(box_id=1, slot_id=0, action='feed'))
        self.ws.write_message.assert_not_awaited()

    async def test_transport_failure_never_retries_movement(self):
        self.ws.write_message.side_effect = OSError('closed')
        with self.assertRaises(OSError):
            await self.device._filament_request(Request(box_id=1, slot_id=0, action='feed'))
        self.assertTrue(self.device.status()['pending'])
        self.ws.write_message.assert_awaited_once()


if __name__ == '__main__':
    unittest.main()
