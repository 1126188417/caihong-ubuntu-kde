# 一加平板 Pro 8GB（OPD2404 / caihong）Ubuntu 26.04 KDE — R3 工程修订与验证最终报告（RESULT-R3）

- **工作分支**：`build/ubuntu-2604-kde-r3`（基于 R2 最终提交 `4c64a1d5a5fc73782103b2256e9962a14acfc2b5` 创建；`main` 保持 R1 合并基线 `d85e0a73ded35455a321ed5ab3de9d02b8b6572e`，R2 原文报告提交 `4c64a1d5` 完整保留未改写）
- **R3 云端全绿运行**：https://github.com/1126188417/caihong-ubuntu-kde/actions/runs/50947960403 （**6/6 作业全部 `success`**，`2026-12-22T01:48:06Z` → `2026-12-22T02:33:57Z`）
- **R3 全绿提交 SHA**：`e13234f06963bd9b9269e2f84ade54d95b71a1bc`
- **包交付状态**：`DEV-INCOMPLETE`（公开仓库不包含任何专有固件、单机校准、密钥或平板备份；需用户在本地离线提供经来源核实的固件后通过严格模式重打包）
- **实机硬件状态**：`hardware_test: NOT_TESTED`、`trial_boot_hardware_test: NOT_TESTED`、`arch_restore: NOT_VERIFIED`、`device_write_authorized: false`（全程未连接平板、未刷写、未切槽、未改写内部存储；A 槽不是备份系统）

## 一、对 R2 独立技术审查 4 项意见的源码级独立核实

在动手修改前，直接对照 `build/ubuntu-2604-kde-r2`（`4c64a1d5`）实际源码逐条核验，确认全部 4 项审查结论均准确属实：

1. **严格模式误判来源已核实**：R2 `scripts/firmware_tool.py` 第 130–167 行在计算 `strict_ready` 时，把 `PRESENT_UNVERIFIED_ORIGIN` 也视作通过；同时第 319–335 行仅向 `--import` 传递 `--hashes`，导致 `--check --strict` 与 `--repack-bundle` 无法统一执行独立可信来源核验。
2. **本地离线重打包在独立目录内不可自包含且会静默跳过验包**：R2 `scripts/pack.sh` 第 96–111 行未将 `firmware-manifest.json`、`verify.sh`、`verify_bundle.py` 和固定提交 `mkbootimg` 打包进发行目录；`firmware_tool.py` 默认查找仓库相对路径，且缺 `verify.sh` 时跳过复验；`verify.sh` 依赖联网克隆 `mkbootimg`。
3. **模块校验为抽样而非全量，且反向测试未分开统计组件级与完整入口级**：R2 `scripts/verify_bundle.py` 第 368–403 行在读取 `modules.dep` 第 1 个匹配模块后即 `break` 退出循环，未检查后续模块。
4. **外置 USB 试用仅停留在受测辅助函数与设计文档阶段**：R2 `scripts/trial_usb_guard.py` 缺少真实 `/sys/class/block` + `blkid` 枚举与设备路径绑定的只读标记挂载，也缺少独立可审计的 `initramfs` 入口脚本。

## 二、R3 核心修订与验证结果

### 1. 固件严格模式区分“文件存在”与“来源已核实”

修改文件：`scripts/firmware_tool.py`、`tests/test_firmware_import.py`

- **统一严格判定规则**：`check_firmware()` 对每个必需固件明确区分 `MISSING`、`EMPTY`、`SYMLINK_ESCAPE`、`HASH_MISMATCH`、`PRESENT_UNVERIFIED_ORIGIN` 与 `VERIFIED` 六种状态。普通 `--check` 允许清点并报告 `PRESENT_UNVERIFIED_ORIGIN`（退出码 `0`），同时明确输出 `strict_ready: false`、`verified_required_count: 0`；严格模式（`--strict` / `--repack-bundle` 默认严格）**仅接受 `status == "VERIFIED"`**（必须提供独立可信的 `--hashes <trusted_hashes.json>` 来源记录且 SHA256 完全匹配，绝不把现场算出的摘要反写当来源证明），任何缺项、空文件、来源未知、摘要不符或越界软链一律返回退出码 `2` 与 `strict_ready: false`。
- **三条路径参数统一**：`--check`、`--import`、`--repack-bundle` 统一接收并校验 `--hashes`，`manifest.json` 的 `dev_incomplete` 严格绑定 `not strict_ready`。
- **合成材料回归对比（仅在临时测试目录内使用，绝不进入对外交付镜像）**：

