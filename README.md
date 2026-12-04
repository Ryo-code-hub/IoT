# 《物联网应用基础》期末项目 —— 某区域温度/湿度/气压数据发布订阅及分析处理系统

远程仓库：<https://github.com/Ryo-code-hub/LoT>

## 项目文档

- [技术栈与项目约束](Docs/技术栈与项目约束.md)
- [MQTT 通信协议规范](Docs/MQTT通信协议规范.md)

## 技术栈

`Python 3` + `Mosquitto` + `paho-mqtt` + **`PySide6`**（三端统一 GUI 框架）+ `SQLite` + `Matplotlib / PyQtGraph` + `PyInstaller`

## 四人分工概览

| 成员 | 角色定位 | 对应架构模块 | 主要职责 |
| :--- | :--- | :--- | :--- |
| **1号（组长）** | Broker 部署 + 发布端开发 + 联调打包 | `MQTT Broker` / `MQTT Publisher` | 制定 Topic 与 JSON 通信规范；部署 Mosquitto；实现数据解析与基于 `PySide6` 的发布端 GUI；组织局域网多机联调与最终打包提交。 |
| **2号** | 实时订阅端与位置交互开发 | `MQTT Subscriber` | 实现 MQTT 实时订阅客户端、基于 `PySide6` 的订阅端 GUI（实时看板、阈值告警）以及传感器位置交互界面。 |
| **3号** | 本地存储与数据分析预测引擎 | `Data Process & Analysis`（后端与算法） | 实现订阅入库与本地持久化存储、数据清洗插补、温湿气压相关性分析及时间序列预测与曲线拟合模型。 |
| **4号** | 分析端可视化界面 + 全套文档统筹 | `Data Process & Analysis`（可视化 GUI）+ 文档 | 对接存储与算法接口开发基于 `PySide6` 的可视化图表 GUI，统筹需求、设计与软件说明文档及答辩演示流程。 |
