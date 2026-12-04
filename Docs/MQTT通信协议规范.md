# MQTT 通信协议规范（接口契约）

> 本文档为全组（1 号发布端、2 号订阅端、3 号数据处理与分析端）共同遵守的通信接口契约，冻结后各端即可并行开发。

---

## 一、MQTT Broker 连接约定

- **协议版本**：MQTT 3.1.1
- **默认端口**：`1883`
- **局域网监听配置**（Mosquitto 2.0+ 必填，否则跨机无法连接）：
  ```conf
  listener 1883 0.0.0.0
  allow_anonymous true
  ```
- **主机地址**：各端界面须支持用户输入 Broker IP 与端口（本机调试默认 `127.0.0.1:1883`，局域网演示填写运行 Mosquitto 主机的局域网 IP）。
- **防火墙要求**：运行 Broker 的主机需放行 **TCP 1883** 入站端口。

---

## 二、Topic 命名规范

### 1. 发布主题（Publisher）

| 主题格式 | 用途说明 |
| :--- | :--- |
| `iot/env/{station_id}/temperature` | 发布指定站点温度数据 |
| `iot/env/{station_id}/humidity` | 发布指定站点相对湿度数据 |
| `iot/env/{station_id}/pressure` | 发布指定站点气压数据 |
| `iot/env/{station_id}/bundle` | **（可选）**同时间戳三合一打包发布（同时包含温度、湿度、气压，便于 3 号直接对齐做多参数相关性分析） |

> 示例：`iot/env/station_01/temperature`

### 2. 推荐通配符订阅（Subscriber / Analysis）

| 订阅表达式 | 含义 |
| :--- | :--- |
| `iot/env/#` | 订阅所有站点的全部主题（含单指标与 `bundle`） |
| `iot/env/+/temperature` | 订阅所有站点的温度数据 |
| `iot/env/station_01/+` | 订阅 `station_01` 站点的所有指标 |

---

## 三、统一 JSON Payload 格式

所有消息均采用 **UTF-8 编码的 JSON 字符串**。

### 1. 单指标消息格式（对应 `temperature` / `humidity` / `pressure` 主题）

```json
{
  "station_id": "station_01",
  "location": { "name": "嘉定校区安楼", "lat": 31.2856, "lng": 121.2149 },
  "timestamp": "2014-02-13T06:00:00",
  "metric": "temperature",
  "value": 2.0,
  "unit": "℃"
}
```

#### 字段说明

| 字段 | 类型 | 必填 | 说明 |
| :--- | :--- | :--- | :--- |
| `station_id` | `string` | 是 | 传感器站点唯一标识，如 `"station_01"`（多站点模拟时对应不同点位） |
| `location` | `object` | 是 | 传感器位置信息对象，用于位置服务交互展示 |
| `location.name` | `string` | 是 | 位置名称描述，如 `"嘉定校区安楼"` |
| `location.lat` | `number` | 是 | 纬度（浮点数） |
| `location.lng` | `number` | 是 | 经度（浮点数） |
| `timestamp` | `string` | 是 | ISO-8601 时间戳，格式 `YYYY-MM-DDTHH:MM:SS` |
| `metric` | `string` | 是 | 指标名称，枚举值：`"temperature"` / `"humidity"` / `"pressure"` |
| `value` | `number \| null` | 是 | 数值（浮点数）；当原始数据为空且发布端启用“保留空值发送”模式时为 `null` |
| `unit` | `string` | 是 | 物理单位，分别对应 `"℃"`、`"RH"`、`"hPa"` |

### 2. 可选 `bundle` 组合消息格式（对应 `iot/env/{station_id}/bundle`）

当发布端启用三合一打包模式以辅助多参数对齐时，Payload 结构如下：

```json
{
  "station_id": "station_01",
  "location": { "name": "嘉定校区安楼", "lat": 31.2856, "lng": 121.2149 },
  "timestamp": "2014-02-13T06:00:00",
  "values": {
    "temperature": 2.0,
    "humidity": 91.0,
    "pressure": 990.0
  },
  "units": {
    "temperature": "℃",
    "humidity": "RH",
    "pressure": "hPa"
  }
}
```

---

## 四、QoS 与缺失值处理策略

1. **QoS 级别**：
   - 发布端、订阅端、分析端均应支持 **QoS 0 / 1 / 2** 配置，**推荐默认使用 `QoS 1`**（确保分析端入库时不丢包，又避免 QoS 2 过高握手开销）。
2. **缺失值（空字符串 `""`）处理策略**：
   - 原始文本中存在 `""` 缺失记录（如 `"2014-02-25T16:00:00": ""`）。
   - **发布端（1 号）**提供策略可选项：
     - **模式 A（跳过不发）**：检测到空字符串时跳过该条记录，不向外发送；
     - **模式 B（发送 `null`）**：将空字符串转换为 `"value": null` 照常发布，交由 **分析端（3 号）**在本地清洗与插补（如线性插值/前后均值填充）。
   - **兼容要求**：**订阅端（2 号）**与**分析端（3 号）**在解析 JSON 时均必须兼容 `value` 为 `null` 的情况（界面显示为 `--` 或 `N/A`，数据库与算法层做空值跳过或插补），严禁因收到 `null` 抛出异常。
