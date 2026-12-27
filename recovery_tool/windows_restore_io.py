"""Windows worker restore disk admission and supplemental local I/O evidence.

This adapter never sends camera commands or changes transaction state. The shared
backend remains responsible for snapshot verification and restore decisions.
"""
from __future__ import annotations

from contextlib import contextmanager
import errno
import json
from pathlib import Path
import shutil
import sys
import traceback

from . import durable_file
from .task_backend import Backend, _restore_snapshot_folder
from .sd_models import CXD90045_STORAGE_IDS, ARM64_STORAGE_IDS

MIB = 1024 * 1024
# NOR extraction/repacking and receipt/temp-file headroom, on the job volume.
NOR_AND_METADATA_RESERVE = 512 * MIB
EMMC_REGIONS = ("nflashaB0", "nflashaB1", "nflasha")


def _json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def _existing_parent(path: Path) -> Path:
    path = path.resolve()
    while not path.exists():
        if path.parent == path:
            raise FileNotFoundError(str(path))
        path = path.parent
    return path


def disk_evidence(path: Path) -> dict:
    """Disk inspection must never obscure the primary failure."""
    try:
        volume = _existing_parent(path)
        usage = shutil.disk_usage(volume)
        return {"path": str(path), "volume": str(volume), "free_bytes": usage.free,
                "total_bytes": usage.total, "used_bytes": usage.used}
    except Exception as exc:
        return {"path": str(path), "disk_usage_error": f"{type(exc).__name__}: {exc}"}


def _size(path: Path, declared: object) -> int:
    if type(declared) is not int or declared <= 0:
        raise ValueError(f"Invalid snapshot byte count: {path}")
    if path.is_symlink() or not path.is_file() or path.stat().st_size != declared:
        raise ValueError(f"Snapshot file size differs from receipt: {path}; expected_bytes={declared}")
    return declared


def _retained_bytes(folder: Path, limit: int) -> int:
    if not folder.is_dir() or folder.is_symlink():
        return 0
    return min(limit, sum(p.stat().st_size for p in folder.rglob("*")
                          if p.is_file() and not p.is_symlink()))


def restore_space_estimate(target: Path, job: Path) -> dict:
    """Estimate additional bytes, excluding the already-present target backup.

    Capture retains two segmented passes AND two assembled images (4R).
    Decryption adds D; transaction preparation references files without copying.
    Immediate fragment evidence reserves two readbacks plus one scratch copy
    (3D worst-case changed contents). NOR/temp metadata reserves another 512 MiB.
    This is admission headroom, not a guarantee against arbitrary repeated I/O
    failures retaining partial files. Native I/O failures remain fully reported.
    """
    target = _restore_snapshot_folder(Path(target).expanduser().resolve())
    verified = _json(target / "verified.json")
    raw_sizes = {name: _size(target / f"{name}.raw.bin", verified[name]["bytes"])
                 for name in EMMC_REGIONS}
    decrypted = _json(target / "decrypted/manifest.json")
    if decrypted.get("status") != "VERIFIED" or not decrypted.get("partitions"):
        raise ValueError(f"Verified decrypted manifest required: {target}")
    plain = 0
    plain_files = []
    for row in decrypted["partitions"]:
        file = (target / "decrypted" / row["file"]).resolve()
        if not file.is_relative_to((target / "decrypted").resolve()):
            raise ValueError("Decrypted snapshot file escapes snapshot directory")
        plain += _size(file, row["bytes"])
        plain_files.append((file.name, row["bytes"]))
    raw = sum(raw_sizes.values())
    stage = job / "scoped-stage"
    capture_remaining = 0
    decrypted_remaining = 0
    planned = plain
    if (stage / "manifest.json").is_file():
        # Current task already prepared: no new capture/decryption is performed.
        manifest = _json(stage / "manifest.json")
        parts = manifest["metadata"]["offline_plan"]["partitions"]
        fragments = [f for part in parts for f in part["fragments"]]
        state = _json(stage / "journal.json")
        completed = len(state.get("fragment_results", []))
        if completed > len(fragments):
            raise ValueError("Restore fragment journal exceeds plan")
        planned = sum(f["sectors"] * 512 for f in fragments[completed:])
    else:
        current = job / "current-snapshot"
        for name, size in raw_sizes.items():
            for suffix in ("raw.bin", "repeat.bin"):
                path = current / f"{name}.{suffix}"
                retained = min(size, path.stat().st_size) if path.is_file() and not path.is_symlink() else 0
                capture_remaining += size - retained
            for read in ("first", "second"):
                capture_remaining += size - _retained_bytes(current / "segments" / f"{name}.{read}", size)
        # Only complete named plaintext outputs can be reused. Manifests,
        # interrupted files and .partial files must not reduce future demand.
        retained_plain = 0
        for name, size in plain_files:
            path = current / "decrypted" / name
            if path.is_file() and not path.is_symlink() and path.stat().st_size == size:
                retained_plain += size
        decrypted_remaining = plain - retained_plain
    readback = 3 * planned
    required = capture_remaining + decrypted_remaining + readback + NOR_AND_METADATA_RESERVE
    return {"target_snapshot": str(target), "job_dir": str(job), "raw_emmc_bytes": raw,
            "decrypted_bytes": plain, "capture_remaining_bytes": capture_remaining,
            "decrypted_remaining_bytes": decrypted_remaining, "readback_reserve_bytes": readback,
            "nor_metadata_reserve_bytes": NOR_AND_METADATA_RESERVE, "required_bytes": required,
            "formula": "remaining(4*raw_eMMC + decrypted) + 3*remaining_fragment_bytes + 536870912; target files referenced, not copied"}


