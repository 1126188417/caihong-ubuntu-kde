# 独立外部 USB 试用隔离设计（R3 可独立审计离线候选）

## 1. 安全边界与当前交付状态

- **状态声明**：`trial_usb_candidate: OFFLINE_AUDIT_CANDIDATE_NOT_BOOT_TESTED`、`hardware_test: NOT_TESTED`、`arch_restore: NOT_VERIFIED`。
- **严禁将 `INSTALL-ONLY-DO-NOT-BOOT/boot-userdata-v2.img` 用作试用镜像**：安装镜像 cmdline 包含 `rw root=PARTLABEL=userdata`，即便只做临时 `fastboot boot` 也可能直接读写平板内置 UFS `userdata` 分区（现有 Arch Linux 所在分区）。
- **A 槽不可视作备用系统**：在用户完成 Arch Linux 全盘数据恢复演练前，任何试用或安装操作都不得依赖 A 槽作为回退保障。
- **本轮不交付宣称已上机验证的 trial boot 镜像**：本轮仅将独立试用路径推进到**可独立审计的离线候选代码与模拟块设备测试阶段**（`trial-usb/initramfs-trial-usb-init.sh` + `scripts/trial_usb_guard.py enumerate-select`）。

## 2. R3 独立 initramfs 枚举与绑定流程（`trial-usb/initramfs-trial-usb-init.sh`）

1. **拒绝 `userdata` 参数**：initramfs 启动后首先检查 `/proc/cmdline`，只要出现 `root=PARTLABEL=userdata` 或 `PARTLABEL=userdata`，立即 fail-closed 停在受限救援 shell。
2. **强制显式 UUID 参数**：要求 `/proc/cmdline` 提供 `caihong.trial_uuid=<UUID>`。
3. **真实设备枚举与物理总线判定（`trial_usb_guard.py enumerate-select`）**：
   - 遍历 `/sys/class/block/*` 并调用 `blkid -o export` 获取全部块设备元数据（不依赖 `/dev/sda` 命名前缀）。
   - 检查所有枚举设备的 UUID 唯一性：缺失 UUID 或出现重复 UUID（包括 USB 与内置 UFS 同 UUID）立即 fail-closed，且**绝不挂载内置存储**。
   - 解析 `/sys/class/block/<dev>/device` 真实物理路径：必须经过 USB 控制器总线（`/usb` 或 `ID_BUS=usb`），显式拒绝 `ufshc` / `1d84000.ufshc` / `mmc_host` / `nvme`。
4. **标记文件读取与目标块设备强绑定**：
   - 直接对通过总线校验的唯一 `/dev/<dev_name>` 执行只读临时挂载（`mount -o ro,nosuid,nodev,noexec`），在挂载点内校验 `/.caihong-ubuntu-trial-root`（`TRIAL_UUID=<UUID>` 且 `ISOLATED_FROM_INTERNAL_UFS=1`），校验后立即卸载。
5. **`switch_root` 前双审计**：
   - `trial_usb_guard.py audit-fstab` 审计 `/newroot/etc/fstab`（禁止引用 `userdata`/`ufshc`/裸 `/dev/sdX`/非 zram swap，非根条目 `fsck passno=0`）。
   - `trial_usb_guard.py audit-automount` 审计 `/newroot/etc/xdg/kded_device_automounterrc` 包含 `AutomountEnabled=false`，阻止 KDE 自动挂载内置 Arch 分区。
6. **全路径零回退**：上述任意一步失败立即进入 `fail_closed()`，绝不回退到 `PARTLABEL=userdata` 或任何其他分区。
