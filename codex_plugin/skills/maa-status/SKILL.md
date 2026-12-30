---
name: maa-status
description: 只读查询 AutoMAA 与明日方舟 MAA 的进度、上号时机、理智、下次计划和最近一次 MAA 报告。用户询问 maa-cli、MaaCore 或 Windows MAA 状态时也可使用。
---

按用户的问题选择此插件的 MCP 工具。返回值的 `source` 为 `demo` 时，答复开头标注「模拟数据」，使用样本时间。为 `files` 时说明快照时间和时区。数据只代表被观测的来源。

- 正在运行、进度、能否上号用 `maa_status`。有活动、临近计划、计划待核对或进度停滞时，说明依据。空闲只代表当前可见的 AutoMAA，没有跨设备的安全上号保证。
- 计划顺序、待复核用 `maa_schedule`。计划时间已过只说明快照仍显示该时间，不能认定漏跑。
- 实测理智和回满用 `maa_sanity`。区分 observed、estimated 与 full_at。recent 为假说明没有最近一小时的有效实测。按账号查询时同时指定方案编号。没有读数不等于理智为零。
- 最近结束的一轮用 `maa_report`。可选 plan。分开说明失败和未确认。详情缺失时仅说明摘要，不能臆测掉落或用更早一轮替代。
- maa-cli、MaaCore 与 Windows 来源用 `maa_clients`。轮询或回执不能证明游戏正在运行或已结束。需要整体对照时同时查询 `maa_status`。

结果有 next_page 且需要全量比较时继续翻页。两次查询的 generated_at 不同时，说明结果来自不同快照。遇到 stale、future、rollback 或 unavailable 时说明限制，别把旧结果当作实时状态。工具未加载时说明连接情况，不主动搜索用户目录或索要凭据。
