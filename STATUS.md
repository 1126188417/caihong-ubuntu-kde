# 项目状态（STATUS）

- **目标设备**：OnePlus Pad Pro 8GB（OPD2404 / `caihong` / SM8650）
- **目标系统**：Ubuntu 26.04 LTS（`resolute`）ARM64 + KDE Plasma 6.6（Wayland）
- **当前阶段**：**第五轮（R5）云端收官轮构建与独立离线验包已全部绿灯通过（Run `#50971146155`，7 分 42 秒，63/63 回归测试通过，完成配对 USB 试用双镜像、5 处 UUID 一致性、真实解包命令行 `/init` 模拟、ARM64 QEMU chroot 实跑及内核 `.config` 驱动核验）**
- **包交付状态**：`DEV-INCOMPLETE`（公开仓库不含专有闭源固件；本地严格 `--repack-bundle` 现同步更新配对 USB 试用根，无法同步时拒绝混用）
- **独立 USB 试用候选状态**：`OFFLINE_BOOT_CANDIDATE_NOT_HARDWARE_TESTED`
- **实机硬件状态**：`hardware_test: NOT_TESTED`、`trial_boot_hardware_test: NOT_TESTED`、`arch_restore: NOT_VERIFIED`、`device_write_authorized: false`（全程未连接平板、未刷写、未分区、未切槽、未改写任何块设备）

## 历史基线（已保留）

- **第一轮（R1）**：分支 `build/ubuntu-2604-kde` 已合并至 `main`（PR #1，合并提交 `d85e0a73ded35455a321ed5ab3de9d02b8b6572e`），Actions Run `#50739057338`。
- **第二轮（R2）**：分支 `build/ubuntu-2604-kde-r2` 全绿运行 Actions Run `#50819899043`（报告同步 `4c64a1d5` 保留不改）。
- **第三轮（R3）**：分支 `build/ubuntu-2604-kde-r3` 全绿运行 Actions Run `#50947960403`（编译提交 `e13234f0`，报告同步 `b0222030` 保留不改；为 R4/R5 提供已验内核与 RootFS 基线）。
- **第四轮（R4）**：分支 `build/ubuntu-2604-kde-r4` 全绿运行 Actions Run `#50964401986`（编译提交 `ec623d53`，文档提交 `a720ead0` 保留不改）。

## 第五轮修订（R5，分支 `build/ubuntu-2604-kde-r5`）

- **绿灯运行链接**：https://github.com/1126188417/caihong-ubuntu-kde/actions/runs/50971146155
- **绿灯提交 SHA**：`f1c3c52bf55b3f6424073a75e681f89fb15c03ab`（`2026-12-22T04:20:37Z` → `04:28:19Z`，总耗时 7 分 42 秒）
- **沿用基线制品**：Run `#50947960403`（`e13234f0`）的 `kernel-control`、`kernel-candidate`、`rootfs-base`
- **配对试用 UUID**：`6ac3a5b9-8718-430a-9164-f1d3795973b2`（命令行、清单、ext4 超级块、标记文件、`/etc/fstab` 五处一致）
- **R5 新建产物流水**：
  - `caihong-ubuntu-26.04-kde-DEV-INCOMPLETE`（ID `17509814092`，`1,697,129,445 B`，`sha256:907bd804fbfa881bcbee5b7f61568698d7a5981cec85a3ceec1b8132ea551d6c`，有效期至 `2027-01-05T04:23:34Z`）
  - `verify-report-PASSED`（ID `17511446881`，`7,525 B`，`sha256:77e8e8cf036b82070e73d2a14724a316d6d8efc290d3d09089ae3d9372a77175`，有效期至 `2027-01-05T04:28:14Z`）
  - `preflight-report`（ID `17509963240`，`113,646 B`，`sha256:aedcd5334301d8892c1d5e6b8ed077e0c681d3a84a6909470cc719dddd573705`，有效期至 `2027-01-05T04:21:01Z`）

### R5 闭环清单

- [x] **配对输出 USB 试用双镜像**：`trial-usb/boot-trial-usb-v2.img` 与 `trial-usb/ubuntu-caihong-trial-usb-arm64.ext4.img.zst` 共享单次生成的唯一 RFC-4122 UUID，五处交叉一致。
- [x] **试用策略实际写入 ext4 并支持严格重包同步**：写入标记文件、唯一 UUID `fstab`、KDE `[General][$i]` 自动挂载禁用、`udev` UFS 隐藏规则、`systemd-gpt-auto-generator -> /dev/null`；`/sbin/init` 解析至 `/usr/lib/systemd/systemd`（`0755`）。
- [x] **独立解包校验 + 真实命令行 11 步 `/init` 模拟 + 63/63 回归测试**：内置 UFS 探测/挂载/写入均为 `0`，原样 R4 命令行与各类错误/冲突场景均拒绝。
- [x] **隔离 ARM64 QEMU 用户态实跑（6/6）与内核 `.config` 驱动审计**：`dash`/`awk`/`busybox switch_root`/`python3 3.14.4`/`trial_usb_guard.py` 在 `chroot_qemu_aarch64` 中实跑通过；自动发现 `CONFIG_PHY_QCOM_QMP_USB=m` 并打入 `phy-qcom-qmp-usb.ko` 及加载清单。
