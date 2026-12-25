# AutoMAA v1 只读联调记录

## Home Assistant

使用 [AutoMAA 3e58631](https://github.com/Rememorio/AutoMAA/commit/3e586317915afcb0a6aaa569b0a47aad7c8be98f) 的原版 AutoMAARunner、Home Assistant Core 2026.12.3 和集成 0.3.0。临时用户目录中只有虚构的方案、运行记录与理智读数。本机 HTTPS 代理只转发配对、读取状态和退出配对三种请求。没有启动游戏。

| 场景 | 结果 |
| --- | --- |
| 配对 | 拒绝带控制权限的配对并撤销该设备。只读配对成功后，两个方案共注册 28 个实体 |
| 进度与理智 | 读取 40% 进度。方案 1 的账号 2 最早回满，实测 100，预计 130/135 |
| 作战结果 | 按 `failedSteps` 和 `unconfirmedSteps` 区分失败与未确认。续跑仍有未确认项时，提醒保持开启，没有重复触发 |
| 断线与恢复 | 读取失败时状态不可用。恢复连接后约 60 秒重新读取，全部实体共享一次状态请求 |
| 撤权与重配 | 撤权后收到 401，HA 提示重新配对，重配后保留实体 ID。删除集成后设备列表恢复为空 |

[PR #12](https://github.com/Rememorio/AutoMAA/pull/12) 合并后，逐文件核对了 [v0.20.0-beta.7 对应提交](https://github.com/Rememorio/AutoMAA/commit/a9e32421b9c29cdf9efa62e28fddc0a9d76429a7) 的 `RemoteStatus.swift`、`RemoteAccess.swift`、`RemoteHTTP.swift`、`RemoteServer.swift`、`RemoteTLS.swift` 和 Runner 的 `main.swift`，与上述联调版本一致。该比对没有覆盖发布二进制、真实账号、跨设备连接或直连 HTTPS 证书导入。

## AstrBot

使用 AstrBot 4.29.4 与 aiocqhttp 1.4.4，在临时目录中加载 0.2.0 ZIP。42 条合成的 OneBot 消息覆盖原有查询、未授权及临时消息、群聊、订阅、退订、重载、空回执和密钥配置失败。测试使用虚构 QQ 号，不依赖真实账号、NapCat 或 Home Assistant。

- 以打包的 Watch 检测状态变化并签名。插件将「待核对」和「解除核对」各发到授权好友的模拟收件箱一次。重复事件、重复异常及退订后的异常没有触发发送。第二个模拟机器人未收到任何发送请求。
- 另一次测试让 OneBot 返回空回执，检查插件重载后仍有 1 条待发消息，再模拟时间推进及发送成功，确认队列清零。
- 使用临时证书和内存 TLS 传输，将打包的 Watch 产生的 HTTP 字节交给插件的 aiohttp 解析器。检查未信任证书、正文篡改、正常收件、重复收件和重载中的回执。没有打开监听端口，未验证真实 QQ 送达、跨设备网络或实际反向代理。

## AutoMAA Watch

使用本机保存的 [PR #12 源码](https://github.com/Rememorio/AutoMAA/commit/3e586317915afcb0a6aaa569b0a47aad7c8be98f) 离线构建 AutoMAARunner。临时用户目录内只写入合成记录。Swift 测试夹具和 Runner 的沙盒禁止访问用户目录、启动其他进程、发送 Apple Events 及主动对外连接。监控程序通过测试包装器执行原版 Runner 的 `--status --data-directory`。每次检查都重新启动单文件监控程序，共用一个临时状态目录。

- 11 次检查覆盖空闲、运行、未确认、方案顺序互换、续跑仍未确认、完成清零、作战失败及重复读取。共得到 3 条事件，依次为方案 1 待核对、换序后的方案 2 解除核对、方案 2 作战失败。
- 观察到开始时间与结束时间均落在同一秒的两次运行可能交换历史顺序。测试覆盖新 ID 优先、再次读取仍保持选择，以及首次遇到冲突保留未确认。
- 另一组测试通过两个独立的本机 HTTPS 模拟服务验证打包程序的配对、权限拒绝、凭据隔离、签名、重试、拒绝重定向及会话撤销。测试只使用临时证书，无需真实账号和外部接收端。

上述两组分别验证 Runner 输入和 HTTPS 通路。没有向真实聊天平台送达消息，也没有验证跨设备网络、真实游戏任务或开机启动。

## macOS 常驻模拟联调

2026-12-25，在 macOS 上使用 AstrBot Core 4.29.4、aiocqhttp 1.4.4、插件 v0.2.0 和本仓库的 Watch 打包程序，按[常驻模拟环境说明](../lab/resident/README.md)跑完一轮 30 分钟测试。AutoMAA 快照和 OneBot 好友均为合成数据。没有登录 QQ 或启动游戏。

- 首次试跑在重启后读取刚启动的进程时遇到 `psutil.AccessDenied`，采样器退出。加入有界重试后从零计时，完整一轮采样 361 次。主动停机期间有 3 次没有 AstrBot 进程的资源读数。
- 实际签名接收 202 个事件，模拟 OneBot 确认 202 条提醒，顺序一致。另有 26 次状态查询全部收到回复。两级队列最终清空。
- 演练了两次 WebSocket 断线、一次拒收、两次快照损坏和恢复、Watch 与 AstrBot 带积压重启，以及模拟器退出后由 launchd 拉起。核对到两个队列的原事件标识跨重启保留。
- 从写入快照到模拟端确认，中位耗时 1.28 秒，P95 为 13.29 秒，最长 40.04 秒。包含主动制造的故障和退避。三个进程在同一采样点的 RSS 之和最高约 327 MiB。
- 另做的离线对照发现，首条投递被拒后，如果第 28 秒又有事件到达，v0.2.0 的空闲等待可能将首次重试推迟到约第 58 秒。重连不保证立即补发。

本次结果仅覆盖单个模拟好友的本机链路。没有验证真实平台保活、睡眠、整机重启或跨天运行。

## 在本仓库复测

- `make dist` 检查代码、运行共享模块与集成测试，构建两个 ZIP、Watch 的单文件 Python 程序和 Python wheel。
- `make test-https` 使用临时证书和本机模拟服务器验证 HTTPS 客户端。此测试无需编译 Swift，不会执行上面的 Runner 联调。
- `make watch-demo` 只播放内置快照。`make test-webhook` 以临时证书在 IPv4 回环地址启动两个服务，运行实际打包的程序。两项均不会调用真实 Runner。Swift 隔离测试依赖另存的源码和夹具，不包含在此仓库。
- 按 [AstrBot 测试说明](../astrbot_plugin_automaa/README.md) 准备 SDK 环境后运行 `make test-astrbot`，使用刚打包的 ZIP 复测 OneBot 消息。
