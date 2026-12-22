# 一加平板 Pro 8GB（OPD2404 / caihong）Ubuntu 26.04 KDE — R4 工程修订报告（RESULT-R4）

- **工作分支**：`build/ubuntu-2604-kde-r4`（基于 R3 文档提交 `b0222030ed5eb86fae4bbd8098a5e78862905a78` 创建；`main` 仍为 R1 基线 `d85e0a73`；R2 提交 `4c64a1d5` 与 R3 报告提交 `b0222030` 完整保留未改写）
- **云端 CI 制品复用策略**：
  - 经核实 `origin/main` 仍为 R1，无法依赖默认分支上的旧 `workflow_dispatch` 入口。R4 在 `.github/workflows/build.yml` 中引入确定性输入指纹校验（`VERIFIED_BASELINE_INPUTS_SHA256 = e5947e04431501dbc4f486072e63b4948e609b363bd09f1de1ae14ce2fa7eaaa`，覆盖 `sources.lock`、`scripts/kernel.sh`、`scripts/rootfs.sh`、`patches/**`）：
  - **沿用（Reused from Run `#50947960403`，提交 `e13234f06963bd9b9269e2f84ade54d95b71a1bc`，平台 `ubuntu-24.04` / `ubuntu-24.04-arm`）**：`kernel-control`（ID `17503201756`，`sha256:e88732b8628e430c28d152c9d2c9b899b66d15b9e77f8dd4a6bdf98a384db9fa`）、`kernel-candidate`（ID `17504181017`，`sha256:2b8e7e1786f814781bf872fc1c8eda7aba9c4484e000194d05140fde017e1574`）、`rootfs-base`（ID `17500712674`，`sha256:358ca166305104d06e6ae5e4aaafb1a3e2db3a471aac0ad22f993d4413c5d11f`）。
  - **重建（Rebuilt fresh in R4）**：`Preflight & Pin Verification`（56/56 测试）、`Assemble Candidate Install Bundle`（全新独立 `trial-usb/boot-trial-usb-v2.img`、`trial-usb/initramfs-trial-usb.cpio.zst`、`trial-usb/trial-initramfs-manifest.json` 及更新后的离线工具链）、`Independent Offline Verification`（含 `verify_trial_candidate.py` 解包校验与 56/56 回归测试）。
- **云端 CI 状态**：`PENDING_PUSH`（本地全部 56 项回归测试与语法检查已通过；推送 `build/ubuntu-2604-kde-r4` 后预计约 3 分钟完成云端复验并回填真实 Run URL、Commit SHA 与 Artifact 摘要）
- **实机与交付边界**：`DEV-INCOMPLETE`、`hardware_test: NOT_TESTED`、`trial_boot_hardware_test: NOT_TESTED`、`arch_restore: NOT_VERIFIED`、`device_write_authorized: false`（全程未连接平板、未刷写、未切槽、未改写任何存储；严禁将安装版 `boot-userdata-v2.img` 重命名或用作试用镜像）。

## 一、优先级一：已复现 USB 隔离误判的修复前后对照

### 1. 复现与修复前后对照表

