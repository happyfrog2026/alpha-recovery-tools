"""Windows restore admission is local, and diagnostics never alter decisions."""
import errno
import hashlib
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from recovery_tool import durable_file
from recovery_tool.task_backend import Backend
from recovery_tool.windows_restore_io import (
    WindowsRestoreBackend, NOR_AND_METADATA_RESERVE, restore_space_estimate)


class WindowsRestoreIOTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.target = self.root / 'backup' / 'snapshot'
        (self.target / 'decrypted').mkdir(parents=True)
        verified = {}
        for name, size in [('nflasha', 4096), ('nflashaB0', 512), ('nflashaB1', 512)]:
            (self.target / f'{name}.raw.bin').write_bytes(b'x' * size)
            verified[name] = {'bytes': size, 'sha256': '0' * 64}
        (self.target / 'verified.json').write_text(json.dumps(verified))
        (self.target / 'decrypted' / 'nflasha2.decrypted.bin').write_bytes(b'p' * 2048)
        (self.target / 'decrypted' / 'manifest.json').write_text(json.dumps({
            'status': 'VERIFIED', 'partitions': [
                {'file': 'nflasha2.decrypted.bin', 'bytes': 2048}]}))
        self.job = self.root / 'restore'
        self.backend = WindowsRestoreBackend()

    def task(self):
        self.job.mkdir()
        (self.job / 'task.json').write_text(json.dumps({
            'kind': 'scoped_restore', 'inputs': {'target_snapshot': str(self.target)}}))

    def usage(self, free):
        return patch('recovery_tool.windows_restore_io.shutil.disk_usage',
                     return_value=SimpleNamespace(free=free, used=100, total=free + 100))

    def test_capture_formula_excludes_existing_target_and_reuses_capture(self):
        before = restore_space_estimate(self.target.parent, self.job)
        self.assertEqual(before['required_bytes'], 4 * 5120 + 4 * 2048 + NOR_AND_METADATA_RESERVE)
        current = self.job / 'current-snapshot'
        current.mkdir(parents=True)
        (current / 'nflasha.raw.bin').write_bytes(b'x' * 4096)
        (current / 'segments' / 'nflasha.first').mkdir(parents=True)
        (current / 'segments' / 'nflasha.first' / 'segment.bin').write_bytes(b'x' * 1024)
        (current / 'decrypted').mkdir()
        (current / 'decrypted' / 'interrupted.partial').write_bytes(b'x' * 4096)
        # Unrelated files cannot lower the reservation.
        (current / 'unrelated.bin').write_bytes(b'x' * 8192)
        after = restore_space_estimate(self.target, self.job)
        self.assertEqual(before['required_bytes'] - after['required_bytes'], 5120)

    def test_prepared_stage_only_reserves_remaining_fragments_and_nor(self):
        stage = self.job / 'scoped-stage'
        stage.mkdir(parents=True)
        (stage / 'manifest.json').write_text(json.dumps({'metadata': {'offline_plan': {
            'partitions': [{'fragments': [{'sectors': 2}, {'sectors': 1}]}]}}}))
        (stage / 'journal.json').write_text(json.dumps({'fragment_results': [{'status': 'verified'}]}))
        estimate = restore_space_estimate(self.target, self.job)
        self.assertEqual(estimate['capture_remaining_bytes'], 0)
        self.assertEqual(estimate['decrypted_remaining_bytes'], 0)
        self.assertEqual(estimate['required_bytes'], 3 * 512 + NOR_AND_METADATA_RESERVE)

    def test_prepare_disk_full_blocks_base_backend_before_camera_work(self):
        events = []
        with self.usage(0), patch.object(Backend, 'prepare') as prepare:
            with self.assertRaises(OSError) as raised:
                self.backend.prepare('scoped_restore', {'target_snapshot': str(self.target)}, self.job, events.append)
        prepare.assert_not_called()
        self.assertEqual(raised.exception.errno, errno.ENOSPC)
        self.assertIn('required_bytes=', str(raised.exception))
        self.assertIn('free_bytes=0', str(raised.exception))
        self.assertIn('windows_restore_space', [e['stage'] for e in events])

    def test_restore_disk_full_blocks_base_backend_before_camera_work(self):
        self.task()
        with self.usage(0), patch.object(Backend, 'restore_run') as run:
            with self.assertRaises(OSError):
                self.backend.restore_run(self.job)
        run.assert_not_called()

    def test_admitted_restore_delegates_and_restores_observer(self):
        self.task()
        previous = lambda e: None
        result = {'status': 'VERIFIED', 'kept': 'exact object'}
        with self.usage(10**12), patch.object(Backend, 'restore_run', return_value=result) as run, \
             patch.object(durable_file, 'windows_io_observer', previous, create=True):
            self.assertIs(self.backend.restore_run(self.job), result)
            run.assert_called_once()
            self.assertIs(durable_file.windows_io_observer, previous)

    def test_caught_backend_failure_retains_traceback_paths_and_windows_error(self):
        self.task()
        events = []
        exc = OSError(errno.EACCES, 'rename denied', str(self.job / 'source'))
        exc.winerror = 32
        exc.filename2 = str(self.job / 'destination')
        exc.operation = 'MoveFileExW'
        result = {'status': 'UNKNOWN_AFTER_WRITE', 'error_code': 'local_io'}
        def caught(_self, job, progress):
            try:
                raise exc
            except OSError:
                progress({'stage': 'restore_failure', 'message': 'rename denied'})
                return result
        with self.usage(10**12), patch.object(Backend, 'restore_run', caught):
            self.assertIs(self.backend.restore_run(self.job, events.append), result)
        evidence = next(e for e in events if e['stage'] == 'windows_restore_failure')
        self.assertEqual(evidence['exception_chain'][0]['winerror'], 32)
        self.assertEqual(evidence['exception_chain'][0]['filename2'], str(self.job / 'destination'))
        self.assertIn('raise exc', evidence['traceback'])
        self.assertIn('free_bytes', evidence['message'])

    def test_returned_failure_without_event_gets_evidence(self):
        self.task()
        events = []
        result = {'status': 'INCOMPLETE', 'summary': 'NOR failed'}
        with self.usage(10**12), patch.object(Backend, 'restore_run', return_value=result):
            self.assertIs(self.backend.restore_run(self.job, events.append), result)
        self.assertEqual(next(e for e in events if e['stage'] == 'windows_restore_result')['result'], result)

    def test_progress_failure_cannot_change_result_or_leave_observer(self):
        self.task()
        result = {'status': 'VERIFIED'}
        def broken(event):
            raise RuntimeError('UI disconnected')
        def run(_self, job, progress):
            progress({'stage': 'readback', 'message': 'saved'})
            durable_file.windows_io_observer({'stage': 'windows_file_retry', 'message': 'retry'})
            return result
        with self.usage(10**12), patch.object(Backend, 'restore_run', run), \
             patch.object(durable_file, 'windows_io_observer', None, create=True):
            self.assertIs(self.backend.restore_run(self.job, broken), result)
            self.assertIsNone(durable_file.windows_io_observer)

    def raw_snapshot(self, folder='1226幺3'):
        """M3 raw snapshot with M3 schema fields and a Chinese path."""
        target = self.root / folder / 'full_backup' / 'snapshot'
        target.mkdir(parents=True)
        regions = {}
        for name in ('nflasha', 'nflashaB0', 'nflashaB1'):
            data = name.encode().ljust(512, b'x')
            filename = name + '-zero.bin'
            (target / filename).write_bytes(data)
            regions[name] = {'size': 512, 'segments': [{
                'offset': 0, 'bytes': 512, 'file': filename,
                'sha256': hashlib.sha256(data).hexdigest()}]}
        (target / 'snapshot.json').write_text(json.dumps({
            'schema': 'camera-recovery-m3-raw-v1',
            'camera_model': 'ILCE-7M3',
            'complete': True, 'raw': True, 'regions': regions,
        }))
        return target

    def test_m3_raw_prepare_skips_legacy_verified_preflight_with_chinese_path(self):
        from recovery_tool import m3_storage
        target = self.raw_snapshot()
        self.assertEqual(m3_storage.resolve_snapshot(target)['camera_model'], 'ILCE-7M3')
        inputs = {'camera_model': 'ILCE-7M3', 'target_snapshot': str(target)}
        with patch.object(self.backend, '_preflight',
                          side_effect=AssertionError('legacy verified.json preflight called')):
            result = self.backend.prepare('scoped_restore', inputs, self.job, lambda e: None)
        self.assertEqual(result['status'], 'READY')
        task = json.loads((self.job / 'task.json').read_text())
        self.assertTrue(task['m3_raw_storage'])

    def test_m3_raw_restore_run_skips_legacy_verified_preflight(self):
        target = self.raw_snapshot()
        self.job.mkdir()
        (self.job / 'task.json').write_text(json.dumps({
            'kind': 'scoped_restore', 'm3_raw_storage': True,
            'inputs': {'camera_model': 'ILCE-7M3', 'target_snapshot': str(target)},
        }))
        with patch.object(self.backend, '_preflight',
                          side_effect=AssertionError('legacy verified.json preflight called')), \
             patch.object(Backend, 'restore_run', return_value={'status': 'VERIFIED'}) as run:
            result = self.backend.restore_run(self.job)
        self.assertEqual(result['status'], 'VERIFIED')
        run.assert_called_once()

    def test_invalid_snapshot_size_fails_locally(self):
        (self.target / 'nflasha.raw.bin').write_bytes(b'bad')
        with patch.object(Backend, 'prepare') as prepare:
            with self.assertRaisesRegex(ValueError, 'size differs'):
                self.backend.prepare('scoped_restore', {'target_snapshot': str(self.target)}, self.job)
        prepare.assert_not_called()


if __name__ == '__main__':
    unittest.main()
