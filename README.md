# 一加平板 Pro · Ubuntu GNOME 内置音频临时测试

仅适用于 caihong、SM8650-MTP、已运行 ADSP 且目前只有虚拟输出的系统。先停止音乐、视频、通话，断开耳机，关闭可能使用麦克风的应用。保持网络可访问 GitHub Raw。在桌面终端用普通用户执行，不要加 sudo。

```bash
(
 set -e
 cd "$(mktemp -d)"
 curl -fLsS --retry 2 -o audio.py https://raw.githubusercontent.com/1126188417/caihong-ubuntu-kde/audio/audio.py
 echo '1fb94403871c39a29bcbc46f02efea30abb1ffb9ee5a18eeaab215bceb6e1508  audio.py' | sha256sum -c -
 python3 -I audio.py
)
```

输出 AUDIO TRIAL READY 后，到设置 → 声音，确认已选内置扬声器，从低音量点一次测试。录音输入可通过说话观察电平条。听到异常立即停止。请保留 ALSA、STOP 或 READY 结果。

## 撤销测试

```bash
rm -f "$XDG_RUNTIME_DIR/systemd/user/wireplumber.service.d/95-caihong-trial.conf"
systemctl --user daemon-reload && systemctl --user restart wireplumber
```

重启系统也会清除本次临时覆盖。撤销范围为 UCM 配置和服务重载，音量、混音器和 WirePlumber 记忆的偏好可能保留。无输出时脚本会尝试自动撤销。若中途终端被关闭请执行上面两行。

## 工作方式

临时复制 UCM 到用户运行目录，校验 [上游两份配置](https://github.com/Osilvfe/caihong-linux-rootfs/tree/29f192c32fbde4774d870e6bba011828c76d5d8b/rootfs/archlinuxarm/usr/share/alsa/ucm2) 的 SHA256、26 个控件名及六路功放量程。测试版将功放启用值从 360 降为 240，检测到唯一 ALSA 输出后设置其音量为 10%。会短暂重启用户音频会话管理器，不主动播放或录音。仅做了离线模拟，未实机验证。不会改系统 UCM、蓝牙固件或分区。
