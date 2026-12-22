# Caihong Ubuntu 26.04 ARM64 KDE · 第六轮（R6）独立离线验证与硬件依赖诊断报告

- **目标设备**：OnePlus Pad Pro 8GB（OPD2404 / `caihong` / SM8650，Arch 位于 B 槽内置 `userdata`，A 槽不可作为恢复系统）
- **目标系统**：Ubuntu 26.04 LTS（`resolute`）ARM64 + KDE Plasma 6.6（Wayland）
- **R6 分支与代码提交**：`build/ubuntu-2604-kde-r6` @ `95cff67f77c9d79e5f2cb3992513896d378d2977`（基于 R5 文档提交 `7c7f5a639474fa416ae68bd6390358302e9ba9cd`）
- **R6 CI 绿灯运行**：[Actions Run #51005541059](https://github.com/1126188417/caihong-ubuntu-kde/actions/runs/51005541059)（Run `#15`，复用 R3 内核与 RootFS 基线，Preflight 42s + Assemble 3m 16s + Verify 3m 17s）
- **复用 R3 基线**：Run `#50947960403`（`e13234f06963bd9b9269e2f84ade54d95b71a1bc`）的 `kernel-control`、`kernel-candidate`（`7.3.0-caihong-candidate-g234219024fe5`）、`rootfs-base`（`sources.lock`、`scripts/kernel.sh`、`scripts/rootfs.sh`、`patches/**` 均未改动）
- **本轮配对试用 UUID**：`b4c37b01-8a07-4937-8eab-fae2c183ed9b`（命令行、清单、ext4 超级块、标记文件、`/etc/fstab` 五处一致）

## 1. 六类分项结论（禁止混写）

| 验收维度 | 状态 | 实测证据与边界说明 |
|---|---|---|
| 1. 云端产物完整性与交叉一致 | **PASSED** | `SHA256SUMS` 12/12 项校验通过（含新增 `kernel-candidate.config`）；内核与 DTB 与 `kernel-candidate` 逐字节一致；安装与试用 ext4 `e2fsck -fn` 通过；全量 1,294/1,294 个内核模块 `vermagic` 通过；5 处试用 UUID 一致 |
| 2. 验包器拒错与严格交付闸门 | **PASSED** | R5 全部 4 类盲点已先在未改代码复现再于 R6 修复；73/73 单元测试通过；真实产物复制件 5/5 项试用负测 + 8/8 项安装负测全部非零阻断发布（`blocks_release: true`）；区分 `--strict-delivery` 与 `--limited-local` |
| 3. 离线 `/init` 模拟与 ARM64 QEMU 用户态 | **PASSED（仅模拟与静态用户态）** | 真实解包命令行 11 步 `/init` 模拟通过（内置 UFS 探测/挂载/写入均为 `0`），原样 R4 缺 UUID 命令行 0 次调用即拒绝；隔离 `chroot_qemu_aarch64` 6/6 检查通过（`dash`/`awk`/`busybox switch_root`/`python3 3.14.4`/`trial_usb_guard.py`） |
| 4. SM8650 `caihong` USB-C 依赖与自举闭环 | **DIAGNOSED（存在未解真机风险）** | USB 控制器、USB3+DP Combo PHY、eUSB2 PHY + PM8550B Repeater、SPMI/RPMH、USB Mass Storage/SCSI/ext4 及 Type-C/UCSI/PMIC GLINK 均已内建（`=y`）；但单 USB-C 口从 PC fastboot 外设切主机 + VBUS 依赖 ADSP（`CONFIG_QCOM_Q6V5_PAS=m` + 闭源 `adsp.mbn`/`adsp_dtb.mbn`），标记为 `UNRESOLVED_OFFLINE_HARDWARE_RISK` |
| 5. 双根离线重打包完整性 | **PASSED（离线合成固件测试）** | `firmware_tool.py` 强制重打包前后双验包（`verify_bundle.py` + `verify_trial_candidate.py`）、试用 ext4 值级元数据比对、动态扩容与 `dumpe2fs -h` 余量校验、双清单同步，并支持本地 `--inject-early-adsp-fw` 钩子 |
| 6. 真机启动 / PID 1 `switch_root` / Plasma / Arch 恢复 | **NOT_TESTED / NOT_VERIFIED** | `DEV-INCOMPLETE`、`hardware_test=NOT_TESTED`、`trial_boot_hardware_test=NOT_TESTED`、`arch_restore=NOT_VERIFIED`、`device_write_authorized=false`；全程未连接平板、未刷写、未分区、未切槽、未访问真实块设备 |

## 2. R6 产物与验包报告指纹（Run `#51005541059`）

| 产物名称 | Artifact ID | 大小（Bytes） | SHA256 |
|---|---:|---:|---|
| `caihong-ubuntu-26.04-kde-DEV-INCOMPLETE` | `17524812881` | `1,696,575,193` | `0f74c777ae2a612ea7daa40a7e0a2bd3452ce03ada6212df5400fd7049b80327` |
| `preflight-report` | `17525015245` | `114,414` | `ba4e8e91f24bd2ee10f486cca438c2f996a21af572cf33c3284cce0f39c5443b` |
| `verify-report-PASSED` | `17525645679` | `13,350` | `0199e6314589a0c5ebf4749468d6297f646ee50c6c56a7d7724a0cdb310f6cf5` |

关键核对值：
- `boot-userdata-v2.img`：`46,010,368 B`；内核 `sha256:14e2148e8c08cf01a66bd00a77d1836b940b79433ce258159dd8798dc58ceea4`；DTB（`sm8650-oneplus-caihong.dtb`，`146,738 B`）`sha256:d4f2882f67c4635aae167d03346dd1c6e5af02fccb0fccaab320fb1255c75af3`。
- `trial-usb/boot-trial-usb-v2.img`：`sha256:8afb2bd3d041ce38a50283f05de6dfdd3ebb850ab1da89fe28b8dccd2f1a12af`；解出 ramdisk 与独立 `initramfs-trial-usb.cpio.zst`（`36,087,929 B`）一致：`sha256:aa184cdd82d986cf81b7c1c1eaf2e8154b42be2b4a0368d54d8d301b29d8eff0`。
- 试用命令行：`console=tty0 ro caihong.trial_usb=1 caihong.trial_uuid=b4c37b01-8a07-4937-8eab-fae2c183ed9b systemd.gpt_auto=0 rd.fstab=0`。

## 3. 第一优先级：R5 盲点复现、修复前后对比与真实产物负测

### 3.1 R5 基线复现 vs R6 修复对照

| 复现输入 | 未修改 R5 基线实测 | R6 修复后实测（单元 + 真实产物） |
|---|---|---|
| R5 配置 + 清单列 `phy-qcom-qmp-usb`，模块目录为空 | `bundled_kos=[]`，`blockers=[]`（放行） | 逐项校验模块文件、传递 `modules.dep` 依赖、`vermagic` 与可解析性；缺件/坏版本/无法解析立即报错退出（`test_r6_repro1_*`） |
| 保留 `CONFIG_PHY_QCOM_QMP_USB=m`，关闭 `QMP_COMBO`/`SNPS_EUSB2`/`QCOM_EUSB2_REPEATER` | `blockers=[]`（误判放行） | 按最终 DTB 启用节点核验板级 PHY 提供者；阻断并报告 `['CONFIG_PHY_QCOM_QMP_COMBO=n', 'CONFIG_PHY_SNPS_EUSB2=n', 'CONFIG_PHY_QCOM_EUSB2_REPEATER=n']`（`test_r6_repro2_*` + 真实负测 #2） |
| 合成配置含 `CONFIG_EXT4_FS=n`（保留真实审计与汇总） | `blockers` 含 `CONFIG_EXT4_FS=n`，但 `trial_candidate_verified` 仍为 `true` | `trial_candidate_verified=false`，CLI 退出码 `1`，CI 无法发布 `PASSED`（`test_r6_repro3_*` + 真实负测 #1） |
| 缺内核 `.config`、清单、独立 cpio、试用根或 QEMU | 条件跳过仍可返回通过 | `--strict-delivery` 直接失败（`STRICT_DELIVERY_EVIDENCE_MISSING`）；`--limited-local` 仅标记 `LIMITED_LOCAL_INCOMPLETE`，绝不显示完整通过（`test_r6_repro4_*` + 真实负测 #3/#4） |

### 3.2 真实产物复制件 5 项试用负测（`trial-negative-tests.json`）

以下 5 项均在 CI 中对真实产物复制件（刷新外层校验和以覆盖语义层）执行，全部返回退出码 `1` 且 `blocks_release: true`：

| 用例 | 退出码 | 阻断发布 | 实际错误码与实测原因 |
|---|---:|---|---|
| `real_bundle_synthetic_ext4_disabled` | `1` | `true` | `KERNEL_EARLY_BOOT_BLOCKERS`: 检测到 `CONFIG_EXT4_FS=n` 及缺失项，阻断通过 |
| `real_bundle_synthetic_board_phys_disabled` | `1` | `true` | `KERNEL_EARLY_BOOT_BLOCKERS`: `['CONFIG_PHY_QCOM_QMP_COMBO=n', 'CONFIG_PHY_SNPS_EUSB2=n', 'CONFIG_PHY_QCOM_EUSB2_REPEATER=n']` |
| `real_bundle_copy_missing_standalone_cpio_strict` | `1` | `true` | `STRICT_DELIVERY_EVIDENCE_MISSING`: 缺少独立 `initramfs-trial-usb.cpio.zst` |
| `real_bundle_copy_missing_kernel_config_strict` | `1` | `true` | `STRICT_DELIVERY_EVIDENCE_MISSING`: 严格交付模式缺少 `--kernel-ref` 或包内 `kernel-candidate.config` |
| `real_bundle_copy_manifest_uuid_tampered` | `1` | `true` | `TRIAL_UUID_MISMATCH_MANIFEST`: 清单 UUID `00000000-0000-4000-8000-000000000000` != 引导命令行 UUID `b4c37b01-8a07-4937-8eab-fae2c183ed9b` |

此外，安装产物语义负测 8/8 项（`HASH_MISMATCH`、`PIN_MISMATCH`、`CMDLINE_ROOT_INVALID` x2、`KERNEL_ARCH_INVALID`、`DTB_COMPATIBLE_INVALID`、`VERMAGIC_MISMATCH`、`BOOT_SIZE_INVALID`）全部 `REJECTED_AS_EXPECTED`。

### 3.3 `/init` 早期模块加载硬化

`trial-usb/initramfs-trial-usb-init.sh` 第 2b 步已移除 `TEST_MODE` 跳过逻辑，并将加载决策与真实加载解耦：对清单中已确认必需的模块，缺少 `modprobe`（`MODPROBE_MISSING`）、缺少 `modules.dep`（`MODULES_DEP_MISSING`）或 `modprobe` 返回非零（`MODULE_LOAD_FAILED`）均在块设备枚举前明确终止；已内建驱动清单为空时跳过加载。全部 4 条分支由 `test_r6_init_early_module_loading_branches_via_shims` 通过替身验证，绝不向 CI 宿主加载目标模块。

## 4. 第二优先级：SM8650 `caihong` 实际 USB-C 依赖矩阵与自举闭环

### 4.1 基于最终 `.config` 与解出 DTB 的依赖表

下表直接提取自 Run `#51005541059` 解出的 `sm8650-oneplus-caihong.dtb` 与 `in/kernel-candidate/config`（`trial-candidate-verify.json`）：

| 组件 | DTB 启用节点 | `compatible` | 驱动文件 | 配置项及最终值 | 内建/模块及依赖 | 首次可用阶段 |
|---|---|---|---|---|---|---|
| 早期 initramfs 与 zstd | — | — | `init/initramfs.c`, `lib/decompress_unzstd.c` | `CONFIG_BLK_DEV_INITRD=y`, `CONFIG_RD_ZSTD=y` | 内建（无模块依赖） | `kernel_builtin_before_initramfs` |
| USB 控制器（DWC3 OTG + xHCI） | `usb@a600000` | `qcom,sm8650-dwc3`, `qcom,snps-dwc3` | `drivers/usb/dwc3/dwc3-qcom.c`, `core.c`, `drivers/usb/host/xhci-plat.c` | `CONFIG_USB=y`, `CONFIG_USB_OTG=y`, `CONFIG_USB_DWC3=y`, `CONFIG_USB_DWC3_QCOM=y`, `CONFIG_USB_DWC3_DUAL_ROLE=y`, `CONFIG_USB_XHCI_HCD=y`, `CONFIG_USB_XHCI_PLATFORM=y` | 内建 | `kernel_builtin_before_initramfs` |
| USB3 + DP Combo PHY | `phy@88e8000` | `qcom,sm8650-qmp-usb3-dp-phy` | `drivers/phy/qualcomm/phy-qcom-qmp-combo.c` | `CONFIG_PHY_QCOM_QMP=y`, `CONFIG_PHY_QCOM_QMP_COMBO=y`（注：非 `PHY_QCOM_QMP_USB=m`） | 内建 | `kernel_builtin_before_initramfs` |
| USB2 eUSB2 PHY + PM8550B Repeater | `phy@88e3000`, `phy@fd00` | `qcom,sm8650-snps-eusb2-phy`, `qcom,pm8550b-eusb2-repeater` | `drivers/phy/phy-snps-eusb2.c`, `drivers/phy/qualcomm/phy-qcom-eusb2-repeater.c` | `CONFIG_PHY_SNPS_EUSB2=y`, `CONFIG_PHY_QCOM_EUSB2_REPEATER=y` | 内建（依赖 SPMI/RPMH） | `kernel_builtin_before_initramfs` |
| SPMI PMIC 与 RPMH 供电 | `spmi@c400000`, `regulators-0/1/5` | `qcom,spmi-pmic-arb`, `qcom,pm8550-rpmh-regulators` | `drivers/spmi/spmi-pmic-arb.c`, `drivers/regulator/qcom-rpmh-regulator.c` | `CONFIG_SPMI=y`, `CONFIG_SPMI_MSM_PMIC_ARB=y`, `CONFIG_MFD_SPMI_PMIC=y`, `CONFIG_REGULATOR_QCOM_SPMI=y`, `CONFIG_REGULATOR_QCOM_RPMH=y` | 内建 | `kernel_builtin_before_initramfs` |
| USB 大容量存储 + SCSI + ext4 | — | — | `drivers/usb/storage/usb.c`, `drivers/scsi/sd.c`, `fs/ext4/super.c` | `CONFIG_SCSI=y`, `CONFIG_BLK_DEV_SD=y`, `CONFIG_USB_STORAGE=y`, `CONFIG_EXT4_FS=y`（`CONFIG_USB_UAS=n`） | 内建 | `kernel_builtin_before_initramfs` |
| Type-C / UCSI / PMIC GLINK / USBSS Mux | `connector@0`, `pmic-glink`, `typec-mux@e` | `usb-c-connector`, `qcom,sm8650-pmic-glink`, `qcom,wcd9395-usbss` | `drivers/soc/qcom/pmic_glink.c`, `drivers/usb/typec/ucsi/ucsi_glink.c`, `drivers/usb/typec/mux/wcd939x-usbss.c` | `CONFIG_TYPEC=y`, `CONFIG_TYPEC_UCSI=y`, `CONFIG_UCSI_PMIC_GLINK=y`, `CONFIG_QCOM_PMIC_GLINK=y`, `CONFIG_RPMSG_QCOM_GLINK_SMEM=y`, `CONFIG_TYPEC_MUX_WCD939X_USBSS=y` | 内建（运行期依赖 ADSP GLINK 服务） | `kernel_builtin_before_initramfs` |
| ADSP Remoteproc | `remoteproc@6800000` | `qcom,sm8650-adsp-pas` | `drivers/remoteproc/qcom_q6v5_pas.c` | `CONFIG_REMOTEPROC=y`, `CONFIG_QCOM_Q6V5_PAS=m`（`CONFIG_QCOM_Q6V5_ADSP=m`） | **模块（`=m`）+ 需闭源 `adsp.mbn` / `adsp_dtb.mbn`** | `module_requires_initramfs_or_rootfs` |

### 4.2 单 USB-C 口自举循环（Bootstrap Cycle）结论

- **关键发现**：R5 误将 `phy-qcom-qmp-usb.ko` 当作缺失的 USB PHY 模块；R6 依据真实 DTB 确认本板 USB3+DP 与 USB2 eUSB2/Repeater 驱动均已内建（`=y`），因此 `initramfs-trial-usb.cpio.zst` 的早期模块清单在当前内核基线下为空（无需强塞无关模块）。
- **真正的未解真机风险（`UNRESOLVED_OFFLINE_HARDWARE_RISK`）**：OnePlus Pad Pro 仅有一个 USB-C 口。用 `fastboot boot` 启动时该口先处于连接 PC 的外设（peripheral）模式，拔掉 PC 改插 U 盘时必须切为主机（host）模式并开启 VBUS 供电；该链路为 `usb-role-switch -> ucsi_glink -> pmic_glink -> ADSP`。由于 `CONFIG_QCOM_Q6V5_PAS=m` 且公开 initramfs 不含专有 `adsp.mbn` / `adsp_dtb.mbn`：
  1. 若 bootloader（ABL）在 `fastboot boot` 交接期间保持 ADSP 与 PMIC GLINK 处于已启动状态，则内建的 `pmic_glink`/`ucsi_glink` 可能在挂载 USB 根之前完成角色切换；
  2. 若 ABL 复位了 ADSP 或要求 Linux 重新拉起 ADSP，则在挂载 USB 根文件系统之前无法读取根中的 `adsp.mbn`/`adsp_dtb.mbn`，形成自举死锁。
- **离线预留方案**：`firmware_tool.py` 已提供本地专用钩子 `--inject-early-adsp-fw`（仅在本地离线使用用户经哈希核实的固件重打包，CI 仅用合成固件测试），可将 `qcom/sm8650/Oneplus/caihong/adsp.mbn` 与 `adsp_dtb.mbn` 打入试用 initramfs 并同步重建 `boot-trial-usb-v2.img` 与 `trial-initramfs-manifest.json`。

## 5. 第三优先级：双根离线重打包完整性与后续试用前提

### 5.1 双根重打包加固与测试覆盖

`scripts/firmware_tool.py` 在 R6 完成双根闭环升级（由 `tests/test_offline_repack.py` 的 `test_7`–`test_10` 覆盖）：
- **重打包前后双验包**：当存在 `trial-usb/` 时，重打包前与重打包后均同时强制调用 `verify_bundle.py` 与 `verify_trial_candidate.py`（默认在存在 `qemu-aarch64-static` 和 `kernel-candidate.config` 时强制 `--strict-delivery`；仅在合成单测夹具中显式传入 `--allow-limited-trial-verify`）。
- **试用 ext4 等强度值级元数据比对**：对试用根中的 `/sbin/init`、`/.caihong-ubuntu-trial-root`、`/etc/fstab`、`/etc/udev/rules.d/99-caihong-trial-hide-ufs.rules`、`/etc/xdg/kded_device_automounterrc`、`/etc/systemd/system/default.target`、`/etc/systemd/system-generators/systemd-gpt-auto-generator` 执行 uid/gid/mode/symlink/xattr/hardlink 值级校验。
- **动态容量规划与余量核验**：基于实际占用动态计算 ext4 尺寸（`max(32, int(used_mb * 1.15) + 64)` MiB），并通过 `dumpe2fs -h` 校验剩余块与剩余 inode 余量。
- **双清单与校验和同步**：同步更新 `manifest.json`、`trial-initramfs-manifest.json`（含 `trial_rootfs_raw_bytes`、`trial_rootfs_sha256`、`initramfs_sha256`、`firmware_strict_ready`、`dev_incomplete`、`early_adsp_firmware_staged`），并在 `SHA256SUMS` 中保留 `dtb-firmware-audit.json` 与 `kernel-candidate.config`。

### 5.2 单 USB-C 口拔插切换前提与后续 ARM64 VM PID 1 `switch_root` 可行性

1. **单 USB-C 口拔插切换前提（真机授权前仅作设计约束）**：
   - 在执行任何真机试用前，必须先确认可验证的完整 Arch 恢复路径（当前 `arch_restore=NOT_VERIFIED`，A 槽不可作为恢复系统）。
   - 单口热切换要求：在 `fastboot boot` 发出内核后、`/init` 轮询超时前完成“拔 PC 线 → 插已写入配对试用 ext4 的 U 盘”；若平板未提供 VBUS 或 ADSP 需重新加载，则需改用带独立供电的 USB-C Hub，并在本地离线重打包阶段使用 `--inject-early-adsp-fw` 配合实机串口/pstore 日志验证。
2. **ARM64 完整系统仿真（`qemu-system-aarch64`）PID 1 `switch_root` 可行性**：
   - **可验证部分**：在云端/本地可用 `qemu-system-aarch64 -M virt -cpu cortex-a57` 配合通用 ARM64 内核（启用 `virtio` + `qemu-xhci` USB 存储）加载本仓库真实 `initramfs-trial-usb.cpio.zst` 与配对试用 ext4（挂在虚拟 USB 控制器，另挂一块模拟内置盘的 `virtio-blk`），实测真正的 PID 1 `/init` → 拒绝非 USB 盘 → 挂载唯一 UUID USB ext4 → 真实 `switch_root` → 启动 `systemd` 进入多用户目标。
   - **不可替代部分**：`qemu-system-aarch64 -M virt` 无法仿真 SM8650 的 `qcom,sm8650-dwc3`、PM8550B eUSB2 Repeater、`pmic-glink`/ADSP 固件交接、UFS 控制器或高通显示子系统；因此即使 VM 中 PID 1 `switch_root` 通过，真机 USB-C 枚举、UFS 隔离与 Plasma 显示仍须在具备完整恢复前提后的真机测试中单独签收。
