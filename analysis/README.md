# 第 3 号：本地存储与分析预测引擎

使用 Python 3.10+、SQLite、paho-mqtt 2.x、NumPy、pandas，遵循仓库 [技术栈](../Docs/技术栈与项目约束.md) 和 [MQTT 协议](../Docs/MQTT通信协议规范.md)。本模块不包含第 4 号负责的 PySide6 GUI。

## 运行（仓库根目录）

```powershell
python -m pip install -r analysis/requirements.txt
python -m analysis.mqtt_ingest --host 127.0.0.1 --port 1883 --qos 1 --db sensor.sqlite3
```

默认订阅 `iot/env/#`，采用 MQTT 3.1.1，支持 QoS 0/1/2。支持正式单指标和 bundle JSON、null，校验 Topic、station_id、metric、unit 及 location。QoS 1/2 在入库成功后确认；写库失败时记录错误、不确认并断开。断线恢复取决于 Broker、QoS 与会话状态，不能保证跨进程崩溃绝对不丢包。不同分析进程须使用不同 `--client-id`。

## 给第 4 号的接口

订阅进程可以独立执行，也可以直接集成到 PySide6 GUI（耗时分析应在工作线程执行）：

```python
from analysis.analysis_engine import SensorStore
from analysis.mqtt_ingest import create_client

store = SensorStore('sensor.sqlite3')
client = create_client(store, qos=1)  # 若独立订阅进程已运行则无需另建客户端
client.connect_async('127.0.0.1', 1883, keepalive=60)
client.loop_start()
# 退出时：client.disconnect(); client.loop_stop()

ids = store.sensors()
locations = store.stations()
raw = store.query('station_01', '2014-02-13', '2014-02-20')
clean = store.clean('station_01', freq='h')
stat = store.statistics('station_01', freq='h')
corr = store.correlation('station_01', freq='h')
result = store.forecast('station_01', 'temperature', '2014-02-13', '2014-03-01', '2014-03-08')
```

示例 ID 和时段应换成实际记录。区间左闭右开；预测边界须对齐小时或日。协议时间不带时区，本模块暂按 UTC 标记无时区时间（保留原始钟点），明确带时区的输入统一转 UTC；需要与实际数据时区约定统一。NaN 表示缺测，不能显示为 0。

| 接口 | 返回值 |
| --- | --- |
| `sensors()` | 站点 ID 列表 |
| `stations()` | DataFrame：station_id/name/lat/lng |
| `query(sensor_id=None,start=None,end=None)` | DataFrame：sensor_id（即 station_id）、timestamp、temperature、humidity、pressure |
| `clean(sensor_id,start=None,end=None,freq=None)` | timestamp 为索引的三列 DataFrame；freq 可为 None/h/D |
| `statistics(sensor_id,start=None,end=None,freq='h')` | summary：count/mean/min/max/std；aggregate：参数×统计量；observed_count、imputed_count |
| `correlation(sensor_id,start=None,end=None,freq=None)` | pearson 相关矩阵、regressions（x,y）键对应 slope/intercept/r2/rmse/mae/n/n_observed、points 散点数据 |
| `forecast(sensor_id,field,train_start,train_end,test_end,freq='h')` | training：actual/fitted；prediction：actual/predicted；metrics：r2/rmse/mae/n_observed、model、validation_mae |
| `forecast_rolling(sensor_id,field,train_start,train_end,test_end,horizon=1)` | 小时级滚动预测；prediction：actual/predicted；metrics：r2/rmse/mae/n_observed、model、validation_mae、horizon |

## 数据库和算法

- readings 表主键为 `(sensor_id,timestamp)`，sensor_id 对应通信协议 station_id；单指标和 bundle 可在同一时间合并，先到的有效值保留，null 不覆盖有效数据，stations 表保存站点位置；WAL 支持并发读取。
- 分析只读取数据库，不直接分析原始数据文本。非数值或非有限值视作缺测。时间排序、内部缺失使用线性时间插补，首尾不外推；`clean(freq='h'/'D')` 对齐后可插补完全缺失的内部时段。温度℃、湿度RH（%）、气压hPa。
- 统计按现有记录清洗后汇总小时/日数据，提供有效观测和插补数量。Pearson 相关与成对最小二乘回归提供相关矩阵、回归公式及指标。
- 时序预测比较持久性、线性、二次、季节性朴素法、周期谐波及趋势+周期六类模型；仅将训练期最后约 20% 的实测观测用于 MAE 择优，在完整训练期重拟合，然后预测后续时段。测试数据不参与选择。至少需 8 个有效训练时间桶，R²、RMSE、MAE 只由测试中实际值计算；若实际值不存在则仍预测、指标返回 None。
- 对真实气象数据新增短期滚动预测：比较持久性、24 小时季节朴素法、滞后 1/2/3/6/12/24/48 小时自回归、带日周期的自回归。训练期内部留出末 20% 以同样的滚动步长择优；测试阶段参数固定，每个预测块仅使用预测起点之前已发生的观测，块内递推（不使用块内真值），预测曲线覆盖指定测试时段。该结果适用于持续接收观测的短期预测，不等同于在一个起点外推全部测试时段。

## 测试和离线演示

```powershell
python -m unittest analysis.test_analysis -v
python -m analysis.demo --out demo_run
```

演示使用正式协议生成两个模拟站点、21 天数据，先入库后再分析；前 14 天训练、后 7 天测试。生成样例 SQLite、原始/清洗/统计/相关/预测 CSV、summary.json。重复运行请选择新输出目录。自动测试包括正式 bundle、站点及单位校验、去重、缺失、预测与模拟 MQTT 回调。模拟结果不代表项目实测精度。

## 本机真实 MQTT 集成测试

连接已启动的 Mosquitto，或使用 Docker 在本机临时启动（仓库根目录）：

```powershell
$conf = (Resolve-Path 'broker/mosquitto.conf').Path
docker run --rm -d --name lot-member3-mqtt-test -p 127.0.0.1:18883:1883 --mount "type=bind,source=$conf,target=/mosquitto/config/mosquitto.conf,readonly" eclipse-mosquitto:2
python broker/test_pubsub.py --host 127.0.0.1 --port 18883
python -m analysis.mqtt_smoke_test --host 127.0.0.1 --port 18883
docker stop lot-member3-mqtt-test
```

已用官方 Mosquitto 2 镜像和 paho-mqtt 2.2.0 验证：Broker 连通性自检通过；真实 QoS 0/1/2 每级均接收 6 条消息并合并为 3 条 SQLite 记录，验证乱序、重复、null、bundle、位置和插补。本机测试未放开防火墙，不等于跨机器联调。

## 课程原始数据验证（独立测试）

启动本机 Broker 后，指定解压原始数据所在目录及一个全新数据库文件：

```powershell
python -m analysis.real_data_check --data-dir ../real-data --db ../real-course.sqlite3 --port 18883
```

验证三份源文件各 8,222 条数据；通过 MQTT QoS 1 发送 8,222 条 bundle 消息，再重新打开 SQLite 核对全部温湿气压数值及时间戳，逐项一致。缺失值分别 15、15、19 条，全部完成内部插补。2014-02-13 至 2014-06-01 用于训练（训练尾部留出验证），2014-06-02 至 2014-06-08 为测试周；1 小时滚动预测温度、湿度、气压的 R² 分别为 0.9641、0.9131、0.9933。固定起点 7 日外推效果较弱，不与滚动测试混淆。实际跨机发布端和 PySide6 GUI 联调仍待开展。
