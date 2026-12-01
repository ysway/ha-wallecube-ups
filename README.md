# UPS Wali for Home Assistant

Home Assistant 自定义集成，用于在同一设备页监控瓦力 UPS。支持 USB HID、Network UPS Tools（NUT）、Bluetooth LE（BLE）和瓦力云。遥测按 **USB → NUT → BLE → 云端** 顺序逐字段取值。具体可用来源取决于型号、固件和连接方式。

> 本项目非瓦力官方产品。USB HID 和 BLE 使用本地协议，固件更新可能改变设备行为。首次部署后请逐项核对实体数值和断电状态，再用于关机或告警自动化。

## 来源与许可

本项目基于瀚思彼岸用户 `yg2366355538` 分享的 UPS Wali，按原帖允许转载的条件发布并标明出处。沿用集成域 `ups_snmp_ha`、设备标识和传感器 ID，以兼容现有配置。转载许可的范围见原帖。 [瀚思彼岸原帖](https://bbs.hassbian.com/thread-30442-1-1.html)

蓝牙遥测参考 zuyan9 的 WalleCube BLE 协议。发行包中的图标和标志来自该项目，适用随附的 `LICENSE.wallecube-ble` 中记录的 0BSD 许可。 [蓝牙项目](https://github.com/zuyan9/ha-wallecube-ble)

## 数据源与优先级

字段逐项回退，不要求四种来源同时配置。高优先级来源缺少某字段或暂时不可用时，继续使用下一个来源；所有来源都没有有效值时，实体显示未知或不可用，不会伪造读数。

| 顺序 | 来源 | 连接方式 | 适用说明 |
| --- | --- | --- | --- |
| 1 | USB HID | HA 主机直连 UPS | 本地轮询；需要把 HID 设备映射进 HA 容器。识别时使用 Linux 物理 USB 端口。 |
| 2 | NUT | HA 连接到 NUT 服务 | 可使用已有 NUT 主机，也可在其他主机运行 NUT。填写服务地址、端口和 UPS 名称。 |
| 3 | BLE | HA Bluetooth 或 ESPHome Bluetooth Proxy | 本地连接，需要 HA 蓝牙覆盖 UPS。填写 BLE 地址。设备通常只允许一个蓝牙客户端同时连接。 |
| 4 | 瓦力云端 | API URL 和访问令牌 | 远程回退及字段补充；依赖 UPS 联网、云服务和有效令牌。 |

云端实时遥测可以补充距上报不超过 120 秒的数据。本地来源可用时，云端补充请求至少间隔 60 秒。云端限流会按服务端要求延后重试。BLE 取得一条通知后断开，连接尝试至少间隔 30 秒。

云端已配置时，累计用电量沿用云端计数器，避免不同计数器切换时干扰 Recorder 的累计统计。纯本地条目可使用蓝牙提供的累计电量。

## Installation

Home Assistant Marketplace 用户可以打开仓库并安装 **UPS Wali**。按钮使用 My Home Assistant 跳转到你的实例。 [自定义仓库说明](https://www.home-assistant.io/integrations/marketplace/#custom-repositories)

[![在 Marketplace 打开 UPS Wali 仓库](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=ysway&repository=ha-wallecube-ups&category=integration)

已安装 HACS 时，也可以按集成类型添加此自定义仓库，再下载最新版。

[![将 UPS Wali 仓库添加到 HACS](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=ysway&repository=ha-wallecube-ups&category=integration)

手动安装时，将发行包中的 `custom_components/ups_snmp_ha` 放入 HA 配置目录。由 3.0.0 或更早的手动安装升级时，先将旧的 `custom_components/ups_wali` 移到 `custom_components` 之外备份，再安装 3.1.0 并重启。现有配置条目通过域 `ups_snmp_ha` 继续加载。

### 添加集成

安装后，按下面的按钮，或在 **设置 → 设备与服务 → 添加集成** 中搜索 **UPS Wali**。也可以打开已安装条目的配置选项。

[![在 Home Assistant 中添加 UPS Wali 集成](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=ups_snmp_ha)

可输入瓦力云 API 地址和令牌发现设备。令牌留空时进入本地设置，可配置 USB、NUT 或 BLE。云端条目也可以在选项中追加本地来源。轮询周期为 5–3600 秒，新配置默认 30 秒。

## 配置各来源

在 **设置 → 设备与服务 → UPS Wali → 配置** 打开集成选项。可配置字段为 `usb_port`、`nut_host`、`nut_port`（默认 `3493`）、`nut_ups`（默认 `ups`）和 `ble_address`。云端设备可在选项中追加一种或多种本地来源。选项可组合启用，集成按字段优先级融合；不需要的来源留空。

当前后端从来源读取并映射的字段如下；驱动未提供或数据不合法的字段会继续回退：

| 来源 | 已映射字段（可能因设备或驱动缺项） |
| --- | --- |
| USB W150 | 电池容量、电池电压、剩余时间、输入/输出电压与电流、由电压和电流计算的功率、市电/充电/放电/过载标志 |
| NUT | `battery.charge`、`battery.runtime`、`battery.voltage`、`battery.temperature`、输入/输出电压与电流、输入/输出功率、`ups.status` 与充电状态 |
| BLE | 电池容量、电压、电流、剩余时间、温度、循环次数、累计耗电、单体电压、输入/输出电压与电流、功率及设备状态标志 |
| 云端 | 设备信息和云端日志提供的有效遥测字段，包括云端提供的健康度、单体电压及其他附加测量 |

### USB HID

1. 将 UPS 连接到运行 HA 的 Linux 主机。
2. 在 Compose 中给 HA 服务添加只读设备目录绑定挂载。

   ```yaml
   services:
     homeassistant:
       volumes:
         - "/dev:/dev:ro"
   ```

   将该条目合并到现有的 `homeassistant.volumes`，再用 Compose 重建 HA 容器。读取设备还需要宿主机节点和容器的设备访问权限。
3. 在集成选项的 USB 端口中填写 `auto`。每次轮询都会检查容器可见的 hidraw 节点。只有一个未被手动绑定的兼容 UPS 时，才会选择它。插拔后会在下次轮询重新识别。若有多个候选设备，填写对应的物理端口（例如 `1-1.4`）。只有一个集成条目可以使用 `auto`。

USB 读取目前只解码已验证的 W150 HID 描述符和 Feature 报告布局。代码识别物理端口上的 UPS 接口 0，跳过接口 1 的键盘设备。无候选或匹配不唯一时，集成会回退到已配置的其他来源。USB 成功读取后，可在“遥测数据源”的 `usb_port` 属性查看识别到的物理端口。

### NUT

NUT 服务可以运行在 HA 主机，也可以运行在另一台可由 HA 访问的主机上。在 NUT 服务端先确认 UPS 已由驱动正常识别，并记下服务地址、监听端口和 UPS 名称；NUT 默认端口为 `3493`，UPS 名称默认 `ups`。在 HA 集成选项填写 NUT 主机、端口和 UPS 名称。网络防火墙应仅允许可信的 HA 客户端访问 NUT 服务。

若 NUT 服务通过 USB HID 驱动连接同一台 UPS，同时启用本集成 USB 后端，两个程序可能竞争同一 USB 设备或读取接口。建议先单独确认 NUT 驱动能稳定工作；若出现读取错误，改用一个拥有 USB 的 NUT 服务作为本地数据来源，或停用其中一个直接访问该设备的后端。不要假定同一 HID 接口可被多个进程可靠共享。

### BLE

HA Bluetooth 需能够看到 UPS 的可连接广播：可使用 HA 主机的蓝牙适配器，或部署覆盖 UPS 所在位置的 ESPHome Bluetooth Proxy。确认 WalleCube BLE 集成能发现设备，并记录其 BLE 地址；在 UPS Wali 选项中配置该地址。上游 BLE 项目列出 W150 和 W180 支持，并提示 W180 支持尚未在实机验证；本集成对 BLE 实体的实际读取能力也应按你的设备和固件逐项核验。本项目开发环境尚未连接可用的 NUT 服务或本机 Bluetooth 适配器，NUT/BLE 的实机兼容情况需要在用户环境验证。

UPS 的 BLE 连接可能是单客户端连接。HA 连接期间，厂商手机应用可能暂时无法连接；需要使用手机应用时，先停止或禁用 BLE 连接，再重新连接。蓝牙覆盖和代理状态也会影响可用性。

### 瓦力云端

添加集成时输入 API URL 和访问令牌，并选择云端设备。默认 API URL 由集成预填。令牌属于敏感凭据，不要贴入公开日志、截图或问题报告。若只打算使用本地来源，可不启用云端；没有本地来源值时相应实体会显示未知。

## 实体与自动化

集成把实体放在同一 UPS 设备下，包含电池容量、电压、剩余时间，输入和输出电压、电流、功率，市电、充电、放电和过载状态，以及云端提供的设备信息和可选诊断实体。部分指标仅由特定来源提供；某个设备未提供的字段不会因此自动创建有效测量值。

市电状态适合用于断电自动化：先在实际断开市电的条件下确认实体确实变为断电状态，再设置通知或关机动作。还应测试恢复市电时的状态变化。UPS 剩余时间是设备估算值，不应替代实际负载下的关机时限测量。

集成的“遥测数据源”诊断实体显示当前主要来源，`field_sources` 属性列出各字段的实际来源，`usb_fields` 属性列出当前由 USB 提供的字段。多来源场景下可用这些属性检查回退是否符合预期。Recorder 负责保存 Home Assistant 历史数据；记录频率受轮询间隔和 Recorder 配置影响。

## 维护与故障排查

- **USB 不可用：**检查物理端口配置、主机 `/dev` 节点、Compose 设备映射和容器重建状态；重新插拔后确认端口及节点变化。仅支持已核验的 HID 报告布局。
- **NUT 不可用：**确认 UPS 名称、服务地址和端口，检查 NUT 服务状态、防火墙以及 HA 到服务端的网络连通性。若 USB 也直连同一 UPS，排查驱动访问冲突。
- **BLE 不可用：**确认 Bluetooth/代理在线、设备在覆盖范围、地址正确，并检查是否已有手机应用或其他客户端占用连接。
- **云端数据缺失：**确认令牌有效、设备在线且最近有上报；重新认证令牌。过期上报不会作为有效实时回退。
- **数值或状态异常：**检查该字段的当前来源和型号/固件支持情况；不要仅凭实体存在推定读数已被实机验证。

更新前备份 Home Assistant 配置。升级后检查集成是否成功加载、来源诊断和关键字段是否合理，并在停电模拟或安全的实机条件下验证自动化。问题报告请提供 HA 版本、UPS 型号及固件、集成版本、启用的数据源和脱敏后的相关日志；请移除访问令牌、账号信息和完整设备标识。

## 参考资料

- [原始集成讨论：瀚思彼岸](https://bbs.hassbian.com/thread-30442-1-1.html)
- [WalleCube BLE 集成与协议说明](https://github.com/zuyan9/ha-wallecube-ble)
- [Home Assistant NUT 集成](https://www.home-assistant.io/integrations/nut/)
- [Linux hidraw 文档](https://docs.kernel.org/hid/hidraw.html)
- [NUT OpenUPS HID 驱动](https://github.com/networkupstools/nut/blob/master/drivers/openups-hid.c)
