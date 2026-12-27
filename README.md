# 一加平板 Pro · DSP 分段安装

## 已显示 DSP READY 76 · 从这里安装

只适用于已运行本页下载脚本、缺少全部 76 个分段的 caihong。若尚未下载，请先看下方下载步骤。请保持供电稳定，先保存工作。以下命令沿用当前终端的代理设置。

复制整段执行。命令下载并验证 [install.py](install.py)，然后用 sudo 将本机缓存中的 76 个分段添加到 `/usr/lib/firmware/qcom/sm8650/Oneplus/caihong/`，留下回退标记。会核对机型、4 个原始文件和全部分段，拒绝覆盖。不会刷写启动分区、重建 initramfs、在线重启 DSP 或自动重启平板。

```bash
(
  set -e
  cd "$(mktemp -d)"
  curl -fL --retry 2 -o install.py https://raw.githubusercontent.com/1126188417/caihong-ubuntu-kde/dsp/install.py
  echo '0f95e49a10a0bda4be5e54879e53868717a7f03526ad33dc14b16177ffa37f6a  install.py' | sha256sum -c -
  sudo python3 -I install.py install "$HOME/caihong-dsp-ea7880"
)
```

出现 **DSP INSTALLED 76 | 80/80 verified** 或 **already verified** 后，保存文件，在 GNOME 菜单正常重启一次。若提示 STOP、摘要不符或其他错误，先不要重启，记录最后几行。不要强制断电。脚本只做过模拟测试，不能保证真机加载成功，手头没有恢复条件时可暂缓重启。

## 重启后 · 检查电池和处理器

```bash
grep -H . /sys/class/remoteproc/*/{name,state}
cat /sys/class/power_supply/qcom-battmgr-bat/{capacity,status}
```

电量以实际读数为准。若仍有错误，保留上方输出和以下日志。无需上传固件。

```bash
sudo dmesg | grep -Ei 'adsp|cdsp|battmgr|remoteproc' | tail -30
```

<details>
<summary>仅在需要撤销时使用，正常安装请跳过</summary>

仅在可打开终端时有效。回退检查标记和现存分段的摘要，只移除本工具安装的分段和标记。保留原始四个主文件与用户缓存。撤销不会立即卸载运行中的固件，正常重启后生效。

```bash
(
  set -e
  cd "$(mktemp -d)"
  curl -fL --retry 2 -o install.py https://raw.githubusercontent.com/1126188417/caihong-ubuntu-kde/dsp/install.py
  echo '0f95e49a10a0bda4be5e54879e53868717a7f03526ad33dc14b16177ffa37f6a  install.py' | sha256sum -c -
  sudo python3 -I install.py undo
)
```

</details>

---

# 一加平板 Pro · 下载并校验 DSP 分段

仅适用于 caihong。下载步骤无需 sudo 或重启。此仓库不含固件。可返回 [GNOME 分支](https://github.com/1126188417/caihong-ubuntu-kde/tree/feat/gnome-desktop) 查看构建说明。

## 第一步 · 按需设置代理

如果终端可以直连 GitHub，跳过这一步。使用 iPhone 热点共享时，请核对小火箭代理共享页面的地址和端口，按实际值修改下方示例。只对当前终端有效。

```bash
export https_proxy=http://172.20.10.1:1082
```

## 第二步 · 复制整段到同一终端

下面的命令会新建一个临时目录，下载 [dsp.py](./dsp.py)，校验 SHA256，匹配后运行。无需输入密码。不要加 sudo。

```bash
(
  set -e
  cd "$(mktemp -d)"
  curl -fL --retry 2 -o dsp.py https://raw.githubusercontent.com/1126188417/caihong-ubuntu-kde/dsp/dsp.py
  echo '528e63abfcb0f512ddb6f6b78e2a39e47eb8cba128cec42c5ea888f36ab59cdf  dsp.py' | sha256sum -c -
  python3 -I dsp.py
)
```

## 看最后一行

- `DSP READY 76` 表示本次缺少的 76 个分段已下载并校验，保存在 `~/caihong-dsp-ea7880`。缺少的数量可能不同。尚未安装，不能据此判断电量已恢复。
- `分段已齐全` 表示当前目录里的清单文件已匹配。
- 如遇 `STOP`、下载或校验失败，保留最后几行提示。下载中断可重跑第二步。不要跳过校验、覆盖系统文件或手动启动 DSP。

脚本检查机型及系统固件目录中已有文件的大小和 Git 对象 ID，版本不匹配即停止。仅向 [Osilvfe 固定版本](https://github.com/Osilvfe/caihong-linux-rootfs/tree/ea7880a94e92cba3b010a43058491cd3c744aa56/firmware/qcom/sm8650/Oneplus/caihong) 对应的 GitHub Raw 地址请求缺少的分段，全部分段约 47 MiB。不会上传平板文件、写入系统固件目录、刷写或重启。
