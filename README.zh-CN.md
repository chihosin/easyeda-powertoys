# ![EasyEDA PowerToys](docs/images/logo-horizontal.svg)

**让嘉立创 EDA 专业版（EasyEDA Pro）的 PCB 设计与检查自动化。** 你可以用 Python、命令行或 AI 编程助手追踪信号、规划布局、检查布线，还可以直接从 `.eprj3` 工程导出 Gerber 文件。

[English](README.md) · [一键安装](#一键安装) · [快速上手](#快速上手) · [配置助手](docs/GettingStarted.md#use-with-a-coding-agent) · [文档](docs/README.md)

## 一键安装

[最新稳定版 v0.5.4](https://github.com/chihosin/easyeda-powertoys/releases/tag/v0.5.4) 将独立的 Python 3.12 环境、SDK、Cruncher、KiTherm 和 openEMS 适配器安装到用户目录下的 `~/.local`。已通过脚本安装 v0.5.0 / v0.5.1 / v0.5.2 / v0.5.3 的用户可直接运行 `easyeda-powertoys upgrade`。

[Stable / Main](docs/GettingStarted.md#stable-and-main) · `easyeda-powertoys upgrade --channel main` · `easyeda-powertoys upgrade --channel stable`

**Linux 和 macOS**

```sh
curl -fsSL https://github.com/chihosin/easyeda-powertoys/releases/latest/download/install.sh | sh
export PATH="$HOME/.local/bin:$PATH"
easyeda-powertoys doctor --install
```

**Windows x64 · PowerShell 5.1 或 7**

```powershell
irm https://github.com/chihosin/easyeda-powertoys/releases/latest/download/install.ps1 | iex
easyeda-powertoys doctor --install
```

要在后续终端会话中使用这些命令，请按[安装指南](docs/GettingStarted.md#managed-installation)设置用户 PATH。

- **使用 AI 助手** · 运行 `easyeda-powertoys skill install`，然后在 Codex 或其他支持 `~/.agents/skills` 的助手中新开会话。
- **使用专业版或射频仿真** · [配置客户端和求解器](docs/GettingStarted.md#optional-native-tools)后，运行 `easyeda-powertoys doctor --all` 检查。Windows 需先单独安装这两个原生工具。
- **热分析** · 安装脚本包含 KiTherm 求解依赖。Linux ARM64 目前只支持模型转换，暂不支持网格求解。

## 快速上手

用刚安装的工具生成 **Orbit** 双层测试板。只需下载一个示例脚本，无需安装嘉立创 EDA 专业版。

[Stable / Main](docs/GettingStarted.md#stable-and-main) · `easyeda-powertoys upgrade --channel main` · `easyeda-powertoys upgrade --channel stable`

**Linux 和 macOS**

```sh
OUT="$(mktemp -d)"
curl -fsSL https://raw.githubusercontent.com/chihosin/easyeda-powertoys/v0.5.4/examples/orbit.py -o "$OUT/orbit.py"
easyeda-powertoys python "$OUT/orbit.py" "$OUT/orbit"
echo "$OUT/orbit"
```

**Windows PowerShell**

```powershell
$OUT = Join-Path $env:TEMP ([guid]::NewGuid().ToString())
New-Item -ItemType Directory -Path $OUT | Out-Null
Invoke-WebRequest -UseBasicParsing https://raw.githubusercontent.com/chihosin/easyeda-powertoys/v0.5.4/examples/orbit.py -OutFile "$OUT\orbit.py"
easyeda-powertoys python "$OUT\orbit.py" "$OUT\orbit"
Write-Output "$OUT\orbit"
```

打开终端最后输出的目录，用浏览器查看 **board.svg**（板面）和 **copper.svg**（铜层）。脚本会检查 73 个焊盘、152 段走线和 33 个过孔。正常情况下，短路、网络断开和悬空线端的数量都应为 0。

接下来可以[生成交互式 3D 预览、导出生产文件并运行热仿真](docs/Orbit.md)。已有自己的工程？可以直接[离线检查已保存的 PCB](docs/GettingStarted.md#inspect-a-board-without-opening-the-editor)。

![Simcom A7680C Shield 四层 LTE 扩展板，板上有 A7680C 模组、USB-C 接口、SIM 卡座、天线和 Arduino 加长排母](docs/images/a7680c-shield-hero.png)

[**Simcom A7680C Shield**](docs/Simcom-A7680C-Shield.md) · [布线与铺铜](#布线与铺铜) · [射频与 USB](#射频与-usb) · [热分析](#热分析)

## 如何用在自己的工程上？

| 任务 | 从这里开始 |
| --- | --- |
| 追踪信号 | [从原理图网络找到 PCB 上对应的焊盘](examples/README.md#trace-schematic-terminals-to-board-pads) |
| 调整布局 | [导入常用设计规则](examples/README.md#reuse-layout-rules-before-placement)，锁定位置固定的器件，再[预览布线和铺铜](docs/NativeDesign.md) |
| 评审设计 | [生成图纸和装配表](packages/easyeda_cruncher/README.md)，或[查看 3D 模型](docs/SOLID.md) |
| 准备投板 | [导出并核对 Gerber 和钻孔文件](docs/Fabrication.md) |
| 检查传输线 | 使用实验性的 [openEMS 适配器](packages/easyeda_openems/README.md) 计算 S 参数、分析差分对并离线查看场图 |
| 排查发热点 | [设置器件功耗并运行 KiTherm 热仿真](packages/easyeda_kitherm/README.md) |

离线工具读取的是上次保存到磁盘的工程。需要在嘉立创 EDA 专业版中修改设计、重新铺铜或运行设计规则检查（DRC）时，请使用新建的 **HALF_OFFLINE** 工程副本。投板前请先了解[各项检查的适用范围](docs/GettingStarted.md#native-operation-limits)。

## 布线与铺铜

Simcom A7680C Shield 是一块四层 LTE 扩展板。设计从两张原理图和既定的机械约束开始，用 PowerToys 完成器件布局、41 个网络的布线和重新铺铜后的连通性检查。

左图是顶层，黄色为射频馈线。右图从板底观察，蓝色为 USB 差分对。两图中橙色的大片铜区分别承担 VBAT 和 5 V 供电。

![Simcom A7680C Shield 顶层和底层铜箔分布，展示天线净空区、射频馈线、USB 差分对和电源铺铜](docs/images/a7680c-shield-routing.png)

STATUS 网络上有一处 45° 分支通过了编辑器的 DRC。PowerToys 检查走线中心线的夹角时发现了它。[查看这处锐角的修正前后对比](docs/Simcom-A7680C-Shield.md#a-junction-that-passed-drc)。

## 射频与 USB

沿着图中亮线，可以从模组的射频引脚一路找到匹配网络。实验性的 [openEMS 适配器](packages/easyeda_openems/README.md)读取已保存的铜箔和叠层数据，展示不同频率下的电场分布。

![Simcom A7680C Shield 顶层铜箔上方 0.4 mm 的电场分布，900 MHz、1.8 GHz 和 2.6 GHz 共用同一相对色标](docs/images/a7680c-shield-field.png)

本次仿真将天线焊盘留空。[查看射频馈线与 USB 四端口结果](docs/Simcom-A7680C-Shield.md#rf-feed-and-usb)，或用[参考传输线示例](packages/easyeda_openems/README.md#try-a-reference-line)在本地试跑。

## 热分析

**如果只能先测一个点，温度探头该放在哪里？** 在环境温度为 25 °C、总发热功率同为 3 W 的持续发射工况下，[KiTherm 仿真](docs/Simcom-A7680C-Shield.md#where-does-the-heat-go)显示，供电方式会改变热点的位置。

- 通过排母输入 5 V 时，稳压器 **U1** 最热，预计达到 **124.3 °C**。
- 通过 USB-C 供电时，二极管 **D10** 最热，预计达到 **98.9 °C**。

![相同温标下两种供电方式的仿真温度分布，热点从天线附近的稳压器移至 USB-C 附近的输入二极管](docs/images/a7680c-shield-thermal.png)

这些数值是稳态仿真预测的器件封装温度，不能直接当作芯片结温或实测结果。可以[查看模型假设](docs/Simcom-A7680C-Shield.md#where-does-the-heat-go)，也可以[在本地运行 Orbit 热仿真示例](docs/Orbit.md#which-part-gets-hottest)。

## 配合 AI 编程助手使用

Python SDK 内置了说明设计和验证步骤的 [Skill](src/py/easyeda_powertoys/skills/easyeda-powertoys/SKILL.md)。[配置好编程助手](docs/GettingStarted.md#use-with-a-coding-agent)后，可以先试一次只读检查。

> 从 USB 接口开始，沿 D+ 和 D− 一直追踪到控制器。分别列出两条线的路径、长度和换层位置，标明哪些检查还需要在嘉立创 EDA 专业版中完成。不要修改工程。

遇到工具缺失、操作不便或报错时，助手可以[起草反馈](docs/GettingStarted.md#give-feedback)。你可以先查看标题和正文，再选择公开提交到 GitHub、修改或跳过。

## 工具与许可证

[Python SDK](docs/NativeDesign.md)、[Cruncher 命令行工具](packages/easyeda_cruncher/README.md)和[独立的 Rust 命令行工具](docs/native.md)采用 [MIT 许可证](LICENSE)。[openEMS 适配器](packages/easyeda_openems/README.md)也采用 MIT 许可证，仿真需要单独安装求解器。可选的[热分析包 easyeda-kitherm](packages/easyeda_kitherm/NOTICE.md) 内置 KiTherm，采用 GPL-3.0-or-later 许可证。嘉立创 EDA 专业版需单独安装。

[示例](examples/README.md) · [参与贡献](CONTRIBUTING.md) · [反馈问题](https://github.com/chihosin/easyeda-powertoys/issues/new/choose) · [安全政策](SECURITY.md) · [更新日志](CHANGELOG.md) · [第三方声明](NOTICE.md)
