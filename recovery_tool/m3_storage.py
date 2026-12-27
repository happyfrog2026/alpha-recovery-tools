"""Raw physical eMMC snapshots for ARM32 and ARM64 models.

Double-read chunks, complete nflasha via EXT_CSD SEC_COUNT, boot0/boot1, and
delta restore. No SDM2 decryption or CP-NOR rebuild is required.
"""
from __future__ import annotations
from hashlib import sha256
import json
import os
from pathlib import Path
import tempfile
from .resumable_region_read import _durable_json, _hash_file
from .transport import FastbootError, USBReadError, DestinationIOError, FastbootIdentityError
from .sd_models import CXD90045_STORAGE_IDS, ARM64_STORAGE_IDS
import re

SCHEMA = 'camera-recovery-m3-raw-v1'
ARM64_SCHEMA = 'camera-recovery-arm64-raw-v1'
MODEL = 'ILCE-7M3'
REGIONS = ('nflashaB0', 'nflashaB1', 'nflasha')
BACKUP_CHUNK = 8 * 1024 * 1024
WRITE_CHUNK = 512 * 1024
RETRIES = 3


def emit(progress, stage, message, **fields):
    if progress:
        progress(dict(stage=stage, message=message, **fields))


def _schema_for(camera_model):
    if camera_model in CXD90045_STORAGE_IDS:
        return SCHEMA
    if camera_model in ARM64_STORAGE_IDS:
        return ARM64_SCHEMA
    return None


def resolve_snapshot(path, camera_model=None):
    p = Path(path).expanduser().resolve()
    candidates = (p, p/'snapshot')
    allowed = ({camera_model} if camera_model else
               set(CXD90045_STORAGE_IDS) | set(ARM64_STORAGE_IDS))
    for folder in candidates:
        manifest = folder/'snapshot.json'
        if manifest.is_file():
            row = json.loads(manifest.read_text())
            model = row.get('camera_model')
            if model in allowed and row.get('schema') == _schema_for(model):
                return dict(path=str(folder), camera_model=model)
    return None


def _regular(folder, name):
    if Path(name).name != name:
        raise ValueError('raw eMMC snapshot contains an invalid file name')
    p = folder/name
    if p.is_symlink() or not p.is_file():
        raise ValueError('raw eMMC snapshot file missing or symbolic: '+name)
    return p


def validate_snapshot(path, progress=None, camera_model=None):
    resolved = resolve_snapshot(path, camera_model)
    if resolved is None:
        raise ValueError('Select a raw eMMC snapshot or its parent task folder')
    folder = Path(resolved['path'])
    row = json.loads((folder/'snapshot.json').read_text())
    if row.get('schema') != _schema_for(row.get('camera_model')):
        raise ValueError('Raw eMMC snapshot schema does not match its camera model')
    if not row.get('complete') or set(row.get('regions', {})) != set(REGIONS):
        raise ValueError('Raw eMMC backup has not completed double-read verification')
    if row.get('firmware_model') and row['firmware_model'] != row.get('camera_model'):
        raise ValueError('Raw eMMC snapshot firmware model differs from its camera model')
    total = sum(r['size'] for r in row['regions'].values())
    verified = 0
    for name in REGIONS:
        region = row['regions'][name]
        if type(region.get('size')) is not int or region['size'] <= 0 or region['size'] % 512:
            raise ValueError('Raw eMMC snapshot has invalid region size')
        expected = 0
        for item in region['segments']:
            if item['offset'] != expected or not 0 < item['bytes'] <= BACKUP_CHUNK or item['bytes'] % 512:
                raise ValueError('Raw eMMC snapshot has invalid segment geometry')
            p = _regular(folder, item['file'])
            if p.stat().st_size != item['bytes'] or _hash_file(p) != item['sha256']:
                raise ValueError('Raw eMMC snapshot checksum differs: '+item['file'])
            expected += item['bytes']; verified += item['bytes']
            emit(progress, 'restore_local_verify', 'Verifying raw eMMC backup files', bytes=verified, total=total)
        if expected != region['size']:
            raise ValueError('Raw eMMC snapshot region coverage is incomplete')
    return folder, row


