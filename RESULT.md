# 独立技术审查报告（RESULT.md）

- **项目**：OnePlus Pad Pro 8GB（OPD2404 / caihong / SM8650）Ubuntu 26.04 ARM64 + KDE Plasma 6.6 云端构建工程
- **目标仓库与分支**：[`1126188417/caihong-ubuntu-kde`](https://github.com/1126188417/caihong-ubuntu-kde) / `build/ubuntu-2604-kde`
- **已验证提交（`head_sha`）**：`9f1593234d3fc6a69da478f3afe2cefc479fb704`
- **云端构建运行（`run_url`）**：[Actions Run #50739057338](https://github.com/1126188417/caihong-ubuntu-kde/actions/runs/50739057338)
- **更新日期**：2026-12-21
- **结论**：云端全链路构建与独立离线验包 **6/6 Jobs 全部通过（`success`）**，交付明确标注缺私有固件的候选包 `caihong-ubuntu-26.04-kde-DEV-INCOMPLETE`；所有真机实测与 Arch 恢复演练保持 `NOT_TESTED` / `NOT_VERIFIED`，未执行任何设备写入。

---

## 1. 云端 GitHub Actions 实测结果（Run #50739057338）

| Job 名称 | 运行器 | 耗时 | 实测结论 | 产出产物与大小 |
|---|---|---|---|---|
| `Preflight & Pin Verification` | `ubuntu-24.04` | 7s | **PASSED** | `preflight-report` (39,261 B，至 2027-01-04) |
| `RootFS Base (Ubuntu 26.04 ARM64 + KDE 6.6)` | `ubuntu-24.04-arm` | 2m 42s | **PASSED** | `rootfs-base` (751.41 MiB，至 2026-12-28) |
| `Kernel Control (bbe2bb2e)` | `ubuntu-24.04` | 46m 54s | **PASSED** | `kernel-control` (31.90 MiB，至 2026-12-28) |
| `Kernel Candidate (bbe2bb2e + a8e20e37)` | `ubuntu-24.04` | 47m 18s | **PASSED** | `kernel-candidate` (31.91 MiB，至 2026-12-28) |
| `Assemble Candidate Install Bundle` | `ubuntu-24.04` | 1m 53s | **PASSED** | `caihong-ubuntu-26.04-kde-DEV-INCOMPLETE` (774.37 MiB，至 2027-01-04) |
| `Independent Offline Verification` | `ubuntu-24.04` | 1m 15s | **PASSED** | `verify-report-PASSED` (1,106 B，至 2027-01-04) |

---

## 2. 本轮关键工程修复与验证证据

1. **补齐并加固仓库与工作流**：补齐上一轮归档缺失的 `.github/workflows/build.yml`、`sources.lock`、`caihong-firstboot.service`、`caihong-scale` 及 KDE/PowerDevil/SDDM 覆盖层；全部 Action 固定至最新 40 位 Commit SHA，最小权限 `contents: read`，`persist-credentials: false`。
2. **实测修正 Ubuntu 26.04（`resolute`）ARM64 包名**：核验 `ports.ubuntu.com` 官方索引（72,375 个包），将不存在的 `plasma-workspace-wayland` 与 `plasma-discover-backend-apt` 替换为 `plasma-workspace` 与 `packagekit`，并补入 `sddm-theme-breeze`，`rootfs-base` 首次云端运行即一次通过。
3. **双变体内核与 UFS 修复集成**：`kernel-control`（基线 `bbe2bb2e`，含 `sm8650.dtsi` UFS MCQ `msi-parent`）与 `kernel-candidate`（同基线干净 `git cherry-pick -x a8e20e37` `ufshcd_lu_init` 共享队列深度修复）均独立交叉编译成功，仅 `kernel-candidate` 进入候选安装包。
4. **独立离线验包闭环**：`verify` 在独立干净 Runner 重新拉取 `caihong-ubuntu-26.04-kde-DEV-INCOMPLETE`，完整通过 `SHA256SUMS`、`boot-userdata-v2.img` 解包（v2 头、4096 页、零 ramdisk、`root=PARTLABEL=userdata`、ARM64 Image、`oneplus,caihong` DTB）、`zstd -t`、`simg2img` 还原、容量边界校验、只读 `e2fsck -fn` 与全部 16 项单元/负向验证测试。

---

## 3. 已知限制与未验证项

- **私有固件缺失（`DEV-INCOMPLETE`）**：云端包不含私有高通固件，需在本机阶段通过 `scripts/local-firmware-import.sh`（只读核验）按清单补齐并重新校验。
- **仓库可见性说明**：当前仓库为 Public，使 751 MiB / 774 MiB 产物和 `ubuntu-24.04-arm` 得以在免费额度内顺利完成；若改回 Private，需注意私有免费账户 500 MB Actions 制品存储上限（需缩短中间产物保留期或清理中间产物）。
- **真机项目全部 `NOT_TESTED`**：UFS 真机稳定性、高通 GPU 渲染、120 Hz、短按熄屏保活、充电安全及独立返回原 Arch 路径均未在真机验证。
