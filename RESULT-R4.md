# 一加平板 Pro 8GB（OPD2404 / caihong）Ubuntu 26.04 KDE — R4 工程修订与验证最终报告（RESULT-R4）

- **工作分支**：`build/ubuntu-2604-kde-r4`（基于 R3 文档提交 `b0222030ed5eb86fae4bbd8098a5e78862905a78` 创建；`main` 仍为 R1 基线 `d85e0a73`；历史 R2 提交 `4c64a1d5` 与 R3 报告提交 `b0222030` 完整保留未改写）
- **R4 云端绿灯运行**：https://github.com/1126188417/caihong-ubuntu-kde/actions/runs/50964401986 （**`Success`，总耗时 4 分 43 秒**，`2026-12-22T03:35:17Z` → `03:40:00Z`）
- **R4 绿灯提交 SHA**：`ec623d5331af4483d9d731e9c1a70ceec4ca03eb`
- **包交付状态**：`DEV-INCOMPLETE`（公开仓库不含任何专有固件、单机校准、密钥或平板备份；`--repack-bundle` 默认强制严格来源核验）
- **独立 USB 试用候选状态**：`OFFLINE_BOOT_CANDIDATE_NOT_HARDWARE_TESTED`（已完成独立构建、离线解包验包与虚拟入口启动路径测试，真机未测；严禁将安装版 `boot-userdata-v2.img` 重命名或用作试用镜像）
- **实机硬件状态**：`hardware_test: NOT_TESTED`、`trial_boot_hardware_test: NOT_TESTED`、`arch_restore: NOT_VERIFIED`、`device_write_authorized: false`（全程未连接平板、未刷写、未切槽、未改写内部存储；A 槽不是备份系统）

## 一、制品复用核查与重建范围说明

- **工作流调度检查**：核实 `origin/main` 仍为 R1（`d85e0a73`），不含 `reuse_run_id` 调度参数。R4 在 `build/ubuntu-2604-kde-r4` 的 `.github/workflows/build.yml` 中加入确定性输入指纹校验（`VERIFIED_BASELINE_INPUTS_SHA256 = e5947e04431501dbc4f486072e63b4948e609b363bd09f1de1ae14ce2fa7eaaa`，覆盖 `sources.lock`、`scripts/kernel.sh`、`scripts/rootfs.sh`、`patches/**`），仅当输入与 R3 全绿运行完全一致时才自动沿用上游构建产物。
- **沿用制品（来自 R3 6/6 全绿 Run `#50947960403`，提交 `e13234f06963bd9b9269e2f84ade54d95b71a1bc`，平台 `ubuntu-24.04` / `ubuntu-24.04-arm`）**：
  - `kernel-control`（ID `17503201756`，`33,450,637 B`，`sha256:e88732b8628e430c28d152c9d2c9b899b66d15b9e77f8dd4a6bdf98a384db9fa`）
  - `kernel-candidate`（ID `17504181017`，`33,442,317 B`，`sha256:2b8e7e1786f814781bf872fc1c8eda7aba9c4484e000194d05140fde017e1574`）
  - `rootfs-base`（ID `17500712674`，`787,879,147 B`，`sha256:358ca166305104d06e6ae5e4aaafb1a3e2db3a471aac0ad22f993d4413c5d11f`）
- **全新重建与验证（R4 Run `#50964401986`，提交 `ec623d53`）**：
  - `Preflight & Pin Verification`（38s，含 56/56 测试与输入指纹匹配）
  - `Assemble Candidate Install Bundle`（2m 26s，重建完整包并新增独立 `trial-usb/boot-trial-usb-v2.img`、`trial-usb/initramfs-trial-usb.cpio.zst`（含真实 ARM64 用户态二进制、ELF 共享库与固定 SHA256 的 `busybox-static 1:1.37.0-7ubuntu1`）及 `trial-usb/trial-initramfs-manifest.json`）
  - `Independent Offline Verification`（1m 31s，完整主包验包 + 全量内核模块校验 + 在线语义负例 + `verify_trial_candidate.py` 独立解包核验试用启动镜像与 initramfs + 56/56 回归测试）

