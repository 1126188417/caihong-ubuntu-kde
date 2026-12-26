# 真机试用与安装记录（OnePlus Pad Pro / caihong）

> 日期：2026-12-26 ｜ 分支：`feat/gnome-desktop`（GNOME 桌面版）
> 目的：把本轮真机试用发现、以及**即将进行的直接刷机（安装路径）与救援方法**记录在仓库里。
> 若刷机失败、平板无法开机，任何人在另一台电脑上都能凭本文档找回出路。

## 1. 设备事实（救援前先了解）

| 项 | 值 |
|---|---|
| 机型 | OnePlus Pad Pro（设备树 `oneplus,caihong`，SoC `qcom,sm8650`） |
| 引导程序 | OnePlus ABL（`oplusboot`），**已解锁**（`verifiedbootstate=orange`） |
| 启动槽 | B（`boot-slot=b`；历史记录 B 为唯一已知可启动槽，A 槽不可用） |
| 内部存储 | `/dev/sda14` = `PARTLABEL=userdata`（当前装 Arch Linux，刷机会被覆盖） |
| 接口 | 单个 USB-C 口（无独立 USB-A） |
| 状态 | 本轮构建 `hardware_test=NOT_TESTED`，以下均为首次真机尝试 |

## 2. 试用路径（`fastboot boot`）真机发现

### 2.1 os_version=0 导致 "Invalid Parameter"（已解决 ✅）

**现象**：
```
fastboot boot boot-trial-usb-v2.img
FAILED (remote: 'Failed to load/authenticate boot image: Invalid Parameter')
```

**根因**：boot 镜像头 `os_version=0`。OnePlus ABL 的 `GetOsVerAndSecPatchLevel`
在镜像头版本字段为 0 时返回 `EFI_INVALID_PARAMETER`。（同族设备 OPD2413 有相同案例。）

**修复**：用仓库自带 `tools/mkbootimg/mkbootimg.py` 重打，仅增加两项非零版本属性，其余字节不变：
```
python3 tools/mkbootimg/mkbootimg.py \
  --header_version 2 --os_version 15.0.0 --os_patch_level 2025-04-01 \
  --kernel kernel --ramdisk ramdisk --dtb dtb \
  --pagesize 0x1000 --base 0x0 \
  --kernel_offset 0x8000 --ramdisk_offset 0x1000000 \
  --second_offset 0x0 --tags_offset 0x100 --dtb_offset 0x4000000 \
  --cmdline '<原 cmdline 不变>' --output boot-*-fixed.img
```
重打后仅 3 个字节变化（偏移 44-47 的 os_version 字段），内核/ramdisk/dtb 全部原样。
**验证**：修复后 `fastboot boot` 返回 `Booting OKAY`，镜像被接受并启动。

### 2.2 USB 热切换失败（未解决 ❌，试用路径在本机不可用）

**现象**：内核启动后黑屏，拔电脑线换 U 盘无任何反应。

**原因**：单 USB-C 口在 `fastboot boot` 时处于「连电脑」的外设模式；拔线插 U 盘后，
端口未切换到 USB 主机模式（VBUS 供电 + 设备枚举均未发生），initramfs 找不到带试用根的 U 盘，
按设计 fail-closed 卡住。

**关于黑屏**：黑屏本身是**预期**的——显示驱动 `CONFIG_DRM_MSM=m` 是模块，
极简 initramfs 不加载它，早期启动阶段必然无显示。黑屏 ≠ 内核没启动。
（candidate 内核配置与能正常显示的 Arch 内核逐项一致，dtb 正确指向 `oneplus,caihong`。）

**供电坞无效**：其 Type-C 口仅能供电、不能传数据，无法完成主机模式枚举。

**结论**：试用路径依赖「`fastboot boot` + USB 热切换」，后者为本机硬件限制（项目原标注的
`UNRESOLVED_OFFLINE_HARDWARE_RISK`），真机确认不可用。改用安装路径。

## 3. 安装路径（直接刷入内置 UFS）—— 本步骤为冒险操作

> 原理：安装 boot 镜像 `root=PARTLABEL=userdata rw`，从内置 userdata 分区启动，
> **不经过 USB**，绕开试用路径的热切换问题。

