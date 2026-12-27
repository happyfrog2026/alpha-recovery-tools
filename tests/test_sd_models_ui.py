"""Read-only worker capability metadata used by both desktop SD frontends."""
import contextlib
import io
import json
import unittest
from unittest.mock import patch
from recovery_tool import task_worker
from recovery_tool.sd_models import guided_models, SUPPORTED_GUIDED_MODELS, get_sd_model


class GuidedModelMetadataTests(unittest.TestCase):
    def test_metadata_requires_no_backend_or_camera_and_matches_registry(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output), patch.object(task_worker, 'Backend', side_effect=AssertionError('Backend must not open')):
            task_worker.handle({'action': 'sd_models'})
        messages = [json.loads(line) for line in output.getvalue().splitlines()]
        self.assertEqual(messages, [{'type': 'result', 'result': {'models': guided_models()}}])
        self.assertEqual({x['id'] for x in messages[0]['result']['models']}, set(SUPPORTED_GUIDED_MODELS))
        self.assertNotIn('ZV-E10', SUPPORTED_GUIDED_MODELS)

    def test_metadata_preserves_existing_validation_status_and_fx6_slot(self):
        rows = {x['id']: x for x in guided_models()}
        self.assertEqual({k for k, v in rows.items() if v['hardware_tested']}, {'ILCE-7M4', 'ILCE-7RM5', 'ILCE-7M3'})
        self.assertEqual(rows['ILME-FX6']['card_slot'], 'B')
        self.assertEqual(rows['ILCE-7M3']['platform'], 'arm32')
        self.assertEqual(rows['ILCE-7M3']['recovery_transport'], 'usb')
        self.assertIsNone(rows['ILCE-7M3']['card_slot'])

    def test_new_4th_gen_guided_models_are_experimental(self):
        rows = {x['id']: x for x in guided_models()}
        for model in ('ILCE-1M2', 'ILCE-9M3', 'ILME-FX2', 'ILME-FX3A'):
            with self.subTest(model=model):
                self.assertIn(model, rows)
                self.assertEqual(rows[model]['platform'], 'arm64')
                self.assertFalse(rows[model]['hardware_tested'])
        self.assertEqual(get_sd_model('ILCE-1M2').initrd_asset,
                         ('stock-a1m2-400-initrd.img', 9_523_200,
                          '1dbcf15375e067794d75f32d142e1f48cbfc356f279d7986a2e9f9e566cb1fe8'))
        self.assertNotEqual(get_sd_model('ILCE-1M2').initrd_asset,
                            get_sd_model('ILCE-1').initrd_asset)
        self.assertEqual(get_sd_model('ILCE-9M3').initrd_asset,
                         get_sd_model('ILCE-1').initrd_asset)
        self.assertEqual(get_sd_model('ILME-FX2').initrd_asset,
                         get_sd_model('ILME-FX3').initrd_asset)
        self.assertEqual(get_sd_model('ILME-FX3A').initrd_asset,
                         get_sd_model('ILME-FX3').initrd_asset)
