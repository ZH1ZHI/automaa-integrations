# AutoMAA Integrations

面向 [AutoMAA](https://github.com/Rememorio/AutoMAA) 与 [MAA](https://github.com/MaaAssistantArknights/MaaAssistantArknights) 的社区集成，提供只读状态查询、运行报告和异常提醒，支持按需接入不同平台。

可以在 [Home Assistant](#在-home-assistant-中查看) 看仪表盘，在 [AstrBot](astrbot_plugin_automaa/README.md) 私聊查询，或用 [Watch](docs/webhook.md) 和 [Python 状态库](#python-状态库) 接入自己的应用。AutoMAA 提供方案、计划和运行记录。MAA 支持 [maa-cli 日志、MaaCore 回调和 Windows 通知](docs/ecosystem.md)。

**先选版本**　[GitHub Releases](https://github.com/ZH1ZHI/automaa-integrations/releases) 的标签跟随 AstrBot 插件。Home Assistant 集成有自己的版本号。点击组件版本查看对应指南。

| 获取方式 | AstrBot 插件 | Home Assistant 集成 | AutoMAA 运行报告 |
| --- | --- | --- | --- |
| [下载 v0.6.0 预发布包](https://github.com/ZH1ZHI/automaa-integrations/releases/tag/v0.6.0) | [0.6.0](https://github.com/ZH1ZHI/automaa-integrations/blob/v0.6.0/astrbot_plugin_automaa/README.md) | [0.4.2](https://github.com/ZH1ZHI/automaa-integrations/blob/v0.6.0/README.md#在-home-assistant-中查看) | 不支持 |
| [从当前源码构建 v0.10.0](docs/release.md#本地构建) | [0.10.0](astrbot_plugin_automaa/README.md) | [0.6.0](#在-home-assistant-中查看) | [QQ 私聊或 HA 管理员卡片](#maa-报告) |

要使用 `MAA 报告`，请选 **v0.10.0**。若发布页尚无此标签，在源码根目录运行 `make release`，从 `dist/release/v0.10.0/` 选取[对应安装包](docs/release.md#选择安装包)。只安装所需组件即可。离线演示使用虚构数据，默认不向外发送消息。

**第一次体验**　想试试提醒和日报，只需 Python 3.11 或以上版本。在仓库根目录运行 `make reminders-demo`，打开 `dist/astrbot-reminders-demo.html`，按[离线试用步骤](#在本机体验-qq-主动提醒)模拟一次私聊，无需登录。

| 想试什么 | 构建命令 | 打开 `dist/` 里的文件 |
| --- | --- | --- |
| [在手机上组合私聊指令](#在手机上组合私聊指令) | `make command-card` | `maa-command-card.html` |
| [MAA 报告](#maa-报告) · 对照 QQ 私聊和 HA 卡片 | [装好开发依赖](#在本机试用)后运行 `make report-demo` | `maa-report.html` |
| 分类订阅、临时静默、取消和日报去重 | `make reminders-demo` | `astrbot-reminders-demo.html` |
| 五种连接场景与两种提醒服务状态 | `make diagnostics-demo` | `astrbot-diagnostics-demo.html` |
| 对照 HA 实体、QQ 文字与图片 | [装好开发依赖](#在本机试用)后运行 `make ecosystem-demo` | `maa-ecosystem-demo.html` |
| 对照 HA 和私聊，核对计划、连接、实测理智与上号冲突 | [装好开发依赖](#在本机试用)后运行 `make monitor-demo` | `ha-monitor-demo.html` |

手机指令卡与报告演示可单独带走。其余页面在本机回放模拟数据，分享完整预览时请放在同一目录，便于从查询页进入提醒预览。带「复制指令」的页面只在点击后复制一条指令。

**QQ 私聊**　已有 AstrBot 和 OneBot 连接时，先按[首次安装与验证](astrbot_plugin_automaa/README.md#收到第一条-qq-回复)试发 `MAA 1`。也可发送 `MAA 卡片` 查看[16 项指令图](astrbot_plugin_automaa/menu.png)，或发 `MAA 菜单` 查看文字版。收到菜单后默认可在 120 秒内直接回复一次编号。任何时候均可发完整指令。

**个人静默**　上课前可发 [`MAA 静默 45`](astrbot_plugin_automaa/README.md#上课时临时静默)，到期把本人匹配的 Watch 提醒合并为一份摘要。日报照常。没有订阅时，静默指令不会帮你订阅。

**私聊查询**　使用[出门与上号检查](astrbot_plugin_automaa/README.md#出门与上号检查)。单次私聊可以同时查看占用情况、下一轮定时和近期理智。也可发送 [`MAA 状态图`、`MAA 理智图`、`MAA 日报图`](astrbot_plugin_automaa/README.md#图片查询) 查看手机图片。发送 `MAA 日报` 只查看一次文字汇总。图片和日报都仅限授权私聊。

| 想知道什么 | 发送 |
| --- | --- |
| 现在上号会不会和 AutoMAA 撞车 | `MAA 上号`。只读当前快照，无法检测手机登录 |
| 出门前哪些方案的实测理智接近上限 | `MAA 出门`、`MAA 出门 1` 或 `MAA 出门图` |
| 哪些账号会在定时任务前回满 | `MAA 7` |
| 哪个方案需要核对，哪些来源数据已过期 | `MAA 8`、`MAA 12` |
| 今天结束了几次，最近五次结果如何 | `MAA 9`、`MAA 10` |
| 方案 1 的第 2 个账号上次实测多少、现在预计多少 | `MAA 账号 1 2` |
| 已经给第 2 个账号起名叫副号，怎么直接查 | `MAA 账号 副号`，先[设置账号别名](astrbot_plugin_automaa/README.md#设置账号别名) |
| 想在每天晚上收到汇总 | 管理员启用 `daily_enabled` 后发送 [`MAA 日报 20:30`](astrbot_plugin_automaa/README.md#每日汇总)，使用北京时间，无需 Watch |
| 只看理智和异常提醒 | 接入 Watch 后发送 [`MAA 订阅 理智 异常`](astrbot_plugin_automaa/README.md#分类提醒) |
| 上课 45 分钟，只在结束时收一份摘要 | `MAA 静默 45`。中途可发 `MAA 静默预览` 或 `MAA 结束静默` |
| 查看自己的提醒范围、待发条数和日报时间 | `MAA 16`。发送 `MAA 提醒设置` 查看用法 |

[完整菜单与权限](astrbot_plugin_automaa/README.md#私聊指令卡) · [后台连接自检](astrbot_plugin_automaa/README.md#后台连接自检)　个人号显示图片和文字。所有编号均只读，订阅和退订要另发文字指令。

**手机版状态消息**　每个来源各占一段，名称、北京时间和状态分行显示。🟠 运行中、🟢 完成、🔴 失败。默认十格，每格 10%。若大字号导致进度条折行，可在插件设置中开启「使用五格进度条」。[查看两种排版](astrbot_plugin_automaa/README.md#手机私聊排版) · [排查收发问题](astrbot_plugin_automaa/README.md#常见问题)

**实验范围**　MaaEnd 经 MXU 读取状态的方案只核对了上游接口和模拟协议。未做真实客户端验证，默认预览和 QQ 测试不接入终末地。

| 接入方式 | 功能与数据来源 | 安装与使用 |
| --- | --- | --- |
| [Home Assistant 集成](custom_components/automaa/) | 演示、本地文件、只读 HTTPS 配对、MAA 观测文件 | [安装集成和仪表盘卡片](#在-home-assistant-中查看) · [计划与连接监测](docs/ha-monitor.md) |
| [AstrBot 插件](astrbot_plugin_automaa/) | 多来源图片与文字、只读 HTTPS 配对、分类提醒、个人静默与可选日报 | [查询、配对和私聊订阅](astrbot_plugin_automaa/README.md) |
| [AutoMAA Watch](automaa_watch/) | Runner、文件、HTTPS、CLI 日志、回调、Windows 通知 | [中文预览、事件说明和 Webhook 投递](docs/webhook.md) |
| [Python 状态库 0.8.0](custom_components/automaa/automaa_status/) | AutoMAA v1 快照及独立的客户端观测记录 | [读取快照](#python-状态库) |

各集成分别安装，使用同一份状态解析代码和示例快照。它们不共享登录凭据，均不执行游戏任务。仓库包含多个项目，安装时请使用对应的构建产物。

## 快速体验

**完成也可能有提醒。** 若 AutoMAA 在成功结束时仍标有 `needsAttention`，`MAA 异常`、历史和日报会保留完成结果并标出提醒。HA 的「待处理事项」会显示「已完成，有提醒」。开启 Watch 的异常推送后，新出现的提醒按运行去重。普通轮询仅读取状态摘要。

只需 Python 3.11+ 即可在仓库根目录运行以下命令，无需登录游戏或 QQ。

```sh
python3 -I -S -B examples/astrbot_preview.py
python3 -I -S -B tools/build_astrbot.py
python3 -I -S -B tools/build_watch.py
python3 -I -S -B dist/automaa-watch.pyz demo
```

第一条命令打印四条聊天预览。第二条生成可上传到 AstrBot 的 `dist/astrbot_plugin_automaa.zip`。最后两条构建并运行独立的事件演示。要体验仪表盘，请继续阅读下方步骤。

**验证范围**　已使用隔离的 AutoMAARunner、模拟记录和本机 HTTPS 代理验证 HA 配对、状态读取、断线恢复和撤权。AstrBot 已用合成 OneBot 事件和本机模拟 HTTPS 服务验证。AutoMAA Watch 已用隔离的原版 Runner 和本机 HTTPS 模拟接收端分别验证。详见[联调记录](docs/verification.md)。

## MAA 报告

用 `MAA 报告` 查看 **AutoMAA 最近一次已结束的运行**。先看哪些账号需要处理，再看结算、主要掉落和结束时理智。只读查询不会启动游戏，也不会订阅日报。

| 需求 | QQ 授权好友私聊 | Home Assistant 管理员 |
| --- | --- | --- |
| 最近一次 | `MAA 报告` 或 `MAA 报告图` | 卡片上点「查看最近一次 MAA 报告」 |
| 只查方案 1 | `MAA 报告 1` 或 `MAA 报告图 1` | 对应方案下点「查看方案 01 报告」 |

用演示模式试试这两条指令。默认记录是方案 2 的待确认作战，方案 1 可以看到掉落。要查看远程详情，给使用的客户端配置 AutoMAA 只读 HTTPS 配对。只接入本地快照时可以查看摘要。MAA CLI、MaaCore 和 Windows 通知不提供这份报告。

上游只开放最近 20 条历史。查不到本次详情时保留本次摘要，不会改查上一份。运行中的任务继续用 `MAA 进度`，全天汇总用 `MAA 日报`。详见[报告字段、HA 动作和权限](docs/report.md)。

## 通过 AstrBot 查询远程 Mac

已有 AstrBot 时，上传插件 ZIP 并[单独配对 AutoMAA](astrbot_plugin_automaa/README.md#配对远程-mac)。查询来源选 `https`，仅查询时保留 `notify_mode=off`。授权好友发送 `MAA 状态` 后，插件直接向 Mac 请求只读状态。无需部署 HA、Watch 或同步文件。

本地和远程快照默认超过 5 分钟就提示过期。连接中断时，授权私聊可以看到标明时间的上次状态。主动提醒另由 Watch 发送。

## 在手机上组合私聊指令

先在仓库根目录运行 `make command-card`。没有 make 时可运行 `python3 -I -S -B lab/pocket.py`，只需 Python 3.11 及以上版本。将生成的 `dist/maa-command-card.html` 单独保存到手机，用支持脚本的浏览器打开。页面不需要服务器、账号、网络或其他文件。

1. 点「查询」选择状态、上号、出门图等指令。16 个编号与插件的文字菜单一致。顶部会显示完整指令。
2. 查方案 1 的第 2 个账号时，点「方案与账号 → 单个账号」，依次填 1 和 2。检查生成的 `MAA 账号 1 2`。填写快照里的序号，别填 QQ 号或游戏账号。
3. 点「复制指令」，在自己已授权的 QQ 好友私聊里粘贴后发送。浏览器拒绝写入时，页面会选中文字供手动复制。文件预览不运行脚本时，仍可从文字清单选择指令。
4. 在「提醒」中先查设置，再选静默时长、订阅类别或北京时间。标有「发送后修改提醒」的指令需要你发给插件才会生效。选中分类后生成的是完整替换指令，清空选择不会生成退订指令。「取消 Watch」保留日报，「取消日报」保留 Watch。

页面不读系统剪贴板、不保存你的选择，也不能读取机器人当前设置。图片卡用于查看，个人 QQ 里点图不会把指令填进聊天框。想在本地试收发可打开[模拟提醒](#在本机体验-qq-主动提醒)。

## 验证私聊指令卡

`make test-command-card` 用 Node.js 核对菜单、时间、编号、分类和复制行为。另可在配置好 AstrBot 开发环境后运行 `make test-command-routing`。它使用本地打包的插件、合成私聊和临时数据目录，将指令卡生成的命令实际送进离线消息处理流程，无需登录 QQ。

准备好 [AstrBot 开发环境](astrbot_plugin_automaa/README.md#本地开发)后，在 macOS 或 Linux 运行 `make test-astrbot-menu`。它启动临时 AstrBot Core，通过回环 WebSocket 收发合成消息，检查图片内容、单次数字选择和陌生消息过滤。它不改动常驻实例，也不需要 QQ 登录。详见[指令与权限](astrbot_plugin_automaa/README.md#私聊指令卡)。

## 在本机体验 QQ 主动提醒

**网页试用**　运行 `make reminders-demo` 并打开 `dist/astrbot-reminders-demo.html`。没有 make 时可以依次执行 `python3 -I -S -B tools/build_astrbot.py` 和 `python3 -I -S -B lab/reminders_preview.py`。

1. 保留预选的「异常」和「理智」，点「填入订阅指令」。此时设置仍为「未订阅」。点「模拟发送」才应用到此页。
2. 在「试投递」中触发「理智即将回满」，再触发「Windows 通知」。第一次出现模拟提醒，第二次显示过滤原因。
3. 在「上课静默」填入 45 分钟，点「填入静默指令」，再点「模拟发送」。触发「运行失败」和「理智即将回满」。点「预览摘要」后模拟发送。点「模拟静默到期」，应看到两类提醒合成一条。没有匹配提醒时不投递空摘要。
4. 选择北京时间，点「填入日报指令」和「模拟发送」。连续两次点「模拟日报到点」，当天只出现一份日报。点「推进到下一天」后可以再次试投递。
5. 用「取消提醒」填入指令并发送，再查设置，验证日报仍然开启。「取消日报」也可单独使用。「全部退订」同时关闭两者。
6. 想带走一条指令时，先填入，再点「复制指令」。粘贴到已授权的 QQ 私聊后，由你决定是否发送。只看用法可输入 `MAA 提醒设置`，查看自己的订阅用 `MAA 16`。

网页假设管理员已开启两项服务，真实插件默认关闭。页面只保存当前标签页的临时设置。可用示例时间测试订阅和去重，日报正文始终来自同一份固定快照。页面不连接 QQ 或游戏，不会启动计时任务。个人 QQ 号仍使用文字指令，点击填入功能仅在网页里演示。

**真实插件与模拟收件箱**

按 [AstrBot 本地开发](astrbot_plugin_automaa/README.md#本地开发) 准备隔离环境后运行 `make notify-demo`。也可以在 macOS 双击 `simulate-qq.command`，依次输入 `MAA 订阅`、`模拟异常`、`模拟恢复`、`MAA 退订`。演示使用临时数据和模拟收件箱，不监听网络，也不需要登录 QQ。

正式安装后提醒默认关闭。管理员需先配置签名接收端，指定的好友还要私聊订阅。Webhook 无法指定收件人，群聊只提供原有的状态查询。

需要观察断线重试和进程恢复时，可单独安装 [macOS 常驻模拟环境](lab/resident/README.md)。它运行真实的 AstrBot 核心、插件和 Watch，两个外部端点均由本机模拟。运行 `make resident-status` 查看状态，`make resident-stop` 停用常驻服务。

## 无人值守的 Mac

- **计划提醒**　如果 08:00 到点，08:15 仍没看到启动记录，随后又收到同方案的启动提醒，可以确认方案跑过。手动补跑也会留下相同记录，不能据此判断定时是否恢复。HA 和 Watch 共用 AutoMAA v1 的只读数据，无需更改上游。QQ 可选[分行显示计划、启动和发现时间](docs/webhook.md#区分计划启动和发现时间)。
- 和 AutoMAA 在同一台 Mac 上时，Watch 可直接调用指定的 `AutoMAARunner --status`。如果还要发现整机离线，在另一台常在线设备上运行 Watch，使用独立的只读 HTTPS 配对。
- 默认关注运行失败、中断、部分完成、进度停滞、人工核对、失联和恢复。可选开启计划未观察到开跑和理智回满预警。按运行和方案分别去重，避免续跑时重复提醒。[连续计划](docs/webhook.md#连续计划如何判断)会按预计启动时间分别核对。
- `make watch-demo` 在终端预览中文提醒。实际监控默认输出逐行 JSON。只有显式加 `--send` 并配置接收端才开始投递。详见[使用指南](docs/webhook.md)和[接收端验签示例](examples/verify_webhook.py)。

## 在浏览器里看模拟仪表盘

已安装开发依赖后，在项目目录运行 `make preview`，打开 [AutoMAA 运行总览](http://127.0.0.1:18123/automaa-lab/overview)。关闭页面后实例仍在运行。使用 `make preview-stop` 停止。未设置开机启动。

- 「运行总览」可切换模拟场景。[只读卡片](http://127.0.0.1:18123/automaa-lab/card) 显示相同的模拟数据，使用随集成打包的卡片。
- 场景切换使用独立实例里的 HA 选择器。它只改写本地模拟快照，新建预览默认刷新 44 个实体，28 个来自 AutoMAA，另外 16 个来自三种 MAA 模拟来源。已有实验预览会保留已配置的 MXU 条目。点击指标查看原生实体详情。
- 试试「等待核对 → 续跑中 → 已完成」。未确认数应依次为 1、1、0。切换到「作战失败」后，失败数为 1，未确认数为 0。时间按切换场景时的北京时间生成，快照保持静止。
- 测试实例只监听 `127.0.0.1:18123`，本机访问自动进入独立的非管理员演示用户。其他本机用户也可访问模拟面板。请勿转发这个端口或将真实凭据、设备、账号数据放进演示目录。
- `config/preview/` 只存放此实例的配置、模拟数据、日志和 HA 会话，不纳入 Git。启动时会重新生成仪表盘与模拟快照。服务端在本进程内限制非回环网络访问，只加载面板需要的默认组件。演示代码位于 [lab/](lab/)，不会随集成压缩包发布。
- 依赖 Home Assistant Core 2026.12.3 和对应的前端版本。准备脚本使用该版本的配置流程、注册表和存储接口。升级时需要重新验证。

## 在本机试用

进入项目目录。有现成的 `.venv` 时直接运行下列命令。

```sh
make demo
make test
```

`make demo` 使用固定的虚构快照，打印四条授权私聊预览，时间统一用 UTC。也可直接运行 `python3 -I -S -B examples/astrbot_preview.py`，无需安装第三方依赖。

`make test` 先运行共享模块、聊天示例和卡片的测试，再在临时目录加载 Home Assistant Core。后者走真实的配置流程、实体注册、刷新、卸载与重载，拦截 Python 的网络连接、地址解析和端口绑定。测试不会修改现有 HA 配置。

**提醒排障**　`python3 -I -S -B tools/queue_report.py --demo` 用模拟数字展示 Watch 发送队列与插件接收库。`MAA 16` 只显示当前好友的情况。管理员可用[离线检查说明](docs/webhook.md#离线查看两端队列)核对私有备份的计数和重试等待时间，工具不会投递或清除消息。

单独运行 `make test-retry` 可用 Python 3.11+ 对 AstrBot 提醒队列做离线压测。测试让 32 个模拟好友接收 320 个事件，注入拒收、异常和重复请求，多次重开临时 SQLite 数据库，检查每位好友的送达顺序和重试时间。测试使用虚拟时钟，无需安装 AstrBot 或启动常驻服务。

`make test-daily` 用临时数据库将 32 个好友的日报跨日、重载和有限重试快进一个闰年。`make test-reminders` 用打包插件生成订阅结果，再通过 Node.js 校验 64 种设置与 18 种事件的组合、全天的分钟选项和后台自检。两项测试均不连接 QQ。

`make test-quiet-state` 用 16 位模拟好友和独立的收件清单核对七天的消息。覆盖重设静默、跨午夜、撤权、重启、分类变化和失败重试。用 `python3 -I -S -B tests/quiet_stress.py --days 366` 可按相同种子回放一个闰年，无需安装服务。

`make test-quiet-restart` 在临时目录中强制结束 27 个测试子进程，检查 SQLite 提交前后恢复、退订、撤权、摘要重试与新消息的顺序。即使对方看见了消息，一旦本地没有确认记录，Watch 仍可能重发。测试不使用已安装的机器人数据。

`make test-ecosystem` 用随机回环端口模拟 MXU 和 Windows MAA，检查合并查询、断线轮询、拒绝重定向、空任务列表和脱敏回执。`make test-astrbot` 还会用打包的插件及 Watch 验证离线消息和签名提醒。两项均无需 QQ 或游戏，后者需要单独准备 [AstrBot 开发环境](astrbot_plugin_automaa/README.md#本地开发)。

**端到端复测**　装好 HA 和 AstrBot 开发依赖后，在 macOS 或 Linux 上按需运行下面的测试。测试会在临时目录启动隔离的 Core，只在 `127.0.0.1` 上使用随机端口，不使用已有账号或常驻服务。见[验证记录](docs/verification.md)。

| 命令 | 检查内容 |
| --- | --- |
| `make test-schedule-delivery` | 让 HA 与 Watch 读取同一批模拟计划，再由打包的 AstrBot 插件接收提醒。核对连续两轮未见启动、迟到、改期和静默摘要。[复测步骤](docs/verification.md#计划提醒如何跨轮次核对) |
| `make test-insights` | 同一组模拟快照先由 HA 验证，再通过本机模拟 OneBot 私聊核对上号提示、出门前的实测理智和图片。默认加速一轮，也可[等真实轮询](docs/ha-monitor.md#对照两端回复) |
| `make test-stack` | 三个安装包读取同一批模拟数据。对比 44 个 HA 实体、聊天回复和签名提醒，覆盖文件损坏、单个客户端断线与恢复。主动注入故障时会看到两条预期的读取错误 |
| `make test-astrbot-quiet` | 用真实计时验证四个好友分别静默、即时收件、提前结束和取消，检查到期合并与重试顺序，约 90 秒。构建后也可运行 `.lab/venv/bin/python -I -B tests/quiet_loopback.py --minutes 45` 实测一节课 |
| `make test-astrbot-delivery` | 四个模拟好友分别订阅和退订，经本地 OneBot 验证拒收重试、空回执与重连。使用真实时钟，通常需要 3 到 5 分钟，临近北京时间午夜可能稍久 |

可选的 `make test-https` 用临时证书在 `127.0.0.1` 的随机端口分别测试 HA 客户端与打包的 AstrBot 插件，覆盖验证证书、配对、读取、拒绝重定向和超大响应、撤销配对。临时证书只在测试进程中受信，结束后清理。`make test-webhook` 使用两个本机 HTTPS 服务测试实际打包的监控程序。这两项单独运行，不属于 `make test` 或 `make dist`。

在另一台机器上重新准备开发环境时，先用 Python 3.14.2 或更高的 3.14 版本创建虚拟环境。第一次安装依赖需要可用的包源。当前验证环境为 macOS、Python 3.14.7 和 Home Assistant Core 2026.12.3。

```sh
python3.14 -m venv .venv
.venv/bin/python -m pip install -r requirements-dev.txt
make dist
```

`make dist` 需要 make、zip 和 Node.js 22.12+（仅开发和测试需要 Node.js）。它会运行静态检查、测试和离线打包，并验证 HA 压缩包、AstrBot 插件文件、Watch 独立程序与 Python wheel。构建产物放在 `dist/`，不纳入 Git。

## 在 Home Assistant 中查看

本节适用于集成 **0.6.0**，随 v0.10.0 打包。若下载了 v0.6.0，请使用对应的 [0.4.2 安装指南](https://github.com/ZH1ZHI/automaa-integrations/blob/v0.6.0/README.md#在-home-assistant-中查看)。升级前先[备份配置和数据](docs/release.md#升级前后怎么检查)。

1. 从[发布附件或本地构建目录](docs/release.md#选择安装包)取出 `automaa-homeassistant.zip`，解压到 HA 配置目录，确认其中有 `custom_components/automaa/manifest.json`。也可以直接复制仓库内同名的组件目录。
2. 重启 HA，在「设置 → 设备与服务 → 添加集成」中搜索 AutoMAA。HA 会提示这是自定义集成。
3. 选择「使用内置演示」，无需准备账号或文件。示例包含两个方案，注册 6 个全局实体和每个方案 11 个实体。
4. 如要回放本地快照，先把 [demo.json](custom_components/automaa/demo.json) 复制到 HA 配置目录的 `automaa/status.json`，再添加「读取本地 JSON 文件」。
5. 也可以直接选择「接入 MAA 客户端」。端口 0 读取 `automaa/sources/<来源>.json`。MXU 为实验项，仅此项支持填写本机端口。每种来源各限一个配置条目，MXU 一个条目可以汇总多实例。[设置与数据含义](docs/ecosystem.md)

本地模式每 60 秒统一读取一次文件。支持 Runner 输出和含 `status` 的 HTTP 响应对象。外部程序负责更新文件，建议先写临时文件再原子替换。快照上限为 2,000,000 字节。文件缺失、损坏或版本不兼容时，首次添加会提示检查文件，已加载的实体会变为不可用。恢复后下次刷新自动恢复。

**时效性**　默认保留最后一份可读快照。请看「快照时间」。预计理智、定时和进度均为生成快照时的值。进度更新异常取自上游的 `active.stale`，无法判断快照提供方是否离线。

**对照两端**　运行 `make monitor-demo`，打开 `dist/ha-monitor-demo.html`。选「出门前看理智」的 08:05，切换「出门」和「理智」。账号 2 实测占比最高，账号 1 预计最早回满。手机宽度下点「模拟私聊」可看同一时刻的回复。

**可选监测**　可以在远程或本地文件条目中启用[计划与连接监测](docs/ha-monitor.md)。仍然每分钟读取一次，过期快照不再当作当前状态。新增数据源健康和每个方案的计划核对，卡片会提示顺延、未观察到启动、授权失效或主机可能离线。只产生 HA 本地事件，默认关闭。

启用后还可分别勾选[待处理事项、实测理智和上号冲突提示](docs/ha-monitor.md#日常提示)。选用已有的课程日历时，待处理和高理智提醒可等到下课后再合并。已解决的事项不会重复提醒。

### 配对远程 Mac（实验性，可选）

1. 在支持 [v1 接口的 AutoMAA](https://github.com/Rememorio/AutoMAA/blob/253c518f249425174bd863345cc5224a65db1854/docs/guide/remote-access.md) 中设置可从 HA 访问的 HTTPS 地址，确保证书受 HA 信任。使用可信网络。HTTP 本机试用模式不支持此接入。
2. 在 Mac 生成**只读**配对码，保持窗口打开。HA 添加 AutoMAA 集成时选「配对远程 Mac」，填写 HTTPS 地址和 12 位配对码。地址只含协议、主机名和可选端口，例如 `https://mac.example:62480`。不要粘贴含配对码的完整二维码链接。
3. 只读验证通过后，HA 每 60 秒为所有远程实体共享一次状态查询。卡片数据来源选「远程 HTTPS」或设置 `source: remote`。本版限一台远程 Mac。

配对只在用户提交时发起。集成核对 `device.canControl` 明确为 `false` 后才保存会话。若误用了可控制的码，会拒绝保存并尝试撤销刚配对的设备。若在配对过程中断线，请在 Mac 检查并移除残留授权。配对码不写入配置条目。会话凭据保存在 HA 的配置条目中，请保护配置目录和备份，不要分享。

- 网络异常或快照无效时，远程实体变为不可用。恢复后会再次读取。不会将连接失败解释为空闲。
- 收到 401 时，HA 提示重新配对。输入同一 Mac 的新只读码，已有实体 ID 保留。正常重载不撤权。删除远程集成时尝试撤销对应设备，离线时请到 Mac 手动移除。
- 配对、状态和撤销使用 `POST /api/v1/pair`、`GET /api/v1/status` 和 `POST /api/v1/logout`。管理员主动查看报告时，先复查只读状态，必要时再读 `GET /api/v1/reports/{id}`。无控制指令，不跟随重定向，单次请求超时 10 秒，读取上限 2,000,000 字节。

### 添加 AutoMAA 卡片

添加集成后刷新浏览器，打开一个允许编辑的仪表盘，选择「编辑 → 添加卡片」，搜索 **AutoMAA** 并保存。集成会注册卡片资源，保留用户已有的仪表盘布局。无需单独安装前端插件、指定实体 ID 或启动测试环境。

也可在仪表盘的手动卡片中填写 YAML。

```yaml
type: custom:automaa-card
source: auto
```

- `auto` 优先显示远程 AutoMAA，其次使用本地文件，同时显示已添加的其他客户端。只有未添加其他来源时才选择演示。若来源暂时无法识别，卡片提示检查来源并保留可用的其他客户端。
- `ecosystem` 只显示 MAA CLI、MaaCore、Windows MAA 和手动启用的实验来源。每个来源独立刷新。超过 5 分钟、文件损坏或读取失败时，该来源显示不可用。
- `remote` 只显示远程状态。`file` 只显示本地快照。`demo` 只显示内置演示。固定来源后，缺失数据会显示提示，不会切换到另一种来源。
- 卡片通过 HA 的设备和实体注册信息识别方案，按当前序号排列。请保持「运行状态」和「方案序号」实体启用。点击指标可打开 HA 原生详情。时间按 HA 配置的时区显示。
- 若卡片没有出现在列表中，确认已复制整个 `custom_components/automaa` 目录（含 `www`），集成加载成功后重新加载页面。

## 实体与提醒

| 范围 | 实体 |
| --- | --- |
| 全局 | 运行状态、运行进度、当前方案序号、下次定时、快照时间、进度更新异常 |
| 每个方案 | 方案序号、上次运行结果、失败步骤数、未确认作战数、预计理智、实测理智、预计回满时间、理智读数覆盖率、方案下次定时、待核对作战提醒、方案需要人工核对 |

- **身份**　实体按来源和方案 UUID 关联。方案设备名包含 UUID 前八位，当前顺序见「方案序号」。账号序号可能因配置改变而重排，仅作为当前读数的属性。新增方案自动发现，移除的方案在当前会话中显示不可用。
- **理智**　优先选择最早回满的账号。实测、估算、上限、采集时间与回满时间始终来自同一条记录。旧快照没有回满时间时显示最近实测，未给出的值保持未知。覆盖率属性另含有效读数和启用账号数量。
- **历史**　只看上游历史窗口中每个方案的最新记录。失败与未确认分别取自 `failedSteps` 和 `unconfirmedSteps`。缺失表示未知，零表示明确没有。无需执行的步骤也可能未计入完成数。
- **续跑**　未确认数大于零时打开「有待核对的作战结果」，明确为零时关闭。缺失计数时，原有开启状态在同一次加载中保留，属性 `count_known` 会标记为假。「方案需要人工核对」独立显示当前 `needsReview`。重载、重启或方案被移除后不保留记忆。
- **通知**　可在 HA 中按提醒实体从关闭变为开启触发自动化，续跑仍为开启时不会因运行 ID 变化再次触发。这种规则会忽略首次加载已经开启以及从未知变为开启的情况。需要时可另设初始化规则。集成本身不向外发送消息。

## Python 状态库

[automaa_status](custom_components/automaa/automaa_status/__init__.py) 是同一份纯 Python 源码。HA 随组件加载，其他项目可直接安装 `dist/automaa_status-0.8.0-py3-none-any.whl`。共享层只依赖 Python 3.10+ 标准库。`Plan.reading` 保留单个优先回满账号的摘要，`Plan.readings` 按账号编号保存该方案的全部有效读数。AutoMAA 快照的 `active`、`history` 和 `history_complete` 用于本地关联和去重，不能直接作为通知正文。[实测理智与上号提示](custom_components/automaa/automaa_status/insights.py) 只接收已经校验的快照和时钟，调用者负责数据时效与展示权限。其他客户端使用独立的 [Observation](docs/ecosystem.md)，不虚构方案、账号或理智。

```python
from pathlib import Path
from automaa_status import read_snapshot

snapshot = read_snapshot(Path("custom_components/automaa/demo.json"))
print(snapshot.state, snapshot.progress)
for plan in snapshot.plans.values():
    print(plan.number, plan.outcome, plan.unconfirmed, plan.pending)
```

下一次读取同一来源时传入 `previous=snapshot`，以保留待核对状态。已解码的对象用 `project(payload, previous=snapshot)`。无效数据会抛出 `InvalidStatus`。

[共享 HTTPS 客户端](custom_components/automaa/automaa_status/remote.py) 负责请求格式、只读权限检查和状态解析。[HA](custom_components/automaa/transport.py)、[AstrBot](astrbot_plugin_automaa/pairing.py) 和 [Watch](automaa_watch/transport.py) 各自提供传输层并独立配对。撤销其中一个设备的配对不影响另外两个。

[聊天预览](examples/astrbot_preview.py) 只负责格式化，默认拒绝查询，授权群聊只显示全局状态。[AstrBot 插件](astrbot_plugin_automaa/main.py) 还会校验接收方、发送者、消息类型和群号。聊天预览使用 UTC，插件显示北京时间。

## 上游依据

[beta.8 模拟快照](tests/fixtures/automaa-v1-beta8.json)由上游的 `RemoteStatus` 生成。用[离线测试](docs/verification.md#计划提醒如何跨轮次核对)即可核对现有 v1 数据，无需编译或运行 AutoMAA。

维护者也可以[用本地 AutoMAA 提交生成新快照](docs/verification.md#对照本地-automaa-版本)，检查 HA 和 Watch 对新版本的判断。检查只用模拟配置和历史，不需要上游添加测试文件。

使用 [AutoMAA v1 接口文档](https://github.com/Rememorio/AutoMAA/blob/253c518f249425174bd863345cc5224a65db1854/docs/development/remote-status.md) 和[维护者对计数语义的说明](https://github.com/Rememorio/AutoMAA/pull/12#issuecomment-8061186404)。实体共用 [Home Assistant 的 DataUpdateCoordinator](https://contributors.home-assistant.io/core/integrations/fetching-data/)。配对和授权逻辑见 [上游 RemoteServer.swift](https://github.com/Rememorio/AutoMAA/blob/253c518f249425174bd863345cc5224a65db1854/Sources/AutoMAAKit/RemoteServer.swift)。
