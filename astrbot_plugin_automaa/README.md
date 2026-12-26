# MAA 与 AutoMAA 查询与提醒

通过 AstrBot 的 aiocqhttp 适配器使用 OneBot v11，在 QQ 查询状态或订阅 [AutoMAA Watch](../docs/webhook.md) 的异常和恢复提醒。插件用固定规则处理命令，不调用模型，不执行游戏任务。**默认没有授权用户，主动提醒关闭。** 升级不会自动订阅已有查询者。

## 先用模拟数据体验

在仓库根目录准备好[离线测试环境](#本地开发)后，运行 `make notify-demo`，或在 macOS 双击 `simulate-qq.command` 手动体验。双击入口会重新打包本地插件和 Watch。两种方式都使用临时数据，不需要真实 QQ 号、密钥或 AutoMAA，也不会启动 NapCat、游戏或监听端口。

在交互式模拟器中逐行输入，默认身份是虚构的授权好友。

```text
MAA 订阅
模拟异常
模拟异常
模拟恢复
MAA 订阅状态
MAA 退订
模拟异常
退出
```

第一次异常应收到「方案 2 · 有 1 步结果未确认」，第二次只显示状态未变。恢复时收到「核对提醒已解除」。退订后没有新消息。`模拟异常` 和 `模拟恢复` 只在本机演示脚本中生效。输入 `群聊`、`访客` 或 `私聊` 切换模拟身份。

## 私聊指令卡

授权好友发送 `MAA 卡片` 可获得内置图片和一份可复制的文字菜单。发送 `MAA 菜单` 只回文字。图片随插件打包，生成回复时无需网络、模型或字体。找不到图片时仍可查看文字。群聊不提供指令卡和数字快捷指令。

| 发送 | 等同于 | 返回内容 |
| --- | --- | --- |
| `MAA 1` | `MAA 状态` | 已启用来源的状态 |
| `MAA 2` | `MAA 理智` | AutoMAA 理智估算 |
| `MAA 3` | `MAA 上次` | AutoMAA 最近结果 |
| `MAA 4` | `MAA 计划` | AutoMAA 计划 |
| `MAA 5` | `MAA 官方 状态` | 选中的 MAA CLI、MaaCore 和 Windows MAA |
| `MAA 6` | `MAA AutoMAA 状态` | 只查 AutoMAA |
| `MAA 7` | `MAA 回满` | 所有方案按预计回满时间排序，标出早于下次定时的账号 |
| `MAA 8` | `MAA 异常` | 进度停滞、失败、未确认、需核对的方案和其他来源的异常 |
| `MAA 9` | `MAA 今日` | 按北京时间开始日期统计快照当天已结束的运行 |
| `MAA 10` | `MAA 历史` | 按开始时间倒序查看最近 5 次已结束的运行 |
| `MAA 11` | `MAA 进度` | 当前方案、进度、已运行时长、距上次更新多久 |
| `MAA 12` | `MAA 来源` | 已启用来源的快照生成时间、有效期或不可用原因 |
| `MAA 13` | `MAA 账号` | 各方案的账号理智与缺失读数 |
| `MAA 14` | `MAA 方案` | 账号数、读数覆盖、定时、上次结果及核对提示 |
| `MAA 15` | `MAA 官方 上次` | MAA CLI、MaaCore 和 Windows MAA 当前能确认的结果 |
| `MAA 16` | `MAA 提醒` | 本人的订阅状态及待发数量，与 `MAA 订阅状态` 相同 |

**按编号细查**　`MAA 方案 2` 查方案 2，`MAA 账号 1` 列出方案 1 的账号，`MAA 账号 1 2` 查方案 1 中的第 2 个账号。编号来自快照，无需发送账号名。列表最多显示 10 项，方案概览最多 8 项，超出会提示剩余数量。每个菜单编号都只读，只有文字订阅和退订指令会改变提醒设置。

**如何读结果**　回满和运行时长以快照生成时间为基准。理智来自 AutoMAA 已有的实测和估算，缺少回满时间的账号不会参与排序。下次定时前回满只提示时间关系，无法预知期间的实际消耗。今日和历史仅覆盖 AutoMAA 返回的记录，同一运行只计一次，重复、缺字段或时间无效会提示不完整。内置演示的“今日”是演示快照的日期。Windows 的轮询和命令回执不能证明作战完成。

收到卡片或菜单后，120 秒内可在原私聊回复一次编号 1 到 16。选择、发送另一条 MAA 指令、插件重载或超时都会结束本次选择。其他时候请使用带 `MAA` 前缀的指令。多个插件共用同一私聊时，可关闭 `menu_numbers`，让其他插件处理所有纯数字。内置演示只有 AutoMAA，未启用官方来源时 `MAA 5` 和 `MAA 15` 会说明该来源未启用。

个人号发送标准图片和文字，图片本身不能填入输入框。[AstrBot 4.29.4 的 OneBot 适配器](https://github.com/AstrBotDevs/AstrBot/blob/v4.29.4/astrbot/core/platform/sources/aiocqhttp/aiocqhttp_message_event.py#L87-L110)会把按钮转成文字。仓库的[官方 QQ 机器人按钮示例](../examples/qq-keyboard.json)是供具有自定义按钮权限的应用参考的 `keyboard` 字段，未接入个人号。按[腾讯按钮协议](https://github.com/tencent-connect/bot-docs/blob/main/docs/develop/api-v2/server-inter/message/trans/msg-btn.md#L42-L60)，`action.type=2` 和 `enter=false` 表示填入指令并等待用户发送。模板或自定义按钮需按官方平台要求开通。离线网页使用该示例预览交互。按钮可见性不能代替服务端鉴权。

## 消息与权限

| 消息 | 授权好友私聊 | 同时授权的群和成员 |
| --- | --- | --- |
| `MAA 状态` | 当前方案、进度、异常与已启用的额外来源 | 整体状态和 AutoMAA 进度 |
| `MAA 方舟 状态` | 只看方舟各来源 | 只显示整体状态 |
| `MAA 官方 状态` | 已启用的 MAA CLI、MaaCore、Windows MAA | 只显示整体状态 |
| `MAA CLI 上次` / `MAA Core 上次` | 当前快照中能确认的结果 | 提示使用私聊 |
| `MAA 理智` | 每个方案优先回满的账号、预计理智、回满时间及覆盖数 | 提示使用私聊 |
| `MAA 上次` | 最新结果、失败数、未确认数、待核对提示 | 提示使用私聊 |
| `MAA 计划` | 各方案下次定时 | 提示使用私聊 |
| `MAA 订阅` | 开启自己的私聊提醒，重复订阅不增加副本 | 提示使用私聊 |
| `MAA 订阅状态` | 查看自己的订阅状态及待发送数量 | 提示使用私聊 |
| `MAA 退订` 或 `MAA 取消订阅` | 清除自己的订阅和待发消息 | 提示使用私聊 |

支持 `/maa 状态` 等写法，时间为北京时间。匹配到的 MAA 命令不会交给默认大模型。未授权用户、临时会话、匿名群消息和机器人自己的消息均不回复。群聊无法订阅，也不会收到主动推送。已交给 OneBot 的消息无法通过退订撤回。

## 安装和查询

在 AstrBot 插件管理页上传 `astrbot_plugin_automaa.zip`。从源码安装时，先在整合仓库根目录执行 `make astrbot` 或 `python3 -I -S -B tools/build_astrbot.py`，上传 `dist/` 中的 ZIP。单独复制源码子目录会缺少共享模块。

插件安装在独立运行的 AstrBot 中，需先配置好 aiocqhttp 适配器。**只需要查询时，保留 `notify_mode=off`。** 查询不依赖 Home Assistant、Watch 或额外的入站端口。默认使用演示数据，无授权用户。

| 设置 | 含义 |
| --- | --- |
| `bot_id` | 机器人自己的 QQ 号，必须与收到的事件一致 |
| `users` | 允许查询及申请订阅的好友 QQ 号列表，每项为数字字符串。单纯加入列表不会推送 |
| `groups` | 可查询整体状态的群号列表，群成员也须在 `users` 中。默认关闭 |
| `menu_numbers` | 默认开启。只允许在发送菜单的同一个平台实例、机器人账号和好友私聊中选择一次数字 |
| `source` | `demo` 仅用内置虚构快照，`file` 读取插件数据目录的 `status.json`，`https` 按需读取已配对 Mac，`off` 只查询额外来源 |
| `extra_sources` | 默认空列表。按需逐项添加 `maa-cli`、`maa-core`、`maa-wpf`。`demo` 忽略此项 |
| `mxu_port` | 默认 0，读取 `sources/mxu.json`。仅启用 `mxu` 后可填同一网络命名空间中的本机 MXU 端口 |
| `max_age` | 文件与 HTTPS 快照的最长有效秒数。默认 300，有效范围为 1 至 86400 的整数 |
| `notify_mode` | `off` 默认不监听。`https` 直接接收 HTTPS。`proxy` 仅允许本机代理转发 |
| `notify_host` | HTTPS 监听 IPv4 地址，默认 `127.0.0.1`。代理模式只接受这个地址 |
| `notify_port` | 监听端口，默认 `18419`。仅在开启提醒时使用 |

插件数据目录通常为 `data/plugin_data/astrbot_plugin_automaa/`。文件模式支持 Runner 输出或带 `status` 的响应对象。由外部程序定期更新，建议原子替换。读取失败不会切回模拟数据。查询与提醒相互独立。只开启提醒不会自动更新查询用的 `status.json`，请注意查询结果的来源和时间。

### 同时查看多个客户端

例如，已配对的 Mac 加上本地 MAA CLI 可选 `source=https`、`extra_sources=["maa-cli"]`。只看官方 MAA 时选 `source=off`。文件从插件数据目录下的 `sources/<来源>.json` 读取。MaaEnd 使用的 `mxu` 仅供协议实验，默认关闭。详见仓库中的[多来源指南](../docs/ecosystem.md)。

授权好友可发送 `MAA AutoMAA 状态`、`MAA CLI 状态`、`MAA Core 状态` 或 `MAA Windows 状态`。`MAA 理智`、`MAA 计划` 和未指定来源的 `MAA 上次` 继续只读取 AutoMAA。其他客户端的「上次」只解释最新快照，无法回溯完整历史。Windows 的成功回执只表示命令回执成功。

同一来源的并发查询共享一次读取。失败来源会单独标出，其他来源仍可查询。群聊隐藏方案、队列位置、任务计数与时间。指令没有控制功能。独立 HTML 预览里的填入按钮仅模拟输入体验，插件在 OneBot 上发送文本。

### 配对远程 Mac

1. 在 Mac 上启用 [AutoMAA v1 远程访问](https://github.com/Rememorio/AutoMAA/blob/a9e32421b9c29cdf9efa62e28fddc0a9d76429a7/docs/guide/remote-access.md)。从 AstrBot 所在网络确认 HTTPS 地址能访问、主机名匹配且 Python 信任证书。生成一个新的**只读**配对码，保持窗口打开。
2. 在 AstrBot 主机上使用与服务相同的系统用户和 Python 环境，进入包含 `data/` 的工作目录。容器部署时，在容器内运行，并持久化插件数据目录。将下方示例地址换成 Mac 的 HTTPS 地址，只填主机名和可选端口。按终端提示输入 12 位码。

   ```sh
   python3 -I -B data/plugins/astrbot_plugin_automaa/pairing.py pair --origin https://mac.example:62480
   ```

3. 在插件设置填好 `bot_id` 和 `users`，将 `source` 设为 `https`，保存后重载插件。授权好友私聊发送 `MAA 状态`。初次建议让 `groups` 留空。

使用自定义数据目录时，给 `pair` 和 `logout` 都加上 `--data-dir /绝对路径/astrbot_plugin_automaa`，指向 AstrBot 的插件数据目录。脚本使用 AstrBot 环境中的 `aiohttp`。非交互式部署可显式选择 `--code-stdin`，由安全的输入源提供一行配对码。请勿把配对码粘贴到聊天、命令参数、二维码链接或插件配置。

配对命令为 `AutoMAA AstrBot` 创建设备。只有确认 `device.canControl` 为 `false` 才保存 `query.session.json`。每次查询都会重新验证权限。macOS 和 Linux 上，会话文件须由服务用户拥有，权限设为 `0600`，所在目录须归该用户所有，且禁止组和其他用户写入。请保护此文件及备份，不要与其他集成共用凭据。

#### 如何判断数据是否有效

| 收到的提示 | 含义与处理 |
| --- | --- |
| AutoMAA 在线 | 本次已通过 HTTPS 取得有效快照。私聊显示快照生成时间距今多久 |
| 进度长时间未更新 | 本次快照仍有效，上游报告当前任务进度停滞 |
| 快照已过期 | `generatedAt` 距今超过 `max_age`。检查文件导出程序或远程状态源，相关查询均暂停展示该来源的旧数据 |
| 时间异常或倒退 | 时间领先本机超过 60 秒，或早于当前来源上一次有效快照。请检查设备时钟和数据来源 |
| 暂时无法获取最新状态 | 网络异常、请求超时或服务暂不可用。恢复后再次查询即可 |
| 配对失效或权限异常 | 在 Mac 核对设备权限，必要时按下方步骤重新配对 |

仅授权用户的有效查询会发起 `GET /api/v1/status`，并发查询共享正在进行的请求。插件不轮询，也不调用控制或战报接口。HTTPS 请求超时设为 5 秒，响应正文最多 2,000,000 字节，不跟随重定向。

遇到临时连接故障时，仅在授权私聊的 `MAA 状态` 回复里附上次成功读取的时间和状态摘要，明确标为「上次记录」。摘要只在内存中使用，距上次成功读取超过 24 小时不再展示。重载、发现会话更换或失效、只读验证失败后清除。群聊不回放历史数据。

#### 撤销或重新配对

在同一工作目录执行以下命令，仅撤销此插件的设备授权。

```sh
python3 -I -B data/plugins/astrbot_plugin_automaa/pairing.py logout
```

服务确认撤销或返回 401 后删除对应的本地文件。断线时保留文件，恢复后重试。再次执行 `pair` 可使用新的只读码，原文件不会被覆盖。若配对中断、文件损坏或 Mac 已更换，请在原 Mac 上检查并移除残留授权，确认后再移走旧文件。切换到 `demo` 或停用插件不会撤销配对。

## 可选的实际投递

以下步骤供正式部署使用。只体验离线演示时跳过整节。一个接收端应对应一个可信 Watch 来源。所有订阅者看到同一来源的方案提醒，请只授权可以查看全部提醒的好友。

1. 配置 `bot_id` 和 `users`。在插件数据目录创建 `watch.secret`，写入双方约定的高熵单行密钥，至少 32 字节，文件不超过 1024 字节。建议由密码管理器生成。macOS 或 Linux 下文件权限设为 `0600`。不要把密钥写入聊天消息、仓库或命令行参数。
2. 选用一种监听方式，保存配置后重载插件。配置错误会关闭接收端，查询仍可用。
   - `https` 模式在同一目录提供 `watch.crt` 证书链和 `watch.key` 对应的未加密私钥，私钥权限为 `0600`。Watch 需要信任证书且主机名匹配。跨设备部署请使用受保护的私网地址，并限制访问范围。
   - `proxy` 模式由同机反向代理提供 HTTPS，仅转发 `POST /automaa/events` 到 `http://127.0.0.1:18419/automaa/events`。保留原始请求体、`Content-Type`、`Idempotency-Key`、`X-AutoMAA-Timestamp`、`X-AutoMAA-Signature`。容器中的回环地址属于容器自身。Watch 只连接代理的 HTTPS 地址。
3. 从授权好友私聊发送 `MAA 订阅`，再用 `MAA 订阅状态` 确认。接收端按订阅时的适配器实例、机器人和好友绑定。切换适配器前先退订再订阅。
4. 在 Watch 环境中设置 `AUTOMAA_WEBHOOK_URL` 为对应的 HTTPS 地址，例如 `https://alerts.example:18419/automaa/events`，设置 `AUTOMAA_WEBHOOK_SECRET` 为同一密钥。按照 [Watch 投递说明](../docs/webhook.md#开启-https-投递) 为发送端单独指定 `--state-dir` 并启用 `--send`。两台设备需要校准时钟。
5. 默认接收运行异常、进度恢复、人工核对及其解除、状态源失联、恢复和配对异常。计划与理智提醒分别由 Watch 的 `--schedule-grace-minutes`、`--sanity-lead-minutes` 开启。完整列表见 [13 种事件](../docs/webhook.md#收到哪些事件)。

### 送达、重试和隐私

- 接收路径固定为 `POST /automaa/events`。只接受不超过 64 KiB 的签名 JSON，验签窗口为前后 300 秒。事件不能指定收件人或提供任意 QQ 消息正文。插件仅使用受支持的字段生成纯文本。
- `202` 表示已持久化接收结果，`204` 表示该 ID 和正文已经处理。无订阅者时同样确认接收，不补发给新订阅者。`401` 表示签名、时间窗或请求头无效，`400` 表示事件数据不符，`409` 表示已使用相同 ID 发送不同内容。接收端暂不可用或容量耗尽时返回 `503`。
- 私聊按收件人分别排队。OneBot 需返回消息 ID，失败或 8 秒超时会重试，等待从 30 秒逐步增长到 15 分钟。每次发送前核对当前权限和订阅，撤权会清理相应待发项。OneBot 确认不代表用户已读。若消息实际发出但回执丢失，重试可能重复到达。
- 本机 `notifications.sqlite3` 保存订阅者、机器人和适配器标识、待发提醒文本、事件 ID 和摘要。成功后移除对应待发文本。去重记录和未送达项最多保留 7 天，最多 4096 个事件。正常重载保留队列。停用插件只暂停处理，永久取消请先退订。不要分享数据库或把它随插件一起打包。

## 本地开发

在项目根目录准备隔离的 Python 3.12+ 环境。以下示例使用 Python 3.14。首次安装依赖需要可用的包源。

```sh
python3.14 -m venv .lab/venv
.lab/venv/bin/python -m pip install 'astrbot==4.29.4' 'aiocqhttp==1.4.4' pycryptodome cryptography
make notify-demo
make test-astrbot
```

`make test-astrbot` 使用实际打包的 ZIP 和 Watch 程序。测试把 OneBot 反向 WebSocket 的最后一跳替换为两个本地收件箱，并在内存里完成 TLS 握手和 HTTP 解析。没有真实 QQ、网络连接或外部进程调用。正式环境的全局白名单、唤醒规则、限流、证书部署和 NapCat 仍需另行验证。

按整合仓库的[开发环境说明](../README.md#在本机试用)准备好 `.venv` 后，可另行执行 `make test-https`，通过仅监听 `127.0.0.1` 的模拟服务验证安装包中的配对命令、HTTPS 查询、超时恢复和撤权。

也可在打包后执行 `.lab/venv/bin/python -I -B tools/onebot_lab.py --chat`。原来的 `--pipe` 仅从标准输入读取一行包含 `bot`、`sender` 字符串的 JSON 和后续逐行 OneBot 事件，输出 `READY` 和 JSON 查询回复。此模式固定使用演示数据，不订阅、不监听、不允许群聊。
