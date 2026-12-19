# 订阅端模块（2号成员负责）

本目录用于存放 **MQTT 实时订阅端与位置交互界面（基于 `PySide6`）** 代码。

- 通信 Topic 与 JSON Payload 请严格遵守 [MQTT通信协议规范.md](../Docs/MQTT通信协议规范.md)
- 协议常量、站点坐标与主题构造函数可直接复用 [common/protocol.py](../common/protocol.py)

## 2 号阶段交接：接收和连接层

- receiver.py 解码单项和 bundle，校验站点及单位；null 显示 --，新值不被旧帧或重复帧覆盖。无偏移时间按组内需求说明标记为 UTC，保留原始钟点；带 `Z` 或偏移量则按其明确的时间换算到 UTC。与 3 号入库端、4 号分析界面的时间轴保持一致。
- transport.py 支持 MQTT 3.1.1、独立 Client ID、iot/env/+/+ 和可配置 QoS（默认 1）；重连后重新订阅，收到成功 SUBACK 才显示已订阅。

```console
cd subscriber
python -B -m unittest -v
```

15 项本地通过：10 项协议/状态和 5 项 MQTT 回调替身。未接真实 Broker，未启动 Paho 或 Qt。在 Qt 中通过排队信号把消息和状态送回主线程，再调用 Dashboard。正式联调先对照一帧原始数据、站点位置和单位，再核断线重连及旧帧。历史回放与实时发送应区分轮次，不能靠断线重连自动抹掉看板读数。