def exception_evidence(exc: BaseException | None) -> dict:
    chain, seen = [], set()
    original = exc
    while exc is not None and id(exc) not in seen:
        seen.add(id(exc))
        chain.append({"type": type(exc).__name__, "message": str(exc),
                      **{key: getattr(exc, key, None) for key in
                         ("errno", "winerror", "filename", "filename2", "operation", "io_details")}})
        exc = exc.__cause__ or exc.__context__
    return {"exception_chain": chain,
            "traceback": "".join(traceback.format_exception(type(original), original, original.__traceback__)) if original else None}


def _safe_progress(progress, event):
    if progress is not None:
        try:
            progress(event)
        except Exception:
            pass


def _diagnostic(progress, stage: str, evidence: dict):
    # JSON in message is intentional: the desktop activity log retains message,
    # while extra event fields alone are not persisted in native-session.log.
    _safe_progress(progress, {"stage": stage,
                             "message": json.dumps(evidence, ensure_ascii=False, default=str),
                             **evidence})


class WindowsRestoreBackend(Backend):
    """Installed by windows.worker_entry only; no shared backend policy changes."""

    @contextmanager
    def _diagnostics(self, job: Path, progress):
        failure_seen = False

        def wrapped(event):
            nonlocal failure_seen
            _safe_progress(progress, event)
            if event.get("stage") == "restore_failure":
                failure_seen = True
                _diagnostic(progress, "windows_restore_failure", {
                    "event": event, **exception_evidence(sys.exc_info()[1]),
                    "disk": disk_evidence(job)})

        previous = getattr(durable_file, "windows_io_observer", None)

        def observer(event):
            _safe_progress(previous, event)
            _safe_progress(progress, event)

        durable_file.windows_io_observer = observer
        try:
            yield wrapped, lambda: failure_seen
        except Exception as exc:
            _diagnostic(progress, "windows_restore_exception", {
                **exception_evidence(exc), "disk": disk_evidence(job)})
            raise
        finally:
            durable_file.windows_io_observer = previous

    def connection_stability(self, stop_file, progress=None, *, camera_model="ILCE-7M4", boot0=None):
        """Use only the main-process allocated diagnostic receipt/stop ID."""
        import re
        from . import task_worker
        from .connection_stability import run
        folder = task_worker.APP_ROOT / "StabilityChecks"
        stop = Path(stop_file)
        if (folder.is_symlink() or stop.is_symlink() or not stop.is_absolute() or
                stop.parent.resolve() != folder.resolve() or
                re.fullmatch(r"[0-9a-f]{32}\.stop", stop.name) is None):
            raise ValueError("Invalid stability stop-file path")
        receipt = stop.with_suffix(".json")
        if receipt.is_symlink() or receipt.exists():
            raise FileExistsError(f"New stability check ID required: {receipt}")
        folder.mkdir(parents=True, exist_ok=True)
        return run(self, receipt, stop_requested=stop.exists, progress=progress,
                   camera_model=camera_model, boot0=boot0)

    def _preflight(self, target: Path, job: Path, progress):
        estimate = restore_space_estimate(target, job)
        disk = disk_evidence(job)
        if "free_bytes" not in disk:
            raise OSError(f"Cannot inspect restore destination free space: {disk}")
        evidence = {**estimate, **disk}
        _diagnostic(progress, "windows_restore_space", evidence)
        if disk["free_bytes"] < estimate["required_bytes"]:
            exc = OSError(errno.ENOSPC,
                          f"Restore needs required_bytes={estimate['required_bytes']}; "
                          f"free_bytes={disk['free_bytes']}; path={job}; formula={estimate['formula']}", str(job))
            exc.io_details = evidence
            raise exc

    def prepare(self, kind, inputs, output_dir, progress=None):
        if kind != "scoped_restore":
            return super().prepare(kind, inputs, output_dir, progress)
        job = Path(output_dir).expanduser().resolve()
        with self._diagnostics(job, progress) as (wrapped, _):
            # Internal plan preparation refers to a captured current_snapshot;
            # restore_run already performed admission before any camera work.
            # Raw eMMC snapshots use snapshot.json (not the legacy
            # verified.json + decrypted/manifest.json layout), so their native
            # validation and small journal do not require the M4 space estimate.
            raw_target = inputs.get("camera_model") in CXD90045_STORAGE_IDS
            if not raw_target and inputs.get("camera_model") in ARM64_STORAGE_IDS:
                from . import m3_storage
                raw_target = m3_storage.resolve_snapshot(
                    inputs["target_snapshot"], camera_model=inputs["camera_model"]) is not None
            if not inputs.get("current_snapshot") and not raw_target:
                self._preflight(Path(inputs["target_snapshot"]), job, wrapped)
            return super().prepare(kind, inputs, output_dir, wrapped)

    def restore_run(self, job_dir, progress=None):
        job = Path(job_dir).expanduser().resolve()
        with self._diagnostics(job, progress) as (wrapped, failure_seen):
            task = _json(job / "task.json")
            raw_m3 = (task.get("m3_raw_storage") is True or
                      task.get("inputs", {}).get("camera_model") in CXD90045_STORAGE_IDS)
            if not raw_m3:
                self._preflight(Path(task["inputs"]["target_snapshot"]), job, wrapped)
            result = super().restore_run(job_dir, wrapped)
            if result.get("status") not in {"VERIFIED", "SUCCESS"} and not failure_seen():
                _diagnostic(progress, "windows_restore_result", {
                    "result": result, "disk": disk_evidence(job),
                    "note": "Backend returned a failure result; see recorded event/receipt for origin"})
            return result
