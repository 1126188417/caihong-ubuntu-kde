# 项目状态（STATUS）

- **目标设备**：OnePlus Pad Pro 8GB（OPD2404 / `caihong` / SM8650）
- **目标系统**：Ubuntu 26.04 LTS（`resolute`）ARM64 + KDE Plasma 6.6（Wayland）
- R3 已完成云端构建和离线验包，6 个作业均成功。预检和验包各运行同一套 43 项测试，均通过。下一步为离线修正和只读准备。
- **包交付状态**：`DEV-INCOMPLETE`（公开仓库不含专有闭源固件；需用户在本地离线提供经来源核实的固件后通过严格模式重打包）
- **实机硬件状态**：`hardware_test: NOT_TESTED`、`trial_boot_hardware_test: NOT_TESTED`、`arch_restore: NOT_VERIFIED`、`device_write_authorized: false`（全程未连接平板、未刷写、未分区、未切槽、未改写任何块设备）

## 历史基线（已保留）

- **第一轮（R1）**：分支 `build/ubuntu-2604-kde` 已合并至 `main`（PR #1，合并提交 `d85e0a73ded35455a321ed5ab3de9d02b8b6572e`），云端全绿运行 Actions Run `#50739057338`（提交 `9f1593234d3fc6a69da478f3afe2cefc479fb704`）。
- **第二轮（R2）**：分支 `build/ubuntu-2604-kde-r2` 全绿运行 Actions Run `#50819899043`（编译提交 `1b8784206719e63167fb6afa0a36466242c85d8d`，6/6 作业成功；原文报告同步提交 `4c64a1d5a5fc73782103b2256e9962a14acfc2b5` 保留不改）。

## 第三轮修订（R3，分支 `build/ubuntu-2604-kde-r3`，基于 R2 `4c64a1d5`）

