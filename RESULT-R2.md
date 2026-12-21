# 第二轮技术审查修订报告（RESULT-R2）

> **当前状态**：R2 修订代码与本地 31 项单元测试、DTS 固件一致性审计已全部完成；因云端沙箱无 GitHub 写凭据，**待推送至 `build/ubuntu-2604-kde-r2` 触发 GitHub Actions 在线编译与验包后，再将真实的 R2 运行链接、提交 SHA 与在线产物校验数据回填到本文档**。
>
> **硬件与安全声明**：全程未连接平板，未执行任何刷写、分区或切槽操作；`hardware_test: NOT_TESTED`、`arch_restore: NOT_VERIFIED`、`device_write_authorized: false`。

## 1. 对第二轮独立技术审查意见的源码级核实

在修改代码前，已拉取并逐行核对了上游源码（`Osilvfe/linux@bbe2bb2e`、`Osilvfe/linux@a8e20e37`、`Osilvfe/caihong-linux-rootfs@ea7880a9`、`Gezeow/opd2404-ubuntu@d7fe9776`）。审查意见经独立核查**全部成立**，具体证据如下：

| 审查项 | 独立核查结论 | 源码证据 |
| :--- | :--- | :--- |
| 硬件固件清单与设备树不一致 | **确认成立** | `sm8650-oneplus-caihong.dts`（`bbe2bb2e`）第 1306/1318 行触控为 `novatek,nt36532e` + `novatek/DT-novatek-nt36532.bin`（非 `goodix/gt9916_cfg.bin`）；第 733–800 行 6 颗 `awinic,aw88261` 引用 `awinic/caihong-aw88261-acf.bin`；第 1023 行 `&iris` 为 `vpu33_4v.mbn`；第 1033 行 `&gpu_zap_shader` 为 `gen70900_zap.mbn`；第 1280–1288 行 `adsp`/`cdsp` 各含双字符串（`*.mbn` + `*_dtb.mbn`）；第 1145 行 `wifi@0` 为 `firmware-name = "caihong"` |
| UFS 队列深度测试与内核 C 源码不符 | **确认成立** | `Osilvfe/linux@a8e20e37` `drivers/ufs/core/ufshcd.c` 中，当 `bqueuedepth == 0` 时进入 `else { lun_qdepth = hba->nutrs; }`（而非 R1 测试模型写的返回 `1`），随后由 `scsi_change_queue_depth(sdev, lun_qdepth)` 经 SCSI midlayer 截断 |
| Gezeow `0001`/`0002` 补丁去重缺少源码级审计 | **确认成立** | 核查 `Osilvfe/linux@bbe2bb2e`：`sc8547.c:1361` 已含 `mutex_trylock(&sc->lock)`；`iris_ctrls.c:157-160,306-309` 与 `iris_hfi_gen2.c:842-851,1804-1839` 已含 `HFI_PROP_DECODE_ORDER_OUTPUT`；现已在 `scripts/kernel.sh` 中生成 `patch-equivalence-audit.txt` 留痕 |
| `pack.sh` cmdline 缺少 `regulator_ignore_unused` 等参数 | **确认成立** | 对照 `Osilvfe/caihong-linux-rootfs@ea7880a9:config/caihong-direct-root-userdata-cmdline.txt`，R2 已补齐 `fbcon=nodefer`、`consoleblank=0`、`rootfstype=ext4`、`quiet loglevel=4 panic=0` 与 `regulator_ignore_unused`（仅显式省略 Arch 专用的 `systemd.mask=caihong-hw-report.service`） |
| `AOSP mkbootimg` 浮动 HEAD 与 Ubuntu 仅检 1 个 pocket | **确认成立** | R2 已在 `preflight.sh`/`pack.sh`/`verify.sh` 统一按 `AOSP_MKBOOTIMG_COMMIT`（`d2bb0af5ba6d3198a3e99529c97eda1be0b5a093`）严格 `fetch + checkout --detach` 并校验 `manifest.json`；`preflight.sh` 现已用 `gpgv` + `ubuntu-archive-keyring.gpg` 验签 `resolute`、`resolute-updates`、`resolute-security` 全部 3 个 pocket |

## 2. 本轮核心工程修订清单

1. **固件清单对齐、DTB 审计与本地固件工具**：
   - 重写 `overlay/usr/share/caihong/firmware-manifest.json`（16 项：15 项 `hardware_required: true`，1 项单机校准 `hardware_required: false`）。
   - 新增 `scripts/audit-dtb-firmware.py` 并在 `scripts/pack.sh` 中对真实编译产物 `*caihong*.dtb` 自动执行审计（在真实 `sm8650-oneplus-caihong.dts` 上实测提取 14 条启用节点 / 9 项唯一 `firmware-name`，`unaccounted_in_manifest: []`、`manifest_dts_entries_missing_in_dtb: []`、`passed: true`）。
   - 实现 `scripts/firmware_tool.py`（包装脚本 `scripts/local-firmware-import.sh`）：支持默认只读 `--check`、`--strict`、`--import` 与 `--repack-bundle`（含路径穿越、符号链接逃逸、空文件、冲突覆盖、块设备及 merged-usr `/lib/firmware` 保护）。
