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

1. 更新插件版本，核对[验证记录](verification.md)，运行 `make dist test-astrbot test-astrbot-menu test-astrbot-dashboard test-retry test-daily test-https test-webhook test-ecosystem test-stack release`。完整测试需要本仓库的 [HA 开发环境](../README.md#在本机试用) 和 [AstrBot 环境](../astrbot_plugin_automaa/README.md#本地开发)。`make dist` 会同时生成三个离线预览页并验证提醒分类。调整定时或投递逻辑后，还可执行 `make test-astrbot-delivery`，它会等待真实时钟到点。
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