| 编号 | 审查复现场景 | 修复前（R3 `e13234f0` 实测） | 修复后（R4 实测） |
|---:|---|---|---|
| 1 | 临时 `fstab` 含预期 USB 根 + 未授权第二个物理 UUID 挂载到 `/other`（`pass=0`） | 误判通过：`rc=0`，`violations=[]` | **已拦截**：`rc=1`，`[FSTAB_ISOLATION_VIOLATION]`（严格白名单仅允许唯一预期 USB 根、`/dev/zram*` swap 与合法虚拟文件系统） |
| 2 | 临时 `kded_device_automounterrc` 仅在注释写 `# AutomountEnabled=false`，生效项为 `AutomountEnabled=true` | 误判通过：`rc=0`，`automount_disabled=true` | **已拦截**：`rc=1`，`[AUTOMOUNT_NOT_DISABLED]`（完整 KConfig/INI 解析器剥离注释、核对 `[General]`、拦截同节冲突与无 `[$i]` 锁定的用户覆盖） |
| 3 | `initramfs-trial-usb-init.sh` 先以 `rw,noatime` 挂载再审计，失败时 `exec /bin/sh` 进入可写救援环境 | 先 `rw` 挂载后审计，失败落入可写 `/bin/sh` | **已修复**：先以 `ro,noload,nosuid,nodev` 挂载（禁止 ext4 日志回放写入）并完成多层审计 -> 卸载后用 `verify-medium` 复核 `major:minor` + sysfs USB 路径 + UUID 绑定同一介质 -> 仅在全部通过后以 `rw,noatime` 挂载并 `mount --move` + `switch_root`；失败不回退、不进可写救援 shell |
| 4 | 全局 `blkid -o export` 可能探测内置 UFS 内容 | 直接调用无参数 `blkid -o export` | **已修复**：先纯通过 `/sys/class/block/*` sysfs 拓扑筛选 USB 设备（不碰内置 UFS 块内容），仅向 `blkid` 传入已核实的 USB `/dev/<dev>` 路径；虚拟环境日志记录证实内置 UFS `sda14` 零 `blkid`、零挂载、零写入 |

### 2. 非桌面独立隔离策略（不单靠桌面配置）

- `trial-usb/policy/etc/udev/rules.d/99-caihong-trial-hide-ufs.rules`：对 `ufshc` 与 `PARTNAME=userdata` 强制设置 `ENV{UDISKS_IGNORE}="1", ENV{UDISKS_AUTO}="0"`。
- `trial-usb/policy/etc/xdg/kded_device_automounterrc`：使用 `[General][$i]` 不可变锁定禁用 `AutomountEnabled` / `AutomountOnLogin` / `AutomountOnPlugin`。
- `audit-rootfs` 同步核验 `/etc/systemd/system-generators/systemd-gpt-auto-generator -> /dev/null` 屏蔽状态并扫描 `/etc/systemd/system` 下 `.mount`/`.automount`/`.swap` 单元禁止引用内部存储。

## 二、优先级二：本地重包验收修正与 15 项固件来源表

- **交付重包默认严格（不传 `--strict` 也强制拦截）**：`firmware_tool.py --repack-bundle` 现默认 `strict=True`，并将 `StrictFirmwareAcceptanceError` 统一映射为退出码 `2`；新增 `test_5_repack_cli_without_strict_flag_rejects_unverified_with_rc2` 实测不带 `--strict` 调用 CLI 传入未核实固件返回 `rc=2`；只读 `--check` 仍保持 `rc=0` 报告缺项/未核实项。
- **元数据值级往返核验（`compare_ext4_metadata`）**：不再仅比对路径集合，改用 `debugfs stat` + `debugfs ea_list` 解析并逐项比对 `type`、`mode`（含 setuid/setgid/sticky 特殊位）、`uid`、`gid`、`symlink_target`、`xattrs`（含 `security.capability`）及 `hardlink_groups`（共享 inode 分组），空快照或任意单项值变化均直接判定失败并输出结构化 `diffs`（新增 `test_6_metadata_roundtrip_rejects_changed_mode_xattr_hardlink_or_empty` 覆盖）。
- **15 项必需固件来源表**：已编写 [docs/FIRMWARE-PROVENANCE.md](docs/FIRMWARE-PROVENANCE.md)（并随包打包），明确区分 5 项 `public_redistributable`（Ubuntu 签名 `linux-firmware`）与 10 项必需 + 2 项可选 `device_local_only`（OPD2404 官方签名固件 / 单机校准），明示“单次本机计算 SHA256 仅标识该副本、不能独立证明来源”且严禁上传任何设备文件。

## 三、优先级三：独立 USB 试用启动候选与真实入口离线启动证据

