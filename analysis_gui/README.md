# 第 4 号：分析端可视化界面（`analysis_gui`）

对接第 3 号 `analysis/analysis_engine.py` 的 `SensorStore`，把存储与分析结果画成四页图表，
并提供图表/报表导出。三端共用 `common/theme.py` 的配色与字体，保证界面风格统一。

## 依赖

```powershell
python -m pip install -r analysis_gui/requirements.txt
```

## 运行

```powershell
# 仓库根目录
python -m analysis_gui --db sensor.sqlite3
```

`analysis/` 是 3 号分支上的模块。合并前可先临时取出（不改动其分支）：

```powershell
git checkout origin/member3/analysis-engine -- analysis/
```

或双击 `analysis_gui/start_analysis_gui.bat`（默认读取仓库根目录的 `sensor.sqlite3`）。
数据库由 3 号的订阅入库端生成：`python -m analysis.mqtt_ingest --db sensor.sqlite3`。

## 四个页面

| 页面 | 内容 | 依赖接口 |
| :--- | :--- | :--- |
| 历史趋势 | 原始观测 + 小时/日均值曲线 | `clean()` |
| 预测对比 | 预测曲线 vs 真实曲线、训练期拟合、残差、R²/RMSE/MAE | `forecast_rolling()` / `forecast()` |
| 相关性分析 | Pearson 热力图 + 指定指标对的散点与回归方程 | `correlation()` |
| 统计报表 | 总体统计表 + 分时段聚合表，可导出 CSV | `statistics()` |

左侧参数：监测站点、分析指标、起止时间、统计聚合（原始/小时/日）、预测窗口（天）、预测方式。
`F5` 或「刷新全部分析」重新计算；耗时计算在 `QThread` 中执行，界面不冻结。

## 导出

- 「导出当前图表 PNG」：按当前页导出 200 dpi 图（统计报表页不可用）。
- 「导出统计报表 CSV」：导出总体统计表，并附带 `<文件名>_分时段.csv`（UTF-8-BOM，Excel 直接打开不乱码）。

## 模块结构

```text
analysis_gui/
├── app.py            # 入口：python -m analysis_gui --db ...
├── data_source.py    # AnalysisGateway：包装 SensorStore，产出画图用的 dataclass；Task 线程
├── charts.py         # 三个 matplotlib 画布：TrendChart / ForecastChart / CorrelationChart
├── main_window.py    # 主窗口、参数面板、四页 Tab、导出逻辑
└── start_analysis_gui.bat
```

## 接口契约（与 3 号约定，已按其 README 对齐）

| 方法 | 返回值 |
| :--- | :--- |
| `sensors()` / `stations()` | 站点 ID 列表 / 含 name、lat、lng 的 DataFrame |
| `query(sensor_id, start, end)` | `sensor_id, timestamp, temperature, humidity, pressure` |
| `clean(sensor_id, start, end, freq)` | timestamp 为索引的三列 DataFrame |
| `statistics(sensor_id, start, end, freq)` | `summary` / `aggregate` / `observed_count` / `imputed_count` |
| `correlation(sensor_id, start, end, freq)` | `pearson` / `regressions` / `points` |
| `forecast_rolling(...)` | `prediction` / `metrics` / `model` / `horizon` |
| `forecast(...)` | 额外含 `training` 与 `validation_mae` |

## 已知限制

1. 协议时间不带时区，3 号按 UTC 标记；界面把用户输入的时间按**同一钟点**解释，与原始数据一致，
   不要当成北京时间换算。
2. 预测边界必须对齐整小时，界面会自动 `floor('h')`；训练期不足 8 个有效小时桶时该页显示报错文案。
3. `SensorStore` 位于 3 号分支 `member3/analysis-engine`，合并前本模块会提示「未找到 analysis 分析引擎」。
4. 界面只读数据库，不写库；订阅入库需 3 号的 `mqtt_ingest` 单独运行。
