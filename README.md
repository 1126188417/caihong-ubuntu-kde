# HW1.2.1 · Ubuntu caihong 只读诊断

仅一加平板 Pro 8+256。独立检查 sde 主备 GPT、蓝牙及校时。不修复分区，不设置启动成功标记。出现 STOP 时保留全部摘要，不重启。只在本地模拟测试过。

```bash
(
set -e
cd "$(mktemp -d)"
curl -fsSL --retry 2 -o inspect12.py https://raw.githubusercontent.com/1126188417/caihong-ubuntu-kde/hw121/inspect12.py
echo 'eab2f38b1aceeddfd07b266ab6edfc50939c459960b7c4932f9217e2ce7452a2  inspect12.py' | sha256sum -c -
sudo /usr/bin/python3 -I -B inspect12.py
)
```