- **新增独立构建与离线验包工具**：
  - `scripts/build-trial-initramfs.sh`：将可执行 `/init`（`trial-usb/initramfs-trial-usb-init.sh`）、`trial_usb_guard.py`、隔离策略模板、真实 ARM64 用户态二进制及 ELF `PT_INTERP`/`DT_NEEDED` 共享库、候选内核 USB/ext4 驱动审计（`CONFIG_USB_DWC3*`/`XHCI`/`USB_STORAGE`/`UAS`/`EXT4_FS`）打包为 `trial-usb/initramfs-trial-usb.cpio.zst`，并用固定提交 `mkbootimg.py` 生成独立 `trial-usb/boot-trial-usb-v2.img`（命令行 `console=tty0 ro caihong.trial_usb=1 systemd.gpt_auto=0 rd.fstab=0`，零 `userdata` 引用），并输出 `trial-usb/trial-initramfs-manifest.json`。
  - `scripts/verify_trial_candidate.py`：独立解包 `boot-trial-usb-v2.img` 与内嵌 `ramdisk`，核验其与安装版 `boot-userdata-v2.img` SHA256 严格不同、`/init` 可执行与 `ro,noload -> audit-rootfs -> verify-medium -> rw` 顺序、无 `exec /bin/sh` 救援壳、运行目录与二进制/动态库完整性。
- **真实 `/init` 入口端到端离线启动测试证据（`tests/test_trial_isolation.py`，可丢弃虚拟环境 + 合成材料，6/6 场景全部通过）**：
  1. 无 USB（`no_usb`）：`FAIL-CLOSED [USB_NOT_FOUND]`，事件日志为空（内置 UFS `sda14` 零 `blkid`/零挂载/零写入）。
  2. 重复 UUID（`duplicate_uuid`）：`FAIL-CLOSED [ISOLATION_REJECTED]`，零挂载、零碰 `sda14`。
  3. 介质热拔插/设备名重用（`hot_swap_reuse`，在 `ro,noload` 卸载瞬间更改 `major:minor`）：`FAIL-CLOSED [MEDIUM_IDENTITY_CHANGED]`，阻断 `rw,noatime` 挂载与 `switch_root`。
  4. 缺少运行时依赖（`missing_dep`）：`FAIL-CLOSED [MISSING_DEPENDENCY]`，立即中止。
  5. 根配置不合格（`bad_rootfs_config`，含未授权第二 UUID）：在 `ro,noload` 阶段即 `FAIL-CLOSED [ROOTFS_AUDIT_FAILED]`，**零 `rw` 挂载**。
  6. 有效独立根 + 延迟 USB 枚举（`valid_delayed_usb`，第 2 次轮询出现 USB）：sysfs 优先跳过 `sda14` -> `ro,noload` 挂载并完成多层审计 -> 卸载并复核介质身份 -> `rw,noatime` 挂载 -> `mount --move` 迁移 `/proc`/`/sys`/`/dev` -> 调用 `switch_root`，全程内置 UFS 零探测/零挂载/零写入。
- **模拟覆盖与 SM8650 真机差异（重要边界）**：
  - 上述 6 项启动路径测试使用合成 sysfs/dev 树与命令记录桩验证了 `/init` 脚本控制流、隔离顺序和失败路径；**尚未在真实 SM8650 硬件上验证** Qualcomm `DWC3` USB-C 主机/VBUS 供电切换、引导程序 `fastboot boot` 内存布局、真实 UFS/USB 枚举时序、GPU/触控与原 Arch 恢复。因此交付物严格定位为**离线可审计/可验证候选（`OFFLINE_BOOT_CANDIDATE_NOT_HARDWARE_TESTED`）**，不可宣称真机可试用。

## 四、本地全量回归测试汇总与仍缺少的本地输入

- **本地单元测试**：`python3 -m unittest discover -s tests -v` **56 / 56 PASSED**（4.18s；`test_firmware_import`: 9、`test_firstboot`: 3、`test_offline_repack`: 6、`test_trial_candidate`: 5、`test_trial_isolation`: 17、`test_ufs_queue_depth`: 6、`test_verify_negative`: 10）；所有 `.sh` 脚本通过 `bash -n`/`sh -n`；全部测试均使用合成材料，未含真机私有文件。
- **仍缺少的本地输入**：用户本机合法持有的 10 项 `device_local_only` 必需固件及其独立可信来源 SHA256 记录表（`trusted-firmware-hashes.json`），以及未来若决定进入真机阶段前所需的离机完整 Arch 备份与恢复演练。
