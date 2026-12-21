# 独立外部 USB 试用方案设计（与安装候选严格隔离）

## 设计原则
- 独立启动镜像、独立 initramfs、独立根镜像，与 `INSTALL-ONLY-DO-NOT-BOOT/boot-userdata-v2.img` 物理隔离。
- 严格通过 USB 总线 + 唯一文件系统 UUID + 根目录标记文件 `.caihong-ubuntu-trial` 三重校验挂载。
- 无外部 USB 介质、发现重复 UUID 或未见标记文件时，立即安全停止（halt/emergency），**绝不回退**至 `PARTLABEL=userdata` 或内部 `/dev/sda*`。
- 试用根文件系统禁用对内部 UFS 的自动挂载、swap 发现、fsck 及桌面磁盘自动挂载服务。

## 当前阻塞项（未生成标称安全的试用镜像）
- 尚未在真机确认 Type-C OTG 外接 USB 存储时的供电、Hub 枚举与同时连接键鼠的稳定性；
- 尚未验证 initramfs 内置 `dwc3-qcom` / `phy-qcom-qmp-usb` / `usb-storage` / `uas` 模块在 caihong 引导链中的实际加载行为。
- 依据任务书 5.2 条款：在无法证明硬件隔离前，**不发布标称安全的试用镜像**，仅保留设计与离线隔离单元测试（`tests/test_trial_isolation.py`）。
