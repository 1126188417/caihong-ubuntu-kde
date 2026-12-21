# 第二轮技术审查修订报告（RESULT-R2）

- **目标仓库**：https://github.com/1126188417/caihong-ubuntu-kde
- **修订分支**：`build/ubuntu-2604-kde-r2`（基于第一轮合并后的 `main` `d85e0a73ded35455a321ed5ab3de9d02b8b6572e`，保留第一轮记录未推倒重来）
- **最终全绿提交**：`1b8784206719e63167fb6afa0a36466242c85d8d`（`Add plasma-session-wayland to package list`）
- **最终全绿 GitHub Actions 运行链接**：https://github.com/1126188417/caihong-ubuntu-kde/actions/runs/50819899043
- **硬件与安全状态**：`hardware_test: NOT_TESTED`、`arch_restore: NOT_VERIFIED`、`device_write_authorized: false`（全程未连接平板，未执行任何刷写、分区或切槽操作）

---

## 1. 对第二轮独立技术审查意见的源码级核实

在修改代码前，已拉取并逐行核对了上游源码（`Osilvfe/linux@bbe2bb2e`、`Osilvfe/linux@a8e20e37`、`Osilvfe/caihong-linux-rootfs@ea7880a9`、`Gezeow/opd2404-ubuntu@d7fe9776`）。审查意见经独立核查**全部成立**，无误判项：

| 审查项 | 独立核查结论 | 上游源码证据 |
| :--- | :--- | :--- |
| 硬件固件清单与设备树不一致 | **确认成立** | `sm8650-oneplus-caihong.dts`（`bbe2bb2e`）L1306/1318 触控为 `novatek,nt36532e` + `novatek/DT-novatek-nt36532.bin`（非 `goodix/gt9916_cfg.bin`）；L733–800 6 颗 `awinic,aw88261` 引用 `awinic/caihong-aw88261-acf.bin`；L1023 `&iris` 为 `vpu33_4v.mbn`；L1033 `&gpu_zap_shader` 为 `gen70900_zap.mbn`；L1280–1288 `adsp`/`cdsp` 各含双字符串（`*.mbn` + `*_dtb.mbn`）；L1145 `wifi@0` 为 `firmware-name = "caihong"`；L853 `&camera_icp` 启用并继承 `sm8650.dtsi` L5437 的 `qcom/sm8650/CAMERA_ICP.mbn` |
| UFS 队列深度测试与内核 C 源码不符 | **确认成立** | `Osilvfe/linux@a8e20e37` `drivers/ufs/core/ufshcd.c` 中，当 `bqueuedepth == 0` 时进入 `else { lun_qdepth = hba->nutrs; }`（而非 R1 测试模型写的返回 `1`），随后由 `scsi_change_queue_depth(sdev, lun_qdepth)` 经 SCSI midlayer 截断至 `[1, shost->can_queue]` |
| Gezeow `0001`/`0002` 补丁去重缺少源码级审计 | **确认成立** | `Osilvfe/linux@bbe2bb2e` 中 `sc8547.c:1361` 已含 `mutex_trylock(&sc->lock)`；`iris_ctrls.c:157-160,306-309` 与 `iris_hfi_gen2.c:842-851,1804-1839` 已含 `HFI_PROP_DECODE_ORDER_OUTPUT`；现已在 `scripts/kernel.sh` 中生成 `patch-equivalence-audit.txt` 随产物留痕 |
| `pack.sh` cmdline 缺少 `regulator_ignore_unused` 等参数 | **确认成立** | 对照 `Osilvfe/caihong-linux-rootfs@ea7880a9:config/caihong-direct-root-userdata-cmdline.txt`，R2 已补齐 `fbcon=nodefer`、`consoleblank=0`、`rootfstype=ext4`、`quiet loglevel=4 panic=0` 与 `regulator_ignore_unused`（仅显式省略 Arch 专用的 `systemd.mask=caihong-hw-report.service`） |
| `AOSP mkbootimg` 浮动 HEAD 与 Ubuntu 仅检 1 个 pocket | **确认成立** | R2 已在 `preflight.sh`/`pack.sh`/`verify.sh` 统一按 `AOSP_MKBOOTIMG_COMMIT`（`d2bb0af5ba6d3198a3e99529c97eda1be0b5a093`）严格 `fetch + checkout --detach` 并核对 `manifest.json`；`preflight.sh` 现已用 `gpgv` + `ubuntu-archive-keyring.gpg` 验签 `resolute`、`resolute-updates`、`resolute-security` 全部 3 个 pocket |

---

## 2. R2 提交链路与在线 CI 真实检出记录

R2 迭代中，新增的真实产物检查在云端直接捕获并修复了两项隐藏缺陷，验证了检测门禁的有效性：

