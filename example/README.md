# 示例：RowViz 最小调用（出图 + 清单）

本目录提供一个自包含的合成示例，演示 RowViz 从数据到发表级图件的最小调用流程。**示例结果仅演示接口，不是正式案例表现或平台得分。**

## 数据

`measure.csv`（6 行合成数据）：

- 列：`lot`（批次 A/B）、`reading`（读数，含一个 `NA`）、`elapsed`（耗时）
- 含一组完全相同的映射后记录（行 2/3，`A,4,2`）

## 调用

```bash
cd example
python ../../submission_viz/run.py run plan_full.json demo-output
python ../../submission_viz/run.py verify demo-output
python ../../submission_viz/run.py inspect measure.csv   # 只看字段与类型
```

## 预期产物

- `demo-output/fig_01_hist_signal.{svg,png}` 直方图 + ECDF（signal 列分布）
- `demo-output/fig_02_qq_signal.{svg,png}` 正态 Q-Q 图
- `demo-output/fig_05_box_signal_by_batch.{svg,png}` signal 按 batch 分组箱线图
- `demo-output/fig_07_scatter_signal_vs_time.{svg,png}` signal~time 散点 + OLS 趋势线
- `demo-output/fig_09_heatmap_correlations.{svg,png}` 数值列相关热图
- `demo-output/figure_manifest.json` 逐图清单（类型/轴/刻度/图例/误差线/色标/图注/DPI）
- `demo-output/figures_report.md` 内嵌 PNG 预览的图表交付报告
- `demo-output/result.json` 面向合同的机器可读主结果（含 `figures` 与 `visualization`）
- 分析类：`stats.json` / `checks.json` / `correlations.json` / `report.md` / `clean.csv` 等

## 图件要素（示例）

- 每张图同时输出**可编辑 SVG 矢量图**与 **300 dpi PNG**（3.5 in 单栏宽）。
- 轴标题带单位（`signal (mV)`、`time (s)`）；刻度取整；图例给出颜色/形状映射。
- 箱线图用 Tukey 须（1.5×IQR）+ 均值三角；散点叠加 OLS 拟合并在图内标注 R²。
- 相关热图使用 -1..+1 顺序色标并标注范围。
- 清洗口径（缺失不填补、重复只检测不删除）记录在 `changes.json` / `quality.json`。
