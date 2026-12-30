# 在 HA 和 AstrBot 中查看多个 MAA 客户端

在装好开发依赖的仓库内运行 `make ecosystem-demo`，打开 `dist/maa-ecosystem-demo.html`。六组虚构场景各有 44 个 HA 实体和 52 条查询回复，包含编号、别名和图片指令。先试「运行中」和「数据过期」，观察 MaaCore 数据过期时，AutoMAA 和 MAA CLI 是否仍能正确显示。点击指令按钮填入文字，按回车回放结果。

想测试推送时，点击输入框下方的「试用分类提醒和每日汇总」打开同目录的 `astrbot-reminders-demo.html`。选好分类后先填入指令，再模拟发送，随后可以逐一触发事件。该页使用独立的模拟好友，订阅设置只在当前页面生效，不改变查询页的 `MAA 16` 回复。两个页面均无需登录或启动后台服务。

**从预览到私聊**　个人 QQ 的图片卡片用于看状态。预览页的指令按钮可以填入网页输入框。点「复制指令」后，手动粘贴到 QQ 发送。页面不会读取剪贴板，不会打开 QQ 或自动发送。没有复制权限时可对选中的文字手动执行复制。

## 选哪种来源

| 来源 | 读取方式 | 可以确认 | 限制 |
| --- | --- | --- | --- |
| AutoMAA | v1 只读 HTTPS 或 `status.json` | 任务进度、方案、理智、定时、历史与待核对项 | 需要支持 v1 的版本。Watch 还可以调用支持 `--status` 的 Runner |
| `maa-cli` | 实时任务日志产生的 `maa-cli.json` | 任务链开始、完成、停止、错误和全部任务结束 | 只跟踪输入流中的事件。进程安静时会过期 |
| `maa-core` | 已持有实例的上层程序转发回调，写出 `maa-core.json` | 与 CLI 相同的任务链状态 | 需要已有调用方传入消息编号，不能直接接管其他 GUI 创建的实例 |
| `maa-wpf` | Windows MAA 通知、轮询或命令回执产生的 `maa-wpf.json` | 最近通知时间、收到轮询、最近一次命令回执 | 不从通知正文或命令回执推断关卡结果。不会下发任务 |
| `mxu`（实验） | 本机 MXU 的 HTTP 状态，或 `mxu.json` | 实例数、连接数、运行数、任务位置与可确认的结果计数 | 用于运行 MaaEnd 的 MXU 实例。看不到游戏里的体力或角色，不能根据任务序号推断进度百分比 |

四个附加来源各对应一个文件和一份状态。每个文件只保留最新观测，建议每个来源只运行一个写入者。一个 MXU 服务可以包含多个实例。若同一份方舟运行同时接入多个来源，各行独立显示，计数不会相加。

## 使用模拟输入验证采集

在项目根目录运行 `make watch`。下面的示例只向新建的临时目录写数据，不调用 maa-cli、MaaCore 或游戏。macOS 和 Linux 可用 Python 3.10+。

```sh
work="$(mktemp -d)"
app=dist/automaa-watch.pyz
printf '%s\n' 'Fight Start' 'Fight Completed' 'AllTasksCompleted' |
  python3 -I -S -B "$app" collect maa-cli --directory "$work/sources"
printf '%s\n' '{"msg":10001}' '{"msg":10000}' '{"msg":3}' |
  python3 -I -S -B "$app" collect maa-core --directory "$work/sources"
python3 -m json.tool "$work/sources/maa-cli.json"
python3 -m json.tool "$work/sources/maa-core.json"
```

第一个文件的 `outcome` 为 `completed`，第二个为 `failed`。回调 `3` 只表示这一轮已经结束，之前的失败会保留。CLI 识别明确的任务链名称和 `Start`、`Completed`、`Error`、`Stopped`、`AllTasksCompleted`。支持无前缀的实时文本或带时间的本地日志。无前缀的文本按收到时间记录，不要用它回放历史文件来估计实时状态。空跑的 `Unstarted` 和无关日志不会生成新状态。没有有效事件时，采集程序退出码为 1。

真实接入时，向标准输入持续写入一个实例的事件。MaaCore 每行只需要 `{"msg":10001}` 一类 JSON，不要附加回调详情、用户数据或截图。支持 `10001` 开始、`10002` 完成、`10000` 出错、`10004` 停止和 `3` 结束。可以在使用共享库的进程中直接创建 `TaskObserver("maa-core")` 并调用 `callback(msg, utc_datetime)`。日志或回调到达的间隔超过有效期后，当前状态就无法确认。

