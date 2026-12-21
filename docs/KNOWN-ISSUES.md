# 已知限制与待实机验证项

1. **固件缺项（DEV-INCOMPLETE）**：高通私有固件（ADSP、CDSP、触屏等）不会上传至云端仓库，云端产物会自动标记为 `DEV-INCOMPLETE`，需在本地使用 `local-firmware-import.sh` 核对并按许可补齐。
2. **所有真机体验指标均为 `NOT_TESTED`**：云端构建和离线检查无法验证 Adreno GPU 硬件加速、UFS 长期稳定性、充电安全、120 Hz 刷新率及短按熄屏功耗。
3. **Node.js 20 弃用过渡**：工作流已设置 `FORCE_JAVASCRIPT_ACTIONS_TO_NODE24=true`；如 GitHub 后续强制要求升级 Action 版本，需同步更新 `.github/workflows/build.yml` 中固定的 40 位提交 SHA。