## 二、优先级一：已复现 USB 隔离误判修复前后对照

| 编号 | 审查复现场景 | 修复前（R3 `e13234f0` 实测） | 修复后（R4 `ec623d53` 实测） |
|---:|---|---|---|
| 1 | 临时 `fstab` 含预期 USB 根 + 未授权第二个物理 UUID 挂载到 `/other`（`pass=0`） | 误判通过：`rc=0`，`violations=[]` | **已拦截**：`rc=1`，`[FSTAB_ISOLATION_VIOLATION]`（严格白名单仅允许唯一预期 USB 根、`/dev/zram*` swap 与合法虚拟文件系统） |
| 2 | 临时 `kded_device_automounterrc` 仅在注释写 `# AutomountEnabled=false`，生效项为 `AutomountEnabled=true` | 误判通过：`rc=0`，`automount_disabled=true` | **已拦截**：`rc=1`，`[AUTOMOUNT_NOT_DISABLED]`（完整 KConfig/INI 解析器剥离注释、核对 `[General]`、拦截同节冲突与无 `[$i]` 锁定的用户覆盖） |
| 3 | `initramfs-trial-usb-init.sh` 先以 `rw,noatime` 挂载再审计，失败时 `exec /bin/sh` 进入可写救援环境 | 先 `rw` 挂载后审计，失败落入可写 `/bin/sh` | **已修复**：先以 `ro,noload,nosuid,nodev` 挂载（禁止 ext4 日志回放写入）并完成多层审计 -> 卸载后用 `verify-medium` 复核 `major:minor` + sysfs USB 路径 + UUID 绑定同一介质 -> 仅全部通过后以 `rw,noatime` 挂载并 `mount --move` + `switch_root`；失败不回退、不进可写救援 shell |
| 4 | 全局 `blkid -o export` 可能探测内置 UFS 内容 | 直接调用无参数 `blkid -o export` | **已修复**：先纯通过 `/sys/class/block/*` sysfs 拓扑筛选 USB 设备（不碰内置 UFS 块内容），仅向 `blkid` 传入已核实的 USB `/dev/<dev>` 路径；虚拟环境日志记录证实内置 UFS `sda14` 零 `blkid`、零挂载、零写入 |

**非桌面独立隔离策略**：新增 `trial-usb/policy/etc/udev/rules.d/99-caihong-trial-hide-ufs.rules`（对 `ufshc` 与 `userdata` 强制 `ENV{UDISKS_IGNORE}="1", ENV{UDISKS_AUTO}="0"`）、`trial-usb/policy/etc/xdg/kded_device_automounterrc`（`[General][$i]` 不可变锁定），并在 `audit-rootfs` 中同步核验 `systemd-gpt-auto-generator -> /dev/null` 屏蔽与 `/etc/systemd/system` 下 `.mount`/`.automount`/`.swap` 单元扫描。

## 三、优先级二：本地重包验收修正、元数据值级差异与 15 项固件来源表

- **交付重包默认严格（不传 `--strict` 也强制拦截）**：`firmware_tool.py --repack-bundle` 现默认 `strict=True`，并将 `StrictFirmwareAcceptanceError` 统一映射为退出码 `2`；`test_5_repack_cli_without_strict_flag_rejects_unverified_with_rc2` 实测不带 `--strict` 调用 CLI 传入未核实固件返回 `rc=2`；只读 `--check` 仍保持 `rc=0` 报告缺项/未核实项。
- **元数据值级往返核验（`compare_ext4_metadata`）**：通过 `debugfs stat` + `debugfs ea_list` 解析并逐项比对 `type`、`mode`（含 setuid/setgid/sticky 特殊位）、`uid`、`gid`、`symlink_target`、`xattrs`（含 `security.capability`）与 `hardlink_groups`（共享 inode 分组），空快照或任意单项值变化均直接失败并输出结构化 `diffs`（`test_6_metadata_roundtrip_rejects_changed_mode_xattr_hardlink_or_empty` 覆盖）。
- **15 项必需固件来源表**：已编写并随包打包 [docs/FIRMWARE-PROVENANCE.md](docs/FIRMWARE-PROVENANCE.md)，明确区分 5 项 `public_redistributable` 与 10 项必需 + 2 项可选 `device_local_only`，说明单次本机计算 SHA256 不能独立证明来源且禁止上传任何设备文件。

