# 开发与验证

[返回首页](../README.md) · [离线试用](quickstart.md) · [安装包和预发布](release.md) · [验证记录](verification.md)

## 快速检查

使用 Python 3.14、Node.js 22.12+ 和 make。在仓库根目录执行 `make check`。这个命令只需要 Python 标准库与 Node.js 内置模块，不需要 HA、AstrBot、配对码或令牌。

[GitHub Actions](../.github/workflows/check.yml) 在拉取请求、推送到 `main` 或手动触发时执行同一条 `make check`。它检查指南、解析器、卡片与提醒预览，并在本地生成三个安装包。无需 `npm install`，不会上传产物或创建 Release。要验证 HA 加载和 Python wheel，请运行下面的 `make dist`。

只检查文档时运行 `python3 -I -S -B tools/check_guides.py`。它会核对项目文档的相对路径、大小写和章节链接，不会访问外部网站。

## 准备开发环境

在另一台机器上重新准备开发环境时，先用 Python 3.14.2 或更高的 3.14 版本创建虚拟环境。第一次安装依赖需要可用的包源。当前验证环境为 macOS、Python 3.14.7 和 Home Assistant Core 2026.12.3。

```sh
python3.14 -m venv .venv
.venv/bin/python -m pip install -r requirements-dev.txt
make dist
```

`make dist` 需要 make 和 Node.js 22.12+（仅开发和测试需要 Node.js）。它会运行静态检查、测试和离线打包，并验证 HA 压缩包、AstrBot 插件文件、Watch 独立程序与 Python wheel。构建产物放在 `dist/`，不纳入 Git。

