# A74 Recovery Tools

English | [简体中文](README_zh.md)

CamRecovery15 **v0.5.1** supports raw full-eMMC backup and restore. On CXD90045 models (α7 III, α7R III and α7R IVA verified; the remaining CXD90045 entries experimental) it uses the shared ARM32 raw route. On ARM64 models it uses one generic CXD90057 fastboot payload: α7 IV and α7R V are hardware-validated; the α1, α7S III, α1 II, α9 III, FX3, FX3A, FX2, FX30 and FX6 entries are experimental for raw storage and still need physical confirmation. The path reads the complete physical `nflasha` user area using EXT_CSD SEC_COUNT plus boot0 and boot1, double-read verifies it, and reads the body model from the firmware version marker rather than trusting `getvar:product`.

Guided SD recovery is also available experimentally for the α1, α7S III, α1 II, α9 III, FX3, FX3A, FX2, FX30 and FX6. The α1 II, α9 III, FX2 and FX3A guided entries use the closest reviewed CXD90057 initrd as an experimental alias because no same-model updater P1 is published; real-hardware verification is required.

New to this? Read [Sony camera bricked? How recovery through the Multi terminal works](https://bluepotato.shop/recover-bricked-sony-camera/). This is a repair tool: it restores the camera's saved state or Sony's stock firmware, and does not install custom firmware.

## Downloads

[GitHub Releases](https://github.com/happyfrog2026/alpha-recovery-tools/releases) provides the Windows x64 installer and the macOS Apple silicon DMG.

The macOS DMG requires macOS 13.0 or later on Apple silicon.

The shared ARM64 fastboot payload reports `CXD90057-fastboot` and performs a one-shot Darwin VWDT keepalive read at entry. The raw-eMMC path reads the complete physical `nflasha` size from EXT_CSD, not the SDM2 extent. Before a snapshot is marked complete it decodes the firmware model/version marker (for example `ILCE-7M4 v3.00`) and compares the model with the selected camera.

## What you need

- A charged camera, an RP2040-based Multi adapter, and two data-capable USB cables.
- **For technical DIY users** — a [DIY Multi service cable](https://github.com/DavidBuchanan314/ILCE-7M4-RE/blob/main/images/multi_breakout.jpg) suits users with soldering experience.
- **For most users** — the ready-made **Multi 15-Pin Breakout Board (M15PB1)** from Blue Potato Engineering provides a stable connection. [Buy it at bluepotato.shop](https://bluepotato.shop/?src=github) (free shipping worldwide).
- Enough free space for a complete backup. For recovery without a backup, obtain the original Sony firmware for your exact model. The α7 III uses USB. Other supported models require a memory card.

## Start here

1. Choose the camera model at the top of the window. Check the label on the camera body if it cannot start. If you change models, check the adapter and connections again.
2. Open **Prepare Multi adapter** and connect **USB 1 (RP2040)** to the computer. If prompted, disconnect USB 1, hold the adapter's **BOOT** button, reconnect USB 1, release BOOT, and click **Check adapter**.
3. With the camera off, connect the Multi plug and both USB cables. Turn the camera on and immediately click **Check connection**. Follow the Windows USB driver prompt when shown.
4. Select an operation.

| Operation | What to do |
| --- | --- |
| **Back up camera** | Choose a destination, wait for verification, and keep the whole backup folder. |
| **Restore saved state** | Select the verified `snapshot` folder or its parent backup folder. The app reads the model from the backup. Check that it matches the connected camera before starting a fresh restore. |
| **Recovery without backup** | Follow the USB or memory card instructions for the selected model below. |

### Recovery without backup

- **α7 III over USB** — Choose the original Sony `.DAT`, `.EXE`, or `.DMG` file. The app extracts and verifies the firmware without running the installer, checks the resident updater, and repairs it if needed. Review the plan and approve administrator access when prompted. The app sends the firmware over USB. No memory card is needed.
- **Other supported models** — Follow the card preparation prompts and insert the card in slot 1, or slot B on the FX6. Follow the update instructions on the camera screen.

Keep the computer awake and power and connections stable until the app and camera finish. After restart, check the body firmware version, menus, live view, and photo capture.

```mermaid
flowchart TD
    A["Choose camera model"] --> B["Prepare Multi adapter and check connection"]
    B --> C["Back up camera"]
    B --> D["Restore saved state"]
    B --> E["Recovery without backup"]
    E --> F["α7 III · USB"]
    E --> G["Other supported models · SD card"]
    C --> H["Check the final result"]
    D --> H
    F --> H
    G --> H
```

## A7R III (ILCE-7RM3) notes

- **Supported scope**: a full raw eMMC snapshot of the three exposed regions — the complete physical `nflasha` user area sized from EXT_CSD `SEC_COUNT`, plus `nflashaB0` and `nflashaB1` — double-read verified, with fragment diff restore and immediate readback. Coverage does not depend on the SDM2 partition table. A7R III eMMC is plaintext (SDM2 magic `82461.00`, byte-unit), unlike the AES-XTS encrypted A7 IV, so no key derivation is needed. The upstream A7R3 backup/restore route was hardware-verified by its author; the capacity-corrected stage2 shared with the A7 III still needs one R3 re-confirmation.
- **Unlock value**: unique per camera, derived by the tools from the 8-byte `(V, C)` pair at `boot0` offset `0x200` satisfying `crc32(V || C) == 0xFFFFFFFF`. It is never hardcoded or written to disk. Select your own `boot0` backup on the connection and backup pages.

### Getting boot0 for the first time

There is a chicken-and-egg problem: BootROM injection needs the per-camera unlock value `V`, `V` lives in `boot0`, and `boot0` (`nflashaB0`) can only be read once fastboot is up — which requires injection. **The way out is a read-only USB service-mode (Senser) export that needs neither the Pico injector nor the unlock value:**

1. Clone [a7r3-toolkit](https://github.com/Kevin2651486613/a7r3-toolkit) and install its dependencies: `pip install -r requirements.txt` (Python 3.10+).
2. Set the camera USB connection mode to **Mass Storage** (`054C:0BFF`), power off, plug in a data USB cable, then power on.
3. Open PowerShell **as Administrator** in `a7r3-toolkit\linux`:

```powershell
python -B .\host\a7r3_win_driver.py install-msc
python -B .\host\a7r3_terminal_server.py --owner-authorized-exec --session-dir session\boot0 --idle-timeout 3600
```

4. Leave that window running and open a **second PowerShell** in the same directory to export only `nflashaB0` in one pass (4 MiB, `filecontrol` mode performs zero writes on the camera, takes tens of seconds):

```powershell
python -B .\host\a7r3_terminal_client.py --request-json '{"action":"raw-backup","mode":"filecontrol","passes":1,"regions":["nflashaB0"]}'
python -B .\host\a7r3_terminal_client.py --request-json '{"action":"close"}'
```

5. The first command returns a JSON with `backup_dir`; `nflashaB0.read1.bin` inside it is the boot0 image. Select it on the connection and backup pages in Camera Recovery.
6. Power off the camera, wait until the access lamp goes out, unplug USB, remove the battery for about 30 seconds, then restore the native USB driver:

```powershell
python -B .\host\a7r3_win_driver.py restore
```

> If the camera can already reach fastboot, `fastboot fetch nflashaB0 nflashaB0.bin` yields the same file. boot0 is per-camera private data: only export and keep your own camera's backup, and never share or upload it.
- **Injection timing**: Fastboot enumerates roughly 36 seconds after injection; please wait patiently. Do not leave the session idle after check connection — the A7R III power MCU keepalive window is about 4 minutes, after which the camera returns to normal mode.
- **cp-nor**: the A7R III three-region model has no separate `cp-nor` region; skipping it during restore is expected.
- **Firmware source**: the RP2040 push-pull firmware and stage1/stage2 payloads come from [Kevin2651486613/a7r3-toolkit](https://github.com/Kevin2651486613/a7r3-toolkit) (GPLv3), pinned at bfe803a4072bb41874832a58dac7932f5c7b53e0. No firmware or per-camera backup is distributed as source in this repository.

## Source development

This source baseline is **0.5.1**. The desktop frontends use a shared Python JSONL worker.

- `native/CameraRecoveryApp.swift` — macOS SwiftUI frontend.
- `windows/app/` — Windows Electron frontend.
- `windows/worker_entry.py` — Windows runtime integration and UTF-8 protocol setup.
- `recovery_tool/` — backup, recovery, USB transport and durable task state.
- `tests/` and `windows/tests/` — offline regression and interface checks.
- `tools/` — preparation of local upstream runtime resources.

Initialize the pinned upstream dependency with `git submodule update --init --recursive`. See [development](docs/development.md), [resource preparation](docs/resources.md), and [upstream versions](UPSTREAMS.json).

## License

The software is provided free of charge for noncommercial use under the [PolyForm Noncommercial License 1.0.0](LICENSE). Third-party components keep their original licenses and notices. See [third-party notices](THIRD_PARTY_NOTICES.md).
