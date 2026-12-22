# R8 Enhanced · Ubuntu 26.04 ARM64 + KDE

**2026-12-23 · 离线构建与 USB 切根验证通过，桌面和真机试用仍受阻。** 目标设备为 OnePlus Pad Pro（caihong / SM8650，8 GB + 256 GB）。本轮未连接设备。保留 Arch 和现有槽位，不运行镜像或刷机脚本。

## 可复核的结果

[代码 0bb5ff39e1df09472e816f48395cd69b15fa8271](https://github.com/1126188417/caihong-ubuntu-kde/commit/0bb5ff39e1df09472e816f48395cd69b15fa8271) · [Actions #22](https://github.com/1126188417/caihong-ubuntu-kde/actions/runs/51118100198) · [独立验证日志](https://github.com/1126188417/caihong-ubuntu-kde/actions/runs/51118100198/job/157862891550)

4 个作业成功，2 个内核构建作业按设计跳过。预检和验包阶段分别通过同一套 88 项测试。严格离线验证返回 STRICT_DELIVERY_PASSED。安装根与 USB 根的 ext4 审计均通过，zram 配置存在，未验证运行时表现。

- [内核来源 R3](https://github.com/1126188417/caihong-ubuntu-kde/actions/runs/50947960403) 的 control 制品为 17503201756，candidate 为 17504181017。核对了输入、制品记录、下载后内部校验和与版本。候选内核为 7.3.0-caihong-candidate-g234219024fe5。
- [新构建的根系统](https://github.com/1126188417/caihong-ubuntu-kde/actions/runs/51118100198/job/157857396679) 实装 plasma-desktop 4:6.6.7-0ubuntu0.1、plasma-discover 6.6.7-0ubuntu0.2、powerdevil 4:6.6.7-0ubuntu0.1、bluez 5.85-4ubuntu0.5、packagekit 1.3.4-3ubuntu1.2、apt 3.2.2ubuntu0.1、fcitx5 5.1.19-1。生成 zh_CN.utf8，apt-cache 找到 jq:arm64。未验证 Discover 图形安装或输入法切换。
- [组装日志](https://github.com/1126188417/caihong-ubuntu-kde/actions/runs/51118100198/job/157859847956) 与验证报告分别记录打包与独立解包。下表 SHA256 对应 GitHub 制品归档。验证报告 ZIP 已下载并独立核对摘要，主包与根系统列出 GitHub 返回值。

| 制品 | ID | 字节 | SHA256 |
|---|---|---:|---|
| [verify-report-PASSED](https://github.com/1126188417/caihong-ubuntu-kde/actions/runs/51118100198/artifacts/17574071235) | 17574071235 | 26183 | `80c5d6776d4557242fdcd04933216913104872e93d9a13286d30aa5589962431` |
| caihong-ubuntu-26.04-kde-DEV-INCOMPLETE | 17572807371 | 1962858117 | `17e6d6c2c1118780f45bf89fc2cf8f96b03d07ca300d8ec40d14178dad511d4c` |
| rootfs-base | 17572871389 | 921632517 | `bdeb9f973173e52af2bd5a4a2a4476f7f56f72804c7b9acbef8edb0483982f56` |

GitHub 记录的到期日期为 2027-01-05 UTC（主包与验证报告）及 2026-12-29 UTC（根系统）。包内试用 boot 的 SHA256 为 `25f7a18ab85fdc59c143cb15473c2a809057b40bb080e7f2b16132953d394dbf`，与归档摘要分开使用。

## 五个隔离虚拟机场景

依据 qemu-vm-switch-root.json。虚拟机采用通用 6.8.0-31-generic ARM64 内核、虚拟 xHCI 和文件模拟磁盘。五组测试中模拟内置盘前后摘要相同，不能排除读取或临时写入。

| 场景 | 秒 | 实际结果 |
|---|---:|---|
| 正确 USB 盘 | 145.39 | PID 1 切根后看到 systemd 和串口 login 提示，同总线虚拟键盘被枚举，未测试按键 |
| 无 USB | 49.76 | USB_NOT_FOUND，未切根 |
| UUID 错误 | 52.53 | USB_NOT_FOUND，未切根 |
| 重复 UUID | 14.13 | ISOLATION_REJECTED，未切根 |
| 延迟接入 | 22.90 | QMP 热插拔后完成切根，看到 systemd |

## 必须保留的阻塞项

1. **用户空间**　正例的 serial_tail_lines 出现 dbus.service 反复启动失败和 wpa_supplicant.service 失败。串口见到 ttyAMA0 登录提示即结束采集，reached_multi_user_target 为 false。未证明服务随后恢复，也不能据此断定平板的无线硬件有故障。首启建号在 tty1，未实测建号、SDDM、Plasma、桌面响应或短按电源键。下次应获取服务退出状态及 journal，区分 VM 内核模块与根系统问题，单独验证服务健康、用户创建和桌面。不得仅用串口提示作为成功条件。
2. **平板早期启动**　trial-candidate-verify.json 的 kernel_early_boot_config.usb_c_bootstrap_analysis 明确显示 CONFIG_QCOM_Q6V5_PAS=m，公开 initramfs 未预置 qcom_q6v5_pas、adsp.mbn 和 adsp_dtb.mbn。存在根挂载前依赖 USB 主机供电与 ADSP 的循环风险。需独立验证本地合规固件、模块依赖和真机角色切换，禁止上传私有文件。
3. **功能边界**　保留系统 BlueZ，未证明原装蓝牙键盘可用。自动亮度实验默认关闭，仅验证模拟输入。Toolbox 与深度休眠改动未进入默认包。内存压力、UFS 稳定性、音频、触控、无线和关屏体验均待实测。
4. **恢复**　引导分区备份不覆盖原系统根和个人数据。DEV-INCOMPLETE，hardware_test=NOT_TESTED，trial_boot_hardware_test=NOT_TESTED，arch_restore=NOT_VERIFIED，device_write_authorized=false。

## 修复记录

R7 #19 在 VM 步骤取消。没有堆栈能唯一证明原始超时原因。R8 改用非阻塞串口读取并增加分片、无换行与超时测试。审核修正了安装镜像文件名、双根审计器随包交付、zram 开关、键盘证据与制品来源。R8 #20 暴露 apt-cache 缺失，#21 查询成功但清理时丢失样本，#22 修正证据保存路径后通过。
