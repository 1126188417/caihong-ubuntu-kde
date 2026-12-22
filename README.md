# caihong-ubuntu-kde

面向 **OnePlus Pad Pro 8GB（OPD2404 / caihong / SM8650）** 的 **Ubuntu 26.04 LTS（resolute）ARM64 + KDE Plasma 6.6（Wayland）** 云端构建与独立离线验证工程。

> **安全红线**：本仓库仅负责云端构建与离线验包，**禁止任何自动刷写、分区、切槽或覆盖现有 Arch 的脚本**。产物中的 `INSTALL-ONLY-DO-NOT-BOOT/boot-userdata-v2.img` 默认以 `rw` 挂载 `PARTLABEL=userdata`，**严禁作为试用镜像直接启动**。公开仓库禁止提交任何平板备份、专有闭源固件、单机校准、密钥或私人日志。

## 当前阶段（2026-12-22 · R6 离线验包加固与 SM8650 USB-C 依赖诊断）

- **云端构建与离线验包**：**全部通过（73/73 单元与回归测试 + 真实产物 5/5 试用负测与 8/8 安装负测阻断 + 隔离 ARM64 QEMU 6/6 实跑 + 真实 DTB/`.config` 依赖矩阵审计）**
  - 最新绿灯运行（R6，复用 R3 内核与 RootFS）：[Build Caihong Ubuntu 26.04 ARM64 KDE #51005541059](https://github.com/1126188417/caihong-ubuntu-kde/actions/runs/51005541059)
  - 对应分支与提交：`build/ubuntu-2604-kde-r6` @ `95cff67f77c9d79e5f2cb3992513896d378d2977`
  - 历史基线保留：R1 已合入 `main`（PR #1 / Run `#50739057338`）；R2（`build/ubuntu-2604-kde-r2` / `#50819899043`）；R3（`build/ubuntu-2604-kde-r3` / `#50947960403`，提供已验内核与 RootFS 基线）；R4（`build/ubuntu-2604-kde-r4` / `#50964401986`）；R5（`build/ubuntu-2604-kde-r5` / `#50971146155`）。
  - R6 新增：修复 R5 验包 4 类盲点并强制 fail-closed（区分 `--strict-delivery` 与 `--limited-local`）、对真实产物复制件执行 5 项试用语义负测（`trial-negative-tests.json`）、硬化 `/init` 早期模块加载、基于真实解出 `sm8650-oneplus-caihong.dtb` + `kernel-candidate.config` 输出 USB-C 依赖矩阵并识别 ADSP 自举循环风险（`UNRESOLVED_OFFLINE_HARDWARE_RISK`），以及 `firmware_tool.py` 双根前后双验包、试用 ext4 值级元数据比对、动态扩容与本地 `--inject-early-adsp-fw` 钩子。
- **私有固件状态**：`DEV-INCOMPLETE`（不含私有高通固件，需按 [docs/FIRMWARE-PROVENANCE.md](docs/FIRMWARE-PROVENANCE.md) 在本地离线核验与重打包）
- **独立 USB 试用候选状态**：`OFFLINE_BOOT_CANDIDATE_NOT_HARDWARE_TESTED`
- **真机实测与恢复演练**：`hardware_test: NOT_TESTED`、`trial_boot_hardware_test: NOT_TESTED`、`arch_restore: NOT_VERIFIED`、`device_write_authorized: false`（当前完整保留平板现有 Arch 系统；A 槽不是备份系统）

## 关键文档导航

- 安全警告与解包须知：[README-先读.md](README-先读.md)
- 实时状态快照：[STATUS.md](STATUS.md)
- 第六轮（验包加固与 USB-C 依赖诊断）报告：[RESULT-R6.md](RESULT-R6.md)
- 历史报告：[RESULT-R5.md](RESULT-R5.md) / [RESULT-R4.md](RESULT-R4.md) / [RESULT-R3.md](RESULT-R3.md) / [RESULT-R2.md](RESULT-R2.md) / [RESULT.md](RESULT.md)
- 15 项必需固件来源与可信摘要规范：[docs/FIRMWARE-PROVENANCE.md](docs/FIRMWARE-PROVENANCE.md)
- 外置 USB 试用隔离设计：[docs/TRIAL-USB-DESIGN.md](docs/TRIAL-USB-DESIGN.md)（独立离线候选入口：`trial-usb/initramfs-trial-usb-init.sh`）
- 恢复前提与边界：[docs/RECOVERY.md](docs/RECOVERY.md) / [docs/TEST-PLAN.md](docs/TEST-PLAN.md) / [docs/KNOWN-ISSUES.md](docs/KNOWN-ISSUES.md)

## R6 产物下载与纯离线验包

前往 [Actions Run #51005541059](https://github.com/1126188417/caihong-ubuntu-kde/actions/runs/51005541059) 页面底部 **Artifacts** 区域下载（内核与基础 RootFS 沿用 R3 [Run #50947960403](https://github.com/1126188417/caihong-ubuntu-kde/actions/runs/50947960403)）：

| 产物名称 | 大小 | 说明 |
|---|---:|---|
| `caihong-ubuntu-26.04-kde-DEV-INCOMPLETE` | 1.58 GiB | R6 候选包（含安装版内核与根镜像、配对 `trial-usb/` 三件套、`kernel-candidate.config`、DTB 审计、离线验包/重打包工具与固定提交 `mkbootimg`；不含私有固件） |
| `verify-report-PASSED` | 13.04 KiB | 独立离线验包通过报告（含 1,294 个内核模块全量校验、5 处 UUID 对账、11 步 `/init` 模拟、ARM64 QEMU 6/6 实跑、真实 DTB/`.config` 依赖矩阵、5 项试用负测与 8 项安装负测、73 项单测） |
| `preflight-report` | 111.73 KiB | 运行环境、输入指纹核验、Ubuntu `resolute` 3-pocket 签名校验与 73 项预检测试记录 |

下载并解压到独立目录后，在断网 Linux/WSL 环境中直接执行纯离线验包（无需克隆本仓库；若本地无 `qemu-aarch64-static`，可加 `--limited-local`，报告将明确标示 `LIMITED_LOCAL_INCOMPLETE`）：

```bash
sha256sum -c SHA256SUMS
./verify.sh --input . --report ./verify-out --offline
```

本地离线补齐经来源核实的私有固件并重打包（**默认严格模式**，重打包前后自动对安装根与配对试用根执行双验包、值级元数据比对与块/inode 余量检查；若需在本地将经哈希核实的 `adsp.mbn` + `adsp_dtb.mbn` 同步注入试用 initramfs，可追加 `--inject-early-adsp-fw`）：

```bash
python3 ./firmware_tool.py \
  --repack-bundle . \
  --source /path/to/verified-firmware-dir \
  --hashes /path/to/trusted-firmware-hashes.json \
  --out ./repacked-bundle
```

## 如何复跑构建

- **自动快速复用**：推送至 `build/ubuntu-2604-kde*` 分支时，`Preflight` 自动校验 `sources.lock`、`scripts/kernel.sh`、`scripts/rootfs.sh`、`patches/**` 的输入指纹；若与已验基线一致，自动跳过双内核与 RootFS 重编，约 **7–8 分钟**完成 Preflight + Assemble + Verify；若改动了内核或 RootFS 输入（或在 `workflow_dispatch` 中设 `force_full_build=true`），则自动执行完整全量编译。
- **仅改文档跳过编译**：仅修改 `README*.md`、`STATUS.md`、`RESULT*.md` 或 `docs/**` 时由 `paths-ignore` 自动跳过。
