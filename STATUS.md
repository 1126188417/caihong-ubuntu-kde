# 项目状态（STATUS）

- **目标设备**：OnePlus Pad Pro 8GB（OPD2404 / `caihong` / SM8650）
- **目标系统**：Ubuntu 26.04 LTS（`resolute`）ARM64 + KDE Plasma 6.6（Wayland）

## R9.1 · 2026-12-23

[构建 #25](https://github.com/1126188417/caihong-ubuntu-kde/actions/runs/51234723964) 的 93 项测试、两套 ext4 审计和 5 个虚拟机场景通过。独立 ARM64 容器验证了首次建号、Breeze 登录主题加载、KWin 与 Plasma 响应。通用虚拟机启动了 D-Bus、NetworkManager 和 wpa_supplicant，仍有 zram 等待超时。详见 [R9 验证报告](RESULT-R9.md)。

**保留 Arch，暂不启动或刷写。** 尚未验证真机图形登录、USB 主机供电、私有固件和恢复流程。可用 [只读检查脚本](scripts/caihong-r9-check.py) 在现有 Arch 上盘点文件，无需管理员权限。

历史记录见 [R8 报告](RESULT-R8.md)。

- **包交付状态**：`DEV-INCOMPLETE`（公开仓库不含专有闭源固件；本地严格 `--repack-bundle` 强制重打包前后双验包、试用 ext4 值级元数据比对、动态扩容与余量核验，并支持本地 `--inject-early-adsp-fw` 钩子）
- **独立 USB 试用候选状态**：`OFFLINE_BOOT_CANDIDATE_NOT_HARDWARE_TESTED`（已标记 `UNRESOLVED_OFFLINE_HARDWARE_RISK`：单 USB-C 口外设切主机依赖 ADSP / `CONFIG_QCOM_Q6V5_PAS=m` + `adsp.mbn`/`adsp_dtb.mbn`）
- **实机硬件状态**：`hardware_test: NOT_TESTED`、`trial_boot_hardware_test: NOT_TESTED`、`arch_restore: NOT_VERIFIED`、`device_write_authorized: false`（全程未连接平板、未刷写、未分区、未切槽、未改写任何块设备）

## 历史基线（已保留）

- **第一轮（R1）**：分支 `build/ubuntu-2604-kde` 已合并至 `main`（PR #1，合并提交 `d85e0a73ded35455a321ed5ab3de9d02b8b6572e`），Actions Run `#50739057338`。
- **第二轮（R2）**：分支 `build/ubuntu-2604-kde-r2` 全绿运行 Actions Run `#50819899043`（报告同步 `4c64a1d5` 保留不改）。
- **第三轮（R3）**：分支 `build/ubuntu-2604-kde-r3` 全绿运行 Actions Run `#50947960403`（编译提交 `e13234f0`，报告同步 `b0222030` 保留不改；为 R4/R5/R6 提供已验内核与 RootFS 基线）。
- **第四轮（R4）**：分支 `build/ubuntu-2604-kde-r4` 全绿运行 Actions Run `#50964401986`（编译提交 `ec623d53`，文档提交 `a720ead0` 保留不改）。
- **第五轮（R5）**：分支 `build/ubuntu-2604-kde-r5` 全绿运行 Actions Run `#50971146155`（编译提交 `f1c3c52b`，文档提交 `7c7f5a63` 保留不改）。

## 第六轮修订（R6，分支 `build/ubuntu-2604-kde-r6`）

- **绿灯运行链接**：https://github.com/1126188417/caihong-ubuntu-kde/actions/runs/51005541059
- **绿灯提交 SHA**：`95cff67f77c9d79e5f2cb3992513896d378d2977`（Run `#15`，Preflight 42s + Assemble 3m 16s + Verify 3m 17s）
- **沿用基线制品**：Run `#50947960403`（`e13234f0`）的 `kernel-control`、`kernel-candidate`、`rootfs-base`
- **配对试用 UUID**：`b4c37b01-8a07-4937-8eab-fae2c183ed9b`（命令行、清单、ext4 超级块、标记文件、`/etc/fstab` 五处一致）
- **R6 新建产物流水**：
  - `caihong-ubuntu-2604-kde-DEV-INCOMPLETE`（ID `17524812881`，`1,696,575,193 B`，`sha256:0f74c777ae2a612ea7daa40a7e0a2bd3452ce03ada6212df5400fd7049b80327`）
  - `verify-report-PASSED`（ID `17525645679`，`13,350 B`，`sha256:0199e6314589a0c5ebf4749468d6297f646ee50c6c56a7d7724a0cdb310f6cf5`）
  - `preflight-report`（ID `17525015245`，`114,414 B`，`sha256:ba4e8e91f24bd2ee10f486cca438c2f996a21af572cf33c3284cce0f39c5443b`）

### R6 闭环清单

- [x] **第一优先级（让验包能拒绝错误产物）**：复现并修复 R5 全部 4 个盲点；`verify_trial_candidate.py` 在阻塞项出现时汇总为 `false` 且 CLI 非零退出；区分 `--strict-delivery` 与 `--limited-local`；对真实产物复制件执行 5/5 项试用负测（`trial-negative-tests.json`）全部阻断发布；硬化 `/init` 第 2b 步移除 `TEST_MODE` 模块跳过并通过替身验证全分支。
- [x] **第二优先级（追踪 SM8650 `caihong` 实际 USB-C 依赖）**：复用 R3 内核与 RootFS，基于真实解出 `sm8650-oneplus-caihong.dtb` 与 `.config` 输出完整驱动依赖矩阵，明确 `QMP_COMBO`/`SNPS_EUSB2`/`QCOM_EUSB2_REPEATER` 均已内建，并显式定位单 USB-C 口角色切换依赖 ADSP（`CONFIG_QCOM_Q6V5_PAS=m` + `adsp.mbn`/`adsp_dtb.mbn`）的 `UNRESOLVED_OFFLINE_HARDWARE_RISK`。
- [x] **第三优先级（双根离线重打包完整性与后续条件）**：`firmware_tool.py` 强制重打包前后双验包、试用 ext4 值级元数据比对、动态扩容与 `dumpe2fs -h` 余量核验、双清单与 `kernel-candidate.config` 同步、新增 4 项严格双根重打包单测（73/73 通过），并在 `RESULT-R6.md` 中说明单口切换条件与 ARM64 VM PID 1 `switch_root` 可行性边界。
