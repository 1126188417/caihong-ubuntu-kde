# 独立外部 USB 试用隔离设计（不触碰现有 Arch Linux）

## 1. 安全边界与当前交付状态

- **严禁将 `INSTALL-ONLY-DO-NOT-BOOT/boot-userdata-v2.img` 用作试用镜像**：该镜像 cmdline 硬编码 `root=PARTLABEL=userdata`，如果直接 `fastboot boot`，会直接挂载并读写平板内置 UFS `userdata` 分区（现有 Arch Linux 所在分区）。
- **本轮（R2）不交付宣称“可直接安全试用”的 trial boot 镜像**：因尚未连接实机验证 initramfs USB-C 主机模式枚举时序，本轮仅交付**生产级隔离门禁脚本**（`scripts/trial_usb_guard.py` 与 `scripts/trial-usb-select.sh`）及离线伪造 `sysfs/dev/marker` 树测试，并将真实硬件试用标记为 `NOT_TESTED`。

## 2. 独立于现有 Arch 的外部 USB 试用路径架构

未来的独立试用镜像（`boot-trial-usb-v2.img`，需配合定制 initramfs）必须同时满足以下五道门禁，由 `scripts/trial_usb_guard.py` 强制执行：

1. **基于 `sysfs` 总线/传输拓扑的 USB 识别（绝不依赖 `/dev/sda` 命名前缀）**：
   - 在 Linux 中，内置 UFS 与外接 USB 均可能分配为 `/dev/sdX`（例如 UFS 为 `sda`/`sdb`，USB 也可能因枚举顺序成为 `sda`）。
   - `trial_usb_guard.py` 解析 `/sys/class/block/<dev>/device` 的真实物理路径与 `uevent`，**要求包含 USB 控制器总线路径（`/usb` 或 `ID_BUS=usb`）**，并**显式拒绝** `ufshc` / `1d84000.ufshc` / `mmc_host` / `nvme` 等内置存储总线。
2. **唯一 UUID 强匹配**：
   - 仅接受通过内核参数或配置指定的 `UUID=<TRIAL_UUID>`。
   - 若未找到匹配 UUID 或存在重复 UUID（例如克隆盘导致两个分区同 UUID），一律 **fail-closed（拒绝启动）**。
3. **根目录隔离标记文件校验**：
   - 目标 USB 分区根目录必须存在 `/.caihong-ubuntu-trial-root`，且同时包含：
     - `TRIAL_UUID=<与预期一致的 UUID>`
     - `ISOLATED_FROM_INTERNAL_UFS=1`
4. **零回退原则（Fail-Closed）**：
   - 任何校验失败时立即返回非零退出码（initramfs 进入受限救援 shell 或直接停机），**绝不允许回退到 `PARTLABEL=userdata` 或任何其他分区**。
5. **挂载表与桌面自动挂载审计**：
   - `trial_usb_guard.py audit-fstab` 检查试用根文件系统的 `/etc/fstab`：禁止引用 `userdata`、`ufshc`、裸 `/dev/sdX`、非 `zram` 磁盘 swap，且非根条目 `fsck passno` 必须为 `0`。
   - `trial_usb_guard.py audit-automount` 检查 `/etc/xdg/kded_device_automounterrc` 是否包含 `AutomountEnabled=false`，防止 KDE 桌面自动挂载内置 Arch 分区。

## 3. 在平板上的可逆性与回退验证

- 外部 USB 试用采用 `fastboot boot` 临时引导，不改写 `boot_a`/`boot_b`/`init_boot` 分区，也不读写 `userdata`。
- 断电重启即可回到原有 Arch Linux；但在未完成实机冷启动验证前，回退状态仍保持为 `arch_restore: NOT_VERIFIED`。
