# Codex 回合提醒实验

[返回查询插件](codex.md) · [AstrBot 提醒](webhook.md)

想知道 Codex 一轮工作何时结束，可以先看这个独立实验。**安装 AutoMAA 查询插件不会开启提醒**。实验没有注册桌面钩子、扫描会话历史、常驻监听或读取用户的 QQ 配置。现有用户的「订阅 全部」也不会自动增加 Codex 消息。

## 先看效果

在仓库根目录执行 `make codex-notices-demo`。只需要 Python 3.10+，直接在终端预览三种模拟私聊和 Home Assistant 事件。脚本不连接服务。

```text
【模拟】Codex
🟢 本轮结束
用时 1 分 5 秒
```

对应的 Home Assistant 事件名为 `automaa_codex_turn`，示例数据如下。

```json
{"status":"completed","simulation":true,"duration_ms":65990}
```

| 回合状态 | 提醒 | 含义 |
| --- | --- | --- |
| `completed` | 🟢 本轮结束 | 这轮生成已经结束。测试是否通过、代码是否合并仍需看实际结果 |
| `failed` | 🔴 本轮失败 | Codex 报告回合失败。错误原文留在本机 |
| `interrupted` | 🟠 本轮中断 | 回合被中断。不能据此判断之前执行的步骤是否已经生效 |

## 事件从哪里来

由持有 [Codex App Server](https://learn.chatgpt.com/docs/app-server) 连接的客户端明确选择一个线程，把收到的 `turn/completed` 通知交给 [Bridge](../lab/codex_notices.py)。不根据聊天正文、某个工具调用的结果或 [Stop 钩子](https://learn.chatgpt.com/docs/hooks) 猜测回合状态。

- 仅接受该线程的三种终态。有 `rootTurnId` 时要求与当前回合 ID 一致。忽略其他线程、子回合、请求、未知状态及无效标识。
- 显式提供接收函数才会尝试转交。接收地址由宿主固定。正文、路径、工具参数、错误、线程和回合标识均不进入通知。可选耗时只接受 0 至 7 天的整数毫秒，异常值直接省略。
- 每个实例在内存中保留最近 256 个回合的去重记录。相同回合重复到达甚至状态冲突时只认首次。重启或记录被挤出后可能再次收到。
- 接收端明确返回 `True` 算已接受。明确返回 `False` 才允许宿主用同一事件和 `retry_rejected=True` 手动重试该端一次。没有自动重试。超时、异常或回执不明时不重发，避免重复提醒。
- 模拟标记固定开启。接口只在实验代码中，未加入查询 ZIP、正式 Watch 协议、HA 实体或 AstrBot 订阅菜单。

## 本地联调

```sh
make test-codex-notices
```

需要本地 Codex CLI、Home Assistant Core 的 Python 环境 `PYTHON` 和 AstrBot 环境 `ASTRBOT_PYTHON`。默认路径见 [Makefile](../Makefile)。测试使用临时 HOME 和 CODEX_HOME，启用本机回环端口。无需登录 Codex、QQ 或游戏。

1. [模拟模型](../tests/codex_turns.py)在真实 Codex App Server 中按脚本依次调用演示插件的 `maa_status` 和 `maa_report`，检查两次工具返回后结束第一轮。第二轮返回请求失败，第三轮挂起并由测试客户端中断。三个终态都由 App Server 生成。这个测试不评估真实模型的选工具能力。
2. [联调脚本](../tests/codex_delivery.py)将同一批事件交给两个接收端。临时 HA Core 监听本地事件总线。临时 AstrBot Core 加载原始 AutoMAA 安装包和一个测试插件，仅向模拟 OneBot 的指定私聊转交。
3. 预期 HA 收到 3 条事件，OneBot 返回 3 个私聊回执。重复事件、订阅前、退订后均无额外消息。回执只说明本机模拟器收到了请求，未验证手机送达。

要用于日常会话，还需要提供明确的会话选择、单独的用户授权与撤销入口，再决定跨重启如何去重。实验不会替用户打开这些能力。
