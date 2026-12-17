# RowViz — 科研数据可视化 Skill（Publication-grade scientific figures）

> 面向「科研数据分析：给出结果，也保留计算依据」赛题中**科研数据可视化**方向的 Agent Skill：
> 把原始科研数据做成**可复核、可投稿**的图件，同时交付绘图代码、图注与逐图清单。

## 它解决什么真实问题

科研数据可视化不是“画张图”，而是一条从原始数据表到可投稿图件的链条：确认数据口径（缺失/异常/重复如何处置）→ 判断统计口径 → **选择图表类型** → **决定编码方式**（位置/长度/颜色/形状）→ **补上坐标轴单位、图例、误差线定义、色标范围、图注** → **按目标刊例导出矢量/300 dpi 位图**。链条上任何一环出错，图看起来仍“漂亮”，但结论可能已被改变。

RowViz 把这条链封装成可重复运行、逐元素可核对的流程。

## 30 秒上手

```bash
# 一键：读 /input/case.json 的 output_contract，自动选图、出图、映射契约
python run_case.py --case /input/case.json --out /app/output

# 精细：先看字段，再写 plan，跑分析+出图+回算核对
python run.py inspect data.csv
python run.py run plan.json out_dir
python run.py verify out_dir

# 用自带合成示例体验完整流程
python run.py run example/plan_full.json demo-output
python run.py verify demo-output
```

## 核心能力

- **智能选型**：连续→直方图+ECDF；分组连续→箱线；双连续→散点+OLS；单类别→计数条形；有序→折线；矩阵→热图；正态性→Q-Q。每张图都有 `rationale`。
- **诚实编码**：位置/长度编码数值；Okabe-Ito 色盲友好调色板 + marker 形状双编码（灰度可辨）；相关矩阵用发散色带（蓝=负/白=0/红=正）并标注 -1..+1，量级用顺序色带。
- **标注齐全**：轴标题带单位、刻度取整、图例映射（符号与图内一致）、误差线定义（Tukey 须 + 均值三角）、色标范围、样本量 n、图注全部落入 `figure_manifest.json`。
- **显著性有据**：分组箱线图的两两显著性括号来自真实事后检验（Welch/Mann-Whitney，Holm 校正），只有真实 p 值才画星号，并记录检验名与阈值。
- **双格式导出**：每张图同时出**可编辑 SVG 矢量图**与 **300 dpi / 3.5 in PNG**；两后端渲染同一场景，逐元素一致。
- **可复核**：`run.py verify` 从 `clean.csv` 重算统计、重渲染全部矢量图并逐字节对照，确认每张 PNG 存在且非空；`reconcile.py` 对每张图声明的视觉元素逐项回算（单位/n/刻度/四分位数/星号/色标/OLS 系数/ECDF 系列/Q-Q 点数），结果写进 `figure_verification.md` 与 `result.json.figure_verification`。

## 目录

```
SKILL.md                  入口（YAML frontmatter + 使用说明）
run.py                    命令行入口（inspect / run / verify / schema / profile）
run_case.py               一键契约入口（读 case.json → 出图 → 映射 output_contract）
figures.py                图表选型 + 8 类图场景 + 双后端构建 + manifest
figurelib.py              SVG/PNG 双后端绘图原语（调色板、刻度、色带）
viz.py                    分析结果 → 图件规格 → 批渲染 → figure_manifest / figures_report
reconcile.py              逐元素与源数据核对（每张图声明的视觉元素回算比较）
analysis.py / inference.py  描述统计 / 相关 / 组间检验 / 两两事后检验（Holm）/ OLS
sources.py                只读、显式字段映射的数据导入
contract.py               从 case 读 output_contract，all_present 实算
example/                  自包含合成示例（measure.csv + plan）
resources/                plan 参考、方法边界、benchmark（朴素 vs RowViz）
references/REFERENCES.md  图表选型/编码/标注/导出规范与常见误用
tests/                    test_core.py（统计）+ test_figures.py（图件双后端与清单）
```

## 依赖

- Python 3.10+（核心与 SVG 仅标准库）
- Pillow ≥9（PNG 300 dpi 后端；环境已预装）
- 可选 SciPy（仅检验假设诊断；缺失时如实降级记录）
- 无网络、无外部数据请求

## 边界

不负责实验设计、统计方法创新、论文写作或图像后期美化；不做交互/动画图、多面板拼图拼接。若数据无法支撑某图型（全常量/样本过少/类别过多），该图记为 `failed` 并给原因，整体 `status` 降为 `partial`，绝不生成假图。详见 `resources/METHODS_AND_LIMITS.md`。

## 自测

```bash
python -m unittest tests.test_core tests.test_figures -v
```

`resources/benchmark.py` 在同一数据上并排跑「朴素做法（NA 当 0、保留重复、饼图、无标注、72 dpi）」与 RowViz，把差异写入 `resources/benchmark_baseline.json`——这是本地可复现证据，不是平台分数。
