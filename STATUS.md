# 项目状态（STATUS）

- **目标设备**：OnePlus Pad Pro 8GB（OPD2404 / `caihong` / SM8650）
- **目标系统**：Ubuntu 26.04 LTS（`resolute`）ARM64 + KDE Plasma 6.6（Wayland）
- **当前阶段**：**第二轮技术审查修订（R2）代码与本地 31 项测试已完成，待推送 `build/ubuntu-2604-kde-r2` 触发在线云端编译与验包**
- **实机硬件状态**：`hardware_test: NOT_TESTED`、`arch_restore: NOT_VERIFIED`、`device_write_authorized: false`（全程未连接、未刷写、未分区、未切槽）

## 第一轮基线（已保留）

- 基线分支与合并：`build/ubuntu-2604-kde` 已合并至 `main`（PR #1，合并提交 `d85e0a73ded35455a321ed5ab3de9d02b8b6572e`）
- 第一轮云端编译绿灯记录：Actions Run `#50739057338`（提交 `9f1593234d3fc6a69da478f3afe2cefc479fb704`，6/6 作业成功）

## 第二轮修订（R2，基于 `main` 创建 `build/ubuntu-2604-kde-r2`）

- [x] 独立核查第二轮审查意见并对照上游源码（`Osilvfe/linux@bbe2bb2e`、`a8e20e37`、`Gezeow/opd2404-ubuntu@d7fe9776`、`Osilvfe/caihong-linux-rootfs@ea7880a9`）逐项确认
- [x] 修正 `firmware-manifest.json` 使其与真实 `sm8650-oneplus-caihong.dts` 完全一致，并新增 CI 级 DTB `firmware-name` 审计脚本 `scripts/audit-dtb-firmware.py`（实测 14 条启用节点 / 9 项唯一固件名 0 漂移）
- [x] 实现真正可用的本地固件检查、导入、安全校验与离线重打包工具 `scripts/firmware_tool.py`（`--check` / `--strict` / `--import` / `--repack-bundle`）及 7 项单元测试
- [x] 抽取共享生产验包器 `scripts/verify_bundle.py`，重写 `scripts/verify.sh` 与 `tests/test_verify_negative.py`：校验逐字节 kernel/DTB、ARM64 magic、精确唯一 `root=PARTLABEL=userdata` token、`debugfs` 检查 `/sbin/init`、`default.target`、SDDM/Wayland、首次向导、`modules.dep` 与真实 `.ko` `vermagic`，并对真实产物副本运行带刷新 `SHA256SUMS` 的语义反向测试，且将 `unittest` 标准错误合并输出至 `tests.txt`
- [x] 修正 `tests/test_ufs_queue_depth.py` 严格还原 `Osilvfe/linux@a8e20e37` C 源码逻辑并区分 `ufshcd_lu_init` 入参与 SCSI midlayer 截断
- [x] 严格锁定 `AOSP_MKBOOTIMG_COMMIT`（消除浮动 HEAD），在 `preflight.sh` 中对 `resolute` / `resolute-updates` / `resolute-security` 全部 3 个 pocket 执行 `gpgv` 验签
- [x] 在 `kernel.sh` 中增加 Gezeow `0001`/`0002` 补丁源码级等价审计；在 `pack.sh` 中对齐上游 `caihong-direct-root-userdata-cmdline.txt`（补齐 `regulator_ignore_unused`、`rootfstype=ext4` 等）
- [x] 加固 `caihong-firstboot-setup.sh`（非法用户名重试、密码连续失败自动 `userdel -r` 回滚防锁死、明示 TTY1 外接键盘要求）并新增 3 项单元测试
- [x] 实现生产级外部 USB 试用隔离门禁 `scripts/trial_usb_guard.py` + `scripts/trial-usb-select.sh`（基于 `sysfs` 总线拓扑而非 `/dev/sda` 前缀，含唯一 UUID、标记文件、零回退、`fstab` 与 KDE automount 审计）及 7 项伪造 `sysfs/dev/marker` 树测试
- [x] 本地 31/31 单元测试与语法校验全部通过
- [ ] 推送 `build/ubuntu-2604-kde-r2` 触发 R2 GitHub Actions 在线编译与验包，并回填真实运行链接与提交记录至 `RESULT-R2.md`
