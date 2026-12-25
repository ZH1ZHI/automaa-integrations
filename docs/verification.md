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

使用 AstrBot 4.29.4 与 aiocqhttp 1.4.4，在临时目录解包插件。24 条合成事件覆盖授权与未授权私聊、群聊、匿名及临时消息、控制命令、文件缺失和损坏等情况。回复由本地函数接收。此测试不连接 QQ，也不依赖 Home Assistant。

## 在本仓库复测

- `make dist` 检查代码、运行共享模块与集成测试，构建两个 ZIP 和 Python wheel。
- `make test-https` 使用临时证书和本机模拟服务器验证 HTTPS 客户端。此测试无需编译 Swift，不会执行上面的 Runner 联调。
- 按 [AstrBot 测试说明](../astrbot_plugin_automaa/README.md) 准备 SDK 环境后运行 `make test-astrbot`，使用刚打包的 ZIP 复测 OneBot 消息。
