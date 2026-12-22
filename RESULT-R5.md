# Caihong Ubuntu 26.04 KDE · 第五轮（R5）离线构建与验证报告

## 1. 分支、提交与 CI 运行总览

- **目标分支**：`build/ubuntu-2604-kde-r5`（基于 R4 文档提交 `a720ead0c3701e2d5be700bbfb7e4829110744ef` 建立；保留 `RESULT-R2.md`、`RESULT-R3.md`、`RESULT-R4.md` 原样未改，不合并 `main`）
- **绿灯源码提交**：`f1c3c52bf55b3f6424073a75e681f89fb15c03ab`
- **Actions 链接**：https://github.com/1126188417/caihong-ubuntu-kde/actions/runs/50971146155 （Run `#13`，`2026-12-22T04:20:37Z` → `04:28:19Z`，总耗时 **7 分 42 秒**）
- **复用来源**：`VERIFIED_BASELINE_INPUTS_SHA256`（`e5947e04431501dbc4f486072e63b4948e609b363bd09f1de1ae14ce2fa7eaaa`）与 R3 绿灯基线 [Run #50947960403](https://github.com/1126188417/caihong-ubuntu-kde/actions/runs/50947960403)（`e13234f06963bd9b9269e2f84ade54d95b71a1bc`）完全一致，自动复用 `kernel-control`、`kernel-candidate` 与 `rootfs-base`。

| 作业名称 | 状态 | 耗时 / 复用说明 |
|---|---|---|
| `Preflight & Pin Verification` | `success` | 24s（`04:20:40Z` → `04:21:04Z`，63/63 单测通过） |
| `Kernel Control (bbe2bb2e)` | `skipped` | 复用 Run `#50947960403`（ID `17503201756`） |
| `Kernel Candidate (bbe2bb2e + a8e20e37)` | `skipped` | 复用 Run `#50947960403`（ID `17504181017`） |
| `RootFS Base (Ubuntu 26.04 ARM64 + KDE 6.6)` | `skipped` | 复用 Run `#50947960403`（ID `17500712674`） |
| `Assemble Candidate Install Bundle` | `success` | 3m 20s（`04:21:06Z` → `04:24:26Z`，生成安装镜像与配对 USB 试用双镜像） |
| `Independent Offline Verification` | `success` | 3m 50s（`04:24:28Z` → `04:28:18Z`，全量验包 + 试用配对验包 + ARM64 QEMU + 63 单测） |

## 2. 产物名称、大小与 SHA256

| 产物名称 | Artifact ID | 大小（Bytes） | SHA256 摘要 | 有效期（UTC） |
|---|---:|---:|---|---|
| `caihong-ubuntu-26.04-kde-DEV-INCOMPLETE` | `17509814092` | `1,697,129,445` | `907bd804fbfa881bcbee5b7f61568698d7a5981cec85a3ceec1b8132ea551d6c` | `2027-01-05T04:23:34Z` |
| `verify-report-PASSED` | `17511446881` | `7,525` | `77e8e8cf036b82070e73d2a14724a316d6d8efc290d3d09089ae3d9372a77175` | `2027-01-05T04:28:14Z` |
| `preflight-report` | `17509963240` | `113,646` | `aedcd5334301d8892c1d5e6b8ed077e0c681d3a84a6909470cc719dddd573705` | `2027-01-05T04:21:01Z` |

独立试用候选关键内部摘要（来自 `verify-report-PASSED/trial-candidate-verify.json`）：
- `trial-usb/boot-trial-usb-v2.img` SHA256：`6db991311b56f0aade72f0a8c496c462ebc240d6f804d15d9c721beaabce26a3`（与 `INSTALL-ONLY-DO-NOT-BOOT/boot-userdata-v2.img` 严格不同）
- 嵌入 `ramdisk` 与独立 `trial-usb/initramfs-trial-usb.cpio.zst` SHA256：`2e0afadee404194b5a77737d6723974011593082764e894c9d319b704ebc6e88`（`36,398,054 B`，逐字节一致）
- 专用试用 ext4 镜像解压原始大小：`3,637,510,144 B`（`e2fsck -fn` 通过）
- 全量内核模块校验：`1294 / 1294` 通过（`7.3.0-caihong-candidate-g234219024fe5`，`modules_skipped=0`，`modules_failed=0`）

## 3. 实际解出的内核命令行与 5 处 UUID 一致性表

从最终 `trial-usb/boot-trial-usb-v2.img` 经固定提交 `unpack_bootimg.py` 原样解出的命令行：

```text
console=tty0 ro caihong.trial_usb=1 caihong.trial_uuid=6ac3a5b9-8718-430a-9164-f1d3795973b2 systemd.gpt_auto=0 rd.fstab=0
```

| 核对位置 | 提取方式 | 实际值 | 核对结果 |
|---|---|---|---|
| `boot-trial-usb-v2.img` 命令行 | `unpack_bootimg.py` 解包 | `6ac3a5b9-8718-430a-9164-f1d3795973b2` | 一致 |
| `trial-initramfs-manifest.json` | JSON `trial_uuid` 字段 | `6ac3a5b9-8718-430a-9164-f1d3795973b2` | 一致 |
| `ubuntu-caihong-trial-usb-arm64.ext4.img.zst` 超级块 | `dumpe2fs -h` 只读读取 | `6ac3a5b9-8718-430a-9164-f1d3795973b2` | 一致 |
| 试用 ext4 内 `/.caihong-ubuntu-trial-root` | `debugfs cat` 只读提取 | `TRIAL_UUID=6ac3a5b9-8718-430a-9164-f1d3795973b2` 且 `ISOLATED_FROM_INTERNAL_UFS=1` | 一致 |
| 试用 ext4 内 `/etc/fstab` | `debugfs cat` + 白名单审计 | 唯一根条目 `UUID=6ac3a5b9-8718-430a-9164-f1d3795973b2 /` | 一致 |

试用根内策略与关键文件只读核验：
- KDE 自动挂载关闭：`/etc/xdg/kded_device_automounterrc` 存在且带 `[General][$i]` 不可变锁定（`AutomountEnabled=false`）。
- UFS 隐藏规则：`/etc/udev/rules.d/99-caihong-trial-hide-ufs.rules` 已写入并命中 `ufshc` + `ENV{UDISKS_IGNORE}="1"`。
- GPT 自动发现屏蔽：`/etc/systemd/system-generators/systemd-gpt-auto-generator` 为指向 `/dev/null` 的符号链接。
- `/sbin/init`：在目标 ext4 内经 chroot 式符号链接解析至 `/usr/lib/systemd/systemd`（常规文件，模式 `0755`）。
- 内核模块依赖：`/usr/lib/modules/7.3.0-caihong-candidate-g234219024fe5/modules.dep` 存在。
- 本地严格重打包同步：`scripts/firmware_tool.py --repack-bundle` 现会同步解包并严格重打包 `trial-usb/ubuntu-caihong-trial-usb-arm64.ext4.img.zst`（保持原 `trial_uuid`）；若试用根缺失、UUID 错配或未通过严格固件验收则直接拒绝，禁止混用旧产物。

## 4. 正反例模拟与回归测试日志摘要

### 4.1 真实解包产物端到端 `/init` 模拟（`simulation_only: true`）

使用从 `boot-trial-usb-v2.img` 解出的真实 `/init`、真实 `/usr/local/sbin/trial_usb_guard.py`、上述**未经修改的原始解包命令行**以及从最终 ext4 只读提取的真实策略文件，在同时挂载模拟内置 UFS（`sda14` / `PARTNAME=userdata`）的隔离环境中完成完整 11 步调用序列：

1. `BLKID -o export .../dev/sdb1`（仅探测 USB 设备，跳过 `sda14`）
2. `MOUNT -o ro,noload,nosuid,nodev,noexec .../dev/sdb1 <probe_dir>`（只读无日志重放探测标记）
3. `UMOUNT <probe_dir>`
4. `MOUNT -o ro,noload,nosuid,nodev .../dev/sdb1 .../newroot`（只读无日志重放挂载并执行 `audit-rootfs`）
5. `UMOUNT .../newroot`
6. `BLKID -o export .../dev/sdb1`（`verify-medium` 复核设备号、sysfs 路径与 UUID）
7. `MOUNT -o rw,noatime .../dev/sdb1 .../newroot`（确认同一介质后才可写挂载）
8. `MOUNT --move .../proc .../newroot/proc`
9. `MOUNT --move .../sys .../newroot/sys`
10. `MOUNT --move .../dev .../newroot/dev`
11. `SWITCH_ROOT .../newroot /sbin/init`

- **内置 UFS（`sda14`）计数**：`internal_ufs_blkid_count=0`、`internal_ufs_mount_count=0`、`internal_ufs_write_count=0`。
- **原样输入 R4 命令行反例**（缺 `caihong.trial_uuid`）：实测被拒绝（`MISSING_TRIAL_UUID`），`r4_missing_uuid_call_count=0`。

### 4.2 单元测试与必须失败回归（63/63 通过）

`tests.txt` 记录 `Ran 63 tests in 3.028s — OK`，覆盖全部 R4 有效测试及 R5 新增必须失败用例：
- 原样 R4 命令行（缺 UUID）→ `FAIL-CLOSED [MISSING_TRIAL_UUID]`，0 次设备调用
- 重复 `caihong.trial_uuid=` / 格式错误 UUID → `DUPLICATE_TRIAL_UUID_PARAM` / `INVALID_TRIAL_UUID`，0 次设备调用
- 命令行与 U 盘 UUID 错配 → `USB_NOT_FOUND`，0 次 `rw` 挂载
- 双盘同 UUID → `UUID_DUPLICATE`，0 次挂载
- 错误标记（`ISOLATED_FROM_INTERNAL_UFS=0`）、缺 udev 规则、注释伪装关闭实则开启 KDE 自动挂载、额外物理盘 `fstab`、热插拔复用设备名、缺依赖 → 全部在 `rw` 挂载与 `switch_root` 前失败关闭，内置 UFS 零触碰，无救援 shell。

## 5. 早期运行环境验证（ARM64 用户态 + 内核 `.config` 驱动闭包）

### 5.1 隔离 ARM64 用户态实跑（`isolation_mode: chroot_qemu_aarch64`）

在 `sudo chroot` + `qemu-aarch64-static` 中（宿主机库与 Python 环境完全不可见）直接执行解包后的 ARM64 二进制，6/6 全部返回 `0`：

| 检查项 | 实际执行命令 | 结果 |
|---|---|---|
| `bin_sh` | `/bin/sh -c 'echo SH_OK'` | `PASS`（`SH_OK`） |
| `usr_bin_awk` | `/usr/bin/awk 'BEGIN { print "AWK_OK" }'` | `PASS`（`AWK_OK`） |
| `busybox_switch_root` | `/bin/busybox --list` | `PASS`（含 `switch_root`） |
| `python3_stdlib` | `/usr/bin/python3 -B -I` 导入全部 guard 标准库 | `PASS`（`PY_STDLIB_OK 3.14.4`） |
| `guard_help` | `/usr/bin/python3 -B -I /usr/local/sbin/trial_usb_guard.py --help` | `PASS` |
| `guard_audit_real_rootfs` | 对真实 ext4 提取的策略目录执行 `audit-rootfs` | `PASS`（`trial_rootfs_isolated: true`） |

### 5.2 候选内核 `.config` 与模块依赖核验（`in/kernel-candidate/config`）

| 内核配置项 | 实测值 | 说明 |
|---|---|---|
| `CONFIG_BLK_DEV_INITRD` / `CONFIG_RD_ZSTD` | `y` / `y` | 内建支持 zstd initramfs 解压 |
| `CONFIG_USB` / `CONFIG_USB_DWC3` / `CONFIG_USB_DWC3_QCOM` | `y` / `y` / `y` | 内建 USB 主机与高通 DWC3 控制器 |
| `CONFIG_USB_XHCI_HCD` / `CONFIG_USB_XHCI_PLATFORM` | `y` / `y` | 内建 xHCI 平台驱动 |
| `CONFIG_PHY_QCOM_QMP_USB` | **`m`** | **已自动打包 `kernel/drivers/phy/qualcomm/phy-qcom-qmp-usb.ko` 进 initramfs，并写入 `/etc/trial-initramfs-modules.list` 在枚举前 `modprobe`** |
| `CONFIG_PHY_QCOM_SNPS_FEMTO_V2` | `unset` | SM8650 高速 USB2 PHY 实际依赖板级 DTS/eUSB2 驱动，尚未在真机确认 |
| `CONFIG_SCSI` / `CONFIG_BLK_DEV_SD` / `CONFIG_USB_STORAGE` | `y` / `y` / `y` | 内建 USB 大容量存储与 SCSI 块设备 |
| `CONFIG_USB_UAS` | `n` | 未启用 UAS，USB 存储将回退至 `usb-storage`（BOT 模式） |
| `CONFIG_EXT4_FS` | `y` | 内建 ext4 文件系统 |

## 6. 四类结论分列与遗留问题

1. **CI 构建与打包结论**：**PASSED**（Run `#50971146155`，7m 42s，复用 R3 已验内核与 RootFS，双镜像及 11 项 `SHA256SUMS` 完整通过）。
2. **启动流程模拟结论**：**PASSED（仅模拟）**（使用最终解包 `/init`、原始解包命令行与真实提取策略跑通 11 步只读审计→复核→可写挂载→模拟 `switch_root`，内置 UFS 探测/挂载/写入均为 0；63/63 单元与反向回归全部通过）。
3. **ARM64 用户态验证结论**：**PASSED（QEMU chroot 隔离）**（解包后的 ARM64 `dash`/`awk`/`busybox switch_root`/`python3 3.14.4` 及 `trial_usb_guard.py` 在无宿主机库回退的 `chroot` 内实跑通过；唯一模块化驱动 `phy-qcom-qmp-usb.ko` 已打入 initramfs 并配置枚举前加载）。
4. **真机硬件结论**：**NOT_TESTED**（`hardware_test=NOT_TESTED`、`trial_boot_hardware_test=NOT_TESTED`、`arch_restore=NOT_VERIFIED`、`device_write_authorized=false`）。

### 遗留问题与真机前置风险

- 专有高通固件仍未包含在公开产物中（`DEV-INCOMPLETE`），需本地按 `docs/FIRMWARE-PROVENANCE.md` 核验后严格重打包。
- 真实 SM8650 USB-C 主机模式切换、VBUS 对外供电、USB2/eUSB2 与 QMP USB3 PHY 实际探测与加载、`fastboot boot` 内存装载地址、显示、触控、休眠与 Arch 恢复均尚未在真机实测。
