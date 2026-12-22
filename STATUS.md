# 项目状态（STATUS）

- **目标设备**：OnePlus Pad Pro 8GB（OPD2404 / `caihong` / SM8650）
- **目标系统**：Ubuntu 26.04 LTS（`resolute`）ARM64 + KDE Plasma 6.6（Wayland）
- **当前阶段**：**第四轮技术审查修订（R4）云端构建与独立离线验包已全部绿灯通过（复用 R3 Run `#50947960403` 内核与 RootFS，重建 Assemble + 独立 USB 试用候选 + Verify，总耗时 4 分 43 秒，56/56 回归测试通过）**
- **包交付状态**：`DEV-INCOMPLETE`（公开仓库不含专有闭源固件；`--repack-bundle` 现默认强制严格来源核验）
- **独立 USB 试用候选状态**：`OFFLINE_BOOT_CANDIDATE_NOT_HARDWARE_TESTED`（已完成独立镜像构建、离线解包校验与真实 `/init` 虚拟启动路径 6/6 测试，真机未测）
- **实机硬件状态**：`hardware_test: NOT_TESTED`、`trial_boot_hardware_test: NOT_TESTED`、`arch_restore: NOT_VERIFIED`、`device_write_authorized: false`（全程未连接平板、未刷写、未分区、未切槽、未改写任何块设备）

## 历史基线（已保留）

- **第一轮（R1）**：分支 `build/ubuntu-2604-kde` 已合并至 `main`（PR #1，合并提交 `d85e0a73ded35455a321ed5ab3de9d02b8b6572e`），Actions Run `#50739057338`。
- **第二轮（R2）**：分支 `build/ubuntu-2604-kde-r2` 全绿运行 Actions Run `#50819899043`（编译提交 `1b878420`，报告同步 `4c64a1d5` 保留不改）。
- **第三轮（R3）**：分支 `build/ubuntu-2604-kde-r3` 全绿运行 Actions Run `#50947960403`（编译提交 `e13234f0`，报告同步 `b0222030` 保留不改）。

## 第四轮修订（R4，分支 `build/ubuntu-2604-kde-r4`）

- **绿灯运行链接**：https://github.com/1126188417/caihong-ubuntu-kde/actions/runs/50964401986
- **绿灯提交 SHA**：`ec623d5331af4483d9d731e9c1a70ceec4ca03eb`（`2026-12-22T03:35:17Z` → `03:40:00Z`，总耗时 4 分 43 秒）
- **沿用基线制品**：Run `#50947960403`（`e13234f0`）的 `kernel-control`、`kernel-candidate`、`rootfs-base`（经 `VERIFIED_BASELINE_INPUTS_SHA256` 一致性核验）
- **R4 新建关键产物流水**：
  - `caihong-ubuntu-26.04-kde-DEV-INCOMPLETE`（ID `17508720431`，`902,813,224 B`，`sha256:7616455db27eb80ee8cea89f49e843bc9afd5ba720fa5b98b09e0c18aae71abd`，有效期至 `2027-01-05T03:37:55Z`）
  - `verify-report-PASSED`（ID `17508555612`，`5,560 B`，`sha256:91345027b8b8a557e1b31cc3469f44857cb878825718a274dc64c641b064b2dc`，有效期至 `2027-01-05T03:39:58Z`）
  - `preflight-report`（ID `17508275697`，`113,515 B`，`sha256:4a34cc3bd4453ef39bcde21db8a796c61ca322f86792972187ee5d6f3e29683f`，有效期至 `2027-01-05T03:35:54Z`）

### R4 闭环清单

- [x] **优先级一 · 修复 USB 隔离误判（`scripts/trial_usb_guard.py`、`trial-usb/initramfs-trial-usb-init.sh`、`trial-usb/policy/`）**：严格 `fstab` 白名单、真实 KConfig/INI 解析器 + `udev/udisks2` UFS 隐藏规则 + `systemd-gpt-auto-generator` 屏蔽、先 `ro,noload` 审计再 `verify-medium` 后 `rw` 挂载且无写救援 shell、纯 sysfs 优先筛选 USB（内置 UFS 零 `blkid`/零挂载/零写入）。
- [x] **优先级二 · 修正本地重包验收（`scripts/firmware_tool.py`、`docs/FIRMWARE-PROVENANCE.md`）**：`--repack-bundle` 默认强制严格（不传 `--strict` 也返回退出码 `2`）；`compare_ext4_metadata` 升级为值级核验（`uid`/`gid`/`mode`/特殊位/`symlink_target`/`xattrs`/`hardlink_groups`）；编写 15 项必需固件来源表。
- [x] **优先级三 · 独立 USB 试用启动候选（`scripts/build-trial-initramfs.sh`、`scripts/verify_trial_candidate.py`）**：构建并离线解包核验 `trial-usb/boot-trial-usb-v2.img` 与 `trial-usb/initramfs-trial-usb.cpio.zst`（含 SHA256 固定的 ARM64 `busybox-static 1:1.37.0-7ubuntu1` 提供 `switch_root`）；完成真实 `/init` 入口 6 项场景测试。
- [x] **R4 云端 CI 绿灯通过（Run `#50964401986`，56/56 测试通过）** 并定稿 `RESULT-R4.md`、`STATUS.md` 与 `README.md`。
