# 项目状态（STATUS）

- **目标设备**：OnePlus Pad Pro 8GB（OPD2404 / `caihong` / SM8650）
- **目标系统**：Ubuntu 26.04 LTS（`resolute`）ARM64 + KDE Plasma 6.6（Wayland）
- **当前阶段**：**第三轮技术审查修订（R3）代码开发与本地 43 项小型/集成回归测试全部通过，待推送 `build/ubuntu-2604-kde-r3` 触发云端 CI 全量编译与验包**
- **包交付状态**：`DEV-INCOMPLETE`（公开仓库不含专有闭源固件；需用户在本地离线提供经来源核实的固件后通过严格模式重打包）
- **实机硬件状态**：`hardware_test: NOT_TESTED`、`trial_boot_hardware_test: NOT_TESTED`、`arch_restore: NOT_VERIFIED`、`device_write_authorized: false`（全程未连接平板、未刷写、未分区、未切槽、未改写任何块设备）

## 历史基线（已保留）

- **第一轮（R1）**：分支 `build/ubuntu-2604-kde` 已合并至 `main`（PR #1，合并提交 `d85e0a73ded35455a321ed5ab3de9d02b8b6572e`），云端全绿运行 Actions Run `#50739057338`（提交 `9f1593234d3fc6a69da478f3afe2cefc479fb704`）。
- **第二轮（R2）**：分支 `build/ubuntu-2604-kde-r2` 全绿运行 Actions Run `#50819899043`（编译提交 `1b8784206719e63167fb6afa0a36466242c85d8d`，6/6 作业成功；原文报告同步提交 `4c64a1d5a5fc73782103b2256e9962a14acfc2b5` 保留不改）。

## 第三轮修订（R3，分支 `build/ubuntu-2604-kde-r3`，基于 R2 `4c64a1d5`）

- **云端 CI 状态**：`PENDING_PUSH`（本地 43/43 回归测试与语法检查已通过；推送后由 `.github/workflows/build.yml` 自动触发，分支通配符 `build/ubuntu-2604-kde*` 已核实）

### R3 闭环清单

- [x] **固件严格模式来源核验（`scripts/firmware_tool.py`）**：将 `PRESENT_UNVERIFIED_ORIGIN` 与 `VERIFIED` 彻底分离；`--strict` 模式拒绝缺失、空文件、来源未核实（无独立可信 SHA256 记录）、摘要不符及越界符号链接，返回退出码 2 与 `strict_ready=false`；统一在 `--check` / `--import` / `--repack-bundle` 三条路径传递独立 `--hashes` 来源表；`dev_incomplete` 严格绑定 `not strict_ready`。
- [x] **独立目录纯离线本地重打包（`scripts/pack.sh`、`scripts/firmware_tool.py`、`scripts/verify.sh`）**：发行包自带 `firmware-manifest.json`、`verify.sh`、`verify_bundle.py`、`trial-usb/initramfs-trial-usb-init.sh` 及固定提交的 `tools/mkbootimg/`（`d2bb0af5ba6d3198a3e99529c97eda1be0b5a093`）；重打包前强制先校验原包，重打包时保留 `dtb-firmware-audit.json` 于 `SHA256SUMS` 并记录文件权限/所有者/特殊位/链接/xattr 往返审计，重打包后强制离线复验输出包并写出 `repack-verify-report.json`，任何依赖或脚本缺失均显式失败、绝不静默跳过。
- [x] **全量内核模块校验与完整入口反向测试（`scripts/verify_bundle.py`、`tests/test_verify_negative.py`）**：将 R2 的首个模块抽样升级为 `debugfs rdump` 导出并逐项核验 `/lib/modules/<KREL>` 下全部模块（`modules.dep` 全条目、依赖目标与全部 `.ko`/`.ko.zst`/`.ko.xz` 的 `vermagic`），输出 `modules_total` / `modules_verified` / `modules_skipped` / `modules_failed`；新增“第 1 个模块正确、第 2 个模块错误”实盘 ext4 负例与完整 `verify_bundle.main()` 入口拒绝错误 rootfs 负例，并将组件级与完整入口级反向测试分开计数。
- [x] **外置 USB 试用离线可审计候选（`scripts/trial_usb_guard.py`、`trial-usb/initramfs-trial-usb-init.sh`、`docs/TRIAL-USB-DESIGN.md`）**：新增 `enumerate-select` 真实 `/sys/class/block` + `blkid` 枚举、物理 USB 总线拓扑校验、按唯一解析设备路径 `/dev/<dev_name>` 绑定的只读标记挂载（绝不挂载内部 UFS，重复 UUID 直接拒绝），并提供可独立审计的 initramfs 入口脚本 `trial-usb/initramfs-trial-usb-init.sh`（状态 `OFFLINE_AUDIT_CANDIDATE_NOT_BOOT_TESTED`，零回退至 `PARTLABEL=userdata`）。
- [x] **本地回归测试与语法检查**：`python3 -m unittest discover -s tests -v` **43/43 全部通过**（含独立仓库外离线重打包 4 项端到端测试）；`bash -n`、`sh -n` 与工作流 YAML 校验全部通过。
- [ ] **推送 `build/ubuntu-2604-kde-r3` 完成 R3 云端 CI 6/6 全绿并回填真实 Run URL 与产物流水**
