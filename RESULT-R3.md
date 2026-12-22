# 一加平板 Pro 8GB（OPD2404 / caihong）Ubuntu 26.04 KDE — R3 工程修订报告（RESULT-R3）

- **工作分支**：`build/ubuntu-2604-kde-r3`（基于 R2 最终提交 `4c64a1d5a5fc73782103b2256e9962a14acfc2b5` 创建；`main` 保持 R1 合并基线 `d85e0a73ded35455a321ed5ab3de9d02b8b6572e`，R2 报告提交 `4c64a1d5` 完整保留未改写）
- **云端 CI 触发条件核实**：`.github/workflows/build.yml` 配置 `on.push.branches: ["main", "build/ubuntu-2604-kde*"]`，推送 `build/ubuntu-2604-kde-r3` 将自动触发完整 6 作业流水线。
- **云端 CI 运行状态**：`PENDING_PUSH`（本地全部 43 项单元与离线集成测试已通过；待用户推送至 GitHub 完成云端 6/6 编译验包后回填真实 Actions Run URL、Commit SHA 与 Artifact 摘要）
- **包交付状态**：`DEV-INCOMPLETE`（公开仓库不包含任何专有固件、单机校准、密钥或平板备份）
- **实机硬件状态**：`hardware_test: NOT_TESTED`、`trial_boot_hardware_test: NOT_TESTED`、`arch_restore: NOT_VERIFIED`、`device_write_authorized: false`（全程未连接平板、未刷写、未切槽、未改写内部存储；A 槽不是备份系统）

---

## 一、对 R2 独立技术审查 4 项意见的源码级独立核实

在动手修改前，直接对照 `build/ubuntu-2604-kde-r2`（`4c64a1d5`）实际源码逐条核验，确认全部 4 项审查结论均准确属实：

1. **严格模式误判来源已核实**：R2 `scripts/firmware_tool.py` 第 130–167 行在计算 `strict_ready` 时，把 `PRESENT_UNVERIFIED_ORIGIN` 也视作通过；同时第 319–335 行仅向 `--import` 传递 `--hashes`，导致 `--check --strict` 与 `--repack-bundle` 无法统一执行独立可信来源核验。
2. **本地离线重打包在独立目录内不可自包含且会静默跳过验包**：R2 `scripts/pack.sh` 第 96–111 行未将 `firmware-manifest.json`、`verify.sh`、`verify_bundle.py` 和固定提交 `mkbootimg` 打包进发行目录；`firmware_tool.py` 默认查找仓库相对路径，且缺 `verify.sh` 时跳过复验；`verify.sh` 依赖联网克隆 `mkbootimg`。
3. **模块校验为抽样而非全量，且反向测试未分开统计组件级与完整入口级**：R2 `scripts/verify_bundle.py` 第 368–403 行在读取 `modules.dep` 第 1 个匹配模块后即 `break` 退出循环，未检查后续模块。
4. **外置 USB 试用仅停留在受测辅助函数与设计文档阶段**：R2 `scripts/trial_usb_guard.py` 缺少真实 `/sys/class/block` + `blkid` 枚举与设备路径绑定的只读标记挂载，也缺少独立可审计的 `initramfs` 入口脚本。

---

## 二、R3 核心修订与验证结果

### 1. 固件严格模式区分“文件存在”与“来源已核实”

修改文件：`scripts/firmware_tool.py`、`tests/test_firmware_import.py`

- **统一严格判定规则**：
  - `check_firmware()` 对每个必需固件明确区分 `MISSING`、`EMPTY`、`SYMLINK_ESCAPE`、`HASH_MISMATCH`、`PRESENT_UNVERIFIED_ORIGIN` 与 `VERIFIED` 六种状态。
  - 普通 `--check` 允许清点并报告已找到的 `PRESENT_UNVERIFIED_ORIGIN` 文件（退出码 0），但同时输出 `strict_ready: false` 与 `verified_required_count: 0`。
  - 严格模式（`--strict` / `--repack-bundle` 默认严格）**仅接受 `status == "VERIFIED"`**（即必须提供独立可信的 `--hashes <trusted_hashes.json>` 来源记录且 SHA256 完全匹配；绝不把现场计算出的摘要反写当来源证明）。任何缺失、空文件、来源未知、摘要不符或越界软链均拒绝（退出码 2，`strict_ready: false`）。
- **三条路径参数统一**：`--check`、`--import`、`--repack-bundle` 统一接收并校验 `--hashes`，且 `manifest.json` 的 `dev_incomplete` 字段严格绑定 `not strict_ready`（不再仅由 `missing_required_count == 0` 决定）。
- **合成材料回归对比（本地实测，未含任何真机固件，合成数据仅在临时测试目录内使用）**：