2. **生产级离线验包与真实产物语义反向测试**：
   - 新增共享生产代码 `scripts/verify_bundle.py`，由 `scripts/verify.sh` 与 `tests/test_verify_negative.py` 共同调用（消除“测试测自己”的模拟逻辑）。
   - 新增同次构建 `kernel-candidate` 逐字节 SHA256 比对、ARM64 `ARMd` magic 校验、唯一精确 `root=PARTLABEL=userdata` token 校验（拒绝子串与重复项）、`debugfs` 只读检查 `/sbin/init`、`default.target -> graphical.target`、`caihong-firstboot.service`、SDDM/Wayland、`/lib/modules/<KREL>/modules.dep` 与真实 `.ko` `vermagic` 首字段。
   - 在 CI `verify` 阶段对真实产物副本执行 8 项语义反向测试（修改内容后刷新 `SHA256SUMS`，确保由语义规则而非哈希规则拦截），并将 `unittest` 的 stdout+stderr 一并写入 `tests.txt`。
3. **UFS 模型修正与首次开机防锁死加固**：
   - 重写 `tests/test_ufs_queue_depth.py`，忠实还原 `Osilvfe/linux@a8e20e37` 并区分 `ufshcd_lu_init` 入参与 SCSI midlayer 截断（6 项测试）。
   - 加固 `overlay/usr/local/sbin/caihong-firstboot-setup.sh`：支持非法用户名重试、密码连续 3 次失败自动 `userdel -r` 回滚防锁死、明示 TTY1 外接键盘要求，并新增 `tests/test_firstboot.py`（3 项测试）。
4. **独立于现有 Arch 的外部 USB 试用隔离门禁**：
   - 新增 `scripts/trial_usb_guard.py` 与 `scripts/trial-usb-select.sh`：基于 `sysfs` 物理总线拓扑识别 USB（绝不依赖 `/dev/sda` 命名前缀），强制唯一 UUID、根目录 `.caihong-ubuntu-trial-root` 标记、零回退（绝不回退 `PARTLABEL=userdata`）及 `/etc/fstab` / KDE automount 隔离审计。
   - 重写 `tests/test_trial_isolation.py` 在伪造 `sysfs/dev/marker` 树上直接调用生产 CLI（7 项测试）。
   - 本轮不交付宣称可直接安全试用的 trial boot 镜像，`INSTALL-ONLY-DO-NOT-BOOT/boot-userdata-v2.img` 仍严禁用于试用。

## 3. 本地验证结果（推送前）

- Shell 语法检查（`bash -n`）、YAML/JSON 校验、真实 DTS 固件审计：全部通过。
- 单元测试（`python3 -m unittest discover -s tests -v`）：**31/31 通过**（`test_firmware_import.py` 7 项、`test_firstboot.py` 3 项、`test_trial_isolation.py` 7 项、`test_ufs_queue_depth.py` 6 项、`test_verify_negative.py` 8 项）。

## 4. 在线编译与验包记录（待推送后回填）

- **目标修订分支**：`build/ubuntu-2604-kde-r2`（基于 `main` `d85e0a73ded35455a321ed5ab3de9d02b8b6572e`）
- **R2 提交 SHA**：`PENDING_PUSH`
- **R2 GitHub Actions 运行链接**：`PENDING_RUN`
- **R2 产物与验包结果**：`PENDING_VERIFICATION`

## 5. 本地仍缺失的设备专有输入（严禁上传公仓）

云端产物依然为 `DEV-INCOMPLETE`（`missing_required_count: 15`），其中 10 项为 `LOCAL_ONLY` 专有/板级文件（触控 `novatek/DT-novatek-nt36532.bin`、`adsp.mbn`/`adsp_dtb.mbn`、`cdsp.mbn`/`cdsp_dtb.mbn`、`vpu33_4v.mbn`、`gen70900_zap.mbn`、`awinic/caihong-aw88261-acf.bin`、`SM8650-MTP-tplg.bin`、`ath12k/WCN7850/hw2.0/board-2.bin`），另 5 项为 `linux-firmware` 可再分发文件（`gen70900_sqe.fw`、`gen70900_gmu.bin`、`amss.bin`、`m3.bin`、`hmtbtfw20.tlv`），以及 1 项可选单机校准文件 `awinic/caihong-aw88261-speaker-cal.bin`。需在本地离线使用 `scripts/local-firmware-import.sh` 导入并重打包。
