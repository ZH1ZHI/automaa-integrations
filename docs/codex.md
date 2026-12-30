# 在 Codex 里查 MAA

[返回首页](../README.md) · [MAA 报告](report.md) · [MAA 采集](ecosystem.md) · [独立的回合提醒实验](codex-notices.md)

这是一个面向本地 Codex 的社区插件。Skill `maa-status` 负责拆解问题，随包的 Python MCP 服务通过标准输入输出给出结构化结果。查询进程只读文件，不监听端口、不执行命令、不需要额外的 Python 包。工具没有配对、启动、停止、改计划或发消息的接口。

## 免安装预览

在源码根目录运行 `make codex-preview`，打开 `dist/automaa-codex-preview.html`。页面用新构建的演示包执行 6 次只读查询，再把工具结果和 3 种模拟提醒写入单个 HTML 文件。打开后可以离线切换问题、展开原始返回值，或查看模拟私聊和 HA 事件。示例措辞由页面编排。页面无需启动 Codex 或连接任何模型。

## 先试模拟版

需要 macOS 或 Linux、能运行 `python3` 的 Python 3.10+，以及支持本地插件的 Codex 客户端。本机验证使用 Codex CLI 0.180.0-alpha.5.1。使用源码时先执行 `make codex`，产物是 `dist/automaa-codex-demo.zip`。拿到 ZIP 的用户可直接解压。

