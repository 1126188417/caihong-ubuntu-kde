# 项目状态（STATUS）

- **目标设备**：OnePlus Pad Pro 8GB（OPD2404 / `caihong` / SM8650）
- **目标系统**：Ubuntu 26.04 LTS（`resolute`）ARM64 + KDE Plasma 6.6（Wayland）
- **当前阶段**：**第二轮技术审查修订（R2）云端编译与独立离线验包已 6/6 全绿通过**
- **实机硬件状态**：`hardware_test: NOT_TESTED`、`arch_restore: NOT_VERIFIED`、`device_write_authorized: false`（全程未连接、未刷写、未分区、未切槽）

## 第一轮基线（已保留）

- 基线分支与合并：`build/ubuntu-2604-kde` 已合并至 `main`（PR #1，合并提交 `d85e0a73ded35455a321ed5ab3de9d02b8b6572e`）
- 第一轮云端编译绿灯记录：Actions Run `#50739057338`（提交 `9f1593234d3fc6a69da478f3afe2cefc479fb704`，6/6 作业成功）

## 第二轮修订（R2，分支 `build/ubuntu-2604-kde-r2`）

- **全绿运行链接**：https://github.com/1126188417/caihong-ubuntu-kde/actions/runs/50819899043
- **全绿提交 SHA**：`1b8784206719e63167fb6afa0a36466242c85d8d`
- **关键产物流水**：
  - `caihong-ubuntu-26.04-kde-DEV-INCOMPLETE`（ID `17448008612`，`811,995,307 B`，`sha256:8437e43d48df9ad687b1658e3d1eddfc63ee5bff8167a5ac5bfcc49157fb234c`，有效期至 `2027-01-04T14:57:16Z`）
  - `verify-report-PASSED`（ID `17449976666`，`3,578 B`，`sha256:347ee3b5ec414010cb591415bca20fef1a32da3d3bdb62c917db53daaca8bf88`，有效期至 `2027-01-04T14:58:48Z`）

### R2 闭环清单

- [x] 独立核查第二轮审查意见并对照上游源码逐项确认
- [x] 修正 `firmware-manifest.json` 对齐真实 `sm8650-oneplus-caihong.dts` 与继承自 `sm8650.dtsi` 的 `&camera_icp`（`qcom/sm8650/CAMERA_ICP.mbn`），通过 CI 真实编译 DTB 审计（`scripts/audit-dtb-firmware.py`，支持 `dtc` `\0` 多字符串拆分）
- [x] 实现本地固件检查、导入、安全校验与离线重打包工具 `scripts/firmware_tool.py`（`--check` / `--strict` / `--import` / `--repack-bundle`）及 7 项单元测试
- [x] 抽取共享生产验包器 `scripts/verify_bundle.py`，重写 `scripts/verify.sh` 与 `tests/test_verify_negative.py`：在 CI 中真实捕获并修复了 Ubuntu 26.04 拆分包缺失 `plasma-session-wayland`（`/usr/share/wayland-sessions/plasma.desktop`）的桌面启动级缺陷；完成逐字节 kernel/DTB 核对、`debugfs` 检查与真实产物副本 8 项语义反向测试
- [x] 修正 `tests/test_ufs_queue_depth.py` 严格还原 `Osilvfe/linux@a8e20e37` C 源码与 SCSI midlayer 分层
- [x] 严格锁定 `AOSP_MKBOOTIMG_COMMIT`（`d2bb0af5ba6d3198a3e99529c97eda1be0b5a093`），在 `preflight.sh` 中对 `resolute` / `resolute-updates` / `resolute-security` 全部 3 个 pocket 执行 `gpgv` 验签
- [x] 在 `kernel.sh` 中加入 Gezeow `0001`/`0002` 补丁源码级等价审计；在 `pack.sh` 中对齐上游 `caihong-direct-root-userdata-cmdline.txt`
- [x] 加固 `caihong-firstboot-setup.sh`（非法用户名重试、密码失败自动 `userdel -r` 回滚、明示 TTY1 外接键盘要求）并补齐 3 项单元测试
- [x] 实现生产级外部 USB 试用隔离门禁 `scripts/trial_usb_guard.py` + `scripts/trial-usb-select.sh`（基于 `sysfs` 总线拓扑、唯一 UUID、标记文件、零回退、`fstab`/automount 审计）及 7 项伪造 `sysfs/dev/marker` 树测试
- [x] 完成 R2 在线编译与验包 6/6 全绿（Run `#50819899043`）并生成最终版 `RESULT-R2.md`
