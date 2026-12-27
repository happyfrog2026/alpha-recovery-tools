"""Model registry/geometry and real stock-P1 offline recovery invariants.

The extracted Sony fixtures stay outside the repository. Set
SONY_FIRMWARE_RESEARCH_ROOT to use another local research directory.
No test opens a transport or executes a camera program.
"""
from dataclasses import FrozenInstanceError
import hashlib
import os
from pathlib import Path
import re
import struct
import tempfile
import unittest
from unittest.mock import patch

from recovery_tool import sd_models, stock_profiles, stock_trigger, stock_updater_source
from recovery_tool.stock_common import StockRecoveryError
from recovery_tool.stock_fat import Fat
from recovery_tool.stock_sd import all_files
from recovery_tool.test_stock_sd import settings_fixture
from recovery_tool.updater_restore import RestoreError, replay


RESEARCH = Path(os.environ.get("SONY_FIRMWARE_RESEARCH_ROOT",
                              "/Volumes/hbs/Sony_Firmware/Recovery_Compatibility_Research_20261204"))
P1_FIXTURES = {
    "ILCE-7M4": "historical/A7M4-p1-p3-602/tar/0400_updater/dev/nflasha1",
    "ILCE-7M3": "A7M3/tar/0400_updater/dev/nflasha1",
    "ILCE-1": "historical/A1/1.35/nflasha1",
    "ILCE-7SM3": "historical/A7SM3/2.15/nflasha1",
    "ILME-FX3": "historical/FX3/2.05/nflasha1",
    # These four guided entries are experimental aliases to the reviewed
    # family initrd until a same-model updater P1 becomes available.
    "ILCE-1M2": "A1M2/p1/nflasha1",
    "ILCE-9M3": "historical/A1/1.35/nflasha1",
    "ILME-FX2": "historical/FX3/2.05/nflasha1",
    "ILME-FX3A": "historical/FX3/2.05/nflasha1",
    "ILME-FX30": "FX30/bridge-1.05/tar/0400_updater/dev/nflasha1",
    "ILME-FX6": "historical/FX6/6.02/nflasha1",
}
PARTINF_FIXTURES = {
    "ILCE-7M3": "A7M3/tar/0300_partconf/partinf.conf",
    "ILCE-1": "A1/decoded/tar/0300_partconf/partinf.conf",
    "ILCE-7SM3": "A7SM3/decoded/tar/0300_partconf/partinf.conf",
    "ILME-FX3": "FX3/decoded/tar/0300_partconf/partinf.conf",
    "ILME-FX30": "FX30/bridge-1.05/tar/0300_partconf/partinf.conf",
    "ILME-FX6": "FX6/decoded-k0/tar/0300_partconf/partinf.conf",
}
NEW_MODELS = tuple(PARTINF_FIXTURES)


