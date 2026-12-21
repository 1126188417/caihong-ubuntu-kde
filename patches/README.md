# 补丁管理与顺序说明

本目录用于存放经受控审核的内核回移补丁及冲突记录。

## 应用顺序（由 `scripts/kernel.sh` 严格执行，禁止 `|| true` 静默跳过）

1. **基线检查**：固定 `Osilvfe/linux` 提交 `bbe2bb2ede48c4a619e3646627f56f53b7117c5a`（含 `sm8650.dtsi` 的 UFS `msi-parent` 变更）。
2. **仅 `candidate` 变体**：
   - 检查 `a8e20e37232839e8f8183c3b489cf58c86fb69d1`（`ufshcd_lu_init` 共享队列深度修复）是否已为基线祖先；若否，执行 `git cherry-pick -x`，有冲突时立即失败并记录。
   - 检查 `f72045871c05766f2d675a92f6dd58cb77ff5ed9`（`TASK SET FULL` 处理）是否已存在等效逻辑，避免重复移植。
3. **Gezeow 板级补丁核查（control 与 candidate 保持一致）**：
   - `0001-sc8547-lock-order.patch`：检查是否已合入；如适用且无损过热/过流/充电保护，则同步应用并记录。
   - `0002-iris-decode-order.patch`：检查是否已合入；如适用则同步应用并记录。
   - Pogo 地址实验补丁：**默认关闭**。
