# 安装包与预发布

只在 QQ 查询状态时，下载并安装 **`astrbot_plugin_automaa.zip`** 即可。已有 AstrBot 和 OneBot 连接的用户可直接按[首次安装指南](../astrbot_plugin_automaa/README.md#收到第一条-qq-回复)验证。没有现成环境时，可以先[离线预览](../astrbot_plugin_automaa/README.md#先用模拟数据体验)。

## 选择安装包

打开 [GitHub Releases](https://github.com/ZH1ZHI/automaa-integrations/releases)，按版本选择 Assets 下的文件。标注 Pre-release 的版本供测试。若目标版本尚未发布，可从对应提交[本地构建](#本地构建)。GitHub 自动生成的 Source code 是开发源码，不能直接上传到 AstrBot。

| 使用场景 | 文件 | 安装或验证 |
| --- | --- | --- |
| QQ 私聊 | `astrbot_plugin_automaa.zip` | 整包上传到 AstrBot。先用内置演示，配置机器人和好友白名单后打开[连接自检](../astrbot_plugin_automaa/README.md#后台连接自检) |
| Home Assistant | `automaa-homeassistant.zip` | [解压到 HA 配置目录](../README.md#在-home-assistant-中查看)，保留 `custom_components/automaa/` 目录，重启 HA |
| 独立采集与通知 | `automaa-watch.pyz` | 先执行 `python3 -I -S -B automaa-watch.pyz demo`。需要时再设置 [Watch 投递](webhook.md) |
| 完整性检查 | `SHA256SUMS` | 记录以上三个附件的 SHA-256。若已下载全部文件，在同一目录执行 `shasum -a 256 -c SHA256SUMS` |

安装包的发布标签取自 [AstrBot 插件版本](../astrbot_plugin_automaa/metadata.yaml)。各组件独立维护版本号。升级前请备份现有配置和对应版本的安装包。升级后先检查只读来源，确认演示状态、配对和授权，再恢复所需提醒。

## 升级前后怎么检查

只更新需要的组件。使用模拟数据体验时，单独打开[预览页](../README.md#快速体验)即可，不需要改动已有服务。

| 组件 | 覆盖过的本机路径 | 升级后检查 |
| --- | --- | --- |
| AstrBot 插件 | 0.6.0、0.7.0、0.8.0 分别直升 0.9.0，另从 0.6.0 逐版升级，最后各在静默期间重启一次 | 在管理后台查看[连接自检](../astrbot_plugin_automaa/README.md#后台连接自检)。确认机器人号、允许的好友、来源和群聊选项。原 0.6.0 的订阅迁移为全部类别，0.7.0 起已选的类别保留。检查[个人静默](../astrbot_plugin_automaa/README.md#上课时临时静默)和日报时间 |
| HA 组件 | 两个 0.4.2 构建分别直升 0.5.1、经 0.5.0 升级、0.5.0 直升，最后各重启一次 | 替换组件目录、重启后检查原条目、实体 ID 与自定义名称。监测默认关闭。两方案从 28 个实体开始，开启全部[监测选项](ha-monitor.md#在自己的-ha-中启用)后为 36 个 |

1. **留好备份。** 先暂停使用中的 Watch 发送端，再停止要升级的插件或服务。保留旧版安装包和同一时点的私有配置、数据目录。AstrBot 的 `notifications.sqlite3` 与 `daily.sqlite3` 可能含有收件路由和待发消息。使用 HA 自己的备份保留配置、注册表和检查点。不要把备份上传到问题报告或代码库。
2. **先核对，再恢复。** 使用原插件标识和原 HA 条目。仅更新代码，保留配置和数据。旧订阅和待发事件可能在启动后继续投递。需要先静默核对时，启动前将 `notify_mode` 设为 `off`、`daily_enabled` 设为 `false`。保留应继续使用的好友白名单，撤权可清掉订阅。只读来源和名单核对后再按需恢复，授权好友可发 `MAA 16` 查看状态。
3. **需要回退时，配套恢复。** 停止新实例，把旧代码与同一时点备份一起恢复。旧版不识别 0.9.0 的个人静默，直接换成旧代码可能逐条发出积压。未验证旧版本能否读取升级后的数据库。恢复备份会丢失备份后的退订、发送回执和配置变化，重新投递前先核对授权和未决事件。避免两个实例同时消费同一份队列。

验证使用独立目录中的合成数据，未覆盖平台管理器的卸载清理、真实配对或实际 QQ 投递。收到消息但没有回执时，Watch 重试可能重复，日报则可能漏掉当天这一份。[验证范围](verification.md)

## 命令行下载

在源码根目录执行 `make download`，默认下载与当前源码版本一致的公开 AstrBot 安装包。下载工具不需要登录。也可以指定版本、附件和保存目录。

```sh
python3 -I -S -B tools/release.py download --tag v0.6.0 --asset astrbot_plugin_automaa.zip
python3 -I -S -B tools/release.py download --tag v0.6.0 --asset automaa-homeassistant.zip
python3 -I -S -B tools/release.py download --tag v0.6.0 --asset automaa-watch.pyz --output dist/watch
```

默认目录为 `dist/downloads/`。工具会读取指定版本的 [GitHub Release 元数据](https://docs.github.com/en/rest/releases/releases)，核对[附件状态、大小与摘要](https://docs.github.com/en/rest/releases/assets)后才写入。若文件已存在且内容不同，请改用另一个目录。未发布、缺失校验信息、内容不符或网络失败时不会安装任何文件。校验能发现下载损坏，下载前还应核对仓库和版本。

## 本地构建

在可信的源码目录运行，推荐 Python 3.11 或更高版本。只需 Python 标准库，无需令牌、用户配置或运行中的 AstrBot。

```sh
make release
# 没有 make 时可用以下等价命令
python3 -I -S -B tools/release.py build
```

结果位于 `dist/release/<标签>/`。构建脚本从明确列出的源文件打包，固定文件顺序、时间戳与权限，生成三个安装包和校验清单。相同 Python 与压缩库环境中可重复构建并比较字节。请用同一目录中的校验清单。开发用的 `make dist` 另有测试、网页预览和 Python wheel，其 ZIP 内文件的时间戳可能不同。

## 维护者预发布

**仅在决定公开版本时执行。** 普通 Git 推送和 `make release` 都不会创建标签或发布页面。

1. 更新插件版本，核对[验证记录](verification.md)，运行 `make dist test-astrbot test-astrbot-menu test-astrbot-dashboard test-retry test-daily test-https test-webhook test-ecosystem test-stack test-insights test-monitor-calendar test-monitor-cadence test-quiet-state test-quiet-restart release`。完整测试需要本仓库的 [HA 开发环境](../README.md#在本机试用) 和 [AstrBot 环境](../astrbot_plugin_automaa/README.md#本地开发)。`make dist` 会生成四个离线预览页和一张[手机指令卡](../README.md#在手机上组合私聊指令)。指令卡可以单独复制到手机，未加入三个安装包。更新指令后可用 `make test-command-routing` 对照插件。调整定时或投递逻辑后，还可执行 `make test-astrbot-delivery test-astrbot-quiet`，它会等待真实时钟到点。
2. 提交并推送目标分支，确认工作区干净。通过安全的环境变量注入方式提供仅有目标仓库 Contents 读写权限的 `GH_TOKEN` 或 `GITHUB_TOKEN`。请勿把令牌写进命令参数、配置文件、问题报告或提交。
3. 在目标分支执行 `make prerelease`。默认仓库为 `ZH1ZHI/automaa-integrations`。从自己的 fork 发布时，改用 `python3 -I -S -B tools/release.py prerelease --repo owner/repository`。
4. 核对命令返回的页面、标签指向和四个附件。可用 `make download` 再做一次公开下载验证。其他仓库请为下载命令也指定对应的 `--repo`。

工具仅从当前提交的 Git 归档重新构建，核对目标分支已推送且标签尚未占用，再创建草稿。逐个核对上传结果，重新读取草稿并核对完整附件清单、目标提交、分支和标签后，才将其发布为预发布版。它不会合并分支或主动设为 Latest。

### 中断后继续上传

先查看 GitHub 的草稿、标签和发布页。若最终发布请求发生超时，服务器可能已经处理了请求。已经发布时只需验证下载。若仍是草稿，回到原来的干净分支，使用首次上传时工具打印的数字编号。将下方示例编号换成实际值。

```sh
python3 -I -S -B tools/release.py prerelease --resume-draft 123456
```

同一版本的完整附件会校验后跳过，只上传缺少的文件。工具会重新核对草稿编号、提交、版本、标题、说明、预发布标志和附件清单。草稿内容变动、分支更新、标签已存在、附件不完整或摘要不同都会阻止发布。工具不会删除或覆盖已有附件。使用 fork 时仍需指定原来的 `--repo`。此选项从 0.7.0 版源码开始提供。
