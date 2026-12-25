# OnePlus Pad Pro（OPD2404 / caihong）15 项必需固件来源与可信摘要获取规范

> **隐私与合规红线**：严禁向本公开仓库、第三方网盘或任何 AI 模型上传设备专有固件、原机分区提取物、单机校准文件、设备序列号或私钥。所有私有固件核验与重打包仅在用户本地离线环境执行。

## 一、分类标准说明

- **`public_redistributable`（公开可分发，5 项）**：来自上游开源/可再分发固件包（如 Ubuntu 官方签名仓库 `linux-firmware` 或上游 `git.kernel.org/pub/scm/linux/kernel/git/firmware/linux-firmware.git`），可通过 GPG 签名的发行版 `Packages` / `dpkg` 校验和或带签名 Git Tag 独立核验。
- **`device_local_only`（仅限本机授权提取，10 项必需 + 2 项可选）**：由高通 / OnePlus / Awinic / Novatek 签名的板级专有二进制文件，不可在公开仓库再分发，须由设备所有者从其合法持有的 OPD2404 官方固件包或本机原始系统分区离线提取。
- **`origin_unconfirmed`（来源未确认）**：凡无法对应到上述带签名上游包或用户可追溯官方固件版本的文件均属于此状态。**单次对本机现存文件计算 SHA256 仅能标识“该副本的当前字节”，不能独立证明其真实来源**；在严格模式（`--strict` 与默认 `--repack-bundle`）下，未列入独立可信 `--hashes` 记录的文件一律返回 `PRESENT_UNVERIFIED_ORIGIN` 并以退出码 `2` 拒绝交付。

## 二、15 项必需固件来源明细（+ 2 项非必需项）

| # | Manifest ID | 相对路径（`/lib/firmware/...`） | 分类 | 可验证包来源 / 版本与可信摘要获取方式 |
|---:|---|---|---|---|
| 1 | `gpu-sqe` | `qcom/gen70900_sqe.fw` | `public_redistributable` | Ubuntu 26.04 `linux-firmware`（经 `ubuntu-keyring` GPG 签名的 `Release`/`Packages`）或上游 `linux-firmware` 签名标签；使用 `dpkg -S` + `sha256sum` 校验已签名 `.deb` 内文件 |
| 2 | `gpu-gmu` | `qcom/gmu_gen70900.bin` | `public_redistributable` | 同上（Ubuntu 26.04 `linux-firmware` / 上游 `linux-firmware` 签名标签） |
| 3 | `wifi-wcn7850-amss` | `ath12k/WCN7850/hw2.0/caihong/amss.bin` | `public_redistributable` | 同上（`linux-firmware` WCN7850 hw2.0；核对 `WHENCE` 与发布签名） |
| 4 | `wifi-wcn7850-m3` | `ath12k/WCN7850/hw2.0/caihong/m3.bin` | `public_redistributable` | 同上（`linux-firmware` WCN7850 hw2.0） |
| 5 | `bt-wcn7850` | `qca/hmtbtfw20.tlv` | `public_redistributable` | 同上（`linux-firmware` WCN7850 Bluetooth；需与配套 `hmtnv20.b*` 匹配） |
| 6 | `touch-novatek` | `novatek/DT-novatek-nt36532.bin` | `device_local_only` | 用户合法持有的 OPD2404 官方全量 OTA `payload.bin`（经官方 OTA 签名验证）或本机原始只读固件分区；核对提取来源版本号后写入本地 `trusted-firmware-hashes.json` |
| 7 | `adsp-mbn` | `qcom/sm8650/Oneplus/caihong/adsp.mbn` | `device_local_only` | OPD2404 官方签名 OTA / `modem` 或 `vendor_dlkm` 分区（含 Qualcomm ELF/MBN 签名段）；与 `adsp_dtb.mbn` 必须来自同一官方版本 |
| 8 | `adsp-dtb` | `qcom/sm8650/Oneplus/caihong/adsp_dtb.mbn` | `device_local_only` | 同上（`remoteproc_adsp` 第二个 `firmware-name` 条目，必须与 `adsp.mbn` 同源同版） |
| 9 | `cdsp-mbn` | `qcom/sm8650/Oneplus/caihong/cdsp.mbn` | `device_local_only` | OPD2404 官方签名 OTA（Qualcomm MBN 签名）；与 `cdsp_dtb.mbn` 同源同版 |
| 10 | `cdsp-dtb` | `qcom/sm8650/Oneplus/caihong/cdsp_dtb.mbn` | `device_local_only` | 同上（`remoteproc_cdsp` 第二个 `firmware-name` 条目） |
| 11 | `iris-vpu` | `qcom/sm8650/Oneplus/caihong/vpu33_4v.mbn` | `device_local_only` | OPD2404 官方签名 OTA（SM8650 Iris VPU33 签名 MBN） |
| 12 | `gpu-zap` | `qcom/sm8650/Oneplus/caihong/gen70900_zap.mbn` | `device_local_only` | OPD2404 官方签名 OTA（板级签名 Adreno 750 ZAP，不可用其他机型替换） |
| 13 | `audio-aw88261-acf` | `awinic/caihong-aw88261-acf.bin` | `device_local_only` | OPD2404 官方系统镜像（6 声道 AW88261 功放配置，严禁混用其他设备参数以免损坏扬声器） |
| 14 | `audio-tplg` | `qcom/sm8650/SM8650-MTP-tplg.bin` | `device_local_only` | 与 `caihong` AudioReach UCM 配套的 SM8650 音频拓扑文件（优先核对上游 `caihong` 社区发布记录或本机可工作 Arch 对应包版本） |
| 15 | `wifi-wcn7850-board2` | `ath12k/WCN7850/hw2.0/board-2.bin` | `device_local_only` | 必须包含 `variant=caihong` 条目（对应 DTS `firmware-name="caihong"`）；来源须核对官方固件或上游 `ath12k-firmware` 对应提交校验 |
| 可选 16 | `audio-aw88261-cal` | `awinic/caihong-aw88261-speaker-cal.bin` | `device_local_only` | **单机校准数据**（非必需启动项）；仅限本机使用，严禁复用他人设备文件或上传 |
| 可选 17 | `camera-icp` | `qcom/sm8650/CAMERA_ICP.mbn` | `device_local_only` | 继承自 `sm8650.dtsi` 的 `&camera_icp`（仅摄像头子系统需要，不影响桌面启动）；来源同 OPD2404 官方签名固件 |

## 三、退出码与严格模式契约（统一 CLI 与文档）

| 命令 | 缺少必需项 / `PRESENT_UNVERIFIED_ORIGIN` | 全部 15 项匹配可信 `--hashes` |
| --- | --- | --- |
| `firmware_tool.py --check --target <dir>`（只读清点） | 退出码 `0`（`strict_ready: false`，列出缺项/未核实项） | 退出码 `0`（`strict_ready: true`） |
| `firmware_tool.py --check --strict --target <dir>` | **退出码 `2`**（拒绝通过） | 退出码 `0`（`strict_ready: true`） |
| `firmware_tool.py --repack-bundle --bundle ... --source ... --out ...`（**默认严格，无需再传 `--strict`**） | **退出码 `2`**（拒绝生成交付包） | 退出码 `0`（生成新包并强制完成离线双验包与元数据值级核验） |
