# 订阅端模块（2号成员负责）

本目录用于存放 **MQTT 实时订阅端与位置交互界面（基于 `PySide6`）** 代码。

- 通信 Topic 与 JSON Payload 请严格遵守 [MQTT通信协议规范.md](../Docs/MQTT通信协议规范.md)
- 协议常量、站点坐标与主题构造函数可直接复用 [common/protocol.py](../common/protocol.py)
