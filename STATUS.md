# 项目状态（STATUS）

- **目标设备**：OnePlus Pad Pro 8GB（OPD2404 / `caihong` / SM8650）
- **目标系统**：Ubuntu 26.04 LTS（`resolute`）ARM64 + KDE Plasma 6.6（Wayland）
- **当前阶段**：**第四轮技术审查修订（R4）代码开发与本地 56/56 回归测试全部通过，待推送 `build/ubuntu-2604-kde-r4` 触发云端快速复验（复用 R3 Run `#50947960403` 内核与 RootFS，重建 Assemble + 独立 USB 试用候选 + Verify）**
- **包交付状态**：`DEV-INCOMPLETE`（公开仓库不含专有闭源固件；`--repack-bundle` 现默认强制严格来源核验）
- **独立 USB 试用候选状态**：`OFFLINE_BOOT_CANDIDATE_NOT_HARDWARE_TESTED`（离线构建与虚拟入口测试覆盖，真机未测）
- **实机硬件状态**：`hardware_test: NOT_TESTED`、`trial_boot_hardware_test: NOT_TESTED`、`arch_restore: NOT_VERIFIED`、`device_write_authorized: false`（全程未连接平板、未刷写、未分区、未切槽、未改写任何块设备）

## 历史基线（已保留）

- **第一轮（R1）**：分支 `build/ubuntu-2604-kde` 已合并至 `main`（PR #1，合并提交 `d85e0a73ded35455a321ed5ab3de9d02b8b6572e`），Actions Run `#50739057338`。
- **第二轮（R2）**：分支 `build/ubuntu-2604-kde-r2` 全绿运行 Actions Run `#50819899043`（编译提交 `1b878420`，报告同步 `4c64a1d5` 保留不改）。
- **第三轮（R3）**：分支 `build/ubuntu-2604-kde-r3` 全绿运行 Actions Run `#50947960403`（编译提交 `e13234f0`，报告同步 `b0222030` 保留不改）。

## 第四轮修订（R4，分支 `build/ubuntu-2604-kde-r4`，基于 R3 `b0222030`）

- **云端 CI 状态**：`PENDING_PUSH`（已配置输入指纹校验自动复用 Run `#50947960403` 的 `kernel-control` / `kernel-candidate` / `rootfs-base`，预计 ~3 分钟完成 Preflight + Assemble + Verify）

### R4 闭环清单

- [x] **优先级一 · 修复 USB 隔离误判（`scripts/trial_usb_guard.py`、`trial-usb/initramfs-trial-usb-init.sh`、`trial-usb/policy/`）**：
  - `audit-fstab` 升级为严格白名单（拒绝未授权第二物理 UUID `/other`、重复根、磁盘 swap 与未授权自动挂载）；
  - `audit-automount` 升级为真实 KConfig/INI 解析器（剥离注释、拦截同节冲突与无 `[$i]` 用户覆盖），叠加 `udev/udisks2` 隐藏 `ufshc` 规则与 `systemd-gpt-auto-generator` 屏蔽审计；
  - `initramfs-trial-usb-init.sh` 改为先 `ro,noload` 挂载并完成多层审计、卸载后 `verify-medium` 复核同一介质、再以 `rw,noatime` 挂载与 `switch_root`，失败不落入可写救援 shell；
  - `enumerate-select` 改为纯 sysfs 优先筛选 USB，仅向 `blkid` 传递 USB 设备路径，内置 UFS 零探测/零挂载/零写入。
- [x] **优先级二 · 修正本地重包验收（`scripts/firmware_tool.py`、`docs/FIRMWARE-PROVENANCE.md`）**：
  - `--repack-bundle` 默认强制严格（不传 `--strict` 也以退出码 `2` 拒绝缺项或 `PRESENT_UNVERIFIED_ORIGIN`）；
  - `compare_ext4_metadata` 升级为值级核验（`uid`/`gid`/`mode`/特殊位/`symlink_target`/`xattrs`/`hardlink_groups`，空证据或任意差异即失败）；
  - 编写 15 项必需固件来源分类与可信摘要获取规范 `docs/FIRMWARE-PROVENANCE.md`。
- [x] **优先级三 · 独立 USB 试用启动候选（`scripts/build-trial-initramfs.sh`、`scripts/verify_trial_candidate.py`、`scripts/pack.sh`、`scripts/verify.sh`）**：
  - 构建并独立解包验包 `trial-usb/initramfs-trial-usb.cpio.zst` 与 `trial-usb/boot-trial-usb-v2.img`（与安装版严格分离）；
  - 真实 `/init` 入口端到端测试覆盖无 USB、重复 UUID、热拔插/名重用、缺依赖、配置不合格、延迟有效根全部 6 项场景。
- [x] **本地回归测试与语法检查**：**56/56 全部通过**（含 17 项 USB 隔离与真实 `/init` 测试、6 项离线重包测试、5 项试用候选测试）。
- [ ] **推送 `build/ubuntu-2604-kde-r4` 完成云端 CI 复验并回填真实 Run URL 与产物流水**
