# A74 Recovery Tools

[English](README.md) | 简体中文

CamRecovery15 **v0.5.1** 支持整片 eMMC 原始备份和恢复。CXD90045 机型（α7 III、α7R III、α7R IVA 已验证；其余 CXD90045 入口为试验性）使用共享的 ARM32 原始路径。ARM64 机型使用一份通用的 CXD90057 fastboot payload：α7 IV 与 α7R V 已实机验证；α1、α7S III、α1 II、α9 III、FX3、FX3A、FX2、FX30、FX6 的原始存储入口为试验性，仍需实机确认。路径从 EXT_CSD SEC_COUNT 读取完整物理 `nflasha` 用户区，加 boot0、boot1 双读校验，并从固件版本标记读取实际机型，而不是信任 `getvar:product`。

α1、α7S III、α1 II、α9 III、FX3、FX3A、FX2、FX30 和 FX6 也继续提供试验性 SD 卡引导恢复。α1 II、α9 III、FX2、FX3A 目前没有同型号官方更新器 P1，仅以最接近的 CXD90057 initrd 作为试验性替代，需实机验证。

本工具用于维修：恢复相机自身保存的状态或索尼原厂固件，不安装第三方固件。英文恢复指南：[Sony camera bricked?](https://bluepotato.shop/recover-bricked-sony-camera/)

## 下载

[GitHub Releases](https://github.com/happyfrog2026/alpha-recovery-tools/releases) 提供 Windows x64 安装包和 macOS Apple silicon DMG。

macOS DMG 需要 Apple 芯片的 macOS 13.0 或更高版本。

共享的 ARM64 fastboot payload 报告 `CXD90057-fastboot`，并在入口执行一次 Darwin VWDT 保活读。原始 eMMC 路径从 EXT_CSD 读取完整物理 `nflasha` 大小，而不是 SDM2 extent。快照在标为完成前会从固件解码型号/版本标记（例如 `ILCE-7M4 v3.00`），并与所选机型核对。

## 使用前准备

- 电量充足的相机、基于 RP2040 的 Multi 转接板，以及两条支持数据传输的 USB 线。
- **有焊接经验的用户** — 可以制作[工程线](https://github.com/DavidBuchanan314/ILCE-7M4-RE/blob/main/images/multi_breakout.jpg)。
- **一般用户** — 可在 **闲鱼**搜索 **Multi 15-Pin Breakout (M15PB1)**（蓝色土豆）。现成转接板接线方便，信号稳定。
- 保存完整备份所需的磁盘空间。无备份恢复需要与机型匹配的索尼原始固件包。α7 III 通过 USB 传输，其他支持的机型还需准备存储卡。

## 开始使用

1. 在窗口顶部选择相机型号。相机无法开机时，可查看机身标签。更换机型后，请重新检查转接头和连接。
2. 打开**准备 Multi 转接头**，将 **USB 1（RP2040）**接到电脑。如果出现提示，先断开 USB 1，按住 RP2040 的 **BOOT** 键，接回 USB 1，松开 BOOT，再点击**检查转接头**。
3. 相机关机时接好 Multi 插头和两条 USB 线。开机后立即点击**检查连接**。Windows 出现 USB 驱动安装提示时按应用引导操作。
4. 选择需要的功能。

| 功能 | 操作 |
| --- | --- |
| **备份相机** | 选择保存位置，等待验证完成，保留整个备份文件夹。 |
| **恢复已保存状态** | 选择已验证的 `snapshot` 文件夹或其上一级备份任务文件夹。应用会从备份中读取机型。请核对机型与当前相机一致，再新建恢复任务。 |
| **无备份恢复** | 根据所选机型，按下方说明通过 USB 或存储卡恢复。 |

### 无备份恢复

- **α7 III 通过 USB 恢复** — 选择索尼原始 `.DAT`、`.EXE` 或 `.DMG` 文件。应用会提取并验证固件，检查机内更新程序，必要时进行修复。整个过程不会运行固件安装包。请核对恢复方案，出现提示时授予管理员权限。应用将通过 USB 传输固件，无需存储卡。
- **其他支持的机型** — 按提示准备存储卡，插入卡槽 1（FX6 使用卡槽 B），再按相机屏幕上的提示完成更新。

操作期间请保持电脑唤醒、相机供电充足、连接稳定，等待应用与相机完成。相机重启后，请检查机身固件版本、菜单、取景和拍照功能。

```mermaid
flowchart TD
    A["选择相机型号"] --> B["准备 Multi 转接头并检查连接"]
    B --> C["备份相机"]
    B --> D["恢复已保存状态"]
    B --> E["无备份恢复"]
    E --> F["α7 III · USB"]
    E --> G["其他支持的机型 · SD 卡"]
    C --> H["核对最终结果"]
    D --> H
    F --> H
    G --> H
```

## A7R III（ILCE-7RM3）说明

- **支持范围**：对三个暴露区域做完整原始 eMMC 快照——容量由 EXT_CSD `SEC_COUNT` 得到的完整物理 `nflasha` 用户区，加 `nflashaB0`、`nflashaB1`——两次读取校验；恢复只写不同的 fragment 并立即读回。覆盖范围不依赖 SDM2 分区表。A7R III eMMC 为明文（SDM2 魔数 `82461.00`，字节单位），与 A7 IV 的 AES-XTS 加密不同，因此无需密钥派生。上游 A7R3 备份/恢复路线已由作者实机验证；与 A7 III 共用的容量修正 stage2 仍需一次 R3 实机确认。
- **解锁值**：逐机唯一，由 tools 从 `boot0` 偏移 `0x200` 的 8 字节 `(V, C)` 校验并提取（满足 `crc32(V || C) == 0xFFFFFFFF`），不硬编码、不落盘。请在连接页与备份页选择自己的 `boot0` 备份文件。

### 首次获取 boot0（第一次使用必须先做）

这里有个先有鸡还是先有蛋的问题：BootROM 注入需要逐机解锁值 `V`，`V` 来自 `boot0`；而 `boot0` 存在相机 eMMC 的 `nflashaB0` 区域，读取它又需要先进入 fastboot（也就是先注入）。**破局办法是走 USB 服务模式（Senser）只读导出，不需要 Pico 注入，也不需要解锁值**：

1. 克隆 [a7r3-toolkit](https://github.com/Kevin2651486613/a7r3-toolkit)，安装依赖：`pip install -r requirements.txt`（需 Python 3.10+）。
2. 相机 USB 连接模式设为 **Mass Storage**（`054C:0BFF`），关机后接好 USB 数据线再开机。
3. **以管理员身份**打开 PowerShell，进入 `a7r3-toolkit\linux` 目录：

```powershell
python -B .\host\a7r3_win_driver.py install-msc
python -B .\host\a7r3_terminal_server.py --owner-authorized-exec --session-dir session\boot0 --idle-timeout 3600
```

4. 保持上面窗口运行，**另开一个 PowerShell** 进入同一目录，只导出 `nflashaB0` 一遍（4 MiB，`filecontrol` 模式相机侧零写入，约几十秒）：

```powershell
python -B .\host\a7r3_terminal_client.py --request-json '{"action":"raw-backup","mode":"filecontrol","passes":1,"regions":["nflashaB0"]}'
python -B .\host\a7r3_terminal_client.py --request-json '{"action":"close"}'
```

5. 第一条命令返回的 JSON 里有 `backup_dir`，其中的 `nflashaB0.read1.bin` 就是所需 boot0；在 Camera Recovery 的连接页和备份页选择它即可。
6. 关闭相机、等访问灯熄灭、拔掉 USB、取出电池约 30 秒，然后恢复原生 USB 驱动：

```powershell
python -B .\host\a7r3_win_driver.py restore
```

> 已经能通过 fastboot 读取的相机，也可以直接用 `fastboot fetch nflashaB0 nflashaB0.bin` 取得同一文件。boot0 是逐机私有数据，请只导出并保存自己相机的备份，不要分享或上传。
- **注入时序**：注入结束后约 36 秒才会枚举 Fastboot，请耐心等待；检查连接完成后请勿长时间放置，A7R III 电源 MCU 的保活窗口约 4 分钟，超时会回到正常模式。
- **cp-nor**：A7R III 三区模型中没有独立的 `cp-nor` 区域，恢复时跳过该项属预期行为。
- **固件来源**：RP2040 推挽固件与 stage1/stage2 载荷来自 [Kevin2651486613/a7r3-toolkit](https://github.com/Kevin2651486613/a7r3-toolkit)（GPLv3），固定为提交 bfe803a4072bb41874832a58dac7932f5c7b53e0。仓库源码不分发固件，也不包含任何个人相机备份。

## 源码开发

本次源码基线为 **0.5.1**。两端界面共用 Python JSONL 后端。

- `native/CameraRecoveryApp.swift` — Mac SwiftUI 界面。
- `windows/app/` — Windows Electron 界面。
- `windows/worker_entry.py` — Windows 运行环境适配和 UTF-8 通信。
- `recovery_tool/` — 备份、恢复、USB 通信和持久化任务状态。
- `tests/`、`windows/tests/` — 离线回归与界面检查。
- `tools/` — 本地上游运行资源准备。

使用 `git submodule update --init --recursive` 初始化固定版本的上游依赖。详见[开发说明](docs/development.md)、[资源准备](docs/resources.md)和[上游版本](UPSTREAMS.json)。

## 许可

软件免费提供，按 [PolyForm Noncommercial License 1.0.0](LICENSE) 许可用于非商业用途。第三方组件保留原有许可与声明，详见[第三方说明](THIRD_PARTY_NOTICES.md)。
