# 项目进度状态（STATUS.md）

最后更新：2026-12-21

## 当前阶段

- **已完成（云端 6/6 Jobs 全绿通过）**：
  - GitHub Actions 运行：[Run #50739057338](https://github.com/1126188417/caihong-ubuntu-kde/actions/runs/50739057338)（分支 `build/ubuntu-2604-kde`，提交 `9f1593234d3fc6a69da478f3afe2cefc479fb704`），总耗时约 51 分钟，全部 6 个 Job 均以 `success` 完成：
    1. `Preflight & Pin Verification`（7s）：上游仓库、40 位 Action SHA、`resolute` 签名索引及 16 项单元测试通过；
    2. `RootFS Base (Ubuntu 26.04 ARM64 + KDE 6.6)`（2m 42s）：原生 `ubuntu-24.04-arm` 构建通过，产出 `rootfs-base`（751.41 MiB）；
    3. `Kernel Control (bbe2bb2e)`（46m 54s）：交叉编译通过，产出 `kernel-control`（31.90 MiB）；
    4. `Kernel Candidate (bbe2bb2e + a8e20e37)`（47m 18s）：干净合入 `a8e20e37` 并编译通过，产出 `kernel-candidate`（31.91 MiB）；
    5. `Assemble Candidate Install Bundle`（1m 53s）：组装通过，产出 `caihong-ubuntu-26.04-kde-DEV-INCOMPLETE`（774.37 MiB，保留至 `2027-01-04T06:45:52Z`）；
    6. `Independent Offline Verification`（1m 15s）：独立干净 Runner 重新拉取产物，完成 `SHA256SUMS`、`unpack_bootimg`、ARM64 Image、DTB `oneplus,caihong`、`zstd -t`、`simg2img`、只读 `e2fsck -fn` 及 16 项测试，上传 `verify-report-PASSED`（1,106 B）。
- **明确边界**：
  - 私有高通固件未纳入云端包（标记 `DEV-INCOMPLETE`）；
  - 全部真机验收项保持 `NOT_TESTED`，Arch 离机完整恢复演练保持 `NOT_VERIFIED`，未对平板执行任何写入、刷机或切槽操作。

## 状态快照（JSON）

```json
{
  "target": "caihong-8gb-ubuntu-26.04-arm64-kde",
  "run_url": "https://github.com/1126188417/caihong-ubuntu-kde/actions/runs/50739057338",
  "head_sha": "9f1593234d3fc6a69da478f3afe2cefc479fb704",
  "kernel_control": "PASSED",
  "kernel_candidate": "PASSED",
  "ufs_source_verified": true,
  "ufs_device_diagnosis": "UNKNOWN",
  "rootfs": "PASSED",
  "firmware": "DEV-INCOMPLETE",
  "install_bundle": "PASSED_DEV_INCOMPLETE",
  "offline_verification": "PASSED",
  "trial_isolation": "UNIT_TESTED_ONLY",
  "hardware_test": "NOT_TESTED",
  "arch_restore": "NOT_VERIFIED",
  "device_write_authorized": false,
  "artifacts": [
    {
      "name": "caihong-ubuntu-26.04-kde-DEV-INCOMPLETE",
      "size_bytes": 811981208,
      "expires_at": "2027-01-04T06:45:52Z"
    },
    {
      "name": "verify-report-PASSED",
      "size_bytes": 1106,
      "expires_at": "2027-01-04T06:47:31Z"
    },
    {
      "name": "preflight-report",
      "size_bytes": 39261,
      "expires_at": "2027-01-04T05:56:57Z"
    },
    {
      "name": "kernel-candidate",
      "size_bytes": 33455207,
      "expires_at": "2026-12-28T06:44:15Z"
    },
    {
      "name": "kernel-control",
      "size_bytes": 33450278,
      "expires_at": "2026-12-28T06:43:51Z"
    },
    {
      "name": "rootfs-base",
      "size_bytes": 787905703,
      "expires_at": "2026-12-28T05:59:26Z"
    }
  ],
  "blockers": [
    "Hardware verification and Arch off-device full backup/restore drill remain NOT_TESTED / NOT_VERIFIED; private Qualcomm firmware remains LOCAL_ONLY (DEV-INCOMPLETE)."
  ]
}
```

## 下一步续接指引

1. 将本轮更新的 `README.md`、`STATUS.md`、`RESULT.md` 提交至 `build/ubuntu-2604-kde`（受 `paths-ignore` 保护，不会重跑编译）；
2. 若需合入 `main`，在 GitHub 创建 PR 将 `build/ubuntu-2604-kde` 合并到 `main`；
3. 如用户决定进入真机试验阶段，先完成离机 Arch 恢复演练与私有固件本地核验，严禁直接刷写或用 `boot-userdata-v2.img` 试用。