## 接入 maa-cli 日志

[maa-cli 0.7.9](https://github.com/MaaAssistantArknights/maa-cli/releases/tag/v0.7.9) 新增卫戍协议（`StrongholdProtocol`）。如果普通作战已完成、卫戍协议失败，采集结果应为完成 1 项、失败 1 项，整轮 `failed`。更新采集端的 Watch 即可识别这个任务名，既有状态文件格式不变。

在启动 maa-cli 的环境中将 `MAA_LOG` 设为 `info`，或在默认日志级别下加一次 `-v`。默认的 `warn` 看不到任务开始、完成和整轮结束。日志通常写入标准错误流，使用 `--log-file=路径` 后改写到文件。[日志选项与格式](https://github.com/MaaAssistantArknights/maa-cli/blob/v0.7.9/crates/maa-cli/src/log.rs#L8-L85)

- 把一个实例的实时日志接到 `collect maa-cli` 的标准输入。若同时接入多台设备，请为每台设备使用单独目录和进程。
- 日志文件的时间按采集端本地时区解析。建议在运行 maa-cli 的设备上采集，只把生成的 `maa-cli.json` 交给其他平台。不要上传原始日志。
- 如果只有错误提示、没有成功进度，先核对日志级别和实际输出流。若快照过期，请确认输入仍有新事件。采集器不会定期重写旧状态。

## Windows MAA

在 Windows MAA 所在电脑上运行接收端。使用仅当前用户可写的目录和私有环境变量。对外仅使用固定的事件类型，原始凭据、通知标题、正文、命令 ID 和 `payload` 不写入文件。

| 用途 | 环境变量 | MAA 侧配置 |
| --- | --- | --- |
| 自定义 Webhook，推荐 | `AUTOMAA_WPF_TOKEN`，至少 16 个可打印 ASCII 字符，建议使用独立随机值 | URL 为 `http://127.0.0.1:18420/maa/webhook`，请求头 `Authorization: Bearer <同一令牌>`，JSON 模板 `{"event":"notice"}` |
| 观察远控轮询，可选 | 同时设置 `AUTOMAA_WPF_USER` 和 `AUTOMAA_WPF_DEVICE`，与本机 MAA 设置一致 | 取任务地址 `http://127.0.0.1:18420/maa/getTask`，汇报地址 `http://127.0.0.1:18420/maa/reportStatus` |

```powershell
py -3 -I -S -B .\automaa-watch.pyz collect maa-wpf --directory .\sources --port 18420
```

可以只配置通知，不用改变现有的远程控制服务。改填轮询地址会替换原有的任务来源。接收端只接受本机 JSON POST，请求体最多 64 KiB。取任务永远返回 `{"tasks":[]}`，因此正常使用时不会收到由本工具触发的命令回执。仅收到轮询不代表任务正在运行。Windows 只提供采集和演示，持久通知队列应运行在 macOS 或 Linux。

## 把同一批结果给 HA、AstrBot 和 Watch

- **Home Assistant**　将文件放在 HA 配置目录下的 `automaa/sources/`。在「设备与服务 → 添加集成 → AutoMAA」中选择「接入 MAA 客户端」。每个来源分别添加，读文件时端口填 0。新来源每 30 秒刷新。卡片 `source: auto` 同时展示 AutoMAA 和附加来源，`source: ecosystem` 仅展示附加来源。
- **AstrBot**　将目录放在 `data/plugin_data/astrbot_plugin_automaa/sources/`。配置 `bot_id` 和好友白名单，`extra_sources` 按需添加四个来源名。`source=off` 只查附加来源，`file` 或 `https` 额外查询 AutoMAA，`demo` 永远只查内置演示。`mxu_port=0` 使用文件。授权范围和指令见[插件说明](../astrbot_plugin_automaa/README.md)。
- **Watch**　无需 HA 或 AstrBot 就能本地观察。下面的命令只将提醒写到终端。每个来源要用独立队列目录。要启用好友通知，请另行设置[签名投递和订阅](webhook.md)。

```sh
python3 -I -S -B dist/automaa-watch.pyz watch --observation ./sources/maa-cli.json \
  --state-dir ./maa-cli-watch --interval 15 --text
```

POSIX 采集目录须为当前用户所有且权限为 `0700`，文件原子替换并设为 `0600`。分开部署时应按读者权限单独发布文件，避免暴露整个插件或会话目录。默认最大有效期为 300 秒，时钟超前 60 秒以上或时间倒退时拒绝使用。HA 针对这些附加来源固定使用 300 秒，AstrBot 和 Watch 可分别修改 `max_age`、`--max-age`。时间采用带时区的 UTC 格式。采集失败不会把旧时间刷新为当前时间。

Watch 第一次读到已有文件时建立基线。只会提示在监控中观察到的变化。两次轮询之间的短暂状态、连续多条通知可能合并。CLI 和回调来源没有事件时不会制造心跳，长时间未更新不能单独证明客户端掉线。查询和提醒各自独立，已有订阅接收允许投递到同一签名接收端的所有来源。

## 终末地 MXU（可行性验证）

**目前仅确认理论可行，未在真实终末地客户端上测试。** [MaaEnd v3.7.0 的构建流程](https://github.com/MaaEnd/MaaEnd/blob/v3.7.0/.github/workflows/install.yml#L333-L369)会在部分平台下载并打包 MXU。[MXU v2.13.1 的状态接口](https://github.com/MaaXYZ/MXU/blob/v2.13.1/src-tauri/src/web_server.rs#L653-L666)返回实例状态，[实例结构](https://github.com/MaaXYZ/MXU/blob/v2.13.1/src-tauri/src/commands/types.rs#L602-L640)包含连接、运行和任务映射。这说明客户端打开相应服务时有只读接入路径。具体发行包、授权和字段仍待实机验证。默认离线预览只显示 MAA 和 AutoMAA。

同机直读只要求 MXU 已提供本机 Web 服务。实验时可在 HA 或 AstrBot 中填写实际端口。常见默认值为 `12701`，以实际监听端口为准。只读取 `127.0.0.1` 的 `GET /api/maa/state`，不跟随重定向，不转发 AutoMAA 的凭据。放在不同容器或设备上时，回环地址指向各自环境。此时可在 MXU 端生成快照，通过已有的只读共享目录传递。无需开启 MXU 局域网访问。

需要给多个读者提供同一份状态时，可以使用 Watch。下面的命令会读取指定本机服务，只在需要接入该服务时运行。

```sh
python3 -I -S -B dist/automaa-watch.pyz collect mxu --port 12701 --directory ./sources --once
```

去掉 `--once` 后每 30 秒读取一次，`--interval` 可调。可选的 `--events` 模式使用安装了 aiohttp 的 Python，运行时去掉 `-S` 和 `--once`。它只订阅 `/api/ws`，收到 `state-changed` 或 `maa-callback` 后合并短时间内的重复事件，重新读取状态。WebSocket 消息本身不会写入快照。断开时继续轮询并尝试重新订阅。

只有单实例运行、队列索引与任务映射都可验证时才显示「第几项」。缺少映射时隐藏不完整的完成数和失败数。多个实例部分失败时，仍保留正在运行的实例计数。

## 实现依据与适用范围

- [MXU 2.13.1 的 Web 路由](https://github.com/MaaXYZ/MXU/blob/v2.13.1/src-tauri/src/web_server.rs)、[实例状态](https://github.com/MaaXYZ/MXU/blob/v2.13.1/src-tauri/src/commands/types.rs#L602-L640)、[事件封装](https://github.com/MaaXYZ/MXU/blob/v2.13.1/src-tauri/src/ws_broadcast.rs)和 [MaaEnd 的打包流程](https://github.com/MaaEnd/MaaEnd/blob/v3.7.0/.github/workflows/install.yml)。具体可用性取决于所用前端和版本。
- [maa-cli 0.7.9 的任务类型](https://github.com/MaaAssistantArknights/maa-cli/blob/v0.7.9/crates/maa-types/src/task_type.rs#L5-L25)、[回调日志](https://github.com/MaaAssistantArknights/maa-cli/blob/v0.7.9/crates/maa-cli/src/run/callback/mod.rs#L154-L181)与 [MaaCore 回调协议](https://docs.maa.plus/zh-cn/protocol/callback-schema.html)。
- [Windows MAA 远控协议](https://docs.maa.plus/zh-cn/protocol/remote-control-schema.html)和 [6.23.5 自定义 Webhook](https://github.com/MaaAssistantArknights/MaaAssistantArknights/blob/v6.23.5/src/MaaWpfGui/Services/ExternalNotification/CustomWebhookNotificationProvider.cs)。

本轮 MXU 与 Windows 测试使用本机协议模拟器。没有实机游戏运行、真实账号、跨设备或 Windows 系统测试。详见[验证记录](verification.md)。