## 四、优先级三：独立 USB 试用候选清单、离线启动证据与云端实测闭环

### 独立试用文件清单（随 R4 产物打包并纳入 `SHA256SUMS`）
- `trial-usb/boot-trial-usb-v2.img`（独立 Android boot v2 候选启动镜像，命令行 `console=tty0 ro caihong.trial_usb=1 systemd.gpt_auto=0 rd.fstab=0`，SHA256 与安装版 `boot-userdata-v2.img` 严格不同）
- `trial-usb/initramfs-trial-usb.cpio.zst`（包含可执行 `/init`、`/usr/local/sbin/trial_usb_guard.py`、`/proc /sys /dev /newroot /run /tmp` 运行目录、真实 ARM64 用户态 `sh`/`mount`/`umount`/`blkid`/`python3` 及其全部 `PT_INTERP`/`DT_NEEDED` 共享库，以及固定 SHA256 `fcf50794faf920455895d7ef103d1c54b9ebf7f18d2e52982dbf3903b7769592` 的静态 ARM64 `busybox-static 1:1.37.0-7ubuntu1` 提供 `sbin/switch_root -> ../bin/busybox`）
- `trial-usb/trial-initramfs-manifest.json`（记录镜像与 initramfs 摘要、二进制可执行清单及候选内核 `CONFIG_USB_DWC3*`/`XHCI`/`USB_STORAGE`/`UAS`/`EXT4_FS` 驱动审计）
- `trial-usb/initramfs-trial-usb-init.sh`、`trial-usb/policy/...`、`verify_trial_candidate.py`、`trial_usb_guard.py`

### 真实 `/init` 入口端到端离线启动证据（可丢弃虚拟环境 + 合成材料，6/6 通过）
1. 无 USB（`no_usb`）：`FAIL-CLOSED [USB_NOT_FOUND]`，事件日志为空（内置 UFS `sda14` 零 `blkid`/零挂载/零写入）。
2. 重复 UUID（`duplicate_uuid`）：`FAIL-CLOSED [ISOLATION_REJECTED]`，零挂载、零碰 `sda14`。
3. 热拔插/设备名重用（`hot_swap_reuse`）：`ro,noload` 卸载后 `major:minor` 变化 -> `FAIL-CLOSED [MEDIUM_IDENTITY_CHANGED]`，阻断 `rw` 挂载与 `switch_root`。
4. 缺运行时依赖（`missing_dep`）：`FAIL-CLOSED [MISSING_DEPENDENCY]`，立即中止。
5. 根配置不合格（`bad_rootfs_config`）：在 `ro,noload` 阶段即 `FAIL-CLOSED [ROOTFS_AUDIT_FAILED]`，**零 `rw` 挂载**。
6. 有效独立根 + 延迟 USB 枚举（`valid_delayed_usb`）：跳过 `sda14` -> `ro,noload` 挂载与多层审计 -> 卸载并复核介质身份 -> `rw,noatime` 挂载 -> `mount --move` -> `switch_root`，全程内置 UFS 零探测/零挂载/零写入。