class Session:
    def __init__(self, connect, progress):
        self.connect, self.progress, self.transport = connect, progress, None
        self.budget = RETRIES

    def close(self):
        if self.transport is not None:
            try:
                self.transport.close()
            finally:
                self.transport = None

    def get(self):
        if self.transport is None:
            try:
                self.transport = self.connect('raw eMMC storage session')
            except (OSError, USBReadError, FastbootError) as exc:
                self.retry(exc)
        return self.transport

    def size(self, name):
        while True:
            try:
                return self.get().region_size(name)
            except (OSError, USBReadError, FastbootError) as exc:
                self.retry(exc)

    def retry(self, exc):
        while True:
            if (isinstance(exc, (DestinationIOError, FastbootIdentityError)) or
                    not isinstance(exc, (OSError, USBReadError, FastbootError)) or self.budget <= 0 or
                    (isinstance(exc, OSError) and exc.errno not in {None, 5, 6, 19, 32, 60, 110, 116})):
                raise exc
            self.budget -= 1
            emit(self.progress, 'm3_reconnect', 'Reconnecting raw eMMC RAM Fastboot', remaining=self.budget, reason=str(exc))
            try:
                self.close()
            except (OSError, FastbootError) as cleanup:
                if getattr(cleanup, 'usb_cleanup_dispose_failed', False):
                    raise
            try:
                self.transport = self.connect('raw eMMC storage USB interrupted; reconnect and reconcile')
                return
            except (OSError, USBReadError, FastbootError) as reconnect_error:
                exc = reconnect_error

    def progressed(self):
        self.budget = RETRIES

    def read(self, name, offset, size):
        while True:
            try:
                with tempfile.TemporaryDirectory(prefix='m3-read-') as tmp:
                    p = Path(tmp)/'read.bin'
                    self.get().read_region(name, p, offset=offset, length=size)
                    data = p.read_bytes()
                    if len(data) != size:
                        raise ValueError('Raw eMMC short storage read')
                    return data
            except (OSError, USBReadError, FastbootError) as exc:
                self.retry(exc)


FIRMWARE_MODEL_VERSION = re.compile(rb'(?:ILCE|ILME)-[A-Z0-9]+[ \t]+v[0-9]+\.[0-9]+')
# Some bodies (ILCE-1M2) store the firmware version and model as two adjacent
# NUL-terminated strings in WBI2 instead of the A7M4-style "ILCE-7M4 v3.00".
FIRMWARE_VERSION_MODEL_NUL = re.compile(
    rb'(?<![0-9.])([0-9]+\.[0-9]{2})\x00{1,32}((?:ILCE|ILME)-[A-Z0-9]+)')
FIRMWARE_NAME_FIELD = re.compile(rb'Name\s*=\s*((?:ILCE|ILME)-[A-Z0-9]+)')
FIRMWARE_SCAN_LIMIT = 64 * 1024 * 1024


def _range_from_nflasha(folder, nflasha, offset, length):
    out = bytearray()
    for segment in nflasha['segments']:
        start = segment['offset']; end = start + segment['bytes']
        if end <= offset or start >= offset + length:
            continue
        lo = max(offset, start); hi = min(offset + length, end)
        with (folder / segment['file']).open('rb') as stream:
            stream.seek(lo - start)
            out.extend(stream.read(hi - lo))
    if len(out) != length:
        raise ValueError('short raw eMMC firmware read')
    return bytes(out)