| 序号 | 提交 SHA | Actions 运行 | 结果 | 关键变更与在线捕获的问题 |
| :--- | :--- | :--- | :--- | :--- |
| 1 | `25364514ee07cf6defa708c0442eea2b24455c13` | [Run #50751233082](https://github.com/1126188417/caihong-ubuntu-kde/actions/runs/50751233082) | 4/6 通过，`Assemble` 拦截 | 完成 R2 全部核心修订；CI 中 `audit-dtb-firmware.py` 对真实编译的 `sm8650-oneplus-caihong.dtb` 检出两项真实差异：① `dtc -I dtb -O dts` 以 `\0` 拼接多字符串 `firmware-name`；② `&camera_icp` 在 DTS 中启用并从 `sm8650.dtsi` 继承了 `qcom/sm8650/CAMERA_ICP.mbn` |
| 2 | `5db6c6fcb31a061061b0b38d4d174e5e072f3fe1` | [Run #50766184981](https://github.com/1126188417/caihong-ubuntu-kde/actions/runs/50766184981) | 5/6 通过，`Verify` 拦截 | 修复 `dtc` `\0` 拆分并补录 `camera-icp` 后 `Assemble` 与 DTB 审计通过；随后 `verify_bundle.py` 的 `debugfs` 检查真实捕获到 **Ubuntu 26.04 桌面启动级缺陷**：`WAYLAND_SESSION_MISSING`（`/usr/share/wayland-sessions/plasma.desktop` 缺失，因 Ubuntu 26.04 将其拆分至独立包 `plasma-session-wayland`） |
| 3 | `1b8784206719e63167fb6afa0a36466242c85d8d` | [Run #50819899043](https://github.com/1126188417/caihong-ubuntu-kde/actions/runs/50819899043) | **6/6 全绿通过** | 在 `scripts/rootfs.sh` 中补入 `plasma-session-wayland`（`4:6.6.4-0ubuntu2`），全部 6 个作业与全部离线验包门禁通过 |

---

## 3. 最终全绿运行（Run `#50819899043`）作业与产物清单

- **运行时间（UTC）**：`2026-12-21T14:15:36Z` → `2026-12-21T14:58:51Z`

### 作业明细（6/6 `success`）

| 作业 | Job ID | 状态 | 开始时间（UTC） | 完成时间（UTC） |
| :--- | :--- | :--- | :--- | :--- |
| `Preflight & Pin Verification` | `156839412034` | `success` | `14:15:38Z` | `14:15:58Z` |
| `Kernel Control (bbe2bb2e)` | `156839666048` | `success` | `14:16:01Z` | `14:51:36Z` |
| `Kernel Candidate (bbe2bb2e + a8e20e37)` | `156839665792` | `success` | `14:16:00Z` | `14:54:47Z` |
| `RootFS Base (Ubuntu 26.04 ARM64 + KDE 6.6)` | `156839666042` | `success` | `14:16:03Z` | `14:18:53Z` |
| `Assemble Candidate Install Bundle` | `156865746804` | `success` | `14:54:50Z` | `14:57:41Z` |
| `Independent Offline Verification` | `156867709591` | `success` | `14:57:43Z` | `14:58:50Z` |

### 在线产物（6 项）

| 产物名称 | Artifact ID | 大小（Bytes） | SHA256 Digest | 过期时间（UTC） |
| :--- | :--- | ---: | :--- | :--- |
| `caihong-ubuntu-26.04-kde-DEV-INCOMPLETE` | `17448008612` | `811,995,307` | `sha256:8437e43d48df9ad687b1658e3d1eddfc63ee5bff8167a5ac5bfcc49157fb234c` | `2027-01-04T14:57:16Z` |
| `verify-report-PASSED` | `17449976666` | `3,578` | `sha256:347ee3b5ec414010cb591415bca20fef1a32da3d3bdb62c917db53daaca8bf88` | `2027-01-04T14:58:48Z` |
| `preflight-report` | `17445986209` | `112,173` | `sha256:ee1d52f6237b912cbaa8ef4615a25dd65eaca537c9d060ef59c93f466a74d054` | `2027-01-04T14:15:56Z` |
| `kernel-candidate` | `17447729444` | `33,455,404` | `sha256:031b24fa6a04e007900bbb3eee5e08f06d2144d35aadfca0688567e7bc70e057` | `2026-12-28T14:54:42Z` |
| `kernel-control` | `17448227296` | `33,450,480` | `sha256:287284b4d90a59d09edeb1e2c16d9c808365d52b371bd5e72a0f83272f1f086a` | `2026-12-28T14:51:29Z` |
| `rootfs-base` | `17446815731` | `787,889,202` | `sha256:0632285b5335bc3a07db5f9b00b061323b1f5b92731bf50bd0bd705691ae9dd8` | `2026-12-28T14:18:31Z` |

---

## 4. 核心工程改进与验证覆盖

1. **硬件固件清单与 DTB 一致性（`overlay/usr/share/caihong/firmware-manifest.json`、`scripts/audit-dtb-firmware.py`）**：
   - 清单共 17 项（15 项 `hardware_required: true`，2 项可选：`audio-aw88261-cal` 单机校准与 `camera-icp` 摄像头子系统）。
   - `Assemble` 阶段对真实编译的 `*caihong*.dtb` 执行 `dtc -I dtb -O dts` 反编译审计，涵盖全部 10 项唯一启用的 DTB `firmware-name`（`awinic/caihong-aw88261-acf.bin`、`caihong`、`novatek/DT-novatek-nt36532.bin`、`qcom/sm8650/CAMERA_ICP.mbn`、`adsp.mbn`、`adsp_dtb.mbn`、`cdsp.mbn`、`cdsp_dtb.mbn`、`gen70900_zap.mbn`、`vpu33_4v.mbn`），0 漏项、0 漂移。
2. **本地固件导入、重打包与验证（`scripts/firmware_tool.py`、`scripts/local-firmware-import.sh`）**：
   - 默认只读 `--check`，支持 `--strict`、`--import`、`--repack-bundle`；具备路径穿越、符号链接逃逸、空文件、冲突覆盖、块设备与 merged-usr `/lib/firmware` 防护；配套 7 项单元测试全部通过。
3. **生产级离线验包与语义反向测试（`scripts/verify_bundle.py`、`scripts/verify.sh`、`tests/test_verify_negative.py`）**：
   - 单元测试直接调用生产代码 `scripts/verify_bundle.py`（无模拟验包逻辑）。
   - `Verify` 作业执行：SHA256SUMS 校验、`boot-userdata-v2.img` 大小与 header v2 校验、同次 `kernel-candidate` 的 `Image` 与 `dtb` 逐字节 SHA256 核对、ARM64 `ARMd` magic、唯一精确 `root=PARTLABEL=userdata` token、`zstd -t` + `simg2img` + `e2fsck -fn`、`manifest.json` 锁定提交核对、`debugfs` 检查 `/sbin/init`、`default.target -> graphical.target`、`caihong-firstboot.service`、SDDM 配置、`/usr/share/wayland-sessions/plasma.desktop`、`/lib/modules/<KREL>/modules.dep` 与真实 `.ko` `vermagic` 首字段匹配。
   - 在真实产物副本上刷新 `SHA256SUMS` 运行 8 项语义反向测试（哈希篡改、pin 篡改、cmdline 子串欺骗 `userdata2`、重复 `root=`、非 ARM64 内核、非 caihong DTB、模块 `vermagic` 不匹配、空 boot 镜像）均按预期拒绝；`unittest` 31/31 通过且 stdout+stderr 完整落盘至 `tests.txt`。
4. **UFS 模型与首次开机加固（`tests/test_ufs_queue_depth.py`、`overlay/usr/local/sbin/caihong-firstboot-setup.sh`、`tests/test_firstboot.py`）**：
   - UFS 测试严格对齐 `Osilvfe/linux@a8e20e37` C 源码并区分 `ufshcd_lu_init` 入参（`bqueuedepth == 0 -> nutrs`）与 SCSI midlayer 截断（6 项测试）。
   - 首次开机脚本支持非法用户名重试、密码连续 3 次失败自动 `userdel -r` 回滚防锁死，并明示 TTY1 外接键盘要求（3 项测试）。
5. **独立于现有 Arch 的外部 USB 试用隔离门禁（`scripts/trial_usb_guard.py`、`scripts/trial-usb-select.sh`、`tests/test_trial_isolation.py`、`docs/TRIAL-USB-DESIGN.md`）**：
   - 基于 `sysfs` 总线拓扑识别 USB（不依赖 `/dev/sda` 命名前缀），强制唯一 UUID、根目录 `.caihong-ubuntu-trial-root` 标记、零回退（绝不回退 `PARTLABEL=userdata`）及 `/etc/fstab` + KDE automount 审计，7 项伪造 `sysfs/dev/marker` 树 CLI 测试通过。
   - 本轮不交付宣称可直接安全试用的 trial boot 镜像，`INSTALL-ONLY-DO-NOT-BOOT/boot-userdata-v2.img` 仍严禁直接用于试用。

---

## 5. 本地仍缺失的设备专有输入（严禁上传公仓）

云端产物 `caihong-ubuntu-26.04-kde-DEV-INCOMPLETE` 保持开发未完备标记（`missing_required_count: 15`）：
- **10 项 `LOCAL_ONLY` 必需板级/专有文件**：`novatek/DT-novatek-nt36532.bin`、`qcom/sm8650/Oneplus/caihong/{adsp.mbn,adsp_dtb.mbn,cdsp.mbn,cdsp_dtb.mbn,vpu33_4v.mbn,gen70900_zap.mbn}`、`awinic/caihong-aw88261-acf.bin`、`qcom/sm8650/SM8650-MTP-tplg.bin`、`ath12k/WCN7850/hw2.0/board-2.bin`。
- **5 项 `linux-firmware` 可再分发文件**：`qcom/gen70900_sqe.fw`、`qcom/gen70900_gmu.bin`、`ath12k/WCN7850/hw2.0/{amss.bin,m3.bin}`、`qca/hmtbtfw20.tlv`。
- **2 项可选 `LOCAL_ONLY` 文件**：`awinic/caihong-aw88261-speaker-cal.bin`（单机校准，严禁跨机复用或上传）、`qcom/sm8650/CAMERA_ICP.mbn`（摄像头子系统）。

需在用户本地离线环境使用 `scripts/local-firmware-import.sh` 导入并重打包验包，切勿上传至公开仓库。
