"""Replay the two-stage USB and serial protocols entirely in memory."""
from collections import deque
from contextlib import ExitStack
import hashlib
import json
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import Mock, patch

from recovery_tool import bridge, card_connection, connection_stability, ram_payloads as ram, write_transaction as tx
from recovery_tool.task_backend import Backend, CONNECTION_PAYLOAD_SHA256
from recovery_tool.transport import (FastbootTransport, FastbootIdentityError, UsbBackend,
                                    StageOnePending, fastboot_products)
from recovery_tool.sd_models import SUPPORTED_GUIDED_MODELS

M3 = "ILCE-7M3"


class Wire:
    """Model the two command loops, including the one-way Thumb handoff."""
    def __init__(self, pair, *, stage=1):
        self.stage = stage
        self.memory = {0xfe020000: pair.stage1[:-4] + b"live"}
        self.blocks = {"nflasha": b"S" * 512, "nflasha2": b"a" * (66 * 1024)}
        self.commands = []
        self.replies = deque()
        self.closed = 0
        self.remaining = 0
        self.bad_stage2 = False
        self.corrupt_load = False
        self.ignore_flash = False

    def close(self):
        self.closed += 1

    def read(self, count, timeout_ms):
        value = self.replies.popleft()
        assert len(value) <= count
        return value

    def write(self, data, timeout_ms):
        assert not self.replies
        if self.remaining:
            assert len(data) <= min(self.remaining, 4096 if self.stage == 1 else 65536)
            self.blob += data
            self.remaining -= len(data)
            if not self.remaining:
                self.replies.append(b"OKAY")
        else:
            self.commands.append(data.decode())
            self.dispatch(self.commands[-1])
        return len(data)

    def dispatch(self, command):
        reply = self.replies.append
        if command.startswith("getvar:"):
            key = command[7:]
            values = {"product": "A7R3", "version": "0.4",
                      "serialno": "A7R3-fastboot" if self.stage == 1 else "A7R3-stage2",
                      "version-bootloader": "m3-stage2-raw-20261216",
                      "read-only": "yes" if self.bad_stage2 else "no"}
            if key.startswith("partition-size:"):
                assert self.stage == 2
                values[key] = f"0x{len(self.blocks[key.split(':')[1]]):08x}"
            reply(b"OKAY" + values[key].encode())
        elif command.startswith("oem peek:"):
            assert self.stage == 1
            _, addr, size = command.split(":")
            addr, size = int(addr, 16), int(size, 16)
            assert 0 < size <= 4096
            base = 0xfe300000 if addr >= 0xfe300000 else 0xfe020000
            view = self.memory[base][addr-base:addr-base+size]
            if base == 0xfe020000:
                assert addr + size <= base + 0x1970
            for i in range(0, len(view), 16):
                words = struct.iter_unpack("<I", view[i:i+16])
                reply((f"INFO{addr+i:08x}:" + "".join(f" {w:08x}" for w, in words)).encode())
            reply(b"OKAY")
        elif command.startswith("download:"):
            self.remaining = int(command[9:], 16)
            self.blob = b""
            reply(b"DATA" + command[9:].encode())
        elif command == "oem load:fe300000":
            self.memory[0xfe300000] = self.blob if not self.corrupt_load else b"z" * len(self.blob)
            reply(b"INFOloaded")
            reply(b"OKAY")
        elif command == "oem call:fe300001":
            assert self.stage == 1
            self.stage = 2  # No OKAY for this non-returning call.
        elif command.startswith("fetch:"):
            assert self.stage == 2
            _, part, start, size = command.split(":")
            start, size = int(start, 16), int(size, 16)
            assert 0 < size <= 65536
            data = self.blocks[part][start:start+size]
            reply(f"DATA{size:08x}".encode())
            for pos in range(0, size, 32768):
                reply(data[pos:pos+32768])
            reply(b"OKAY")
        elif command == "flash:nflasha2":
            assert self.stage == 2
            old = self.blocks["nflasha2"]
            # This fixture changes only the second sector.
            assert self.blob == tx.sparse_fragment(len(old)//512, 1, b"b"*512)
            if not self.ignore_flash:
                self.blocks["nflasha2"] = old[:512] + b"b"*512 + old[1024:]
            reply(b"OKAY")
        elif command == "oem emmc-init":
            reply(b"OKAY")
        elif command == "reboot":
            reply(b"OKAY")
        else:
            raise AssertionError(command)


class PairedTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.tmp = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        assets = []
        for i, (name, length, _) in enumerate(ram.M3_ASSETS):
            blob = bytes([i + 1]) * length
            (self.tmp / name).parent.mkdir(parents=True,exist_ok=True)
            (self.tmp / name).write_bytes(blob)
            assets.append((name, length, hashlib.sha256(blob).hexdigest()))
        stack.enter_context(patch.object(ram, "ASSET_DIR", self.tmp))
        stack.enter_context(patch.object(ram, "M3_ASSETS", tuple(assets)))
        stack.enter_context(patch("recovery_tool.card_connection.native_writer_blockers", return_value=[]))
        self.pair = ram.load_pair(M3)
        self.task = {"inputs": {"camera_model": M3, "port": "simulated"}, **ram.pair_metadata(M3)}

    def test_records_and_sender_cleanup(self):
        body = self.pair.stage1
        records = list(bridge.arm32_records(body))
        self.assertEqual(records, [
            bridge.record(0, 0x8cb102dc), bridge.record(1, 0xfe020000, body[:4084]),
            bridge.record(1, 0xfe020ff4, body[4084:]), bridge.record(0xffff, 0xfe020001),
            bridge.record(0, 0x8cb102dc)])
        for sender in (b"uart_boot 1", b"uart_boot 2", b"zve10_uart_od 15"):
            b = bridge.Bridge("fake", serial_factory=lambda *a, **kw: None)
            sent = []
            b.send = lambda kind, data=b"": sent.append((kind, data))
            b.ack = lambda **kw: {1: sender, 9: bytes([0, 5, 1, 0, 0, 0, 0])}.get(sent[-1][0], b"")
            b.boot_arm32(body, sleep=lambda _: None, monotonic=iter([0, 16]).__next__)
            self.assertEqual([data for kind, data in sent if kind == 4], records)
            self.assertEqual([kind for kind, _ in sent if kind != 9], [1, 3, 2] + [4]*5 + [3])
            self.assertIn((3, b"\0"), sent)
            with patch.object(b, "blob", side_effect=bridge.BridgeError("short transfer")):
                with self.assertRaisesRegex(bridge.BridgeError, "short transfer"):
                    b.boot_arm32(body, sleep=lambda _: None)
                self.assertEqual(sent[-1], (3, b"\0"))

    def test_probe_never_hands_off_and_uncertain_job_cannot_continue_stage1(self):
        wire = Wire(self.pair)
        with patch("recovery_tool.transport.UsbBackend", return_value=wire) as usb, \
             patch("recovery_tool.task_backend.list_ports", return_value=[]), \
             patch("recovery_tool.task_backend.board_install.bootsel_volumes", return_value=[]), \
             patch("recovery_tool.task_backend.Bridge") as board:
            probe = Backend().connection_probe(camera_model=M3)
            self.assertEqual(probe["data"]["mode"], "STAGE1")
            self.assertFalse(probe["capability_verified"])
            with self.assertRaises(StageOnePending):
                Backend()._transport(self.task, None, allow_bridge=False)
            self.assertTrue(all(c.startswith("getvar:") for c in wire.commands))
            with Backend()._transport(self.task, None) as device:
                self.assertEqual(device.verify_product(), "A7R3")
            board.assert_not_called()
            usb.assert_called_with(serial=("A7R3-fastboot", "A7R3-stage2"))
        self.assertEqual(wire.memory[0xfe300000], self.pair.stage2)
        self.assertEqual(wire.commands.count("oem call:fe300001"), 1)
        self.assertEqual(wire.closed, 4)

    def test_explicit_bridge_entry_and_cross_model_failure(self):
        wire = Wire(self.pair)
        with patch("recovery_tool.transport.UsbBackend", return_value=wire), \
             patch("recovery_tool.task_backend._BridgeDiagnostic"), \
             patch("recovery_tool.task_backend.Bridge") as board:
            with Backend()._transport(self.task, None, force_bridge=True) as device:
                self.assertTrue(device.paired)
            sender = board.return_value.__enter__.return_value
            self.assertEqual(sender.boot_arm32.call_args.args[0], self.pair.stage1)
            sender.wait_uart.assert_not_called()
            with self.assertRaises(FastbootIdentityError):
                FastbootTransport(wire, camera_model="ILCE-7M4")
            (self.tmp / ram.M3_ASSETS[1][0]).write_bytes(b"changed")
            with self.assertRaisesRegex(ValueError, "changed"):
                Backend()._transport(self.task, None, force_bridge=True)
            self.assertEqual(board.call_count, 1)

    def test_stage1_close_failure_stops_explicit_entry_before_download(self):
        wire = Wire(self.pair)
        wire.close = Mock(side_effect=OSError("dispose failed"))
        with patch("recovery_tool.transport.UsbBackend", return_value=wire), \
             patch("recovery_tool.task_backend.list_ports", return_value=["mock"]), \
             patch("recovery_tool.task_backend.board_install.bootsel_volumes", return_value=[]), \
             patch("recovery_tool.task_backend.Bridge") as board:
            board.return_value.__enter__.return_value.ping.return_value = b"uart_boot 2"
            result = Backend().connection_enter_ram(confirmed=True, camera_model=M3)
            self.assertEqual(result["data"]["status"], "ERROR")
            self.assertIn("dispose failed", result["data"]["message"])
            self.assertTrue(all(c.startswith("getvar:") for c in wire.commands))
            wire.close.assert_called_once()

    def test_different_abi_or_staged_bytes_stop_before_call(self):
        for wrong_first in (True, False):
            wire = Wire(self.pair)
            if wrong_first:
                wire.memory[0xfe020000] = b"X" * len(self.pair.stage1)
            else:
                wire.corrupt_load = True
            with self.assertRaisesRegex(FastbootIdentityError, "bytes differ"):
                FastbootTransport(wire, camera_model=M3, handoff=self.pair)
            self.assertEqual(wire.closed, 1)
            self.assertNotIn("oem call:fe300001", wire.commands)
            if wrong_first:
                self.assertFalse(any(c.startswith("download:") for c in wire.commands))

    def test_wrong_stage2_capability_is_fatal_without_replay(self):
        wire = Wire(self.pair)
        wire.bad_stage2 = True
        with patch("recovery_tool.transport.UsbBackend", return_value=wire), \
             patch("recovery_tool.task_backend._BridgeDiagnostic"), \
             patch("recovery_tool.task_backend.Bridge") as board:
            with self.assertRaisesRegex(FastbootIdentityError, "capability"):
                Backend()._transport(self.task, None, force_bridge=True)
            self.assertEqual(wire.closed, 1)
            self.assertEqual(wire.commands.count("oem call:fe300001"), 1)
            self.assertEqual(board.call_count, 1)

    def test_descriptor_and_configuration_stay_on_the_paired_session(self):
        dev = Mock(iSerialNumber=3)
        with patch("usb.core.find", return_value=[dev]) as find, \
             patch("usb.util.get_langids", return_value=(0x409,)), \
             patch("usb.util.get_string", return_value="ZVE10-fastboot"), \
             patch("usb.control.get_configuration", side_effect=[1, 0, 2]), \
             patch("usb.util.claim_interface") as claim, patch("usb.util.release_interface"), \
             patch("usb.util.dispose_resources") as dispose:
            UsbBackend(serial="ZVE10-fastboot").close()
            find.assert_called_once_with(find_all=True, idVendor=0x18d1, idProduct=0x4ee0, backend=None)
            dev.set_configuration.assert_not_called()
            UsbBackend(serial="ZVE10-fastboot").close()
            dev.set_configuration.assert_called_once_with(1)
            with self.assertRaises(FastbootIdentityError):
                UsbBackend(serial="ZVE10-fastboot")
            self.assertEqual(dispose.call_count, 3)
            self.assertEqual(claim.call_count, 2)

    def test_card_exit_records_runtime_and_selected_model_separately(self):
        wire = Wire(self.pair, stage=2)
        journal = self.tmp / "exit.json"
        with patch("recovery_tool.transport.UsbBackend", return_value=wire):
            result = card_connection.return_normal(
                journal_path=journal, camera_model=M3, ignore_historical_tasks=True,
                normal_probe=iter([None, {"status": "MSC"}]).__next__)
        self.assertTrue(result["reboot_sent"])
        self.assertEqual(wire.commands.count("reboot"), 1)
        receipt = json.loads(journal.read_text())
        self.assertEqual((receipt["camera_model"], receipt["product"]), (M3, "A7R3"))

    def test_stability_entry_pins_both_stages(self):
        backend = Mock()
        backend.connection_probe.return_value = {"control": {"status": "READY"}, "data": {"status": "READY"}}
        backend._transport.return_value = FastbootTransport(Wire(self.pair, stage=2), camera_model=M3)
        clock = [0]
        result = connection_stability.run(
            backend, self.tmp / "sample.json", camera_model=M3, duration_seconds=1,
            monotonic=lambda: clock[0], sleep=lambda t: clock.__setitem__(0, clock[0]+t))
        self.assertEqual(result["status"], "VERIFIED")
        pins = backend._transport.call_args.args[0]
        self.assertEqual(pins["stage2_sha256"], ram.M3_ASSETS[1][2])
        self.assertEqual(pins["payload_sha256"], ram.M3_ASSETS[0][2])

    def test_paired_fragment_requires_direct_readback_before_confirmation(self):
        for fail in (False, True):
            wire = Wire(self.pair, stage=2)
            wire.ignore_flash = fail
            job = self.tmp / str(fail)
            before = self.tmp / "old"
            target = self.tmp / "new"
            before.write_bytes(wire.blocks["nflasha2"])
            target.write_bytes(b"a"*512 + b"b"*512 + before.read_bytes()[1024:])
            tx.prepare(job, kind="stock_sd_recovery", reboot=True, input_files=[],
                       identity=[{"region": "nflasha", "bytes": 512,
                                  "sha256": hashlib.sha256(wire.blocks["nflasha"]).hexdigest()}],
                       regions=[{"name": "nflasha2", "original": before, "target": target}])
            factory = lambda: FastbootTransport(wire, camera_model=M3)
            if fail:
                with self.assertRaisesRegex(tx.TransactionError, "readback differs"):
                    tx.apply(job, transport_factory=factory)
                state = json.loads((job / "journal.json").read_text())
                self.assertEqual(state["status"], "UNKNOWN_AFTER_WRITE")
                self.assertTrue(state["inflight"])
                self.assertEqual(state["confirmed_fragments"], 0)
                self.assertNotIn("reboot", wire.commands)
            else:
                state = tx.apply(job, transport_factory=factory)
                self.assertEqual(state["status"], "REBOOT_ACKNOWLEDGED")
                self.assertEqual(state["confirmed_fragments"], 1)
                self.assertEqual(wire.commands.count("reboot"), 1)
                self.assertEqual(wire.blocks["nflasha2"], target.read_bytes())
            self.assertEqual(wire.commands.count("flash:nflasha2"), 1)
            flash = wire.commands.index("flash:nflasha2")
            self.assertEqual(wire.commands[flash+1], "fetch:nflasha2:00000200:00000200")

    def test_arm64_retains_sector_count_ack_and_model_scope(self):
        for model in SUPPORTED_GUIDED_MODELS:
            job = self.tmp / model
            if model == M3:
                with self.assertRaisesRegex(ValueError, "original ILCE-7M3"):
                    Backend().prepare("stock_sd_recovery", {"camera_model": model, "sd_ready": True}, job)
                continue
            Backend().prepare("stock_sd_recovery", {"camera_model": model, "sd_ready": True}, job)
            task = json.loads((job / "task.json").read_text())
            if model not in ("ILCE-7M4", "ILCE-7RM5"):
                self.assertEqual(task["payload_sha256"], CONNECTION_PAYLOAD_SHA256)
            self.assertIn("CXD90057-fastboot", fastboot_products(model))
            self.assertNotIn("ZVE10", fastboot_products(model))
        from recovery_tool.task_backend import _check_model_scope
        _check_model_scope("full_backup", {"camera_model": M3})
        wire = Wire(self.pair, stage=2)
        wire.ignore_flash = True
        device = FastbootTransport(wire, require_product=False)
        payload = tx.sparse_fragment(132, 1, b"b"*512)
        with self.assertRaisesRegex(tx.TransactionError, "sector count"):
            tx._write_response(device, "nflasha2", payload, 1)
