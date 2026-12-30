# AutoMAA Watch

AutoMAA Watch 在前台读取 [AutoMAA v1 状态](https://github.com/Rememorio/AutoMAA/blob/253c518f249425174bd863345cc5224a65db1854/docs/development/remote-status.md) 或[其他客户端的观测文件](ecosystem.md)。可输出中文、逐行 JSON 或向一个 HTTPS 地址投递事件。它独立于 Home Assistant 和 AstrBot，常规读取只用 Python 标准库。只有可选的 MXU 事件流需要 aiohttp。持久投递依赖 POSIX 文件锁，Windows 端只开放 `collect` 和 `demo`。

如果要发现家里 Mac 断电或休眠，**把监控进程放在另一台常在线设备上，用只读 HTTPS 配对**。同机运行时，整台 Mac 离线也会让监控一起停下。投递端自身无法上网时，消息会留在本机，恢复后才能送到。

## 先离线看效果

在仓库根目录使用 Python 3.11 或更新版本。只有第一条命令需要源码。也可用 `make watch-demo` 完成构建和中文预览。

```sh
python3 -I -S -B tools/build_watch.py
python3 -I -S -B dist/automaa-watch.pyz demo
python3 -I -S -B dist/automaa-watch.pyz demo --json
```

演示把 12 次模拟轮询压缩成 8 条变化。它不读用户配置、不配对、不启动程序，也不使用任何 Webhook 环境变量。下面是其中 3 条。

```text
2026-05-28 20:26:40 UTC  方案 2  有 1 步结果未确认，请在 Mac 上核对
2026-05-28 20:28:40 UTC  方案 2  核对提醒已解除
2026-05-28 20:29:40 UTC  方案 1  本次运行有 1 步失败
```

## 选择一种读取方式

下方的 `watch` 命令会实际读取指定的数据源。默认每轮结束后等待 60 秒，按 Ctrl+C 退出，不安装后台服务。先用 `--once --text` 检查一次。返回 0 且没有输出，表示当前没有新的提醒。去掉 `--once` 持续观察，去掉 `--text` 改为每行一个 JSON 对象。`--text` 和 `--send` 互斥。

### 读取单个客户端的脱敏结果

先用 [collect](ecosystem.md) 生成当前快照。使用 `watch --observation /path/to/sources/mxu.json` 监控一个来源。文件名必须与来源一致。每个来源使用独立的 `--state-dir`。额外来源不支持定时或理智提醒。它们的通知内容只有固定的 `source` 字段，接收端选择对应的中文提示。

### 和 AutoMAA 在同一台 Mac

填入自己信任的 AutoMAARunner 可执行文件的绝对路径。路径取决于安装位置。

```sh
python3 -I -S -B dist/automaa-watch.pyz watch \
  --runner "/Applications/AutoMAA.app/Contents/MacOS/AutoMAARunner" \
  --state-dir "$HOME/.automaa-watch/local" --once --text
```

只执行指定程序的 `--status`。默认由 Runner 读取当前用户的 AutoMAA 数据。隔离测试时补上 `--data-directory "/绝对路径/模拟数据"`，只可用于 `--runner`。不经 shell 拼接命令，执行超时为 10 秒，不传递 Webhook 地址和密钥。监控不执行游戏任务。

### 已有程序持续导出 JSON

```sh
python3 -I -S -B dist/automaa-watch.pyz watch \
  --file "/绝对路径/status.json" --state-dir "$HOME/.automaa-watch/file" --text
```

支持 Runner 输出或含 `status` 字段的响应，单次上限 2,000,000 字节。建议导出程序先写临时文件再原子替换。时间固定的旧文件会过期，体验功能请用 `demo`。

### 从另一台设备读取 Mac

先在 Mac 开启远程访问，使用监控程序所在设备的 Python 信任、主机名匹配的 HTTPS 证书。在 AutoMAA 生成**只读**配对码，保持配对窗口打开。把示例地址换成实际地址。

```sh
python3 -I -S -B dist/automaa-watch.pyz pair \
  --origin https://mac.example:62480 \
  --session "$HOME/.automaa-watch/mac.session.json"

python3 -I -S -B dist/automaa-watch.pyz watch \
  --session "$HOME/.automaa-watch/mac.session.json" \
  --state-dir "$HOME/.automaa-watch/remote" --text
```

配对码在提示时输入，或用 `--code-stdin` 从可信的标准输入读取一行。工具在 AutoMAA 中显示为 `AutoMAA Webhook`。新配对如果带控制权限，工具会尝试撤销它并拒绝保存。只使用配对、状态、退出三个接口，不共享 HA 的会话。不要将链接、配对码或 Cookie 放到 Git 中。

撤权前先停止监控。运行下列命令撤销指定的独立配对，成功或会话已失效后移除本地文件。网络不可达时保留文件，必要时在 Mac 手动撤销。重新配对后重启监控，同一来源和目的地可继续使用原状态目录。

```sh
python3 -I -S -B dist/automaa-watch.pyz logout \
  --session "$HOME/.automaa-watch/mac.session.json"
```

## 收到哪些事件

第一次读取会记录已有运行，避免补发旧失败。仍需要人工核对的方案和已开启的理智预警会立即判断。去重使用本地运行和方案 UUID。对外的 `plan` 是事件发生时的显示序号，重新排序后可能变化，不能用作长期标识。

| 事件类型 | 触发条件 |
| --- | --- |
| `run.failed` | 新运行明确失败或 `failedSteps` 大于 0。`failed_steps` 可能为空 |
| `run.interrupted` | 新运行中断，缺少结束记录 |
| `run.partial` | 仅部分完成，未给出正数失败或未确认计数。不会将它算作确定的作战失败 |
| `run.stale` / `run.progress_resumed` | 同一运行在两份不同时间的连续快照中均标为停滞。只有同一运行恢复更新才报恢复 |
| `plan.review_required` / `plan.review_cleared` | `needsReview` 为真或存在未确认步骤。续跑不重复提醒，缺失汇总保留已知未确认状态，明确清零且无人工核对标记后解除。另有下述单次运行提醒 |
| `source.unavailable` / `source.recovered` | 默认连续 3 次无法读取、数据无效或过期才报警。重新得到有效快照时恢复 |
| `source.auth_required` | 会话被撤销、被拒绝或权限不合要求时立即提醒。恢复也使用 `source.recovered` |
| `schedule.unobserved` / `schedule.observed` | 可选。提前记住的开跑时间已过宽限期，空闲且找不到运行证据时提醒。后续观察到运行再通知 |
| `sanity.near_full` | 可选。方案内最早的有效回满时间进入预警范围，且早于下次运行或未安排运行。按方案合并，附带有读数的账号数和总数 |
| `integration.failed` / `integration.recovered` | 新观察到的任务失败或中断。确认完成后才报告恢复。仅空闲、停止和 Windows 命令回执均不算恢复 |
| `integration.unavailable` / `integration.restored` | 该来源的读数连续失效或重新可用。对于事件型来源，长时间没有新事件也可能过期 |
| `integration.notice` | 观察到新的 Windows MAA 通知时间。只保留最近一条时间，短时间内多条通知可能合并 |

当运行已完成且 `needsAttention=true`，没有失败、未确认或人工核对标记时，Watch 沿用 `plan.review_required` 的字段。此时 `needs_review=false`，`unconfirmed_steps` 为 0 或未提供时的 `null`。它仅提示查看这次运行，按运行去重，接收端不应等待对应的解除事件。旧版插件会显示通用核对提示。常规轮询不会拉取报告或转发原始原因。

来源时钟稍快、已经滚到下一次定时时，Watch 会在本机到点前保留已观察到的本轮计划。宽限期不会提前结束。

- `--interval 60`、`--max-age 300` 单位均为秒。超过最大快照年龄、时间倒退或未来超过 60 秒视为不可用。`--failure-threshold 3` 指连续失败次数。单次读取失败会使 `--once` 返回非零，事件仍遵循阈值。
- `--schedule-grace-minutes 15` 开启计划提醒。v1 只提供最近 20 次历史，且无法区分手动与定时开跑。忙碌时暂缓判断，监控中断、排程取消或记录不足时跳过。提醒只表示在观察窗口内没有看到该方案启动。它不证明任务一定漏跑，也不会补跑。
- `--sanity-lead-minutes 30` 开启预计回满提醒。当前正在执行的方案、缺失读数、未来读数和超过 24 小时的读数都跳过。理智是按自然恢复速度估计的，不能代表手机端最新消耗。
- 多个运行同秒开始、同秒结束时，监控优先采用新出现的运行 ID，之后记住该次选择。首次遇到冲突且无法区分先后时，保留未确认提醒。只有摘要的旧数据仍可提供方案计数，不能可靠识别每一次运行。
- 上游只保留有限历史。长时间离线或两次读取间出现过多运行时，已经移出历史的结果无法补回。

## 连续计划如何判断

假设 08:00 和 09:00 各有一次计划，宽限期为 15 分钟，Watch 在两次开始前都读到了对应的预计时间。

| 观察结果 | 计划提醒 |
| --- | --- |
| 08:15 仍未见记录，08:24 才发现 08:20 的启动 | 第一次提醒未见启动，随后对 08:00 这一轮补一条已观察到启动 |
| 08:15 未见记录，下一次启动恰好在 09:00 | 09:00 的启动归入第二轮。第一轮不补发启动通知 |
| 两次都没有启动证据，来源持续正常且空闲 | 08:15 和 09:15 各提醒一次。重复读取不会重新提醒同一轮 |
| 期间只有短暂的读取失败或历史不全 | 缺少证据时暂停新的未启动判断。此前已发出的提醒仍可由同一轮内有效的迟到记录解除 |

实际提醒发生在达到条件后的首次有效读取。监测按方案 ID 匹配，Webhook 事件包含当次方案序号和对应的 `scheduled_at` 字段。服务端时钟略快时，宽限期按本机与快照的较早时间核对。HA 和 Watch 会排除时间矛盾的记录。若同一份快照中的一个运行 ID 对应多个方案或多个启动时间，也不会用它确认启动或推断漏跑。

### 区分计划、启动和发现时间

AstrBot 收到新计划事件时，私聊会分行显示北京时间。举例来说，手机在 09:30 收到的消息可能如下。

```text
AutoMAA 提醒 · 方案 2
北京时间
计划 12-27 08:00
发现 12-27 08:15
🟡 已过宽限期
尚未观察到本次运行
```

如果 08:16 出现同一方案的启动记录，08:18 读到快照，开启启动时间后会收到第二条通知。

```text
AutoMAA 提醒 · 方案 2
北京时间
计划 12-27 08:00
启动 12-27 08:16
发现 12-27 08:18
🟠 已观察到方案启动
触发方式未知
```

「计划」取自 `scheduled_at`，「启动」取自当前快照中匹配这一轮的最早有效 `startedAt`，「发现」取自 Watch 的事件时间 `time`。在同一分钟内启动和发现、秒数不同时，私聊会显示到秒。静默、网络重试和排队会延后收信，保留原有时间。静默摘要只列最近收到的两条，更多提醒仅计入分类统计。

- 本地 `--text` 自动显示可用的启动时间，时区为 UTC。JSON 和 Webhook 默认沿用原格式。
- 要让 QQ 显示「启动」，先把接收端更新到 [AstrBot 插件 0.10.0](release.md#选择安装包)，再给同版 Watch 的 `watch` 命令加上 `--schedule-grace-minutes 15 --include-started-at`。订阅好友可发 `MAA 订阅 计划`。单独使用这一条订阅命令会把本人的提醒范围改为仅计划。
- 只有 `schedule.observed` 会增加 `data.started_at`，采用 ISO 8601 UTC。接收端校验 `scheduled_at ≤ started_at ≤ time`，不会接收额外的来源标签或运行 ID。旧消息缺少该字段时省略启动行。升级前已入队的文字保留旧格式。
- 老接收端可能以 HTTP 400 拒收。先升级接收端，再使用原队列重试。关闭选项只影响新事件，无法改写已经入队的事件。要回退接收端，先关闭选项并确认旧队列已送完。

同一方案的手动补跑也可能匹配。v1 没有触发来源，无法据此判断定时任务恢复或运行成功。查看结果请另查运行记录。

启用计划提醒并使用 `--state-dir` 后，Watch 有时会额外保存下一轮的预计时间。旧版 v1 队列仍可读取，已排队事件与重试时刻会保留。旧版重写文件后可能丢失这项额外信息。升级前先停止原进程并备份状态目录。未提前读到的计划无法追溯。

## 开启 HTTPS 投递

接 QQ 可使用 [AstrBot 的私聊订阅功能](../astrbot_plugin_automaa/README.md#可选的实际投递)，将事件发到插件的 HTTPS 接收地址 `/automaa/events`。该插件要求签名，且只给授权后主动订阅的好友推送。若只想手动发送消息查询状态，可用[插件自己的只读配对](../astrbot_plugin_automaa/README.md#配对远程-mac)，无需部署 Watch。其他平台可以按下文协议处理 `type` 和 `data`。

只有 `watch --send` 会向 Webhook 发请求。请使用独立的状态目录。下面的 macOS zsh 示例在当前终端临时读取地址和密钥，输入时不回显。接收端不支持验签时可省略密钥那一行，并确保环境中未设置 `AUTOMAA_WEBHOOK_SECRET`。

```zsh
read -rs 'AUTOMAA_WEBHOOK_URL?Webhook HTTPS 地址 ' && export AUTOMAA_WEBHOOK_URL
read -rs 'AUTOMAA_WEBHOOK_SECRET?双方约定的签名密钥 ' && export AUTOMAA_WEBHOOK_SECRET

python3 -I -S -B dist/automaa-watch.pyz watch \
  --session "$HOME/.automaa-watch/mac.session.json" \
  --state-dir "$HOME/.automaa-watch/delivery" \
  --schedule-grace-minutes 15 --sanity-lead-minutes 30 --send

unset AUTOMAA_WEBHOOK_URL AUTOMAA_WEBHOOK_SECRET
```

也可以把上例的 `--session` 换为 `--file` 或 `--runner`。地址仅支持 HTTPS 域名或 IPv4、可选端口、路径和查询串。拒绝用户信息、片段、未编码的非 ASCII 字符和重定向。两个 HTTPS 连接互相独立，不转发 Cookie、配对码、方案名、运行 UUID、原始日志、截图或账号标识。

### 接收协议

每次 POST 一个 JSON 对象。`time` 为监控观察到变化的 UTC 时间，重试不变。示例为便于阅读进行了缩进。

```json
{
  "version": 1,
  "id": "a792d431-c620-4cb6-90e0-9ad8785348c4",
  "time": "2026-05-28T20:26:40+00:00",
  "type": "plan.review_required",
  "data": {"plan": 2, "needs_review": true, "unconfirmed_steps": 1}
}
```

- `Content-Type` 为 `application/json`。`Idempotency-Key` 等于正文的 `id`。接收端应持久化已处理的 ID，对重复 ID 直接返回 2xx。
- 配置签名时，`X-AutoMAA-Timestamp` 为本次尝试的 Unix 秒数。`X-AutoMAA-Signature` 是 `sha256=` 加小写十六进制 HMAC-SHA256。密钥用 UTF-8 编码，签名输入依次为时间戳 ASCII 字节、一个英文句点和**未经重新序列化的原始请求体**。
- 可复用 [Python 验签示例](../examples/verify_webhook.py)。示例校验时间窗为前后 300 秒，校验签名及事件 ID。接入 HTTP 框架时应拒绝重复的签名、时间戳或幂等请求头，并将三个请求头按示例名称传入。验签通过后仍需按事件 ID 去重。

### 离线查看两端队列

`MAA 16` 显示一位好友的订阅和待发情况。碰到 503 或 Watch 停止时，管理员可以分别检查发送和接收两端。先用 Python 3.11+ 运行模拟示例，预览只需标准库。

```sh
python3 -I -S -B tools/queue_report.py --demo
```

| 读数 | 如何判断 |
| --- | --- |
| Watch 待发 | 单个状态目录的积压和可重试前的等待秒数。满 256 条后，新事件可能无法保存 |
| 接收库去重记录 | 最近 7 天内仍保留的不同事件数。即使所有好友都已收到，去重数也可能达到 4,096 |
| 按好友排队 | 同一事件可以给多位好友排队。统计副本中的原始待发项，包含到期后尚未清理的项目 |
| 静默和重试 | 以检查时的电脑时间计算。同一项可能同时处在静默和重试中，不能把两列直接相加 |

如需核对自己的**离线副本**，在 macOS 或 Linux 上先停止对应服务，使用可信、完整且仅本人可读写的普通备份文件。在仓库根目录将命令中的路径换成副本位置。避免上传原文件，其中可能有私聊标识和待发内容。

```sh
python3 -I -S -B tools/queue_report.py --watch /path/to/backup/state.json
python3 -I -S -B tools/queue_report.py --receiver /path/to/backup/notifications.sqlite3 --json
```

每次只选择一个来源。工具不查找现有安装、不启动插件、不投递或清除任何项目。它在内存中读取副本，只输出统计，不打印账号、地址、文件名和消息。读取成功返回 0，无法核对返回 2。打开副本成功不能说明接收端正在运行，也不能说明消息已被阅读。

- Watch 支持 v1 状态文件，按原格式校验内容，最多读取 8,000,000 字节。应使用可信的本机备份，校验值只用于发现误改或截断。
- 接收库支持有个人静默表的 0.9.0 格式，使用 Python 的 SQLite `deserialize` 和表清单功能。大小上限 128 MiB。需要完整的独立数据库文件，遇到 WAL、共享内存或日志文件会停止。不要为运行工具删除数据库的辅助文件。
- 符号链接、多个硬链接、其他用户所有或对其他人开放的文件会被拒绝。请保留原始文件与备份，避免对运行中的数据目录做改动。

### 重试和本地文件

- 本地输出未指定 `--state-dir` 时仅在当前进程去重。多次启动 `--once` 需要相同的状态目录才能累计失败次数和跟踪变化。`--send` 必须指定该目录。
- 每个目录同时只允许一个进程使用。使用专用目录，权限 `0700`，文件 `0600`。会话文件含地址和凭据，须妥善保存。`state.json` 含本地关联 UUID、时间、计数、目的地与来源的摘要及待发事件。它不含 Webhook 网址、密钥或 AutoMAA 会话令牌。
- 先原子保存事件，再按先进先出的顺序投递。2xx 确认后移出队列。连接出错、408、425、429 和 5xx 会在之后的轮询重试，最短等待从 30 秒逐步增加到 15 分钟。请求可能已经被接收，重试沿用同一个事件 ID 和正文，签名时间会更新。
- 其他 HTTP 响应会停止程序，保留待发队列。修复接收端后用原命令重启。更换数据来源、输出方式、接收 URL 或启停签名时需换目录，防止积压事件误投。签名密钥可以轮换。队列上限 256 条，满时停止而不覆盖旧记录。请先恢复接收端，等待允许重试的时刻，再用原目录和目标重启处理积压。因容量不足未保存的变化，需要下次采样仍能观察到才有机会补回。
- `watch --once` 返回 `0` 表示读取成功且队列已清空，`1` 表示本次读取失败或仍有待发事件，`2` 表示配置、存储或投递被拒绝。前台进程按 Ctrl+C 退出时返回 `130`。

有关测试范围和复测命令，见[联调记录](verification.md)。
