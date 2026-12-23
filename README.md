# caihong-ubuntu-kde

面向 **OnePlus Pad Pro 8GB（OPD2404 / caihong / SM8650）** 的 **Ubuntu 26.04 LTS（resolute）ARM64 + KDE Plasma 6.6（Wayland）** 云端构建与独立离线验证工程。

> **安全红线**：本仓库仅负责云端构建与离线验包，**禁止任何自动刷写、分区、切槽或覆盖现有 Arch 的脚本**。产物中的 `INSTALL-ONLY-DO-NOT-BOOT/boot-userdata-v2.img` 默认以 `rw` 挂载 `PARTLABEL=userdata`，**严禁作为试用镜像直接启动**。公开仓库禁止提交任何平板备份、专有闭源固件、单机校准、密钥或私人日志。

## R9.1 · 2026-12-23

[构建 #25](https://github.com/1126188417/caihong-ubuntu-kde/actions/runs/51234723964) 的 93 项测试、两套 ext4 审计和 5 个虚拟机场景通过。独立 ARM64 容器验证了首次建号、Breeze 登录主题加载、KWin 与 Plasma 响应。通用虚拟机启动了 D-Bus、NetworkManager 和 wpa_supplicant，仍有 zram 等待超时。详见 [R9 验证报告](RESULT-R9.md)。

**保留 Arch，暂不启动或刷写。** 尚未验证真机图形登录、USB 主机供电、私有固件和恢复流程。可用 [只读检查脚本](scripts/caihong-r9-check.py) 在现有 Arch 上盘点文件，无需管理员权限。

历史记录见 [R8 报告](RESULT-R8.md)。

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

R8 每次重建根系统。内核仅在 R3 来源、输入和制品校验匹配时复用，制品过期或输入变化时重新编译。

- **仅改文档跳过编译**：仅修改 `README*.md`、`STATUS.md`、`RESULT*.md` 或 `docs/**` 时由 `paths-ignore` 自动跳过。
