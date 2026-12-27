# 一加平板 Pro · 下载并校验 DSP 分段

仅适用于 caihong。此分支提供下载工具，未包含固件。保留原系统和当前桌面，不需要 sudo 或重启。可返回 [GNOME 分支](https://github.com/1126188417/caihong-ubuntu-kde/tree/feat/gnome-desktop) 查看构建说明。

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