若要运行完整的消息收发测试，请另外准备 [AstrBot 开发环境](../astrbot_plugin_automaa/README.md#本地开发)。两个环境分开安装。已有独立环境时，可以在运行 make 时指定 `PYTHON`、`RUFF` 和 `ASTRBOT_PYTHON`。

## 验证 Home Assistant 安装

用 `make ha-zip` 单独构建手动安装包。HACS 会读取根目录的 [hacs.json](../hacs.json)，从 `custom_components/automaa/` 提取文件。新增组件文件后请更新 `tools/release.py` 的 `HA_FILES`，再运行 `make check` 和[可选的 HACS 离线测试](verification.md#hacs-自定义仓库)。不要将嵌套目录的手动安装包配置为 HACS 的 `zip_release`。

[组件图标源文件](assets/automaa.svg)使用方形画布。修改时按照 [HA 品牌图说明](https://contributors.home-assistant.io/core/integrations/brands/)导出 256 和 512 像素的 PNG 到 `custom_components/automaa/brand/`。自定义仓库安装与[默认商店审核](https://www.hacs.xyz/docs/publish/action/)是两条流程。

## 构建和只读预览

只需 Python 3.11+ 即可在仓库根目录运行以下命令，无需登录游戏或 QQ。

```sh
python3 -I -S -B examples/astrbot_preview.py
python3 -I -S -B tools/build_astrbot.py
python3 -I -S -B tools/build_watch.py
python3 -I -S -B dist/automaa-watch.pyz demo
```

第一条命令打印四条聊天预览。第二条生成可上传到 AstrBot 的 `dist/astrbot_plugin_automaa.zip`。最后两条构建并运行独立的事件演示。要体验仪表盘，请看[本地预览步骤](quickstart.md#在浏览器里看模拟仪表盘)。

进入项目目录。有现成的 `.venv` 时直接运行下列命令。

```sh
make demo
make test
```

`make demo` 使用固定的虚构快照，打印四条授权私聊预览，时间统一用 UTC。也可直接运行 `python3 -I -S -B examples/astrbot_preview.py`，无需安装第三方依赖。

`make test` 先运行共享模块、聊天示例和卡片的测试，再在临时目录加载 Home Assistant Core。后者走真实的配置流程、实体注册、刷新、卸载与重载，拦截 Python 的网络连接、地址解析和端口绑定。测试不会修改现有 HA 配置。

**验证范围**　已使用隔离的 AutoMAARunner、模拟记录和本机 HTTPS 代理验证 HA 配对、状态读取、断线恢复和撤权。AstrBot 已用合成 OneBot 事件和本机模拟 HTTPS 服务验证。AutoMAA Watch 已用隔离的原版 Runner 和本机 HTTPS 模拟接收端分别验证。详见[联调记录](verification.md)。

## 提醒、重试和端到端测试

**提醒排障**　`python3 -I -S -B tools/queue_report.py --demo` 用模拟数字展示 Watch 发送队列与插件接收库。`MAA 16` 只显示当前好友的情况。管理员可用[离线检查说明](webhook.md#离线查看两端队列)核对私有备份的计数和重试等待时间，工具不会投递或清除消息。

单独运行 `make test-retry` 可用 Python 3.11+ 对 AstrBot 提醒队列做离线压测。测试让 32 个模拟好友接收 320 个事件，注入拒收、异常和重复请求，多次重开临时 SQLite 数据库，检查每位好友的送达顺序和重试时间。测试使用虚拟时钟，无需安装 AstrBot 或启动常驻服务。

`make test-daily` 用临时数据库将 32 个好友的日报跨日、重载和有限重试快进一个闰年。`make test-reminders` 用打包插件生成订阅结果，再通过 Node.js 校验 64 种设置与 18 种事件的组合、全天的分钟选项和后台自检。两项测试均不连接 QQ。

`make test-quiet-state` 用 16 位模拟好友和独立的收件清单核对七天的消息。覆盖重设静默、跨午夜、撤权、重启、分类变化和失败重试。用 `python3 -I -S -B tests/quiet_stress.py --days 366` 可按相同种子回放一个闰年，无需安装服务。

`make test-quiet-restart` 在临时目录中强制结束 27 个测试子进程，检查 SQLite 提交前后恢复、退订、撤权、摘要重试与新消息的顺序。即使对方看见了消息，一旦本地没有确认记录，Watch 仍可能重发。测试不使用已安装的机器人数据。

`make test-ecosystem` 用随机回环端口模拟 MXU 和 Windows MAA，检查合并查询、断线轮询、拒绝重定向、空任务列表和脱敏回执。`make test-astrbot` 还会用打包的插件及 Watch 验证离线消息和签名提醒。两项均无需 QQ 或游戏，后者需要单独准备 [AstrBot 开发环境](../astrbot_plugin_automaa/README.md#本地开发)。

**端到端复测**　在 macOS 或 Linux 上按需运行下面的测试。计划提醒测试只需 HA 开发环境，全程在进程内模拟。其余测试需要 AstrBot 开发环境，涉及 HA 时也要装好 HA 依赖。测试使用临时目录，需要网络时只在 `127.0.0.1` 上使用随机端口，不使用已有账号或常驻服务。见[验证记录](verification.md)。

| 命令 | 检查内容 |
| --- | --- |
| `make test-schedule-delivery` | 让 HA 与 Watch 读取同一批模拟计划，再由打包的 AstrBot 插件接收提醒。核对连续两轮未见启动、迟到、改期和静默摘要。[复测步骤](verification.md#计划提醒如何跨轮次核对) |
| `make test-insights` | 同一组模拟快照先由 HA 验证，再通过本机模拟 OneBot 私聊核对上号提示、出门前的实测理智和图片。默认加速一轮，也可[等真实轮询](ha-monitor.md#对照两端回复) |
| `make test-stack` | 三个安装包读取同一批模拟数据。对比 44 个 HA 实体、聊天回复和签名提醒，覆盖文件损坏、单个客户端断线与恢复。主动注入故障时会看到两条预期的读取错误 |
| `make test-astrbot-quiet` | 用真实计时验证四个好友分别静默、即时收件、提前结束和取消，检查到期合并与重试顺序，约 90 秒。构建后也可运行 `.lab/venv/bin/python -I -B tests/quiet_loopback.py --minutes 45` 实测一节课 |
| `make test-astrbot-delivery` | 四个模拟好友分别订阅和退订，经本地 OneBot 验证拒收重试、空回执与重连。使用真实时钟，通常需要 3 到 5 分钟，临近北京时间午夜可能稍久 |

可选的 `make test-https` 用临时证书在 `127.0.0.1` 的随机端口分别测试 HA 客户端与打包的 AstrBot 插件，覆盖验证证书、配对、读取、拒绝重定向和超大响应、撤销配对。临时证书只在测试进程中受信，结束后清理。`make test-webhook` 使用两个本机 HTTPS 服务测试实际打包的监控程序。这两项单独运行，不属于 `make test` 或 `make dist`。

## 验证私聊指令卡

`make test-command-card` 用 Node.js 核对菜单、时间、编号、分类和复制行为。另可在配置好 AstrBot 开发环境后运行 `make test-command-routing`。它使用本地打包的插件、合成私聊和临时数据目录，将指令卡生成的命令实际送进离线消息处理流程，无需登录 QQ。

准备好 [AstrBot 开发环境](../astrbot_plugin_automaa/README.md#本地开发)后，在 macOS 或 Linux 运行 `make test-astrbot-menu`。它启动临时 AstrBot Core，通过回环 WebSocket 收发合成消息，检查图片内容、单次数字选择和陌生消息过滤。它不改动常驻实例，也不需要 QQ 登录。详见[指令与权限](../astrbot_plugin_automaa/README.md#私聊指令卡)。

## Python 状态库

[automaa_status](../custom_components/automaa/automaa_status/__init__.py) 是同一份纯 Python 源码。HA 随组件加载，其他项目可直接安装 `dist/automaa_status-0.8.0-py3-none-any.whl`。共享层只依赖 Python 3.10+ 标准库。`Plan.reading` 保留单个优先回满账号的摘要，`Plan.readings` 按账号编号保存该方案的全部有效读数。AutoMAA 快照的 `active`、`history` 和 `history_complete` 用于本地关联和去重，不能直接作为通知正文。[实测理智与上号提示](../custom_components/automaa/automaa_status/insights.py) 只接收已经校验的快照和时钟，调用者负责数据时效与展示权限。其他客户端使用独立的 [Observation](ecosystem.md)，不虚构方案、账号或理智。

```python
from pathlib import Path
from automaa_status import read_snapshot

snapshot = read_snapshot(Path("custom_components/automaa/demo.json"))
print(snapshot.state, snapshot.progress)
for plan in snapshot.plans.values():
    print(plan.number, plan.outcome, plan.unconfirmed, plan.pending)
```

下一次读取同一来源时传入 `previous=snapshot`，以保留待核对状态。已解码的对象用 `project(payload, previous=snapshot)`。无效数据会抛出 `InvalidStatus`。

[共享 HTTPS 客户端](../custom_components/automaa/automaa_status/remote.py) 负责请求格式、只读权限检查和状态解析。[HA](../custom_components/automaa/transport.py)、[AstrBot](../astrbot_plugin_automaa/pairing.py) 和 [Watch](../automaa_watch/transport.py) 各自提供传输层并独立配对。撤销其中一个设备的配对不影响另外两个。

[聊天预览](../examples/astrbot_preview.py) 只负责格式化，默认拒绝查询，授权群聊只显示全局状态。[AstrBot 插件](../astrbot_plugin_automaa/main.py) 还会校验接收方、发送者、消息类型和群号。聊天预览使用 UTC，插件显示北京时间。

## 接入其他平台

接入新平台时，先确定状态来源和需要展示的内容，再选择适合的入口。

| 需求 | 现有入口 | 适配端负责 |
| --- | --- | --- |
| 查询 AutoMAA 方案、进度或理智 | [快照与解析](#python-状态库) | 加载本地文件或按设备只读配对，保留来源和观测时间 |
| 展示 MAA 客户端运行状态 | [独立观测记录](ecosystem.md) | 处理记录过期和缺失，不推测账号与理智 |
| 接收异常和恢复事件 | [Watch Webhook](webhook.md#接收协议) | 验签、事件去重、收件人授权和退出订阅 |
| 按需查看已结束的运行 | [报告权限](report.md) | 先核对当前用户和目标方案，缺少详情时保留同一次运行的摘要 |

复用状态解析层时，各适配端分别管理授权与配对。不要共享会话文件，或在问题报告中附带真实快照、账号和投递队列。先使用 [v1 模拟快照](../tests/fixtures/automaa-v1-beta8.json) 或内置演示数据编写测试。

## 上游依据

[beta.8 模拟快照](../tests/fixtures/automaa-v1-beta8.json)由上游的 `RemoteStatus` 生成。用[离线测试](verification.md#计划提醒如何跨轮次核对)即可核对现有 v1 数据，无需编译或运行 AutoMAA。

升级 maa-cli 时可[从源码核对任务名称](verification.md#maa-cli-任务和-maacore-回调)。维护者也可以[用本地 AutoMAA 提交生成新快照](verification.md#对照本地-automaa-版本)，检查 HA 和 Watch 的定时判断，以及 [HA 与 AstrBot 的报告兼容性](verification.md#报告接口)。测试仅使用临时配置和模拟历史，所有检查都在集成仓库内维护。

使用 [AutoMAA v1 接口文档](https://github.com/Rememorio/AutoMAA/blob/253c518f249425174bd863345cc5224a65db1854/docs/development/remote-status.md) 和[维护者对计数语义的说明](https://github.com/Rememorio/AutoMAA/pull/12#issuecomment-8061186404)。实体共用 [Home Assistant 的 DataUpdateCoordinator](https://contributors.home-assistant.io/core/integrations/fetching-data/)。配对和授权逻辑见 [上游 RemoteServer.swift](https://github.com/Rememorio/AutoMAA/blob/253c518f249425174bd863345cc5224a65db1854/Sources/AutoMAAKit/RemoteServer.swift)。
