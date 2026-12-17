# 提交说明：RowViz 科研数据可视化 Skill

## 好任务

科研数据可视化不是“画张图”，而是一条从原始数据表到可投稿图件的链条：先确认数据口径（缺失值、异常值、重复记录如何处理），再判断统计口径，然后选择图表类型、决定编码方式（位置、长度、颜色、形状）、补上坐标轴单位/图例/误差线定义/色标范围，最后按目标刊例导出矢量或 300 dpi 位图。链条上任何一环出错，图看起来仍然“漂亮”，但结论可能已经被改变——把无序分类画成饼图、误差线不说清是 SD 还是 SEM、坐标轴截断基线、灰度打印下颜色不可辨、导出分辨率不足。本题要求做一个可被 Agent 调用的 Skill，在组织方固定的 3 个科研案例上，把原始数据真正做成图件并同时交付绘图代码与图注，而不是给一段“建议使用柱状图”的文字。做好这道题，意味着把“科研人员递来的一张原始表”变成可复核、可直接进入投稿或组会材料的图件。

## 好作品

### Skill 名称与入口

`SKILL.md` 是入口，名称为 `rowviz-scientific-visualization`。命令入口为 `run.py`（及 `run_case.py` 一键契约入口），核心库：

- `figures.py`：图表选型规则 + 8 类图（直方图/箱线/散点/条形/折线/ECDF/热图/Q-Q）的绘制场景 + 双后端构建与 manifest；
- `figurelib.py`：纯标准库 SVG 矢量后端 + Pillow PNG 300 dpi 后端，共享同一套绘图原语（色盲友好 Okabe-Ito 调色板、顺序色标、数值刻度算法）；
- `viz.py`：把分析结果转成图件规格、批渲染、写 `figure_manifest.json` 与 `figures_report.md`；
- `reconcile.py`：逐元素核对——把每张图声明的视觉元素（单位/n/刻度/四分位数/显著性星号/色标范围/分类水平/散点 OLS 系数/ECDF 系列/Q-Q 点数）由 `clean.csv` 重算并与 manifest 比较，写 `figure_verification.md` 与 `result.json.figure_verification`；
- `analysis.py`/`inference.py`：描述统计、相关、组间检验、两两事后检验（Welch / Mann-Whitney，Holm 校正）、OLS 回归（图件背后的数值依据）；
- `sources.py`：只读、显式字段映射的数据导入；
- `contract.py`：从 `/input/case.json` 读 `output_contract` 并把 `result.json` 映射到契约，`all_present` 实算。

### 关键流程与设计

1. **先读真实输入**：`run.py inspect` 给字段/类型/缺失/基数；图型与坐标范围由真实数据决定，不凭领域标签补造。
2. **图表选型有据**：连续变量→直方图+ECDF；分组连续→箱线图；双连续→散点+OLS；单类别→条形图（明确不用饼图）；有序序列→折线；矩阵→热图；正态性→Q-Q。每张图的 `rationale` 写明为什么。
3. **编码诚实**：位置/长度编码数值，不用面积/角度夸大；色盲友好调色板 + marker 形状双编码保证灰度可读；相关矩阵用发散色带（蓝=负/白=0/红=正）而非顺序色带；数值轴按真实 min/max 留边距，不截断基线。
4. **标注齐备**：轴标题带单位、刻度取整、图例映射（图例符号与图内 marker 一致）、误差线定义（Tukey 须 + 均值三角 + 空心圆离群）、色标范围、样本量 n 与图注全部落到 manifest 与报告；分组箱线图的两两显著性括号来自真实事后检验（Holm 校正），只有真实 p 值才画星号。
5. **双格式导出**：每图同时出可编辑 SVG 矢量图与 300 dpi / 3.5 in PNG；两后端渲染同一场景，逐元素一致。
6. **可复核**：`run.py verify` 从 `clean.csv` 重算统计、重渲染全部矢量图并逐字节对照，确认每张 PNG 存在且非空；`reconcile.py` 再对每张图逐元素回算核对（43/43 项通过）；`result.json` 保留 `case_id`、`status`、`figures`、`visualization`、`figure_verification`、`sources`、`uncertainty`、`artifacts` 与契约字段。

### 适用条件与边界

适合把结构化表格（CSV/TSV/JSON/JSONL）和只读 SQLite 数据做成发表级图件，含缺失/异常/重复的清洗口径记录。不负责实验设计、统计方法创新、论文写作或图像后期美化；不做动画/交互图；导出字体缺失时会回退并如实记录。详细限制见 `resources/METHODS_AND_LIMITS.md`。

## 好效果

### 本地验证（真实运行，非平台得分）

本机 Python 3.12.14、Pillow 12.3.0 环境，对 `example/measure.csv`（6 行合成数据，含一个 `NA` 和一组完全相同的映射后记录）跑完整流程：

- `run.py run example/plan_full.json out` 成功：`status=success`，生成 **9 张图**（每张图 SVG + 300 dpi PNG），包括直方图+ECDF、Q-Q、分组箱线图、散点+OLS、ECDF、相关热图。
- `run.py verify out` 逐字节通过：`verified` 等于产物数，重算统计/检验/回归一致，全部矢量图与报告重渲染逐字节一致，9 张 PNG 全部存在且非空。
- **逐元素核对**（`reconcile.py`）：9 张图共 22 个元素检查全部通过；在 Iris 固定案例适配器下，18 张图 **43/43 个元素检查全部通过**。
- **本地评测器**（`朱先生威能3` 的 local-eval-skill，challenge-9562cc8d）：**PASS，0 FAIL / 0 WARN，可测 56/56**（含运行期 R1/R2/R4/R5/R6/R7/R8）；自测 26/26 通过。
- `figure_manifest.json` 完整记录每图的类型、轴标题+单位、刻度、图例、误差线、色标范围、图注、数据来源、DPI 与 `element_checks`。

### 与基础 Agent 的差异

基础 Agent 通常直接写一段临时 matplotlib/office 脚本，产出的图难追溯、缺图注/单位/误差线定义、导出不足以投稿，且清洗口径无记录。本 Skill 把“真实输入→清洗→统计→选型→编码→标注→双格式导出→回算”封装成可复跑链，并用 `figure_manifest.json`/`figures_report.md`/`verify` 提供端到端可核验性。是否带来平台意义上的质量/效率增益，需由组织方在固定案例与白板上做“加载 vs 不加载”的公平对照；本提交不宣称已取得平台分数或增益。

### 已知限制

- PNG 后端依赖 Pillow；无 Pillow 时仍可用 SVG 矢量后端，并在结果中记录降级。
- 图型为常见科研图（分布/比较/相关/趋势/构成/正态性）；复杂布局（多面板拼图、双轴）需在 plan 中分图或用补充脚本。
- 逐图核对是数值/文本/结构级检查，不能替代人工对统计口径、分母与图形语义的最终判断。