解压后保留整个 `automaa-codex` 文件夹，包括隐藏的 `.agents` 目录。以下命令在它的上一级目录执行。它们会把插件市场和插件添加到**当前用户的 Codex**，不会启动游戏。测试开发者可跳到下方的[隔离验收](#隔离验收)，无需改动个人配置。

```sh
codex plugin marketplace add ./automaa-codex
codex plugin add automaa@automaa-integrations
codex plugin list --marketplace automaa-integrations
```

在新的本地对话中选择 AutoMAA，试一句「看看现在是否能上号，再看最近一轮有没有漏掉结算」。客户端如未刷新，可重启后检查插件列表和工作区插件策略。

模拟版固定标记 `source=demo`，按样本时间展示。当前方案 1 的账号 2 正在运行，进度 40%。最近结束的是方案 2，有 1 步未确认。单独查看「方案 1 上次掉了什么」时能看到账号 1 的固源岩 × 5。模拟时间不代表今天。

| 问题 | 工具 | 如何读结果 |
| --- | --- | --- |
| 现在可以上号吗 | `maa_status` | 当前进度、占用和下一次计划。空闲只覆盖可见范围。十分钟内有计划时提示即将开始 |
| 哪个号最早回满 | `maa_sanity` | 分开返回实测值、实测时间和估算。按预计回满排序。超过一小时的实测不当作近期读数 |
| 下一个方案是什么 | `maa_schedule` | 按计划时间排序，另给出时间是否已过和待复核标记。一次查询无法确认漏跑 |
| 看最近的 MAA 报告 | `maa_report` | 最近结束的一轮，可选方案编号。区分失败和未确认。没有详情时不回退到更早一轮 |
| 单独运行的 maa-cli 怎么样 | `maa_clients` | 独立查看 maa-cli、MaaCore 和 Windows MAA。仅收到轮询不能推断游戏运行情况 |

方案用 `plan`，方案内账号用 `account`。指定账号时同时传方案。计划和理智每页最多 20 条，用 `next_page` 续查。时间以 UTC 返回。账号序号可能随方案变化，不能当作固定身份。

## 本机文件版

只有准备好受信任的状态导出后，才需要 `make codex-files` 生成的 `dist/automaa-codex-files.zip`。文件版和模拟版使用相同的插件标识。切换前先卸载旧插件与对应的本地市场，单独解压新包再安装。不要把两份文件覆盖解压到同一个目录。

文件版标记 `source=files`，只读取当前用户 `~/.automaa-codex/` 下的固定文件。插件不自动创建目录、不扫描游戏安装位置、不读取日志或钥匙串。仅提供你愿意让 Codex 查看摘要的来源。插件进程不联网，**返回的摘要会进入 Codex 会话**，包括方案和账号序号、进度、时间和结果计数。不要把凭据、配对响应或聊天记录放入该目录。

| 文件名 | 来源 | 限制 |
| --- | --- | --- |
| `status.json` | 现有导出器提供的 AutoMAA v1 状态，或带 `status` 的封装 | 上限 2,000,000 字节。文件只提供报告摘要，不查询掉落明细 |
| `maa-cli.json` | [Watch 读取 maa-cli 输出](ecosystem.md#接入-maa-cli-日志) | `maa-observation-v1`，不读取原始日志 |
| `maa-core.json` | Watch 转换的 MaaCore 回调 | 同上 |
| `maa-wpf.json` | Watch 转换的 Windows MAA 通知或回执 | 同上 |

不强制同时配置四个来源。只有 `maa-cli.json` 时，可以单独问「最近看到的 maa-cli 状态如何」。没有 `status.json` 时，AutoMAA 的四个工具会报告来源不可用。观测文件各自最多 65,536 字节。目录及文件使用普通本地路径，拒绝符号链接和特殊文件。建议由导出端原子替换文件，目录仅自己可读写。使用 [Watch 采集](ecosystem.md#使用模拟输入验证采集)时，把该来源的 `--directory` 明确设为 `"$HOME/.automaa-codex"`。Watch 要求目录权限为 `0700`。它可以生成三个 MAA 观测文件，AutoMAA 的 `status.json` 仍需单独提供。文件版不含内置演示数据，来源不可读时会明确报错。

- `stale` 表示距生成超过 5 分钟。`future` 表示快于本机超过 60 秒。`rollback` 表示生成时间早于本次服务进程之前接受的快照。
- `unavailable` 表示未提供、格式不兼容或文件类型不安全。不会在答复中包含路径、异常原文或原始 JSON。
- `no_history` 表示无已结束记录。`incomplete_history` 表示缺少可信的关联信息。`unknown_plan` 或 `unknown_account` 表示找不到指定编号。

## 卸载与切换

```sh
codex plugin remove automaa@automaa-integrations
codex plugin marketplace remove automaa-integrations
```

仅在不再使用该本地市场时移除它。该操作不会删除用户导出的状态文件。插件安装使用本地缓存，修改源码、重新构建或更换 ZIP 后需要刷新安装。

## 隔离验收

在源码根目录运行。普通检查只使用本地 Python 和 Node。第二条命令额外需要支持 `app-server` 的 Codex CLI。

```sh
make check
make test-codex-host
```

宿主测试分别安装两种包，使用临时 HOME、CODEX_HOME 和模拟文件，调用 Codex App Server 读取 Skill、发现 5 个 MCP 工具，并对每个包发起 6 次工具调用。文件版还用打包后的 Watch 转换合成的 CLI 和 MaaCore 输入。使用临时只读线程，不提交模型对话，不需要登录，结束时卸载测试插件并清理测试市场。该测试覆盖工具链，未验证模型措辞、桌面点击安装或用户实际快照。

可选运行 `make test-codex-turns`。测试会在临时 Codex 环境中安装演示包，以 127.0.0.1 上的模拟模型发起一轮连续查询，再生成失败和中断各一轮。第一轮按脚本依次调用 `maa_status` 和 `maa_report`，校验两份结果都回到同一轮对话。该步骤不连接外部模型，也不会启动 HA 或 AstrBot。需要验证通知路径时再看[回合提醒实验](codex-notices.md)。

参考 [OpenAI 插件结构与本地市场](https://developers.openai.com/plugins/build/plugins)、[本地 stdio 服务](https://developers.openai.com/plugins/deploy/desktop-only) 和 [MCP 生命周期](https://modelcontextprotocol.io/specification/2025-11-25/basic/lifecycle)。
