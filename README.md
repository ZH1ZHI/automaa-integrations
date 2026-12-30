# AutoMAA Integrations

面向 [AutoMAA](https://github.com/Rememorio/AutoMAA) 与 [MAA](https://github.com/MaaAssistantArknights/MaaAssistantArknights) 的社区集成，提供只读状态查询、运行报告和异常提醒，支持按需接入不同平台。

这些工具由社区独立维护。可以在手机上问「现在能上号吗」，在家里的仪表盘查看进度，或让其他服务接收异常提醒。各组件独立安装，不执行游戏任务。

| 想做什么 | 选哪个组件 | 第一步 |
| --- | --- | --- |
| QQ 私聊查状态、看报告图 | [AstrBot 插件](astrbot_plugin_automaa/README.md) | 已有 OneBot v11 时，用演示来源试发 `MAA 1` |
| 看多个方案、计划和连接状态 | [Home Assistant 集成](docs/home-assistant.md) | 添加 AutoMAA，选择「使用内置演示」 |
| 收到异常与恢复通知 | [AutoMAA Watch](docs/webhook.md) | 用 `make watch-demo` 看模拟事件 |
| 在 Codex 里用自然语言查进度、理智和报告 | [Codex 插件](docs/codex.md) | `make codex-preview` 离线预览，`make codex` 构建插件 |
| 接入自己的平台 | [Python 状态库](docs/development.md#python-状态库) | 读取随仓库提供的快照 |

## 快速体验

只需 Python 3.11+。在仓库根目录运行下面的命令，就能看到模拟进度、理智、上次运行结果和下次定时。无需登录 QQ、启动游戏或配置设备。

```sh
python3 -I -S -B examples/astrbot_preview.py
```

- <a name="在本机体验-qq-主动提醒"></a>[试用分类提醒和静默](docs/quickstart.md#在本机体验-qq-主动提醒)　运行 `make reminders-demo`，打开 `dist/astrbot-reminders-demo.html`。
- <a name="在手机上组合私聊指令"></a>[在手机上组合私聊指令](docs/quickstart.md#在手机上组合私聊指令)　运行 `make command-card`，将 `dist/maa-command-card.html` 保存到手机。
- [查看全部离线演示](docs/quickstart.md)　对照私聊、HA 仪表盘和报告卡片。

## 选择版本

发布标签跟随 AstrBot 插件。Home Assistant 集成有独立的版本号。点击组件版本可查看对应的安装指南。

| 获取方式 | AstrBot 插件 | Home Assistant 集成 | AutoMAA 运行报告 |
| --- | --- | --- | --- |
| [下载 v0.6.0 预发布包](https://github.com/ZH1ZHI/automaa-integrations/releases/tag/v0.6.0) | [0.6.0](https://github.com/ZH1ZHI/automaa-integrations/blob/v0.6.0/astrbot_plugin_automaa/README.md) | [0.4.2](https://github.com/ZH1ZHI/automaa-integrations/blob/v0.6.0/README.md#在-home-assistant-中查看) | 不支持 |
| [从当前源码构建 v0.10.0](docs/release.md#本地构建) | [0.10.0](astrbot_plugin_automaa/README.md) | [0.6.0](#在-home-assistant-中查看) | [QQ 私聊或 HA 管理员卡片](#maa-报告) |

使用 `MAA 报告` 请选择 v0.10.0。如果 [Releases](https://github.com/ZH1ZHI/automaa-integrations/releases) 还没有对应版本，运行 `make release`，从 `dist/release/v0.10.0/` 取出需要的文件。[安装包、升级与回退](docs/release.md)

## 通过 AstrBot 查询远程 Mac

从插件管理页上传 `astrbot_plugin_automaa.zip`。先[设置机器人和授权好友](astrbot_plugin_automaa/README.md#收到第一条-qq-回复)，再[配对远程 Mac](astrbot_plugin_automaa/README.md#配对远程-mac)。只做查询时保留 `notify_mode=off`。私聊发送 `MAA 上号` 查看是否有任务占用，`MAA 出门图` 查看出门前的实测理智。

## 在 Home Assistant 中查看

将 `automaa-homeassistant.zip` 解压到 HA 配置目录，确认存在 `custom_components/automaa/manifest.json`。重启后，在「设置 → 设备与服务」添加 AutoMAA。集成会注册卡片，已有仪表盘布局保持不变。

- [通过 HACS 自定义仓库安装](docs/home-assistant.md#通过-hacs-自定义仓库安装)
- <a name="添加-automaa-卡片"></a>[添加 AutoMAA 卡片](docs/home-assistant.md#添加-automaa-卡片)
- <a name="配对远程-mac实验性可选"></a>[配对远程 Mac](docs/home-assistant.md#配对远程-mac实验性可选)
- <a name="实体与提醒"></a>[实体与提醒](docs/home-assistant.md#实体与提醒) · [计划与连接监测](docs/ha-monitor.md)

## MAA 报告

授权好友发 `MAA 报告`，或由 HA 管理员在卡片上查看最近一次已结束的 AutoMAA 运行。文件来源仅提供摘要。查看掉落等详情需要只读 HTTPS 配对或内置演示。[报告字段和权限](docs/report.md)

单独使用 MAA 时可以[接入 maa-cli 日志、MaaCore 回调或 Windows 通知](docs/ecosystem.md)。这些来源提供各自的观测状态，无法生成 AutoMAA 的运行报告。MaaEnd 的 MXU 接入仅验证过模拟协议。

## 无人值守的 Mac

让另一台常开设备运行 [Watch](docs/webhook.md) 或 [HA 监测](docs/ha-monitor.md)，才能在 Mac 整机离线时从外部发现异常。需要 QQ 推送时，再配置[签名投递和好友订阅](astrbot_plugin_automaa/README.md#可选的实际投递)。主动提醒和日报默认关闭。

## 在本机试用

[准备开发环境](docs/development.md#准备开发环境) · [核对验证记录](docs/verification.md) · [反馈问题](https://github.com/ZH1ZHI/automaa-integrations/issues)

- <a name="在浏览器里看模拟仪表盘"></a>[在浏览器里看模拟仪表盘](docs/quickstart.md#在浏览器里看模拟仪表盘)
- <a name="验证私聊指令卡"></a>[验证私聊指令卡](docs/development.md#验证私聊指令卡)
- <a name="python-状态库"></a>[Python 状态库](docs/development.md#python-状态库) · [接入其他平台](docs/development.md#接入其他平台)
- <a name="上游依据"></a>[上游依据](docs/development.md#上游依据) · [AutoMAA v1 兼容性检查](docs/verification.md#对照本地-automaa-版本)