> **模拟覆盖与 SM8650 真机差异**：上述 6 项启动测试及 56 项单元测试均使用合成材料与命令记录桩验证 `/init` 控制流与隔离不变量；真实 SM8650 硬件上的 `DWC3` USB-C 主机/VBUS 供电、`fastboot boot` 内存地址与时序、显示/触控与原 Arch 恢复均尚未实测。

## 五、R4 云端 CI 迭代闭环与 Run `#50964401986` 产物流水

### 云端实测捕获与修复闭环（依托制品复用，单轮仅 3–5 分钟）
1. `5a2b9ef7`（Run `#50959062603`）：暴露 `build-trial-initramfs.sh` 引用了 `Image.gz` 而非未压缩 `Image`（并顺带修正 `ubuntu-rootfs.tar.zst` 与 `mkbootimg` 偏移）。
2. `9c4de65a`（Run `#50960324979`）：`Preflight` + `Assemble` 通过，暴露 GitHub Actions 因上游内核跳过而连带跳过无显式 `if:` 的 `verify` 作业 -> 补齐显式 `if:`。
3. `91c58d71`（Run `#50961273289`）：主包 1–5 项验包全过，暴露 `verify_trial_candidate.py` 向 `verify_arm64_kernel_magic` 传了 `Path` 而非 `bytes` -> 改为 `.read_bytes()`。
4. `bd185ef7`（Run `#50962252414`）：`verify_trial_candidate.py` 解包真实 ARM64 initramfs 时**真实捕获 Ubuntu 26.04 `minbase` 缺失 `switch_root`** -> 在 `build-trial-initramfs.sh` 中拉取并 SHA256 校验 `busybox-static 1:1.37.0-7ubuntu1`（`arm64`）提供 `sbin/switch_root -> ../bin/busybox`。
5. **`ec623d53`（Run `#50964401986`）**：**全部目标作业绿灯通过（总耗时 4 分 43 秒，56/56 测试全部通过）！**

### Run `#50964401986` 作业与产物流水

| 作业名称 | 状态 | 开始时间（UTC） | 完成时间（UTC） |
| --- | --- | --- | --- |
| Preflight & Pin Verification（含 56/56 测试与输入指纹校验） | `success` | `2026-12-22T03:35:19Z` | `2026-12-22T03:35:57Z` |
| Kernel Control / Kernel Candidate / RootFS Base | `skipped`（沿用 Run `#50947960403`） | `2026-12-22T03:35:57Z` | `2026-12-22T03:35:57Z` |
| Assemble Candidate Install Bundle（含独立试用镜像与 initramfs） | `success` | `2026-12-22T03:36:00Z` | `2026-12-22T03:38:26Z` |
| Independent Offline Verification（含主包 + 试用候选解包 + 56/56 测试） | `success` | `2026-12-22T03:38:29Z` | `2026-12-22T03:40:00Z` |

| R4 新建产物名称 | Artifact ID | 字节数 | SHA256 Digest | 有效期（UTC） |
| --- | --- | ---: | --- | --- |
| `caihong-ubuntu-26.04-kde-DEV-INCOMPLETE` | `17508720431` | `902,813,224` | `sha256:7616455db27eb80ee8cea89f49e843bc9afd5ba720fa5b98b09e0c18aae71abd` | `2027-01-05T03:37:55Z` |
| `verify-report-PASSED` | `17508555612` | `5,560` | `sha256:91345027b8b8a557e1b31cc3469f44857cb878825718a274dc64c641b064b2dc` | `2027-01-05T03:39:58Z` |
| `preflight-report` | `17508275697` | `113,515` | `sha256:4a34cc3bd4453ef39bcde21db8a796c61ca322f86792972187ee5d6f3e29683f` | `2027-01-05T03:35:54Z` |

## 六、仍缺少的本地输入

- 用户本机合法持有的 10 项 `device_local_only` 必需固件及其独立可信来源校验表（`trusted-firmware-hashes.json`）；
- 进入任何实机验证前所需的离机可读个人数据与原 Arch 完整备份及恢复演练。