class ModelRegistryTests(unittest.TestCase):
    def test_capabilities_are_explicit_and_immutable(self):
        rows = sd_models.guided_models()
        self.assertEqual(tuple(row["id"] for row in rows), sd_models.SUPPORTED_GUIDED_MODELS)
        self.assertEqual(len(rows), 12)
        self.assertNotIn("ZV-E10", sd_models.SUPPORTED_GUIDED_MODELS)
        for row in rows:
            model = sd_models.get_sd_model(row["id"])
            self.assertEqual(model.platform, "arm32" if model.id == "ILCE-7M3" else "arm64")
            self.assertEqual(model.hardware_tested, model.id in ("ILCE-7M4", "ILCE-7RM5", "ILCE-7M3"))
            self.assertEqual(model.card_slot, {"ILME-FX6": "B", "ILCE-7M3": None}.get(model.id, "1"))
            self.assertEqual(model.settings_size, 20_971_520)
            with self.assertRaises(FrozenInstanceError):
                model.platform = "different"
        for value in ("ZV-E10", "ILCE-7C", "", None, {}):
            with self.subTest(value=value), self.assertRaises(StockRecoveryError):
                sd_models.get_sd_model(value)
        self.assertEqual(sd_models.get_sd_model("ILCE-1").initrd_asset,
                         sd_models.get_sd_model("ILCE-7SM3").initrd_asset)
        self.assertNotEqual(sd_models.get_sd_model("ILCE-1").source_version,
                            sd_models.get_sd_model("ILCE-7SM3").source_version)

    def test_new_structural_mapping_does_not_use_m4_sector_hash(self):
        for model_id in NEW_MODELS:
            with self.subTest(model=model_id):
                model = sd_models.get_sd_model(model_id)
                data = bytearray(512)
                data[:4] = b"8246"
                struct.pack_into("<4I", data, 32, model.sdm2_updater_start,
                                 model.updater_size // model.sdm2_unit_bytes, model.sdm2_type, 0xffffffff)
                struct.pack_into("<4I", data, 48, model.sdm2_settings_start,
                                 model.settings_size // model.sdm2_unit_bytes, model.sdm2_type, 0xffffffff)
                data[240:260] = b"camera-specific-data"
                stock_trigger._verify_sdm2(bytes(data), camera_model=model_id)
                for offset in (32, 36, 40, 44, 48, 52, 56, 60):
                    wrong = bytearray(data)
                    struct.pack_into("<I", wrong, offset, 0)
                    with self.assertRaisesRegex(RestoreError, "mapping mismatch"):
                        stock_trigger._verify_sdm2(bytes(wrong), camera_model=model_id)


class TrueP1Tests(unittest.TestCase):
    def fixture(self, model_id):
        source = (Path(".local/r5-backups-inspection/nflasha1.logical.A.img")
                  if model_id == "ILCE-7RM5" else RESEARCH / P1_FIXTURES[model_id])
        if not source.is_file():
            self.skipTest(f"External stock P1 fixture missing: {source}")
        model = sd_models.get_sd_model(model_id)
        raw = source.read_bytes()
        self.assertLessEqual(len(raw), model.updater_size)
        # Distribution FAT images can be trimmed. This explicitly synthetic
        # full-partition fixture adds a sentinel in the non-filesystem tail.
        return raw.ljust(model.updater_size, b"\xa5")

    def test_zero_length_live_kernel_rejected_even_with_self_consistent_md5(self):
        for model_id in ("ILCE-7M4", "ILCE-7RM5"):
            with self.subTest(model=model_id):
                fs = Fat(self.fixture(model_id))
                # Keep a real stock initrd and valid FAT allocation, but model
                # a damaged kernel directory entry whose visible size is zero.
                kernel_entry = fs.locate("boot/vmlinux.bin")[0]
                struct.pack_into("<I", fs.data, kernel_entry + 28, 0)
                self.assertEqual(fs.read("boot/vmlinux.bin"), b"")
                checksums = b"".join(hashlib.md5(content).hexdigest().encode() +
                                     b"  ./" + name.encode() + b"\n"
                                     for name, content in (("boot/vmlinux.bin", b""),
                                                           ("boot/initrd.img", fs.read("boot/initrd.img"))))
                fs.replace("p1chksum", checksums)
                broken = fs.bytes()
                before = hashlib.sha256(broken).hexdigest()
                for action in (stock_profiles.inspect_environment, stock_updater_source.reconstruct):
                    with self.subTest(action=action.__name__), \
                         self.assertRaisesRegex(StockRecoveryError, "kernel is empty") as caught:
                        action(broken, camera_model=model_id)
                    self.assertEqual(caught.exception.code, "UPDATER_KERNEL")
                    self.assertEqual(hashlib.sha256(broken).hexdigest(), before)

    def test_true_partition_geometry_matches_independent_sony_config(self):
        for model_id, relative in PARTINF_FIXTURES.items():
            with self.subTest(model=model_id):
                source = RESEARCH / relative
                if not source.is_file():
                    self.skipTest(f"External Sony partinf missing: {source}")
                rows = re.findall(r"^(0x[0-9a-f]+),(0x[0-9a-f]+),(0x[0-9a-f]+),(0x[0-9a-f]+)",
                                  source.read_text(errors="replace"), re.MULTILINE | re.IGNORECASE)
                sector = bytearray(512)
                sector[:4] = b"8246"
                for index, row in enumerate(rows[:2]):
                    struct.pack_into("<4I", sector, 32 + 16 * index, *(int(value, 16) for value in row))
                stock_trigger._verify_sdm2(bytes(sector), camera_model=model_id)

    def test_real_p1_inspection_and_known_live_kernel_retention_all_models(self):
        for model_id in sd_models.SUPPORTED_GUIDED_MODELS:
            if sd_models.get_sd_model(model_id).recovery_transport != "sd":
                continue
            with self.subTest(model=model_id):
                original = self.fixture(model_id)
                environment = stock_profiles.inspect_environment(original, camera_model=model_id)
                self.assertTrue(environment["updater_environment_known"])
                fs = Fat(original)
                kernel = fs.read("boot/vmlinux.bin")
                changed_kernel = kernel[:-1] + bytes((kernel[-1] ^ 1,))
                fs.replace("boot/vmlinux.bin", changed_kernel)
                modified = fs.bytes()
                candidate, proof = stock_updater_source.reconstruct(modified, camera_model=model_id)
                self.assertFalse(proof["initrd_replaced"])
                self.assertTrue(proof["checksum_repaired"])
                self.assertEqual(Fat(candidate).read("boot/vmlinux.bin"), changed_kernel)
                self.assertEqual(Fat(candidate).read("boot/initrd.img"), fs.read("boot/initrd.img"))
                self.assertEqual(stock_updater_source.reconstruct(candidate, camera_model=model_id)[0], candidate)

    def test_real_p1_corrupt_initrd_repair_preserves_live_data_all_models(self):
        for model_id in sd_models.SUPPORTED_GUIDED_MODELS:
            if sd_models.get_sd_model(model_id).recovery_transport != "sd":
                continue
            with self.subTest(model=model_id):
                original = self.fixture(model_id)
                fs = Fat(original)
                initrd = fs.read("boot/initrd.img")
                fs.replace("boot/initrd.img", bytes((initrd[0] ^ 1,)) + initrd[1:])
                kernel = fs.read("boot/vmlinux.bin")
                live_kernel = kernel[:-1] + bytes((kernel[-1] ^ 1,))
                fs.replace("boot/vmlinux.bin", live_kernel)
                broken = fs.bytes()
                before = all_files(Fat(broken))
                candidate, proof = stock_updater_source.reconstruct(broken, camera_model=model_id)
                model = sd_models.get_sd_model(model_id)
                asset = stock_updater_source.ASSET_DIR / model.initrd_asset[0]
                self.assertTrue(proof["initrd_replaced"])
                self.assertTrue(proof["checksum_repaired"])
                after = all_files(Fat(candidate))
                self.assertEqual(after["BOOT/INITRD.IMG"], asset.read_bytes())
                self.assertEqual(after["BOOT/VMLINUX.BIN"], live_kernel)
                self.assertEqual({key: value for key, value in before.items()
                                  if key not in ("BOOT/INITRD.IMG", "P1CHKSUM")},
                                 {key: value for key, value in after.items()
                                  if key not in ("BOOT/INITRD.IMG", "P1CHKSUM")})
                self.assertEqual(candidate[512:Fat(candidate).root_start],
                                 broken[512:Fat(broken).root_start])
                self.assertEqual(candidate[Fat(candidate).total:], broken[Fat(broken).total:])
                self.assertEqual(stock_updater_source.reconstruct(candidate, camera_model=model_id)[0], candidate)

    def test_new_models_reject_missing_or_corrupt_bundled_asset(self):
        for model_id in NEW_MODELS:
            if sd_models.get_sd_model(model_id).recovery_transport != "sd":
                continue  # ILCE-7M3 uses the USB updater, not SD initrd assets.
            with self.subTest(model=model_id), tempfile.TemporaryDirectory() as directory:
                fs = Fat(self.fixture(model_id))
                target = fs.read("boot/initrd.img")
                fs.replace("boot/initrd.img", bytes((target[0] ^ 1,)) + target[1:])
                broken = fs.bytes()
                with patch.object(stock_updater_source, "ASSET_DIR", Path(directory)):
                    with self.assertRaisesRegex(StockRecoveryError, "Missing bundled"):
                        stock_updater_source.reconstruct(broken, camera_model=model_id)
                    asset = Path(directory) / sd_models.get_sd_model(model_id).initrd_asset[0]
                    asset.write_bytes(b"wrong reference")
                    with self.assertRaisesRegex(StockRecoveryError, "differs from reviewed extraction"):
                        stock_updater_source.reconstruct(broken, camera_model=model_id)

    def test_true_p1_trigger_sparse_replay_and_idempotence_all_models(self):
        for model_id in sd_models.SUPPORTED_GUIDED_MODELS:
            if sd_models.get_sd_model(model_id).recovery_transport != "sd":
                continue
            with self.subTest(model=model_id):
                model = sd_models.get_sd_model(model_id)
                updater = self.fixture(model_id)
                settings = settings_fixture(b"\x00\x04").ljust(model.settings_size, b"\xa5")
                before = Fat(settings).read("Backup.bin")
                part, candidate, proof = stock_trigger.build(settings, updater, camera_model=model_id)
                self.assertEqual(replay(settings, [part]), candidate)
                fs = Fat(candidate)
                self.assertEqual(fs.read("updater/mode"), b"")
                self.assertEqual(fs.read("updater/mode5"), b"")
                self.assertEqual(fs.read("updater/dat4"), b"\0\0")
                self.assertEqual(fs.read("Backup.bin"), before)
                self.assertEqual(proof["plan"]["target"], f"slot{model.card_slot}:/BODYDATA.DAT")
                again, unchanged, second = stock_trigger.build(candidate, updater, camera_model=model_id)
                self.assertIsNone(again)
                self.assertEqual(unchanged, candidate)
                self.assertEqual(second["sparse_sectors"], [])

