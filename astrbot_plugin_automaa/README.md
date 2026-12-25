# AutoMAA 只读查询

AstrBot 的 OneBot v11 插件，使用 aiocqhttp 适配器。命令通过固定规则处理，不需要模型或 API Key。默认没有授权用户。安装插件不会连接 QQ、配对 Mac 或启动游戏。

| 消息 | 授权好友私聊 | 同时授权的群和成员 |
| --- | --- | --- |
| `MAA 状态` | 状态、当前方案、进度与进度异常 | 整体状态和进度 |
| `MAA 理智` | 每个方案优先回满的账号、预计理智、回满时间及覆盖数 | 提示使用私聊 |
| `MAA 上次` | 最新结果、失败数、未确认数、待核对提示 | 提示使用私聊 |
| `MAA 计划` | 各方案下次定时 | 提示使用私聊 |

支持 `/maa 状态` 等写法，时间为北京时间。未授权的消息、临时私聊、匿名群消息和机器人自己的消息均不回复。匹配到的 MAA 命令不会交给 AstrBot 的默认大模型处理。其他消息沿用原来的处理流程。

## 构建安装包

在整合仓库根目录使用 Python 3.11+ 运行 `python3 -I -S -B tools/build_astrbot.py`，或运行 `make astrbot`。在 AstrBot 插件管理页上传生成的 `dist/astrbot_plugin_automaa.zip`。打包脚本自动加入共享的状态解析模块和演示数据，运行时无需安装 Home Assistant。

## 本机模拟 QQ

先按照下方「本地开发」一节准备测试环境并打包。在 macOS 上双击 `模拟QQ.command`，或在终端里运行 `./模拟QQ.command`。默认模拟授权好友。依次输入以下内容，每行回车一次。

```text
MAA 理智
群聊
MAA 状态
MAA 理智
访客
MAA 状态
私聊
MAA 上次
退出
```

私聊可看到虚构账号读数，群聊只应看到总进度或私聊提示，访客应显示「插件没有回复」。启动器只加载本目录的 ZIP 和隔离环境，与安装到 AstrBot 的插件配置相互独立。修改源码后请先重新打包。

## 配置

通过 AstrBot 插件管理页上传插件 ZIP，按实际需要设置以下字段。测试可直接使用下文的离线脚本，无需登录 QQ。

| 字段 | 含义 |
| --- | --- |
| `bot_id` | 接收消息的机器人 QQ 号，必须匹配输入事件 |
| `users` | 允许查询的发送者 QQ 号列表，每项为数字字符串 |
| `groups` | 允许查询的群号列表。留空只允许授权私聊 |
| `source` | `demo` 使用内置虚构数据，`file` 读取本地快照 |

`file` 模式只读 AstrBot 数据目录中的 `plugin_data/astrbot_plugin_automaa/status.json`。文件可以是 AutoMAA v1 的 Runner 输出或带有 `status` 的响应对象。请由独立的数据提供方更新文件，建议先写临时文件再原子替换。本版没有联网配对、后台轮询、群推送或任务控制功能。

回复标明来源。私聊显示快照时间，读数和计划均为生成快照时的值。文件缺失、损坏或版本不兼容时显示不可用。不会自动切换到模拟数据。账号序号只代表当前方案的排列。

## 本地开发

打包脚本从仓库内的 `custom_components/automaa/` 读取 `automaa_status/__init__.py` 和 `demo.json`。更新共享代码后请重新构建 ZIP。

在项目根目录运行单元测试和打包。

```sh
python3 -I -S -B -m unittest discover -s tests -v
python3 -I -B tools/build_astrbot.py
```

要测试 OneBot 消息处理流程，在项目根目录准备一个独立的 Python 3.12+ 环境。以下命令适用于 macOS 和 Linux。首次安装依赖需要联网，运行测试无需登录 QQ。

```sh
python3.14 -m venv .lab/venv
.lab/venv/bin/python -m pip install 'astrbot==4.29.4' 'aiocqhttp==1.4.4' pycryptodome
.lab/venv/bin/python -I -B tools/onebot_lab.py
```

在最后一条命令后追加 `--chat` 可手动输入。

脚本在临时目录里校验并解包 ZIP，使用 OneBot 适配器转换合成事件，用已注册的过滤器筛选消息。AstrBot 调度器执行插件、回复装饰和回复阶段，脚本把事件发送函数替换为本地收件箱。脚本不启动 WebSocket、NapCat 或 QQ，也不加载原有服务、其他插件、模型或会话数据库。正式环境的全局白名单、唤醒规则、限流及其他插件仍需另行联调。`--pipe` 模式只从标准输入读取一行包含 `bot`、`sender` 字符串的 JSON 和后续逐行的 OneBot 事件，输出 `READY` 和 JSON 回复。此模式固定使用模拟数据，不允许群聊。
