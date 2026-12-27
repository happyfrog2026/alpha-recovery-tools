from pathlib import Path
import json
import tempfile
import unittest
from unittest.mock import patch
from recovery_tool import m3_storage as m
from recovery_tool.sd_models import ARM64_STORAGE_IDS


class Device:
    def __init__(self, blocks):
        self.blocks = blocks; self.writes = []
    def close(self): pass
    def region_size(self, name): return len(self.blocks[name])
    def read_region(self, name, path, offset=0, length=None):
        Path(path).write_bytes(self.blocks[name][offset:offset + length]); return length
    def write_raw_fragment(self, name, offset, data):
        self.writes.append((name, offset, bytes(data)))
        self.blocks[name][offset:offset + len(data)] = data


class Arm64StorageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name); self.snapshot = self.root / 'snapshot'
        self.device = Device({n: bytearray(bytes([i + 1]) * 2048)
                              for i, n in enumerate(m.REGIONS)})
        self.connect = lambda reason: self.device
        for name, value in [('BACKUP_CHUNK', 1024), ('WRITE_CHUNK', 1024)]:
            p = patch.object(m, name, value); p.start(); self.addCleanup(p.stop)
        self.identity = patch.object(m, 'identify_firmware_model', return_value={
            'camera_model': 'ILCE-7M4', 'firmware_version': '3.00'})
        self.identity_mock = self.identity.start(); self.addCleanup(self.identity.stop)

    def test_arm64_raw_schema_model_and_restore(self):
        events = []
        result = m.backup(self.snapshot, self.connect, camera_model='ILCE-7M4',
                          progress=events.append)
        check = next(e for e in events if e['stage'] == 'firmware_model_checked')
        self.assertEqual((check['selected_model'], check['firmware_model'],
                          check['firmware_version'], check['matched']),
                         ('ILCE-7M4', 'ILCE-7M4', '3.00', True))
        self.assertIn('read=ILCE-7M4', check['message'])
        self.assertIn('result=MATCH', check['message'])
        row = json.loads((self.snapshot / 'snapshot.json').read_text())
        self.assertEqual(row['schema'], m.ARM64_SCHEMA)
        self.assertEqual(row['firmware_model'], 'ILCE-7M4')
        self.assertEqual(row['firmware_version'], '3.00')
        self.assertTrue(row['complete'])
        self.assertEqual(m.resolve_snapshot(self.root)['camera_model'], 'ILCE-7M4')
        self.assertEqual(m.resolve_snapshot(self.snapshot, camera_model='ILCE-7RM5'), None)
        self.device.blocks['nflasha'][0] = 99
        restored = m.restore(self.snapshot, self.root / 'restore', self.connect)
        self.assertEqual(restored['status'], 'VERIFIED')
        self.assertEqual(self.device.blocks['nflasha'][0], 3)

    def test_firmware_model_mismatch_blocks_verification(self):
        self.identity_mock.return_value = {'camera_model': 'ILCE-7RM5', 'firmware_version': '4.00'}
        events = []
        with self.assertRaisesRegex(ValueError, 'Firmware model ILCE-7RM5 differs'):
            m.backup(self.snapshot, self.connect, camera_model='ILCE-7M4',
                     progress=events.append)
        check = next(e for e in events if e['stage'] == 'firmware_model_checked')
        self.assertFalse(check['matched'])
        self.assertEqual(check['firmware_model'], 'ILCE-7RM5')
        self.assertIn('result=MISMATCH', check['message'])
        self.assertFalse(json.loads((self.snapshot / 'snapshot.json').read_text())['complete'])

    def test_arm64_backend_prepares_a_raw_task_without_pair_pins(self):
        from recovery_tool.task_backend import Backend, CONNECTION_PAYLOAD_SHA256
        job = self.root / 'job'
        result = Backend().prepare('full_backup', {'camera_model': 'ILME-FX3'}, job)
        self.assertEqual(result['status'], 'READY')
        task = json.loads((job / 'task.json').read_text())
        self.assertTrue(task['m3_raw_storage'])
        self.assertEqual(task['payload_sha256'], CONNECTION_PAYLOAD_SHA256)
        self.assertNotIn('stage2_sha256', task)
        self.assertTrue(Backend._m3_storage_task(task))
        # A legacy ARM64 snapshot task has no raw marker and is not misrouted.
        self.assertFalse(Backend._m3_storage_task({'kind': 'scoped_restore',
            'inputs': {'camera_model': 'ILME-FX3'}}))
        self.assertIn('ILME-FX3', ARM64_STORAGE_IDS)


if __name__ == '__main__':
    unittest.main()