### 3.1 前置准备

1. 安装 boot 镜像同样需做 os_version 修复（见 2.1），产出 `boot-userdata-v2-fixed.img`
   （ramdisk 为空是正常的，它直接挂载 userdata 分区，不需要 initramfs）。
2. 根镜像解压：`zstd -d ubuntu-caihong-arm64.ext4.sparse.img.zst -o ubuntu-caihong-arm64.ext4.sparse.img`
   （得到 Android sparse 格式根镜像，约 1.84 GB，可直接被 fastboot 刷写）。
3. 在 Windows 主机装 platform-tools（含 fastboot.exe），并把上述两个文件拷到主机。

### 3.2 刷机命令（在 Windows fastboot 主机执行）

```
:: 先确认设备与槽位（重要：确认当前槽为 b，确认分区名）
fastboot devices
fastboot getvar current-slot
fastboot getvar all

:: 刷启动镜像到 B 槽
fastboot flash boot_b boot-userdata-v2-fixed.img

:: 刷根文件系统到 userdata（覆盖 Arch）
fastboot flash userdata ubuntu-caihong-arm64.ext4.sparse.img

:: 确保 B 槽激活并重启
fastboot set_active b
fastboot reboot
```

> ⚠️ 分区名 `boot_b` / `userdata` 为预期值；**刷前务必用 `fastboot getvar all` 核对**本机实际分区名。

## 4. 救援路径（刷机失败、无法开机时）

1. **引导程序（ABL）本轮未被触碰**，`fastboot` 始终可用（长按电源键进入 fastboot）。
   最坏情况是「软砖」（系统起不来），**不是硬砖**——因为 bootloader 分区没被写。
2. 重新进 fastboot，用**正确/修复过的镜像**重新刷写即可恢复：
   - 换回可启动的 boot 镜像：`fastboot flash boot_b <正确的 boot 镜像>`。
   - 若想退回 Arch：需原 Arch 的 boot 镜像 + 根分区备份（本轮未做备份，退回 Arch 需重新获取）。
3. **绝对不要**：刷写 `abl`/`xbl`/`aop`/`tz` 等引导程序分区，也不要 `fastboot flashing lock`
   （一旦上锁且系统起不来，将无法再刷任何东西，才是真砖）。
4. 若黑屏但不确知内核是否启动，需串口（UART）日志才能确诊；本文档 2.2 的结论（黑屏=预期）
   仅适用于「无显示驱动的极简 initramfs 阶段」。

## 5. 关键产物 SHA256（供他人核对）

| 文件 | 大小 | SHA256 |
|---|---|---|
| `boot-userdata-v2-fixed.img`（安装 boot，已修 os_version） | 46010368 | `4964adbd1468dbef0064f9475921581ae85130349ee3a774fef1349da29df34d` |
| `boot-trial-usb-v2-fixed.img`（试用 boot，已修 os_version） | 82214912 | `96ae8236d848a1d63173406920edd1906bff17d39f077a913fc5ea1ee14e2874` |
| `ubuntu-caihong-arm64.ext4.sparse.img.zst`（安装根） | 1085745472 | `5505c3dcc5d9a3f48e697d2f2c5c98dc3c32596c96f5e620ed7579a6dc33ccb3` |
| `ubuntu-caihong-trial-usb-arm64.ext4.img.zst`（试用根） | 1084938370 | `f6e617c60309c17dabbb555007f13163edee157ea1ae07ba6a288fed81b95417` |

> 说明：以上为**本地重打包后**（已注入 15 项固件 + 早期 ADSP，`dev_incomplete=false`）的产物。
> 云端原构建产物仍是 `DEV-INCOMPLETE`，需本地重打包注入固件后才能刷机。

## 6. 待办 / 未解风险

- 安装路径刷机后**可能仍黑屏**（显示/触屏/缩放未在真机调优），需真机迭代。
- GNOME 版桌面改动在 `feat/gnome-desktop` 分支，尚未合并主干。
- 固件路径修正见 PR #2（`fix/firmware-manifest-paths`）。
