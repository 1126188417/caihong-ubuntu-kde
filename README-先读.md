# 先读：安全警告与产物说明（OnePlus Pad Pro 8GB）

## 严禁直接用 `INSTALL-ONLY-DO-NOT-BOOT/boot-userdata-v2.img` 试用 Ubuntu！

- 该文件内核命令行包含 `root=PARTLABEL=userdata rw`。
- 即使只用 `fastboot boot` 临时启动，它也会以**可读写（rw）**方式挂载平板内部 `userdata` 分区，可能直接启动或改写您现有的 Arch Linux 系统，且缺少与 Arch 匹配的内核模块。
- **本轮构建未执行任何真机测试，不授权对平板进行刷写、切槽或分区修改。**

## 产物清单

- `INSTALL-ONLY-DO-NOT-BOOT/boot-userdata-v2.img`：未来单系统安装专用 Android boot v2 镜像（严禁当前试跑）。
- `ubuntu-caihong-arm64.ext4.sparse.img.zst`：zstd 压缩的 Android sparse 格式 ext4 根镜像。
- `SHA256SUMS`：各产物独立校验值。
- `manifest.json`、`sources.lock`、`packages.tsv`、`firmware-status.json`：构建溯源与固件缺项清单。
- `local-firmware-import.sh`：离线检查本地固件目录的脚本（默认只读检查，不联网，不写块设备）。

## 本地验包方法

```bash
sha256sum -c SHA256SUMS
zstd -t ubuntu-caihong-arm64.ext4.sparse.img.zst
```