| 输入场景 | R2 `--check --strict` | R3 `--check --strict`（退出码 / 必需缺失 / 已核验 / `strict_ready`） |
| --- | --- | --- |
| 空目录 | 退出码 `2`，`strict_ready=false` | 退出码 `2` / `15` / `0` / `false` |
| 15 个必需路径均为非空普通测试文件，**无**独立 `--hashes` 来源记录 | 误判通过（退出码 `0`，`strict_ready=true`） | **已拦截**：退出码 `2` / `0` / `0` / `false`（全部记为 `PRESENT_UNVERIFIED_ORIGIN`） |
| 15 个必需路径均为非空普通测试文件，提供独立匹配的 `--hashes` | 仅 `--import` 支持 | 退出码 `0` / `0` / `15` / `true` |

### 2. 独立目录纯离线本地重打包（无源码树、断网可验、绝不静默跳过）

修改文件：`scripts/pack.sh`、`scripts/firmware_tool.py`、`scripts/verify.sh`、`tests/test_offline_repack.py`

- **发行包自包含**：`scripts/pack.sh` 将 `firmware-manifest.json`、`verify.sh`、`verify_bundle.py`、`trial-usb/initramfs-trial-usb-init.sh` 及固定提交的 `tools/mkbootimg/`（`d2bb0af5ba6d3198a3e99529c97eda1be0b5a093`）一并打入发行包。
- **断网显式失败**：`scripts/verify.sh` 新增 `--offline` 模式并自动优先使用包内 `tools/mkbootimg`，校对 `MKBOOTIMG_COMMIT` 与 `sources.lock` 锁定值一致；离线缺依赖或脚本时显式报错退出，绝不联网拉取，也绝不静默跳过验包。
- **重打包前后双验包与元数据审计**：`firmware_tool.py --repack-bundle` 在重打包前强制先运行 `verify_bundle.py` 校验原包，重打包时保留 `dtb-firmware-audit.json` 并继续纳入 `SHA256SUMS` 校验覆盖、记录权限/所有者/特殊位/符号链接/xattr 往返快照，重打包后强制再次离线解包复验并写出 `repack-verify-report.json`。
- **仓库外干净目录端到端实测（`tests/test_offline_repack.py`，4/4 通过）**：覆盖成功离线重打包 + `dtb-firmware-audit.json` 摘要覆盖验证、缺 `verify_bundle.py`/`mkbootimg` 显式失败、原包被篡改前检拦截、未提供可信 `--hashes` 严格模式拒绝。

### 3. 全量内核模块校验与完整入口反向测试

修改文件：`scripts/verify_bundle.py`、`tests/test_verify_negative.py`

- **全量模块枚举与核验**：移除 R2 读取首个模块后 `break` 的抽样逻辑，`verify_rootfs_ext4_debugfs()` 通过 `debugfs rdump` 导出完整 `/lib/modules/<KREL>`，逐一核验 `modules.dep` 全条目、依赖目标与全部 `.ko`/`.ko.zst`/`.ko.xz` 的 `vermagic`，记录 `modules_total` / `modules_verified` / `modules_skipped` / `modules_failed` 及 `modules_exhaustive: true`。
- **反向测试分层统计（`tests/test_verify_negative.py`，共 10 项）**：
  - 组件级 / 单项语义负例：8 项（`test_1` ~ `test_8`）
  - 实盘 ext4 全量模块负例（第 1 个模块正确、第 2 个模块错误 `vermagic`）：1 项（`test_9`）
  - 完整 CLI 入口（`verify_bundle.main()`）整包负例：1 项（`test_10`）
  - 云端 `Verify` 作业同时对真实构建产物副本运行了 `verify_bundle.py --run-semantic-negatives` 在线反向复测。

### 4. 外置 USB 试用推进至可独立审计的离线候选

修改/新增文件：`scripts/trial_usb_guard.py`、`trial-usb/initramfs-trial-usb-init.sh`、`docs/TRIAL-USB-DESIGN.md`、`tests/test_trial_isolation.py`

- **真实枚举与设备绑定挂载（`enumerate-select`）**：遍历 `/sys/class/block/*`，仅按 `sysfs` 物理 USB 总线拓扑筛选外部设备（显式排除 `ufshc`/`platform/soc` 内部 UFS 且**绝不挂载**）；结合 `blkid -o export` 检查全局 UUID 唯一性（跨 USB/UFS 重复 UUID 在挂载前即拒绝）；只读标记挂载严格绑定唯一解析路径 `/dev/<dev_name>`。
- **可独立审计的 initramfs 入口脚本**：新增 `trial-usb/initramfs-trial-usb-init.sh`（POSIX `sh -n` 通过，状态 `OFFLINE_AUDIT_CANDIDATE_NOT_BOOT_TESTED`，零回退至 `PARTLABEL=userdata`）。
- **隔离回归测试**：`tests/test_trial_isolation.py` 扩展至 **11/11 通过**；实机保持 `trial_boot_hardware_test: NOT_TESTED`。

