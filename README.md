# caihong-ubuntu-kde

面向 **OnePlus Pad Pro 8GB（OPD2404 / caihong / SM8650）** 的 **Ubuntu 26.04 LTS（resolute）ARM64 + KDE Plasma 6.6** 云端构建与独立离线验证工程。

> **安全红线**：本仓库仅负责云端构建与离线验包，**禁止任何自动刷写、分区、切槽或覆盖现有 Arch 的脚本**。产物中的 `INSTALL-ONLY-DO-NOT-BOOT/boot-userdata-v2.img` 默认以 `rw` 挂载 `PARTLABEL=userdata`，**严禁作为试用镜像直接启动**。

## 当前阶段（2026-12-21）

- **云端构建与离线验包**：**全部通过（6/6 Jobs GREEN）**
  - 最近一次全绿运行：[Build Caihong Ubuntu 26.04 ARM64 KDE #50739057338](https://github.com/1126188417/caihong-ubuntu-kde/actions/runs/50739057338)
  - 对应分支与提交：`build/ubuntu-2604-kde` @ `9f1593234d3fc6a69da478f3afe2cefc479fb704`
  - 已验证双变体内核（`control` 基线 `bbe2bb2e` vs `candidate` 叠加 UFS 共享队列深度修复 `a8e20e37`）、原生 ARM64 Ubuntu 26.04 + KDE Plasma 6.6 根文件系统、候选安装包组装以及独立干净 Runner 的离线全项验包（`SHA256SUMS`、`unpack_bootimg`、ARM64 Image 魔数、DTB `oneplus,caihong`、`zstd -t`、`simg2img` 与只读 `e2fsck -fn`）。
- **私有固件状态**：`DEV-INCOMPLETE`（不含私有高通固件，需按清单在本地导入校验）
- **真机实测与恢复演练**：`NOT_TESTED` / `NOT_VERIFIED`（当前保留平板现有 Arch 系统）

## 关键文档导航

- 安全警告与解包须知：[README-先读.md](README-先读.md)
- 实时状态与 JSON 快照：[STATUS.md](STATUS.md)
- 独立技术审查报告：[RESULT.md](RESULT.md)
- 恢复前提与边界：[docs/RECOVERY.md](docs/RECOVERY.md)
- 未来实机对照验收表：[docs/TEST-PLAN.md](docs/TEST-PLAN.md)
- 独立 USB 试用隔离设计：[docs/TRIAL-USB-DESIGN.md](docs/TRIAL-USB-DESIGN.md)
- 已知限制与问题：[docs/KNOWN-ISSUES.md](docs/KNOWN-ISSUES.md)

## 产物下载与本地验包

前往 [Actions Run #50739057338](https://github.com/1126188417/caihong-ubuntu-kde/actions/runs/50739057338) 页面底部 **Artifacts** 区域下载：

| 产物名称 | 大小 | 有效期（UTC） | 说明 |
|---|---:|---|---|
| `caihong-ubuntu-26.04-kde-DEV-INCOMPLETE` | 774.37 MiB | 2027-01-04 | 候选安装包（仅含 `candidate` 内核、sparse+zst 根镜像、校验与审计清单；不含私有固件） |
| `verify-report-PASSED` | 1.1 KB | 2027-01-04 | 独立离线验包通过报告（`tests.json` / `unpack_bootimg.txt` / `e2fsck.txt`） |
| `preflight-report` | 38.3 KB | 2027-01-04 | 运行环境、固定哈希与 Ubuntu `resolute` 签名索引校验记录 |
| `kernel-candidate` | 31.91 MiB | 2026-12-28 | 候选内核（`bbe2bb2e` + `a8e20e37`）与配套模块 |
| `kernel-control` | 31.90 MiB | 2026-12-28 | 对照基线内核（`bbe2bb2e`）与配套模块 |
| `rootfs-base` | 751.41 MiB | 2026-12-28 | 原生 ARM64 Ubuntu 26.04 + KDE 6.6 基础根文件系统归档 |

下载 `caihong-ubuntu-26.04-kde-DEV-INCOMPLETE.zip` 解压后，在 Linux/WSL 环境执行以下校验命令确认文件完整性：

```bash
sha256sum -c SHA256SUMS
```

## 如何复跑构建

- **推送代码触发**：推送至 `build/ubuntu-2604-kde` 分支（仅修改 `README*.md`、`STATUS.md`、`RESULT.md` 或 `docs/**` 时由 `paths-ignore` 跳过，不会重复触发编译）。
- **手动触发**：若后续合并至默认分支，可在 GitHub Actions 页面通过 `workflow_dispatch` 手动触发，并可选择是否默认启用可撤销的单 `zram0`（4 GB 上限）。

## 已知限制与下一步

1. **缺私有固件**：云端产物标记为 `DEV-INCOMPLETE`，不内置私有高通固件或原机备份；后续进入本机阶段前需使用 `scripts/local-firmware-import.sh`（默认只读检查、不联网）核对补齐。
2. **真机项均未测试**：云端编译与离线验包通过不代表真机 GPU、UFS 稳定性、120 Hz、短按熄屏或充电安全已验收。
3. **下一步**：
   - 如需将开发分支合入 `main`，请在检查无误后通过 PR 合并（当前 `main` 仅含初始 `README.md`）；
   - 如计划转入实机验证阶段，须先完成离机可读的个人数据与 Arch 完整备份及恢复演练，再基于独立外部 USB 试用路径评估日用体验。
