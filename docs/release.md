# 安装包与预发布

只在 QQ 查询状态时，下载并安装 **`astrbot_plugin_automaa.zip`** 即可。已有 AstrBot 和 OneBot 连接的用户可直接按[首次安装指南](../astrbot_plugin_automaa/README.md#收到第一条-qq-回复)验证。没有现成环境时，可以先[离线预览](../astrbot_plugin_automaa/README.md#先用模拟数据体验)。

## 选择安装包

打开 [GitHub Releases](https://github.com/ZH1ZHI/automaa-integrations/releases)，按版本选择 Assets 下的文件。标注 Pre-release 的版本供测试。若目标版本尚未发布，可从对应提交[本地构建](#本地构建)。GitHub 自动生成的 Source code 是开发源码，不能直接上传到 AstrBot。

| 使用场景 | 文件 | 安装或验证 |
| --- | --- | --- |
| QQ 私聊 | `astrbot_plugin_automaa.zip` | 整包上传到 AstrBot。先用内置演示，配置机器人和好友白名单后打开[连接自检](../astrbot_plugin_automaa/README.md#后台连接自检) |
| Home Assistant | `automaa-homeassistant.zip` | [解压到 HA 配置目录](home-assistant.md#安装和首次验证)，保留 `custom_components/automaa/` 目录，重启 HA。已有 HACS 也可[从源码安装](home-assistant.md#通过-hacs-自定义仓库安装) |
| 独立采集与通知 | `automaa-watch.pyz` | 先执行 `python3 -I -S -B automaa-watch.pyz demo`。需要时再设置 [Watch 投递](webhook.md) |
| 完整性检查 | `SHA256SUMS` | 记录以上三个附件的 SHA-256。若已下载全部文件，在同一目录执行 `shasum -a 256 -c SHA256SUMS` |

**先核对组件版本。** 发布标签取自 [AstrBot 插件版本](../astrbot_plugin_automaa/metadata.yaml)。[v0.6.0 预发布包](https://github.com/ZH1ZHI/automaa-integrations/releases/tag/v0.6.0) 中的插件为 0.6.0，HA 集成为 0.4.2。要使用 [MAA 报告](report.md)，请选 v0.10.0 中的插件 0.10.0 或 HA 集成 0.6.0。两者可独立使用。安装后可在 AstrBot 的插件详情或 HA 组件目录的 `manifest.json` 中核对版本。

[Python 状态库](development.md#python-状态库)也有自己的版本号。v0.6.0 源码中的库版本为 0.6.1，当前源码为 0.8.0。三个安装包都自带所需的解析代码。只有在自己的 Python 项目里调用时，才需要单独构建 wheel。

## 升级前后怎么检查

只更新需要的组件。若只想看看效果，可先[用模拟数据预览](quickstart.md)。下表中的旧版本包含从历史提交构建的安装包，具体提交和测试范围见[升级验证记录](verification.md#安装包升级验证)。

| 组件 | 已验证的升级路径 | 升级后检查 |
| --- | --- | --- |
| AstrBot 插件 | 从 0.6.0、0.7.0、0.8.0、0.9.0、0.9.1、0.9.2 分别直升 0.10.0，也验证了逐版升级和静默期间跨版本重启 | 在[连接自检](../astrbot_plugin_automaa/README.md#后台连接自检)核对来源和授权。0.6.0 的订阅迁移为全部类别，之后版本保留已选类别。用 `MAA 16` 检查[个人静默](../astrbot_plugin_automaa/README.md#上课时临时静默)和日报时间 |
| HA 集成 | 从 0.4.2、0.5.0、0.5.1、0.5.2、0.5.3 分别直升 0.6.0，也验证了逐版升级和再次重启 | 检查原条目、实体 ID、自定义名称和监测选项。两个方案默认有 28 个实体，开启基础监测后为 31 个，全部[提示选项](ha-monitor.md#在自己的-ha-中启用)开启后为 36 个 |
| Watch | 从 v0.6.0 升到 v0.10.0，模拟发送失败、重启、再次失败和恢复 | 保留原来源和 `--state-dir`。核对[本地队列](webhook.md#离线查看两端队列)中的待发数和重试时间。先更新接收端，再按需启用 `--include-started-at` |

1. **留好备份。** 先暂停使用中的 Watch 发送端，再停止要升级的插件或服务。保留旧版安装包和同一时点的私有配置、数据目录，包括 Watch 的 `--state-dir`。AstrBot 的 `notifications.sqlite3` 与 `daily.sqlite3` 可能含有收件路由和待发消息。使用 HA 自己的备份保留配置、注册表和检查点。不要把备份上传到问题报告或代码库。
2. **先核对，再恢复。** 使用原插件标识和原 HA 条目。仅更新代码，保留配置和数据。旧订阅和待发事件可能在启动后继续投递。需要先静默核对时，启动前将 `notify_mode` 设为 `off`、`daily_enabled` 设为 `false`。保留应继续使用的好友白名单，撤权可清掉订阅。只读来源和名单核对后再按需恢复，授权好友可发 `MAA 16` 查看状态。
3. **需要回退时，配套恢复。** 停止新实例，把旧代码与同一时点备份一起恢复。0.9.0 之前的插件不识别个人静默，直接换成旧代码可能逐条发出积压。未验证旧版本能否读取升级后的数据库。恢复备份会丢失备份后的退订、发送回执和配置变化，重新投递前先核对授权和未决事件。避免两个实例同时消费同一份队列。

验证使用独立目录中的合成数据，未覆盖平台管理器的卸载清理、真实配对或实际 QQ 投递。收到消息但没有回执时，Watch 重试可能重复，日报则可能漏掉当天这一份。[验证范围](verification.md)

## 命令行下载

在源码根目录执行 `make download`，默认下载与当前源码版本一致的公开 AstrBot 安装包。若 v0.10.0 尚未公开，命令会停止并提示[本地构建](#本地构建)，不会自动下载旧版。下载无需登录。下面三个示例均明确选择旧版 v0.6.0，只需运行与目标组件对应的一条。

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

当前源码会在 `dist/release/v0.10.0/` 生成三个安装包和 `SHA256SUMS`。只需要一个组件时，可以单独构建到 `dist/`。开发用的 `make dist` 还会运行测试、生成网页预览和 Python wheel。

| 组件 | 单独构建 | 不使用 make |
| --- | --- | --- |
| AstrBot | `make astrbot` | `python3 -I -S -B tools/build_astrbot.py` |
| Home Assistant | `make ha-zip` | `python3 -I -S -B tools/release.py build-ha` |
| Watch | `make watch` | `python3 -I -S -B tools/build_watch.py` |

三个单独构建的文件与相同源码及环境下 `make release` 生成的本地安装包逐字节一致。单独构建时，文件在写入并通过完整性检查后才会替换同名旧包。若同时运行过两种构建，可在仓库根目录分别检查两组文件。

```sh
(cd dist/release/v0.10.0 && shasum -a 256 -c SHA256SUMS)
(cd dist && shasum -a 256 -c release/v0.10.0/SHA256SUMS)
```

本地构建时，插件内跨目录的说明链接指向 `main`，HA 的文档入口指向仓库首页的安装小节。预发布时，这两处都指向发布所用的提交。即便版本号相同，链接不同也会改变校验值。

要从可信的同一提交复现预发布附件，可在该提交的干净源码目录执行下方命令。将 `owner/repository` 换成目标仓库。构建脚本固定文件顺序、时间戳与权限，使用相同源码、仓库、提交号、Python 和压缩库版本时可逐字节比对。

```sh
python3 -I -S -B tools/release.py build --repo owner/repository \
  --source-commit "$(git rev-parse HEAD)" --output dist/reproduced
```

## 维护者预发布

**仅在决定公开版本时执行。** 普通 Git 推送和 `make release` 都不会创建标签或发布页面。

1. 更新插件版本，核对[验证记录](verification.md)，运行 `make dist test-astrbot test-astrbot-menu test-astrbot-dashboard test-retry test-daily test-https test-webhook test-ecosystem test-stack test-insights test-monitor-calendar test-monitor-cadence test-quiet-state test-quiet-restart release`。完整测试需要本仓库的 [HA 开发环境](development.md#准备开发环境) 和 [AstrBot 环境](../astrbot_plugin_automaa/README.md#本地开发)。`make dist` 会生成[离线预览页](quickstart.md)和一张[手机指令卡](quickstart.md#在手机上组合私聊指令)。指令卡可以单独复制到手机，未加入三个安装包。更新指令后可用 `make test-command-routing` 对照插件。调整定时或投递逻辑后，还可执行 `make test-astrbot-delivery test-astrbot-quiet`，它会等待真实时钟到点。
2. 提交并推送目标分支，确认工作区干净。通过安全的环境变量注入方式提供仅有目标仓库 Contents 读写权限的 `GH_TOKEN` 或 `GITHUB_TOKEN`。请勿把令牌写进命令参数、配置文件、问题报告或提交。
3. 在目标分支执行 `make prerelease`。默认仓库为 `ZH1ZHI/automaa-integrations`。从自己的 fork 发布时，改用 `python3 -I -S -B tools/release.py prerelease --repo owner/repository`。
4. 核对命令返回的页面、标签指向和四个附件。可用 `make download` 再做一次公开下载验证。其他仓库请为下载命令也指定对应的 `--repo`。

工具仅从当前提交的 Git 归档重新构建，核对插件包内的版本与源码一致、目标分支已推送且标签尚未占用，再创建草稿。预发布说明会标出两个安装包各自的版本号。逐个核对上传结果，重新读取草稿并核对完整附件清单、目标提交、分支和标签后，才将其发布为预发布版。它不会合并分支或主动设为 Latest。

### 中断后继续上传

先查看 GitHub 的草稿、标签和发布页。若最终发布请求发生超时，服务器可能已经处理了请求。已经发布时只需验证下载。若仍是草稿，回到原来的干净分支，使用首次上传时工具打印的数字编号。将下方示例编号换成实际值。

```sh
python3 -I -S -B tools/release.py prerelease --resume-draft 123456
```

同一版本的完整附件会校验后跳过，只上传缺少的文件。工具会重新核对草稿编号、提交、版本、标题、说明、预发布标志和附件清单。草稿内容变动、分支更新、标签已存在、附件不完整或摘要不同都会阻止发布。工具不会删除或覆盖已有附件。使用 fork 时仍需指定原来的 `--repo`。此选项从 0.7.0 版源码开始提供。