| 输入场景 | R2 `--check --strict` | R3 `--check --strict`（退出码 / `missing_required` / `verified_required` / `strict_ready`） |
| --- | --- | --- |
| 空目录 | 退出码 `2`，`strict_ready=false` | 退出码 `2` / `15` / `0` / `false` |
| 15 个必需路径均为非空普通测试文件，**无** `--hashes` 可信来源记录 | 误判通过（退出码 `0`，`strict_ready=true`） | **已拦截**：退出码 `2` / `0` / `0` / `false`（全部记为 `PRESENT_UNVERIFIED_ORIGIN`） |
| 15 个必需路径均为非空普通测试文件，提供独立匹配的 `--hashes` | 仅 `--import` 支持 | 退出码 `0` / `0` / `15` / `true` |

### 2. 独立目录纯离线本地重打包（无源码树、断网可验、绝不静默跳过）

修改文件：`scripts/pack.sh`、`scripts/firmware_tool.py`、`scripts/verify.sh`、`tests/test_offline_repack.py`

- **发行包自包含**：`scripts/pack.sh` 现在将 `firmware-manifest.json`、`verify.sh`、`verify_bundle.py`、`trial-usb/initramfs-trial-usb-init.sh` 及固定提交的 `tools/mkbootimg/`（含 `mkbootimg.py`、`unpack_bootimg.py`、`gki/` 与 `MKBOOTIMG_COMMIT` = `d2bb0af5ba6d3198a3e99529c97eda1be0b5a093`）一并打入发行包。
- **断网显式失败**：`scripts/verify.sh` 新增 `--offline` 模式并自动优先使用包内 `tools/mkbootimg`，校对 `MKBOOTIMG_COMMIT` 与 `sources.lock` 锁定值一致；离线模式下缺 `mkbootimg` 或 `verify_bundle.py` 时显式报错退出，绝不联网拉取，也绝不静默跳过验包。
- **重打包前后双验包与元数据审计**：
  - `firmware_tool.py --repack-bundle` 自动从发行包目录解析 `firmware-manifest.json`、`verify_bundle.py` 和 `tools/mkbootimg/`，不依赖 git 仓库工作树；自动兼容 `/usr/sbin` 中的 `e2fsck`/`debugfs`/`mke2fs`。
  - **重打包前**：强制运行 `verify_bundle.py` 校验原包（含 `SHA256SUMS`、`boot-userdata-v2.img`、ext4 与全部模块），原包被篡改即拒绝继续。
  - **重打包中**：保留 `dtb-firmware-audit.json` 并继续纳入输出 `SHA256SUMS` 校验覆盖；对解包/导入/再打包前后记录权限、所有者、特殊位（setuid/setgid/sticky）、符号链接与扩展属性（xattr / capabilities）往返快照；更新 `manifest.json` 的 `dev_incomplete`、`strict_ready`、`verified_required_count` 与 `missing_required_count`。
  - **重打包后**：强制对新生成的输出包再执行一次完整离线 `verify_bundle.py` 解包复验，并写出用户可读报告 `repack-verify-report.json`。
- **干净独立目录端到端实测（`tests/test_offline_repack.py`，4/4 通过）**：
  1. 在仓库外的全新临时目录（无源码树、无网络、仅用普通临时文件构建真实 ext4 + sparse/zstd + boot v2 包）完成完整离线重打包并验证 `dtb-firmware-audit.json` 摘要覆盖与 `repack-verify-report.json` 输出；
  2. 缺少 `verify_bundle.py` 或 `tools/mkbootimg` 时显式报错失败（绝不静默跳过）；
  3. 原包任意文件摘要被篡改时，重打包前校验即拦截拒绝；
  4. 未提供可信 `--hashes` 的未核实固件在默认严格重打包模式下被拒绝（退出码 2）。

### 3. 全量内核模块校验与完整入口反向测试

修改文件：`scripts/verify_bundle.py`、`tests/test_verify_negative.py`

- **全量模块枚举与核验**：移除 R2 在读取首个模块后 `break` 的抽样逻辑。`verify_rootfs_ext4_debugfs()` 通过 `debugfs -R "rdump /lib/modules/<KREL> ..."` 导出完整模块树，逐一核验：
  - `modules.dep` 中的每一项模块路径均实际存在且每项依赖目标均存在；
  - 每一个 `.ko` / `.ko.zst` / `.ko.xz` 模块文件的 `vermagic=` 首字段均精确等于同次候选 `KERNEL_RELEASE`；
  - 在 `verify-report.json` 中输出全量计数：`modules_total`、`modules_verified`、`modules_skipped`、`modules_failed` 及 `modules_exhaustive: true`。
- **新增负例与分层计数**：
  - `test_9_exhaustive_modules_rejects_later_bad_module_on_real_ext4`：在真实 ext4 镜像内放置第 1 个 `vermagic` 正确的模块和第 2 个 `vermagic` 错误的模块，证明不再因首个命中而漏检。
  - `test_10_full_entrypoint_rejects_bad_rootfs_in_complete_bundle`：构造完整发行包目录（完整 `SHA256SUMS`、boot v2、manifest、sources.lock、sparse/zstd 压缩的损坏 rootfs），直接调用完整 CLI 入口 `verify_bundle.main()`，验证端到端入口拒绝错误 rootfs（缺 `plasma.desktop` 或含错误模块）。
