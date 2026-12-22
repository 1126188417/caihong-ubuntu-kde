# caihong-ubuntu-kde

面向 **OnePlus Pad Pro 8GB（OPD2404 / caihong / SM8650）** 的 **Ubuntu 26.04 LTS（resolute）ARM64 + KDE Plasma 6.6（Wayland）** 云端构建与独立离线验证工程。

> **安全红线**：本仓库仅负责云端构建与离线验包，**禁止任何自动刷写、分区、切槽或覆盖现有 Arch 的脚本**。产物中的 `INSTALL-ONLY-DO-NOT-BOOT/boot-userdata-v2.img` 默认以 `rw` 挂载 `PARTLABEL=userdata`，**严禁作为试用镜像直接启动**。公开仓库禁止提交任何平板备份、专有闭源固件、单机校准、密钥或私人日志。

## 当前阶段（2026-12-22 · R4 闭环）

- **云端构建与离线验包**：**全部通过（56/56 单元与真实 `/init` 虚拟启动路径测试通过）**
  - 最新绿灯运行（R4，复用 R3 内核与 RootFS，耗时 4 分 43 秒）：[Build Caihong Ubuntu 26.04 ARM64 KDE #50964401986](https://github.com/1126188417/caihong-ubuntu-kde/actions/runs/50964401986)
  - 对应分支与提交：`build/ubuntu-2604-kde-r4` @ `ec623d5331af4483d9d731e9c1a70ceec4ca03eb`
  - 历史基线保留：R1 已合入 `main`（PR #1 / Run `#50739057338`）；R2 保持在 `build/ubuntu-2604-kde-r2`（Run `#50819899043` / `4c64a1d5`）；R3 保持在 `build/ubuntu-2604-kde-r3`（Run `#50947960403` / `b0222030`，为 R4 提供已验内核与 RootFS 制品）。
  - R4 新增：独立可离线验证的 USB 试用启动候选（`trial-usb/boot-trial-usb-v2.img` + `trial-usb/initramfs-trial-usb.cpio.zst`）、严格白名单 `fstab` + 真实 KConfig 解析 + `udev/udisks2`/`systemd` 多层隔离、先 `ro,noload` 审计再 `verify-medium` 后 `rw` 的 `/init` 入口、`--repack-bundle` 默认严格（退出码 `2`）+ 元数据值级往返核验及 15 项固件来源规范。
- **私有固件状态**：`DEV-INCOMPLETE`（不含私有高通固件，需按 [docs/FIRMWARE-PROVENANCE.md](docs/FIRMWARE-PROVENANCE.md) 在本地离线核验与重打包）
- **独立 USB 试用候选状态**：`OFFLINE_BOOT_CANDIDATE_NOT_HARDWARE_TESTED`
- **真机实测与恢复演练**：`hardware_test: NOT_TESTED`、`trial_boot_hardware_test: NOT_TESTED`、`arch_restore: NOT_VERIFIED`（当前完整保留平板现有 Arch 系统；A 槽不是备份系统）

## 关键文档导航

- 安全警告与解包须知：[README-先读.md](README-先读.md)
- 实时状态快照：[STATUS.md](STATUS.md)
- 第四轮工程修订与验证报告：[RESULT-R4.md](RESULT-R4.md)
- 历史审查报告：[RESULT-R3.md](RESULT-R3.md) / [RESULT-R2.md](RESULT-R2.md) / [RESULT.md](RESULT.md)
- 15 项必需固件来源与可信摘要规范：[docs/FIRMWARE-PROVENANCE.md](docs/FIRMWARE-PROVENANCE.md)
- 外置 USB 试用隔离设计：[docs/TRIAL-USB-DESIGN.md](docs/TRIAL-USB-DESIGN.md)（独立离线候选入口：`trial-usb/initramfs-trial-usb-init.sh`）
- 恢复前提与边界：[docs/RECOVERY.md](docs/RECOVERY.md) / [docs/TEST-PLAN.md](docs/TEST-PLAN.md) / [docs/KNOWN-ISSUES.md](docs/KNOWN-ISSUES.md)

## R4 产物下载与纯离线验包

前往 [Actions Run #50964401986](https://github.com/1126188417/caihong-ubuntu-kde/actions/runs/50964401986) 页面底部 **Artifacts** 区域下载（内核与基础 RootFS 沿用 R3 [Run #50947960403](https://github.com/1126188417/caihong-ubuntu-kde/actions/runs/50947960403)）：

| 产物名称 | 大小 | 有效期（UTC） | 说明 |
|---|---:|---|---|
| `caihong-ubuntu-26.04-kde-DEV-INCOMPLETE` | 860.99 MiB | 2027-01-05 | R4 候选包（含安装版内核与根镜像、独立 `trial-usb/boot-trial-usb-v2.img` + `initramfs-trial-usb.cpio.zst`、DTB 审计、离线验包/重打包工具与固定提交 `mkbootimg`；不含私有固件） |
| `verify-report-PASSED` | 5.43 KiB | 2027-01-05 | 独立离线验包通过报告（含全量内核模块校验、试用候选解包校验、语义反向测试与 56 项回归测试） |
| `preflight-report` | 110.85 KiB | 2027-01-05 | 运行环境、输入指纹核验、Ubuntu `resolute` 3-pocket 签名校验与 56 项预检测试记录 |

下载并解压到独立目录后，在断网 Linux/WSL 环境中直接执行纯离线验包（无需克隆本仓库）：

```bash
sha256sum -c SHA256SUMS
./verify.sh --input . --report ./verify-out --offline
```

本地离线补齐经来源核实的私有固件并重打包（**默认严格模式**，缺项或未核实来源均以退出码 `2` 拒绝，重打包前后自动双验包并执行元数据值级比对）：

```bash
python3 ./firmware_tool.py \
  --repack-bundle . \
  --source /path/to/verified-firmware-dir \
  --hashes /path/to/trusted-firmware-hashes.json \
  --out ./repacked-bundle
```

## 如何复跑构建

- **自动快速复用**：推送至 `build/ubuntu-2604-kde*` 分支时，`Preflight` 自动校验 `sources.lock`、`scripts/kernel.sh`、`scripts/rootfs.sh`、`patches/**` 的输入指纹；若与已验基线一致，自动跳过双内核与 RootFS 重编，约 **4–5 分钟**完成 Preflight + Assemble + Verify；若改动了内核或 RootFS 输入（或在 `workflow_dispatch` 中设 `force_full_build=true`），则自动执行完整 40 分钟全量编译。
- **仅改文档跳过编译**：仅修改 `README*.md`、`STATUS.md`、`RESULT*.md` 或 `docs/**` 时由 `paths-ignore` 自动跳过。