def identify_firmware_model(folder, row):
    """Read the model from the decoded SDM2 firmware version marker.

    This is independent of the selected model. It scans only the first
    FIRMWARE_SCAN_LIMIT bytes of each SDM2 slot, using the family AES-XTS key.
    """
    from . import decrypt_snapshot
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
    folder = Path(folder)
    nflasha = row.get('regions', {}).get('nflasha')
    if not nflasha:
        return None
    header = _range_from_nflasha(folder, nflasha, 0, 4096)
    temp_name = None
    try:
        # Close the file before decrypt_snapshot.table reopens it by path:
        # Windows refuses that reopen while the writer handle is still open.
        with tempfile.NamedTemporaryFile(dir=folder, prefix='sdm2-head-',
                                         suffix='.bin', delete=False) as stream:
            stream.write(header)
            # decrypt_snapshot.table checks the partition extents against file
            # size. A sparse temp file gives it that size without copying eMMC.
            stream.truncate(sum(s['bytes'] for s in nflasha['segments']))
            stream.flush()
            temp_name = Path(stream.name)
        try:
            entries = decrypt_snapshot.table(temp_name, camera_model=row.get('camera_model'))
        except RuntimeError:
            return None
    finally:
        if temp_name is not None:
            try:
                temp_name.unlink(missing_ok=True)
            except OSError:
                pass
    key = decrypt_snapshot.derive_key()
    null_candidates = set()
    name_candidates = set()
    for entry in entries:
        remaining = min(entry['bytes'], FIRMWARE_SCAN_LIMIT)
        offset = 0
        carry = b''
        while remaining > 0:
            count = min(16 * 1024 * 1024, remaining)
            raw = _range_from_nflasha(folder, nflasha,
                                      entry['start_sector'] * 512 + offset, count)
            plain = bytearray()
            for i in range(count // 512):
                tweak = (entry['start_sector'] + offset // 512 + i).to_bytes(16, 'little')
                decryptor = Cipher(algorithms.AES(key), modes.XTS(tweak)).decryptor()
                plain.extend(decryptor.update(raw[i * 512:(i + 1) * 512]) + decryptor.finalize())
            match = FIRMWARE_MODEL_VERSION.search(carry + plain)
            if match:
                text = match.group(0).decode('ascii', 'strict')
                model, version = text.rsplit(' v', 1)
                return {'camera_model': model, 'firmware_version': version}
            for match in FIRMWARE_VERSION_MODEL_NUL.finditer(carry + plain):
                null_candidates.add((match.group(2).decode('ascii', 'strict'),
                                     match.group(1).decode('ascii', 'strict')))
            for match in FIRMWARE_NAME_FIELD.finditer(carry + plain):
                name_candidates.add(match.group(1).decode('ascii', 'strict'))
            carry = bytes(plain[-64:])
            offset += count; remaining -= count
    if len(null_candidates) == 1:
        model, version = next(iter(null_candidates))
        return {'camera_model': model, 'firmware_version': version}
    # Last resort for layouts that expose only /setting's Name field. If both
    # a NUL-paired candidate and a name field exist they must agree.
    if len(name_candidates) == 1:
        model = next(iter(name_candidates))
        if not null_candidates or all(item[0] == model for item in null_candidates):
            version = next(iter(null_candidates))[1] if len(null_candidates) == 1 else None
            return {'camera_model': model, 'firmware_version': version}
    return None


def _save(path, data):
    with path.open('xb') as stream:
        stream.write(data);stream.flush();os.fsync(stream.fileno())


def backup(snapshot_dir, connect, progress=None, camera_model="ILCE-7M3"):
    folder = Path(snapshot_dir).expanduser().resolve()
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    schema = _schema_for(camera_model)
    if schema is None:
        raise ValueError('No raw eMMC profile for the selected camera model')
    manifest = folder/'snapshot.json'
    row = json.loads(manifest.read_text()) if manifest.exists() else dict(
        schema=schema, camera_model=camera_model, complete=False, raw=True,
        includes=['physical eMMC user area', 'boot0', 'boot1', 'P5 startup snapshot'],
        excluded=['RPMB', 'external controller flash'], regions={})
    if row.get('schema') != schema or row.get('camera_model') != camera_model:
        raise ValueError('Backup task belongs to another snapshot model or format')
    session = Session(connect, progress)
    try:
        sizes = {name:session.size(name) for name in REGIONS}
        if any(n <= 0 or n % 512 for n in sizes.values()):
            raise ValueError('raw eMMC geometry invalid')
        total = sum(sizes.values());done = 0
        for name in REGIONS:
            region = row['regions'].setdefault(name, dict(size=sizes[name], segments=[]))
            if region['size'] != sizes[name]:
                raise ValueError('Live eMMC size differs from backup task')
            # Verified segments remain immutable. Only a pending first read is
            # compared again after reconnect or restart.
            offset = 0
            for item in region['segments']:
                p = _regular(folder, item['file'])
                if item['offset'] != offset or p.stat().st_size != item['bytes'] or _hash_file(p) != item['sha256']:
                    raise ValueError('raw eMMC saved verified checkpoint changed')
                offset += item['bytes']; done += item['bytes']
            if offset > sizes[name]:
                raise ValueError('raw eMMC checkpoint exceeds live region')
            while offset < sizes[name]:
                size = min(BACKUP_CHUNK, sizes[name]-offset)
                stem = f'{name}-{offset:08x}'
                first = folder/(stem+'.first')
                if first.is_symlink():
                    raise ValueError('raw eMMC first-read path is symbolic')
                pending_valid = (first.is_file() and first.stat().st_size == size and
                                 region.get('pending') == dict(offset=offset, bytes=size, sha256=_hash_file(first)))
                if pending_valid:
                    a = first.read_bytes()
                else:
                    # A first read is not verified backup data. A crash before
                    # its receipt commit only requires restarting this pair.
                    if first.exists():
                        first.unlink()
                    region.pop('pending', None)
                    a = session.read(name, offset, size)
                    _save(first, a)
                    region['pending'] = dict(offset=offset, bytes=size, sha256=sha256(a).hexdigest())
                    _durable_json(manifest, row)
                emit(progress, 'backup_read', 'Reading raw eMMC chunk a second time', region=name, offset=offset, bytes=done, total=total)
                b = session.read(name, offset, size)
                mismatches = 0
                while a != b:
                    mismatches += 1
                    if mismatches >= RETRIES:
                        raise ValueError('raw eMMC chunk did not produce two matching reads')
                    a = b; b = session.read(name, offset, size)
                target = folder/(stem+'.bin')
                if target.is_symlink():
                    raise ValueError('raw eMMC segment path is symbolic')
                if target.exists() and target.read_bytes() != b:
                    target.unlink()  # uncommitted segment; current A/B agree
                if not target.exists():
                    _save(target, b)
                region['segments'].append(dict(offset=offset, bytes=size, file=target.name, sha256=sha256(b).hexdigest()))
                region.pop('pending', None); _durable_json(manifest, row)
                first.unlink(); offset += size; done += size; session.progressed()
                emit(progress, 'backup_verified', 'raw eMMC chunk double-read verified', region=name, bytes=done, total=total)
        if camera_model in ARM64_STORAGE_IDS:
            identity = identify_firmware_model(folder, row)
            if identity is None:
                emit(progress, 'firmware_model_checked',
                     f"Firmware model unreadable; selected={camera_model}; result=UNREADABLE",
                     selected_model=camera_model, firmware_model=None, matched=False)
                raise ValueError('Could not read the camera model from firmware; snapshot is not verified')
            matched = identity['camera_model'] == camera_model
            emit(progress, 'firmware_model_checked',
                 f"Firmware model check: selected={camera_model}; read={identity['camera_model']}; "
                 f"firmware_version={identity['firmware_version']}; result={'MATCH' if matched else 'MISMATCH'}",
                 selected_model=camera_model, firmware_model=identity['camera_model'],
                 firmware_version=identity['firmware_version'], matched=matched)
            if not matched:
                raise ValueError(f"Firmware model {identity['camera_model']} differs from selected {camera_model}")
            row.update(firmware_model=identity['camera_model'],
                       firmware_version=identity['firmware_version'])
        row['complete'] = True;_durable_json(manifest, row)
        return dict(status='VERIFIED', camera_model=camera_model, snapshot=str(folder), bytes=total,
                    message='eMMC user area and both boot areas double-read verified',
                    **({'firmware_model': row['firmware_model'],
                        'firmware_version': row['firmware_version']} if row.get('firmware_model') else {}))
    finally:
        session.close()


def restore(snapshot_dir, job_dir, connect, progress=None):
    folder, snapshot = validate_snapshot(snapshot_dir, progress)
    job = Path(job_dir).expanduser().resolve();job.mkdir(parents=True, exist_ok=True, mode=0o700)
    receipt_path = job/'m3-restore.json'
    camera_model = snapshot['camera_model']
    receipt = dict(schema='camera-recovery-m3-restore-v1', camera_model=camera_model,
                   snapshot=str(folder), status='INCOMPLETE', processed=0, verified=0, failed=0, inflight=None)
    _durable_json(receipt_path, receipt)
    session = Session(connect, progress)
    try:
        for name in REGIONS:
            if session.size(name) != snapshot['regions'][name]['size']:
                raise ValueError('Raw eMMC restore source size differs from live '+name)
        total = sum((s['bytes']+WRITE_CHUNK-1)//WRITE_CHUNK for r in snapshot['regions'].values() for s in r['segments'])
        # Physical user area first; boot0 last. Every fragment is reconciled
        # with the target again after an uncertain write.
        for name in ('nflasha', 'nflashaB1', 'nflashaB0'):
            for item in snapshot['regions'][name]['segments']:
                target = _regular(folder, item['file']).read_bytes()
                if len(target) != item['bytes'] or sha256(target).hexdigest() != item['sha256']:
                    raise ValueError('Raw eMMC restore source changed after validation')
                for pos in range(0, len(target), WRITE_CHUNK):
                    data = target[pos:pos+WRITE_CHUNK];offset=item['offset']+pos
                    attempts = 0
                    while True:
                        current = session.read(name, offset, len(data))
                        if current == data:
                            receipt['verified'] += 1;session.progressed();break
                        receipt['inflight'] = dict(region=name, offset=offset, bytes=len(data), target_sha256=sha256(data).hexdigest())
                        _durable_json(receipt_path, receipt)
                        try:
                            # Restore only differing contiguous sectors within
                            # this bounded fragment, preserving all equal data.
                            start = None
                            runs = []
                            for i in range(0, len(data)+512, 512):
                                changed = i < len(data) and current[i:i+512] != data[i:i+512]
                                if changed and start is None:
                                    start = i
                                elif not changed and start is not None:
                                    runs.append((start, i));start = None
                            for first, last in runs:
                                session.get().write_raw_fragment(name, offset+first, data[first:last])
                            actual = session.read(name, offset, len(data))
                            if actual == data:
                                receipt['verified'] += 1;session.progressed();break
                            attempts += 1
                            if attempts >= RETRIES:
                                receipt['failed'] += 1;break
                        except (OSError, USBReadError, FastbootError) as exc:
                            session.retry(exc)  # next iteration reads before any write
                    receipt['processed'] += 1;receipt['inflight'] = None;_durable_json(receipt_path, receipt)
                    emit(progress, 'restore_write', 'Restoring raw eMMC', region=name,
                         processed=receipt['processed'], total=total, verified=receipt['verified'], failed=receipt['failed'])
        receipt['status'] = 'VERIFIED' if not receipt['failed'] else 'PARTIAL'
        _durable_json(receipt_path, receipt)
        return dict(status=receipt['status'], camera_model=camera_model, emmc_status=receipt['status'],
                    nor_status='NOT_REQUIRED', processed=receipt['processed'],
                    verified=receipt['verified'], failed=receipt['failed'],
                    message='raw eMMC restore verified' if not receipt['failed'] else f"Restore completed with {receipt['failed']} fragments not restored")
    finally:
        session.close()
