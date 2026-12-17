# 自测与复现（tests/）

本目录是 RowViz 的自测套件，用来在提交前证明数值核心、清洗口径、契约适配、图件双后端一致性和复现检查确实按文档工作。它不是对科学结论或图件美观的外部同行评审。

## 运行

```bash
# 在 Skill 根目录（含 run.py 的那一层）运行
python -m unittest tests.test_core tests.test_figures -v
```

核心统计仅用 Python 标准库（`unittest`）；图件 PNG 后端需 Pillow。全部通过时退出码为 0。

## 覆盖的内容

### tests/test_core.py（统计与契约核心）

| 测试类 | 断言的真实行为 |
|---|---|
| `TestTailProbabilities` | t / F / χ² 尾概率与 t 临界值对上标准分布表（如 t=2.228,df=10 → p≈0.05） |
| `TestDescriptives` | n、缺失计数、均值、中位数、线性插值 Q1/Q3；单值不可估 SD |
| `TestGroupTest` | Welch t 的均值差、t 值、Cohen d 与手算一致；ANOVA 的 df 与 eta² |
| `TestOLS` | 精确直线 y=3+2x 恢复出截距 3、斜率 2、R²=1；共线设计被拒绝而非给出假解 |
| `TestPrepare` | 默认不删除重复；`dedup=true` 缺少 `dedup_reason` 时直接报错 |
| `TestContractAdapter` | 无法计算/无证据的契约字段写为缺失（`all_present=false`），绝不硬编码为 true |
| `TestEndToEndVerify` | 真实跑 `run.py run` 再 `verify`；篡改报告后 `verify` 必须失败 |

### tests/test_figures.py（图件引擎与清单）

| 测试类 | 断言的真实行为 |
|---|---|
| `TestFigureKinds` | hist/qq/box/scatter/bar/ecdf/heatmap 七类图都能真实构建，返回含 SVG/PNG 路径与 DPI 的 manifest |
| `TestDualBackendConsistency` | PNG 的 dpi 元数据等于请求值（300）；PNG 有实际绘制的墨迹（非空白）；SVG 是合法 `<svg>` XML |
| `TestManifestCompleteness` | `render_figures` 写 `figure_manifest.json` 与 `figures_report.md`，每图记录类型/轴/图例/误差线/色标/选型理由与导出路径 |

## 这些测试说明什么、不说明什么

- **说明**：内置统计代码在已知算例上给出的数字是对的；清洗与契约适配不静默造假；图件双后端描述同一场景、导出分辨率正确；`verify` 能发现被手改的报告或矢量图。
- **不说明**：不证明平台固定案例上的实际表现或得分；不替代对真实数据的目视核查；SciPy 缺失时的诊断分支不在此覆盖（工具会如实记录 `scipy_available: false`）。

如某次改动改动了数值口径或图件规格，请同步更新这里的断言，而不是删除断言。
