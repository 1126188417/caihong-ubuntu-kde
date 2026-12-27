# HW1.2 · 校时与启动槽只读检查

仅适合已进入 Ubuntu 的一加平板 Pro caihong 8+256。不要为了测试而重启。此检查不会设置成功位，也不切换启动槽。

```bash
(
set -e
cd "$(mktemp -d)"
curl -fsSL --retry 2 -o check.py https://raw.githubusercontent.com/1126188417/caihong-ubuntu-kde/hw12/check.py
echo '24ebe7d66a75fb18583824190a33c6d6cdf48af013d495a33ac9ad4d569a8f45  check.py' | sha256sum -c -
sudo /usr/bin/python3 -I -B check.py
)
```

检查 Chrony、RTC、目录所有权，读取 sde 的 GPT 主备表及 boot_a 和 boot_b 头部和部分镜像。校验 CRC、分区名和布局。只输出摘要。标志位解释依据 [qbootctl](https://github.com/linux-msm/qbootctl/blob/39a6e6daaf029fb0a083777679a15ea2c18f72de/gpt-utils.h)。active 仅表示活动槽。kernel_string 仅表示找到内核版本文本，压缩内核可能无法检出。任何单个字段都不足以证明当前运行槽。STOP 时保留输出，不写盘。硬件尚未验证。
