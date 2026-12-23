# R9.1 · OnePlus Pad Pro 8 GB / Ubuntu 26.04 ARM64 + KDE

**2026-12-23 · 云端验证通过。设备试用仍受阻。**

[构建代码 a2038630a9](https://github.com/1126188417/caihong-ubuntu-kde/commit/a2038630a9beb81534e5b07bb33caf31a0031679) · [Actions #25](https://github.com/1126188417/caihong-ubuntu-kde/actions/runs/51234723964) · [ARM64 根系统与桌面测试](https://github.com/1126188417/caihong-ubuntu-kde/actions/runs/51234723964/job/158256883848) · [独立验包](https://github.com/1126188417/caihong-ubuntu-kde/actions/runs/51234723964/job/158260320214)

本轮在独立分支重新生成根文件系统。4 个作业成功，2 个内核编译作业因复用[已核验的 R3 内核](https://github.com/1126188417/caihong-ubuntu-kde/actions/runs/50947960403)跳过。预检与独立验包分别运行同一套 93 项测试。安装根和 USB 根的 ext4 离线检查均通过，7 项试用异常测试按预期被拦截。

## 从 R8 到 R9.1

- R8 串口已有登录提示，但系统总线崩溃，网络服务无法正常运行。[换用另一种虚拟 CPU](https://github.com/1126188417/caihong-ubuntu-kde/actions/runs/51229984976)仍能复现。[R9 #23](https://github.com/1126188417/caihong-ubuntu-kde/actions/runs/51231004039) 改用 dbus-broker 并增加服务检查，解决了这一测试环境中的启动失败。底层崩溃原因未确定。
- [登录环境检查](https://github.com/1126188417/caihong-ubuntu-kde/actions/runs/51231840255)发现 SDDM 的默认 Wayland 命令依赖未安装的 Weston。R9.1 明确指定已安装的 KWin，另补入 UPower。[#24](https://github.com/1126188417/caihong-ubuntu-kde/actions/runs/51233780321) 在 Git 预检期间被更新的工作流替代。后续构建限制网络等待时间并拆分测试日志，保留源版本和签名校验。
- ARM64 临时容器为每次测试创建独立用户，检查密码已设置、第二次执行不会重复建号。测试后销毁临时副本。虚拟输出使用软件渲染，实际运行 KWin、Breeze 登录主题测试进程和 Plasma 6.6.7，检查活动管理器与 KDE 门户响应。容器独立运行 dbus-daemon，虚拟机单独检验 systemd 启动的 dbus-broker。
- [无 DRM 目录](https://github.com/1126188417/caihong-ubuntu-kde/actions/runs/51232602182)与[只有空目录](https://github.com/1126188417/caihong-ubuntu-kde/actions/runs/51233007175)的对照分别列出 0 和 1 个会话。空目录只供隔离测试，不写入交付根系统。没有实际 GPU、输入事件、SDDM 密码登录或平板屏幕测试。

## 通用 ARM64 虚拟机

| 场景 | 秒 | 观察结果 |
|---|---:|---|
| 正确 USB 根与同总线键盘 | 133.73 | 枚举键盘，切根并看到串口登录提示，三项服务启动 |
| 缺少 USB | 39.36 | 停止，未切根 |
| 错误 UUID | 41.26 | 停止，未切根 |
| 两个 USB 的 UUID 重复 | 8.99 | 拒绝选择，未切根 |
| 延迟接入 USB | 18.77 | 切根并看到 systemd 接手 |

正常场景要求系统总线、NetworkManager 和 wpa_supplicant 均有启动证据。没有验证 Wi-Fi 连接。测试止于串口登录和服务证据，未确认 multi-user.target 达成。5 次模拟内置盘最终摘要相同，无法排除读取或短暂写入。

虚拟机用 6.8.0-31-generic 内核。日志显示缺少该内核的 zram 模块并等待设备超时。平板包使用 `7.3.0-caihong-candidate-g234219024fe5`，启动清单的 42 项加上 zram 等显式检查项，共涉及 103 个模块文件。文件存在无法证明设备上能正常加载，实际压缩交换空间、卡顿和内存压力表现待测。

## 早期启动与恢复

[R9.1 模块核对与模拟重打包](https://github.com/1126188417/caihong-ubuntu-kde/actions/runs/51235989146)用 debugfs 只读提取 #25 的 USB 根模块。zram 的 3 个模块和 qcom_q6v5_pas 的 6 个模块分别与候选内核包的 SHA256 一致。使用两份模拟固件在临时副本重打包，重新解包并比对后，用其中的 ARM64 modprobe --show-depends 成功解析 6 个模块。没有加载模块、执行模拟固件或发布这个临时镜像。

公开试用包仍未加入本机 ADSP 固件和相应的早期模块。USB 主机角色、VBUS、触控、Pogo、短按关屏及唤醒、蓝牙、音频、GPU 和 Arch 完整恢复均未验证。状态保持 `DEV-INCOMPLETE`、`hardware_test=NOT_TESTED`、`arch_restore=NOT_VERIFIED`、`device_write_authorized=false`。

在现有 Arch 上可用普通用户运行 `python3 -I caihong-r9-check.py`。脚本只按 15 条清单检查文件路径、类型、大小是否为零和压缩后缀，并读取机型、槽位、根设备匹配结果、模块可见性和当时的 Type-C 角色。只分享 R9 ARCH 摘要。文件存在不代表来源可信或固件适用。不要上传固件或个人备份。

## GitHub 制品

下表为 GitHub 归档摘要。独立验证报告 ZIP 已另行下载并核对 SHA256。主包和根系统采用 GitHub 返回值。产物仅供离线审计。

| 制品 | ID | 字节 | SHA256 |
|---|---|---:|---|
| [verify-report-PASSED](https://github.com/1126188417/caihong-ubuntu-kde/actions/runs/51234723964/artifacts/17622942941) | 17622942941 | 32368 | `497a0a79a1fe3fea1603907f38679ace6fdf8710a16fa84067df5d19b10a47c4` |
| [rootfs-base](https://github.com/1126188417/caihong-ubuntu-kde/actions/runs/51234723964/artifacts/17622016267) | 17622016267 | 927918381 | `50aa61dedc6dac81af2ba83a1f1b240d215032403ad5fc1fd2e6e544005aa71d` |
| [caihong-ubuntu-26.04-kde-DEV-INCOMPLETE](https://github.com/1126188417/caihong-ubuntu-kde/actions/runs/51234723964/artifacts/17621752881) | 17621752881 | 1974207218 | `42ad76c73eae622cbd00d26242fe0ff43a0ee583911e87fd90cbeb4161ccca8a` |
