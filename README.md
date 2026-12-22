# caihong-ubuntu-kde

面向 **OnePlus Pad Pro 8GB（OPD2404 / caihong / SM8650）** 的 **Ubuntu 26.04 LTS（resolute）ARM64 + KDE Plasma 6.6（Wayland）** 云端构建与独立离线验证工程。

> **安全红线**：本仓库仅负责云端构建与离线验包，**禁止任何自动刷写、分区、切槽或覆盖现有 Arch 的脚本**。产物中的 `INSTALL-ONLY-DO-NOT-BOOT/boot-userdata-v2.img` 默认以 `rw` 挂载 `PARTLABEL=userdata`，**严禁作为试用镜像直接启动**。公开仓库禁止提交任何平板备份、专有闭源固件、单机校准、密钥或私人日志。

## 当前阶段（2026-12-22 · R5 云端收官闭环）

- **云端构建与离线验包**：**全部通过（63/63 单元与回归测试 + 隔离 ARM64 QEMU 用户态 6/6 实跑 + 内核驱动配置审计）**
  - 最新绿灯运行（R5，复用 R3 内核与 RootFS，耗时 7 分 42 秒）：[Build Caihong Ubuntu 26.04 ARM64 KDE #50971146155](https://github.com/1126188417/caihong-ubuntu-kde/actions/runs/50971146155)
  - 对应分支与提交：`build/ubuntu-2604-kde-r5` @ `f1c3c52bf55b3f6424073a75e681f89fb15c03ab`
  - 历史基线保留：R1 已合入 `main`（PR #1 / Run `#50739057338`）；R2（`build/ubuntu-2604-kde-r2` / `#50819899043`）；R3（`build/ubuntu-2604-kde-r3` / `#50947960403`，提供已验内核与 RootFS 基线）；R4（`build/ubuntu-2604-kde-r4` / `#50964401986`）。
  - R5 新增：与 `boot-trial-usb-v2.img` 命令行严格配对的专用 USB 试用 ext4 镜像（`trial-usb/ubuntu-caihong-trial-usb-arm64.ext4.img.zst`，5 处 UUID 一致，内置全部多层隔离策略）、真实解包命令行 11 步 `/init` 端到端模拟、隔离 `chroot + qemu-aarch64-static` 实跑验证、内核 `.config` 早期 USB/PHY/SCSI/ext4 审计与 `phy-qcom-qmp-usb.ko` 自动模块打包，以及本地重打包时的试用根同步校验。
- **私有固件状态**：`DEV-INCOMPLETE`（不含私有高通固件，需按 [docs/FIRMWARE-PROVENANCE.md](docs/FIRMWARE-PROVENANCE.md) 在本地离线核验与重打包）
- **独立 USB 试用候选状态**：`OFFLINE_BOOT_CANDIDATE_NOT_HARDWARE_TESTED`
- **真机实测与恢复演练**：`hardware_test: NOT_TESTED`、`trial_boot_hardware_test: NOT_TESTED`、`arch_restore: NOT_VERIFIED`、`device_write_authorized: false`（当前完整保留平板现有 Arch 系统；A 槽不是备份系统）

## 关键文档导航

- 安全警告与解包须知：[README-先读.md](README-先读.md)
- 实时状态快照：[STATUS.md](STATUS.md)
- 第五轮（云端收官）验证报告：[RESULT-R5.md](RESULT-R5.md)
- 历史报告：[RESULT-R4.md](RESULT-R4.md) / [RESULT-R3.md](RESULT-R3.md) / [RESULT-R2.md](RESULT-R2.md) / [RESULT.md](RESULT.md)
- 15 项必需固件来源与可信摘要规范：[docs/FIRMWARE-PROVENANCE.md](docs/FIRMWARE-PROVENANCE.md)
- 外置 USB 试用隔离设计：[docs/TRIAL-USB-DESIGN.md](docs/TRIAL-USB-DESIGN.md)（独立离线候选入口：`trial-usb/initramfs-trial-usb-init.sh`）
- 恢复前提与边界：[docs/RECOVERY.md](docs/RECOVERY.md) / [docs/TEST-PLAN.md](docs/TEST-PLAN.md) / [docs/KNOWN-ISSUES.md](docs/KNOWN-ISSUES.md)

## R5 产物下载与纯离线验包

前往 [Actions Run #50971146155](https://github.com/1126188417/caihong-ubuntu-kde/actions/runs/50971146155) 页面底部 **Artifacts** 区域下载（内核与基础 RootFS 沿用 R3 [Run #50947960403](https://github.com/1126188417/caihong-ubuntu-kde/actions/runs/50947960403)）：

| 产物名称 | 大小 | 有效期（UTC） | 说明 |
|---|---:|---|---|
| `caihong-ubuntu-26.04-kde-DEV-INCOMPLETE` | 1.58 GiB | 2027-01-05 | R5 候选包（含安装版内核与根镜像、**配对的 `trial-usb/boot-trial-usb-v2.img` + `initramfs-trial-usb.cpio.zst` + `ubuntu-caihong-trial-usb-arm64.ext4.img.zst`**、DTB 审计、离线验包/重打包工具与固定提交 `mkbootimg`；不含私有固件） |
| `verify-report-PASSED` | 7.35 KiB | 2027-01-05 | 独立离线验包通过报告（含全量 1294 个内核模块校验、5 处 UUID 交叉对账、11 步 `/init` 模拟、ARM64 QEMU chroot 实跑、内核 `.config` 驱动审计与 63 项回归测试） |
| `preflight-report` | 110.98 KiB | 2027-01-05 | 运行环境、输入指纹核验、Ubuntu `resolute` 3-pocket 签名校验与 63 项预检测试记录 |

下载并解压到独立目录后，在断网 Linux/WSL 环境中直接执行纯离线验包（无需克隆本仓库）：

```bash
sha256sum -c SHA256SUMS
./verify.sh --input . --report ./verify-out --offline
```

本地离线补齐经来源核实的私有固件并重打包（**默认严格模式**，自动同步安装根与配对试用根，缺项、未核实来源或无法同步均直接拒绝，重打包前后自动双验包并执行元数据值级比对）：

```bash
python3 ./firmware_tool.py \
  --repack-bundle . \
  --source /path/to/verified-firmware-dir \
  --hashes /path/to/trusted-firmware-hashes.json \
  --out ./repacked-bundle
```

## 如何复跑构建

- **自动快速复用**：推送至 `build/ubuntu-2604-kde*` 分支时，`Preflight` 自动校验 `sources.lock`、`scripts/kernel.sh`、`scripts/rootfs.sh`、`patches/**` 的输入指纹；若与已验基线一致，自动跳过双内核与 RootFS 重编，约 **5–8 分钟**完成 Preflight + Assemble + Verify；若改动了内核或 RootFS 输入（或在 `workflow_dispatch` 中设 `force_full_build=true`），则自动执行完整 40 分钟全量编译。
- **仅改文档跳过编译**：仅修改 `README*.md`、`STATUS.md`、`RESULT*.md` 或 `docs/**` 时由 `paths-ignore` 自动跳过。