## 三、R3 云端 CI 编译与验包完整记录

### 迭代与问题闭环

1. **首轮 R3 推送（`866a627c`，Run `#50940114399`）**：5/6 作业通过（含真实发行包 Assemble 与 Verify 阶段的全量内核模块验包），仅收尾单元测试在装有 `fdtget` 的 `Verify` 环境中暴露出 3 个合成测试的假 DTB 缺少合法 FDT v17 头部（`FDT_ERR_BADVERSION`）。
2. **修复推送（`e13234f0`，Run `#50947960403`）**：将合成测试假 DTB 升级为严格符合规范的 FDT v17 二进制头（含根节点 `compatible = "oneplus,caihong"`），在 `Preflight` 同步安装 `device-tree-compiler` 以便 40 秒内暴露同类问题，并新增 `workflow_dispatch` 的 `reuse_run_id` 快速复用路径供后续仅改脚本时跳过内核重编。**全部 6/6 作业与 43/43 回归测试全绿通过。**

### Run `#50947960403` 作业明细

| 作业名称 | 状态 | 开始时间（UTC） | 完成时间（UTC） |
| --- | --- | --- | --- |
| Preflight & Pin Verification（含 43/43 单元测试） | `success` | `2026-12-22T01:48:09Z` | `2026-12-22T01:48:50Z` |
| RootFS Base (Ubuntu 26.04 ARM64 + KDE 6.6) | `success` | `2026-12-22T01:48:54Z` | `2026-12-22T01:51:33Z` |
| Kernel Control (`bbe2bb2e`) | `success` | `2026-12-22T01:48:52Z` | `2026-12-22T02:17:59Z` |
| Kernel Candidate (`bbe2bb2e` + `a8e20e37`) | `success` | `2026-12-22T01:48:52Z` | `2026-12-22T02:28:54Z` |
| Assemble Candidate Install Bundle | `success` | `2026-12-22T02:28:57Z` | `2026-12-22T02:31:32Z` |
| Independent Offline Verification | `success` | `2026-12-22T02:31:35Z` | `2026-12-22T02:33:56Z` |

### Run `#50947960403` 产物流水（Artifacts）

| 产物名称 | Artifact ID | 字节数 | SHA256 Digest | 有效期（UTC） |
| --- | --- | ---: | --- | --- |
| `caihong-ubuntu-26.04-kde-DEV-INCOMPLETE` | `17504286213` | `812,036,420` | `sha256:0c1d673abdde4a5a4451ee8d528b02af76344026b59343c41e374fe111b43d2f` | `2027-01-05T02:31:06Z` |
| `verify-report-PASSED` | `17502014920` | `4,414` | `sha256:8088aaf2d9a85de71734a0736f8686ff00e6fa07b8fa7067ef200e9ef585d87c` | `2027-01-05T02:33:52Z` |
| `preflight-report` | `17500873383` | `113,018` | `sha256:b50c7beb77a551341833b0b6d7e8fcd423d55f4d4a161ac5c341af2eebb78f85` | `2027-01-05T01:48:46Z` |
| `kernel-candidate` | `17504181017` | `33,442,317` | `sha256:2b8e7e1786f814781bf872fc1c8eda7aba9c4484e000194d05140fde017e1574` | `2026-12-29T02:28:46Z` |
| `kernel-control` | `17503201756` | `33,450,637` | `sha256:e88732b8628e430c28d152c9d2c9b899b66d15b9e77f8dd4a6bdf98a384db9fa` | `2026-12-29T02:17:54Z` |
| `rootfs-base` | `17500712674` | `787,879,147` | `sha256:358ca166305104d06e6ae5e4aaafb1a3e2db3a471aac0ad22f993d4413c5d11f` | `2026-12-29T01:51:11Z` |

## 四、测试汇总与安全边界重申

- **回归测试总数**：**43 / 43 PASSED**（`test_firmware_import`: 9、`test_offline_repack`: 4、`test_verify_negative`: 10、`test_trial_isolation`: 11、`test_ufs_queue_depth`: 6、`test_firstboot`: 3），且在本地与云端 `Preflight` / `Verify` 环境中均已通过。
- **未验证边界**：云端全绿与离线全量验包通过**不等于真机通过**。UFS 卡死复现/修复、触控、GPU/Wayland 显示、120 Hz、短按熄屏、充电安全、外置 USB 实机引导及原 Arch 恢复演练均仍为 `NOT_TESTED` / `NOT_VERIFIED`；严禁将 `INSTALL-ONLY-DO-NOT-BOOT/boot-userdata-v2.img` 作为试用镜像直接启动。
