# 在 macOS 上常驻测试 AstrBot 和 Watch

这套环境用三个用户级 LaunchAgent 跑通实际通信链路。模拟器只使用仓库自带样例、合成机器人和一个虚构好友。它不接入 QQ，不读取 AutoMAA 的配置或凭据，也不调用 Runner、PlayCover 或游戏。

```text
本机模拟快照 → Watch 打包程序 → 签名 HTTPS → AstrBot 插件 → SQLite 待发队列
                     本机模拟 OneBot ← 反向 WebSocket ← aiocqhttp 适配器
```

AstrBot Core 使用独立的数据库、配置、事件总线、插件管理器和消息流水线。仅加载本项目插件。内置插件、管理面板、模型和在线元数据更新关闭。模拟器通过真实的反向 WebSocket 发出 `MAA 订阅`，并对好友私聊返回 OneBot 回执。服务以 `127.0.0.1` 为唯一监听地址，测试证书只供本机 Watch 使用，不修改系统信任设置。各进程还用 Python 审计钩子限制目标端口并禁止拉起外部程序。审计钩子不提供操作系统级隔离，请勿把外部插件放入此实例。

## 日常操作

在仓库根目录运行。首次安装完成后，重启服务无需重新构建。

| 命令 | 作用 |
| --- | --- |
| `make resident-status` | 查看各进程、订阅数、模拟器心跳、队列和当前问题 |
| `make resident-check` | 同上，若任一检查未通过则返回非零。投递中或故障演练期间可能暂时返回非零 |
| `make resident-start` | 加载缺少的服务，保留现有数据库。关掉终端仍运行，登录当前 macOS 账户后自动启动 |
| `make resident-stop` | 卸载本项目的三个作业，移除对应登录项，保留私有数据。正在长测时应先结束测试 |
| `make resident-soak` | 运行一轮 30 分钟测试，期间主动制造短暂故障。完成后恢复空闲，服务继续运行 |

正常空闲时 `issues` 为空、`mock.connected` 为真、`mock.active` 为假，`queues.watch` 与 `queues.plugin` 均为零。`queues.age` 是 Watch 已处理的最新快照年龄，单位为秒。模拟器空闲时每 45 秒刷新一次，Watch 每 2 秒轮询。模拟器在连接时发送一次订阅，空闲时不会循环生成测试提醒。进程退出后由 launchd 重拉，卡死或睡眠不会触发该机制。没有修改 Mac 的睡眠设置。

## 首次安装

在图形界面登录的普通用户下操作。已验证 Python 3.14.7、AstrBot 4.29.4、aiocqhttp 1.4.4、websockets 17.4 和 psutil 7.1.3。首次准备依赖需要包源。请使用只包含测试依赖的独立虚拟环境，安装会复制该环境里的库。已有项目专用环境可跳过前两条。

```sh
python3.14 -m venv .lab/venv
.lab/venv/bin/python -m pip install 'astrbot==4.29.4' 'aiocqhttp==1.4.4' 'websockets==17.4' 'psutil==7.1.3' cryptography pycryptodome
make resident-install
make resident-start
make resident-check
```

首次加载 SDK 时需要等待。检查返回 `issues` 为空后再运行长测。`make test`、`make dist` 和 `make notify-demo` 都不会注册常驻服务或注入故障。

## 30 分钟测试

`make resident-soak` 会使用独占锁。运行前保持 Mac 唤醒，测试期间保留前台命令。触发源和消息收发都在本机进行。

- 每 5 秒读取队列，记录进程号、RSS、累计 CPU 时间和打开的文件描述符。每个模拟失败事件用不同的失败步数标识，方便逐条核对顺序。步数仅为测试标记。
- 覆盖 166 次单条失败、4 组各 8 条的突发失败、2 轮无效快照及恢复，共 202 条预期通知。另发 26 次 `MAA 状态` 查询。
- 两次断开反向 WebSocket，一次明确拒收。短暂停用 AstrBot，在 Watch 有待发事件时强制重启 Watch。另一次在插件积压时重启 AstrBot。还会重启一次模拟器。
- 仅向本实验室指定的 launchd 标签操作，故障不会下发给游戏。测试命令正常退出或按 Ctrl+C 会撤销控制文件。若测试命令被强制结束，模拟器最长约 20 秒后回到空闲。若恰逢 AstrBot 卸载窗口，使用 `make resident-start` 补载。
- 每轮结果保存在 `dist/soak-*/`。`trace.jsonl` 记录输入和采样，`frames.json` 保存回执类型和序号，`summary.json` 汇总指标。`failed_checks` 为空表示这一轮检查通过。延迟从写入模拟快照到模拟器写出成功回执计算，包含 Watch 轮询、故障等待和正常重试。
- 插件最多存 4096 条七日内去重记录。测试前已有超过 3800 条记录时暂停连续长测，等待记录过期。无须删除数据库。
- 这套测试不能验证真实 QQ 或 NapCat 的登录保活、远程网络、游戏任务、机器重启或睡眠期间的行为。连接在实际发送后、收到确认前中断仍可能重复投递。

## 目录与清理

运行目录是 `~/Library/Application Support/AutoMAA-Local-Lab/`，日志为 `core.log`、`sim.log` 和 `watch.log`。不要上传运行目录，里面有随机生成的本地密钥、证书、配置和数据库。启动项为 `~/Library/LaunchAgents/io.github.zh1zhi.automaa-lab.{core,sim,watch}.plist`。安装不会覆盖已存在的运行目录或同名配置。

程序、打包插件和依赖是安装时的独立副本，更新仓库不会自动替换。Python 主解释器仍需保留。测试证书有效期为一年。如需更新依赖、换端口或更换证书，先 `make resident-stop`，再将专用运行目录移到私有备份位置，按首次安装步骤重新部署。若只需停用，运行 `make resident-stop` 即可。
