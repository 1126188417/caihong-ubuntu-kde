# 独立技术审查报告（RESULT.md）

- **项目**：OnePlus Pad Pro 8GB（OPD2404 / caihong / SM8650）Ubuntu 26.04 ARM64 + KDE Plasma 6.6 云端构建工程
- **目标仓库**：`https://github.com/1126188417/caihong-ubuntu-kde`（目标开发分支：`build/ubuntu-2604-kde`，已创建）
- **生成日期**：2026-12-21
- **执行模式**：已完成 GitHub 权限核验与分支创建、上一轮压缩包缺项补齐、Ubuntu 26.04 (`resolute`) ARM64 软件源包名实测修正与上游提交在线核验；因浏览器端 Codespace 远程连接失败且后续网页上传触发策略拦截，当前交付已修复的完整归档 `caihong-ubuntu-kde-repo-v2.zip`，**未声称云端编译成功**。

---

## 1. 权限与环境核查结论

| 检查项 | 实际状态 | 说明 |
|---|---|---|
| GitHub 身份与仓库权限 | **已确认拥有者写入与 Actions 权限** | 登录账号 `1126188417`，已基于 `main` 创建 `build/ubuntu-2604-kde` 分支；注意仓库当前为 **Public（公开）**，如按任务书需设为私有请在 Settings 中修改 |
| 云端推送与 Actions 触发 | **待本地推送触发** | 临时 Codespace `zany parakeet` (`zany-parakeet-7gqpjq6qvhrv9x`) 网页端卡在 `Opening Remote...`，后续网页端文件上传触发策略拦截；建议在 `https://github.com/codespaces` 删除该临时 Codespace，并在本地终端推送 `caihong-ubuntu-kde-repo-v2.zip` |
| 平板实机写入/刷机/切槽 | **严格禁止且未执行** | 保留现有 Arch 系统，无任何一键覆盖脚本 |
| 离线语法、包名与单元测试 | **已执行并通过** | 补齐缺失的 7 个关键文件，实测校验 Ubuntu 26.04 `resolute` ARM64 72,375 个包并修正 2 个无效包名；全部 8 个脚本 `bash -n`、YAML/JSON 校验及 16 项单元测试通过 |
| 云端 GitHub Actions 实际运行 | **PENDING（待推送触发）** | 尚无 `run_url` 与 `head_sha` |

---

## 2. 本轮接续发现并提前修复的关键缺陷

1. **补齐上一轮压缩包（`caihong-ubuntu-kde-repo.zip`）遗漏的 7 个必需文件**（若直接推送将导致工作流无法触发或构建立即失败）：
   - `.github/workflows/build.yml`（全部 Action 固定至实测最新 40 位 Commit SHA、`permissions: contents: read`、`persist-credentials: false`、`FORCE_JAVASCRIPT_ACTIONS_TO_NODE24: 'true'`、`paths-ignore` 防状态更新递归触发）
   - `sources.lock`（完整锁定 `Gezeow/opd2404-ubuntu`、`Osilvfe/caihong-linux-rootfs`、`Osilvfe/linux`、`AOSP mkbootimg` 与历史分区边界常量）
   - `overlay/etc/systemd/system/caihong-firstboot.service`（被 `scripts/rootfs.sh` 软链引用的首次启动建用户服务）
   - `overlay/usr/local/bin/caihong-scale`（200%/225%/250% 缩放切换脚本）
   - `overlay/etc/xdg/kdeglobals`（Ubuntu 橙 `#E95420` + Yaru/Breeze 回退）
   - `overlay/etc/xdg/powermanagementprofilesrc`（短按电源键熄屏锁屏且保持后台运行，禁用未验证自动挂起）
   - `overlay/etc/sddm.conf.d/10-caihong-wayland.conf`（Wayland + Breeze 登录界面）
2. **提前修复 Ubuntu 26.04（`resolute`）ARM64 软件包名错误**（实测拉取 `ports.ubuntu.com/ubuntu-ports/dists/resolute/{main,universe}/binary-arm64/Packages.xz` 验证）：
   - `plasma-workspace-wayland` 在 `resolute` 中已不存在 → 修正为 `plasma-workspace`（配合 `kwin-wayland`）
   - `plasma-discover-backend-apt` 在 `resolute` 中已不存在 → 修正为 `packagekit`（配合 `plasma-discover`）
   - 补入 `sddm-theme-breeze`
3. **在线核验上游提交与固定哈希**：
   - `Osilvfe/linux` `bbe2bb2ede48c4a619e3646627f56f53b7117c5a`（`arch/arm64/boot/dts/qcom/sm8650.dtsi` UFS MCQ `msi-parent`）已确认
   - `Osilvfe/linux` `a8e20e37232839e8f8183c3b489cf58c86fb69d1`（`drivers/ufs/core/ufshcd.c` `bQueueDepth` 共享队列修复）已确认
   - `Osilvfe/linux` `f72045871c05766f2d675a92f6dd58cb77ff5ed9`（`drivers/ufs/core/ufshcd.c` `TASK SET FULL` 处理）已确认
   - AOSP `mkbootimg` 已固定至 `d2bb0af5ba6d3198a3e99529c97eda1be0b5a093`
   - GitHub Actions 40 位 SHA 全部实测解析：`actions/checkout@3d3c42e5...` (`v7.0.1`)、`actions/cache@55cc8345...` (`v6.1.0`)、`actions/upload-artifact@cf430e03...` (`v7.0.2`)、`actions/download-artifact@9000827c...` (`v8.0.2`)

---

## 3. 尚未验证项与审核重点

- **首次云端运行必查**：
  1. `Osilvfe/linux` 在 `bbe2bb2e` 上执行 `git cherry-pick -x a8e20e37` 是否干净合入；
  2. `ubuntu-24.04-arm` 原生 ARM64 runner 上 `mmdebstrap` 安装 `resolute` + Plasma 6.6 的实际依赖解析与镜像体积；
  3. 产物 `caihong-ubuntu-26.04-kde-DEV-INCOMPLETE` 在独立 `verify` job 中的 `unpack_bootimg`、`simg2img`、`e2fsck -fn` 全流程通过情况。
- **所有真机测试项保持 `NOT_TESTED`**，严禁在未完成离机 Arch 恢复演练前向用户提供刷机命令。
