# Caihong HW1.1 · Ubuntu GNOME 26.04

已在 HW1 看到 bt OK 的用户请跳过 bt 安装，仅在正常重启后使用 btcheck。\n\n仅供 OnePlus Pad Pro caihong，当前用户的 GNOME Wayland 桌面终端。未实机验证。各项可独立进行。不要用 sudo 启动整个脚本。不改引导、分区、输入法或充电参数。

## 1. 字体与脚本

安装字体后彻底退出浏览器再打开。检查 ✅ ✔ ✓ 🔴 🟠 🟡 🟢 。若字形列表完整但 Chrome 仍显示方框，对比 GNOME 文本编辑器。不要清空个人字体目录。

```bash
sudo apt install fonts-noto-color-emoji fonts-noto-core && fc-cache -f
```

在空目录或本轮专用目录中下载。两个文件必须都显示 OK，任何失败都先停下。

```bash
(
set -e
mkdir -p ~/caihong-hw11
cd ~/caihong-hw11
base=https://raw.githubusercontent.com/1126188417/caihong-ubuntu-kde/hw11
for f in tablet.py audio.py; do
  curl -fsSL --retry 2 "$base/$f" -o "$f"
done
echo 'b47263668654a003ec0de6728194b120c27aa7999885275229ab8a477ea8fc36  tablet.py
5f4d18dbaf27c92d25b8cce472b450b1619a17be9fed72746d47812d21b90f98  audio.py' | sha256sum -c -
python3 -I tablet.py fonts
)
```

## 2. 锁屏与电源键

保存工作，确认知道密码、键盘可以解锁。先执行下面的五秒锁屏测试，自动请求亮屏，解锁仍需本人操作。黑屏超过十秒可按空格。若不能正常解锁，停止，不试实体键。

```bash
cd ~/caihong-hw11 && python3 -I tablet.py lock
```

只有上一步锁定和唤醒都正常时，才选择下面的一次性实体键测试。先保存工作。命令临时阻止常规关机和睡眠，不能保证拦截所有关机来源。若终端提示先确认，再等 READY。30 秒内轻按一次，黑屏后等三秒再轻按一次，不要长按。第二次未检测到时约 15 秒请求亮屏。脚本只读取本次 logind 的短按事件，不读取键盘输入。监听结束后不常驻。若提示未检测到或系统异常，不要反复按。

```bash
cd ~/caihong-hw11 && systemd-inhibit --who=caihong-key-test --what=shutdown:sleep --mode=block python3 -I tablet.py key
```

## 3. 临时音频

关闭所有音视频和通话，拔掉耳机，保持平板与耳朵的距离。确认后加载临时 UCM 并播放四秒 520 Hz 正弦音，设输出 30%，功放启用值 240/360。异常时 Ctrl+C。记录 pcm1p 的状态、播放路由和是否听到声音。不会录音。上游配置来源为 [Osilvfe](https://github.com/Osilvfe/caihong-linux-rootfs/tree/29f192c32fbde4774d870e6bba011828c76d5d8b/rootfs/archlinuxarm/usr/share/alsa/ucm2)。

```bash
cd ~/caihong-hw11 && python3 -I tablet.py audio
```

撤销临时配置，音量和混音器偏好可能保留。重启也会清除临时配置。

```bash
cd ~/caihong-hw11 && python3 -I audio.py undo
```

## 4. WCN7850 蓝牙

确认本次内核仍报告 WCN7850 缺 hmtnv20.bin 后，下载 [Osilvfe 固定版本文件](https://github.com/Osilvfe/caihong-linux-rootfs/blob/29f192c32fbde4774d870e6bba011828c76d5d8b/firmware/qca/hmtnv20.bin)。仅在用户确认后，以管理员权限核验并新增 /usr/lib/firmware/qca/hmtnv20.bin，拒绝覆盖同名文件。保留家目录安装记录。可能改变地址、需重新配对或使蓝牙不可用。不会重启或修改 initramfs。建议先完成其他测试。

```bash
cd ~/caihong-hw11 && python3 -I tablet.py bt
```

仅在显示 bt OK 后，保存工作并通过桌面菜单正常重启。再运行检查并用设置尝试连接耳机。

```bash
cd ~/caihong-hw11 && python3 -I tablet.py btcheck
```

如需撤销，下面的命令只删除与本轮记录及摘要相符的文件。随后正常重启。

```bash
cd ~/caihong-hw11 && python3 -I tablet.py undo-bt
```