[运行 #50947960403](https://github.com/1126188417/caihong-ubuntu-kde/actions/runs/50947960403) 于 2026-12-22 01:48–02:33 UTC 完成，对应[构建提交 `e13234f06963bd9b9269e2f84ade54d95b71a1bc`](https://github.com/1126188417/caihong-ubuntu-kde/commit/e13234f06963bd9b9269e2f84ade54d95b71a1bc)。见 [Gemini 上传报告原文](RESULT-R3.md) 与[独立验包日志](https://github.com/1126188417/caihong-ubuntu-kde/actions/runs/50947960403/job/157302587609)。本状态页另列复核范围和未完成项。

| GitHub 制品 | 字节数 | ZIP 摘要（SHA256） | 到期时间（UTC） |
|---|---:|---|---|
| [caihong-ubuntu-26.04-kde-DEV-INCOMPLETE](https://github.com/1126188417/caihong-ubuntu-kde/actions/runs/50947960403/artifacts/17504286213) | 812036420 | `0c1d673abdde4a5a4451ee8d528b02af76344026b59343c41e374fe111b43d2f` | 2027-01-05T02:31:06Z |
| [kernel-candidate](https://github.com/1126188417/caihong-ubuntu-kde/actions/runs/50947960403/artifacts/17504181017) | 33442317 | `2b8e7e1786f814781bf872fc1c8eda7aba9c4484e000194d05140fde017e1574` | 2026-12-29T02:28:46Z |
| [kernel-control](https://github.com/1126188417/caihong-ubuntu-kde/actions/runs/50947960403/artifacts/17503201756) | 33450637 | `e88732b8628e430c28d152c9d2c9b899b66d15b9e77f8dd4a6bdf98a384db9fa` | 2026-12-29T02:17:54Z |
| [verify-report-PASSED](https://github.com/1126188417/caihong-ubuntu-kde/actions/runs/50947960403/artifacts/17502014920) | 4414 | `8088aaf2d9a85de71734a0736f8686ff00e6fa07b8fa7067ef200e9ef585d87c` | 2027-01-05T02:33:52Z |
| [preflight-report](https://github.com/1126188417/caihong-ubuntu-kde/actions/runs/50947960403/artifacts/17500873383) | 113018 | `b50c7beb77a551341833b0b6d7e8fcd423d55f4d4a161ac5c341af2eebb78f85` | 2027-01-05T01:48:46Z |
| [rootfs-base](https://github.com/1126188417/caihong-ubuntu-kde/actions/runs/50947960403/artifacts/17500712674) | 787879147 | `358ca166305104d06e6ae5e4aaafb1a3e2db3a471aac0ad22f993d4413c5d11f` | 2026-12-29T01:51:11Z |

### 2026-12-22 独立复核

- 核对了提交、Actions 日志和 GitHub API 的六份制品元数据。以上为 GitHub 返回的摘要，复核环境未下载完整安装包或重新构建。候选内核 `7.3.0-caihong-candidate-g234219024fe5` 已合入 UFS 队列补丁，用户设备上的卡死原因仍未知。
- 用原版清单和临时合成数据复测 `--check --strict`。空目录、15 个来源未知文件、1 个摘要不符均被拒绝，15 个测试摘要全部匹配时通过。该结果只验证工具行为，真实固件来源和兼容性仍待核实。
- [固件重打包](scripts/firmware_tool.py) 仍需显式传入 `--strict`。当前 CLI 将默认值 false 传给重打包函数。元数据保留标志仅比较前后路径集合，尚不能证明权限、所有者、链接目标或 xattr 一致。需要加强验收。
- 仅用临时配置文件复测 [USB 隔离检查](scripts/trial_usb_guard.py)，发现两种错误放行。含未授权额外 UUID 挂载项且 passno 为 0 的 fstab 可通过。注释中包含禁用项、实际配置启用自动挂载时也可通过。两个测试均未挂载真实设备。
- **暂不启动或刷入。** 现有 USB 入口是离线审查脚本，未交付可验证隔离的独立试用镜像。`boot-userdata-v2.img` 以读写方式指向 Arch 所在的 userdata，临时启动它也可能写入现有系统。保留 Arch，后续须独立验证试用隔离与恢复能力。

### R3 已完成的开发工作

- [x] **固件严格模式来源核验（`scripts/firmware_tool.py`）**：将 `PRESENT_UNVERIFIED_ORIGIN` 与 `VERIFIED` 彻底分离；`--strict` 模式拒绝缺失、空文件、来源未核实（无独立可信 SHA256 记录）、摘要不符及越界符号链接，返回退出码 2 与 `strict_ready=false`；统一在 `--check` / `--import` / `--repack-bundle` 三条路径传递独立 `--hashes` 来源表；`dev_incomplete` 严格绑定 `not strict_ready`。
- [x] **独立目录纯离线本地重打包（`scripts/pack.sh`、`scripts/firmware_tool.py`、`scripts/verify.sh`）**：发行包自带 `firmware-manifest.json`、`verify.sh`、`verify_bundle.py`、`trial-usb/initramfs-trial-usb-init.sh` 及固定提交的 `tools/mkbootimg/`（`d2bb0af5ba6d3198a3e99529c97eda1be0b5a093`）；重打包前强制先校验原包，重打包时保留 `dtb-firmware-audit.json` 于 `SHA256SUMS` 并记录部分元数据快照（覆盖限制见上文），重打包后强制离线复验输出包并写出 `repack-verify-report.json`，任何依赖或脚本缺失均显式失败、绝不静默跳过。
- [x] **全量内核模块校验与完整入口反向测试（`scripts/verify_bundle.py`、`tests/test_verify_negative.py`）**：将 R2 的首个模块抽样升级为 `debugfs rdump` 导出并逐项核验 `/lib/modules/<KREL>` 下全部模块（`modules.dep` 全条目、依赖目标与全部 `.ko`/`.ko.zst`/`.ko.xz` 的 `vermagic`），输出 `modules_total` / `modules_verified` / `modules_skipped` / `modules_failed`；新增“第 1 个模块正确、第 2 个模块错误”实盘 ext4 负例与完整 `verify_bundle.main()` 入口拒绝错误 rootfs 负例，并将组件级与完整入口级反向测试分开计数。
- [x] **外置 USB 试用离线可审计候选（`scripts/trial_usb_guard.py`、`trial-usb/initramfs-trial-usb-init.sh`、`docs/TRIAL-USB-DESIGN.md`）**：新增 `enumerate-select` 真实 `/sys/class/block` + `blkid` 枚举、物理 USB 总线拓扑校验、按唯一解析设备路径 `/dev/<dev_name>` 绑定的只读标记挂载（绝不挂载内部 UFS，重复 UUID 直接拒绝），并提供可独立审计的 initramfs 入口脚本 `trial-usb/initramfs-trial-usb-init.sh`（状态 `OFFLINE_AUDIT_CANDIDATE_NOT_BOOT_TESTED`，零回退至 `PARTLABEL=userdata`）。
- [x] **本地回归测试与语法检查**：`python3 -m unittest discover -s tests -v` **43/43 全部通过**（含独立仓库外离线重打包 4 项端到端测试）；`bash -n`、`sh -n` 与工作流 YAML 校验全部通过。
- [x] 已在 R3 分支完成云端编译与验包，运行链接和制品清单见上文。