- **反向测试分层统计（`tests/test_verify_negative.py`，共 10 项）**：
  - 组件级 / 单项语义负例：8 项（`test_1` ~ `test_8`）
  - 实盘 ext4 全量模块负例：1 项（`test_9`）
  - 完整 CLI 入口（`verify_bundle.main()`）整包负例：1 项（`test_10`）
  - CI 运行阶段还将叠加 `verify_bundle.py --run-semantic-negatives` 对真实云端编译产物副本的在线负例复测。

### 4. 外置 USB 试用推进至可独立审计的离线候选

修改/新增文件：`scripts/trial_usb_guard.py`、`trial-usb/initramfs-trial-usb-init.sh`、`docs/TRIAL-USB-DESIGN.md`、`tests/test_trial_isolation.py`

- **真实枚举与设备绑定挂载（`enumerate-select`）**：
  - 遍历 `/sys/class/block/*`，仅按真实 `sysfs` 总线拓扑识别外部 USB 设备（显式排除 `ufshc` / `platform/soc` 内部 UFS 存储，即使内部 UFS 名称是 `sdb14` 或带有相同 UUID/标记也直接拒绝且**绝不挂载**）。
  - 结合 `blkid -o export` 检查全局 UUID 唯一性：一旦 USB 与内部 UFS 或多个分区出现重复 UUID，在挂载前即失败退出。
  - 只读挂载标记文件检查直接绑定到唯一解析出的设备路径 `/dev/<dev_name>`，校验 `.caihong-ubuntu-trial-usb` 与预期 token，不匹配即立即卸载并拒绝启动。
- **可独立审计的 initramfs 入口脚本**：新增 `trial-usb/initramfs-trial-usb-init.sh`（POSIX `sh -n` 语法通过，状态明确标注 `OFFLINE_AUDIT_CANDIDATE_NOT_BOOT_TESTED`），内置 `sysfs` 总线白名单、零 UFS 挂载、零回退到 `PARTLABEL=userdata`、严格 `ro` 标记核对和紧急交互救援 shell 失败路径。
- **隔离回归测试**：`tests/test_trial_isolation.py` 由 R2 的 7 项扩展至 **11 项全部通过**（覆盖 `enumerate-select` 设备绑定、内部 UFS 零挂载证明、跨总线重复 UUID 拦截、`fstab`/swap/automount 审计以及 `initramfs-trial-usb-init.sh` 静态安全不变量检查）。
- **真机边界保持不变**：`trial_boot_hardware_test: NOT_TESTED`，不涉及任何实机引导或刷写。

---

## 三、本地小型测试与静态检查汇总

在提交云端 CI 前，于干净环境完成全部本地检查：

| 检查项 | 命令 / 范围 | 结果 |
| --- | --- | --- |
| 全量单元与离线集成测试 | `python3 -m unittest discover -s tests -v` | **43 / 43 PASSED**（约 2.9s） |
| 固件严格模式与导入回归 | `tests/test_firmware_import.py` | **9 / 9 PASSED** |
| 独立目录离线重打包与负例 | `tests/test_offline_repack.py` | **4 / 4 PASSED** |
| 验包全量模块与完整入口负例 | `tests/test_verify_negative.py` | **10 / 10 PASSED**（组件 8 + 实盘全模块 1 + 完整入口 1） |
| 外置 USB 试用隔离与 initramfs 审计 | `tests/test_trial_isolation.py` | **11 / 11 PASSED** |
| UFS 队列深度源码模型测试 | `tests/test_ufs_queue_depth.py` | **6 / 6 PASSED** |
| 首次开机用户创建与回滚测试 | `tests/test_firstboot.py` | **3 / 3 PASSED** |
| 脚本语法与工作流 YAML 校验 | `bash -n scripts/*.sh`、`sh -n trial-usb/initramfs-trial-usb-init.sh`、`yaml.safe_load(.github/workflows/build.yml)` | **全部通过** |

---

## 四、云端 CI 适配与下一步

- **CI 预检工具补齐**：`.github/workflows/build.yml` 的 `preflight` 作业补充安装 `e2fsprogs`、`zstd`、`android-sdk-libsparse-utils`，确保 CI 预检阶段即以真实系统二进制运行 `test_offline_repack.py` 与 `test_verify_negative.py` 全套 43 项测试。
- **下一步**：用户将本修订包推送至新分支 `build/ubuntu-2604-kde-r3` 后，触发并核验 R3 云端 6 作业全量编译与离线验包，随后将真实 Actions Run 链接、Commit SHA、各 Artifact 摘要及 `verify-report.json` 关键字段（含全量模块数统计）回填至本报告终版。
- **安全约束重申**：本轮及后续未获明确真机迁移授权前，继续保持零平板连接、零刷写、零切槽、零块设备写入；绝不将 `INSTALL-ONLY-DO-NOT-BOOT/boot-userdata-v2.img` 用作临时试用启动镜像。
