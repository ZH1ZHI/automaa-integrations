// Read-only Lovelace card. HA loads this module with the integration.
import { discover, headline } from "./model.js";

const sources = [
  { value: "auto", label: "自动（优先远程状态）" },
  { value: "remote", label: "远程 HTTPS" },
  { value: "file", label: "本地快照" },
  { value: "ecosystem", label: "MAA 客户端" },
  { value: "demo", label: "内置演示" }
];

const css = `
:host{display:block;container-type:inline-size;--ink:#16263b;--soft:#67768b;--teal:#087f72;--line:#dce5ec;--blue:#2368cb;font:14px/1.5 -apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",sans-serif;color:var(--ink);background:#f2f6f9;border-radius:var(--ha-card-border-radius,16px);overflow:hidden;font-variant-numeric:tabular-nums}
*{box-sizing:border-box}button{background:transparent;color:inherit;border:0;padding:0;font:inherit;cursor:pointer;text-align:left}button:focus-visible{outline:3px solid #4b97ff;outline-offset:3px}button:hover{filter:brightness(.95)}button:disabled{cursor:default}ha-icon{--mdc-icon-size:18px;display:inline-flex;align-items:center;justify-content:center;flex:none}main{margin:0 auto;max-width:1110px;padding:25px clamp(18px,3.5cqw,40px) 32px}.row,.spread,.pill,.stamp,.metric{display:flex;align-items:center;gap:9px}.spread{justify-content:space-between}
.logo{height:36px;width:36px;border-radius:12px;background:#152e42;color:#75edcf;display:grid;place-items:center}.logo ha-icon{--mdc-icon-size:25px}.brand{font-weight:750;font-size:24px;letter-spacing:-.8px}.stamp,.minor{color:var(--soft);font-size:13px}.stamp:hover{color:#186dba}.pill{border-radius:30px;font-size:12px;font-weight:550;padding:4px 10px;gap:6px;line-height:1.5;white-space:nowrap}.source{border:1px solid #c8d8e5;color:#48657b;font-weight:500;margin-left:4px}.source ha-icon{--mdc-icon-size:15px}
.hero{margin-top:16px;background:linear-gradient(110deg,#102436 4%,#15364d 60%,#22626e);position:relative;isolation:isolate;border-radius:22px;color:#fff;overflow:hidden;padding:26px 32px 28px}.art{position:absolute;inset:0 0 0 auto;height:100%;width:78%;z-index:-1;mask-image:linear-gradient(90deg,transparent,#000 52%);pointer-events:none}.hero .pill{background:#153846ba;border:1px solid #ffffff25;color:var(--accent);width:fit-content}.dot{display:inline-block;width:7px;height:7px;border-radius:50%;background:currentColor;box-shadow:0 0 0 3px #ffffff0d}
h1,h2,h3,p{margin:0}h1{font-size:clamp(24px,3.3cqw,34px);letter-spacing:.3px;line-height:1.3;margin:14px 0 6px}h2{font-size:17px;font-weight:650;letter-spacing:.2px}h3{font-size:17px;font-weight:650}.hero p{color:#b7d1de;font-size:14px}.hero .next{color:#e9f6fa;margin-top:26px;gap:7px;font-size:14px}.next ha-icon{color:#7fe2d0}.next strong{font-weight:650;font-size:16px}.ring{position:absolute;right:7%;top:50%;transform:translateY(-50%);width:148px;height:148px;display:grid;place-items:center;border-radius:50%;background:#0b263c7a;backdrop-filter:blur(4px)}.ring>svg{position:absolute;inset:0;transform:rotate(-90deg)}.ring b{font-size:38px;letter-spacing:-1.3px;line-height:1.2}.ring b small{font-size:21px;padding-left:2px}.ring span{font-size:12px;letter-spacing:2px;color:#c0dce8}.ring>div{text-align:center;display:grid;gap:4px}
.section{margin:23px 0 12px}.count{background:#e1e8ef;padding:1px 8px;border-radius:8px;font-size:12px;color:#57687d}.plans{display:grid;grid-template-columns:1fr 1fr;gap:16px}.plan{background:#fff;border:1px solid var(--line);border-radius:19px;box-shadow:0 3px 8px #13314a05;padding:20px 22px 17px;min-width:0}.icon{display:grid;place-items:center;border-radius:11px;width:34px;height:34px;background:var(--tint);color:var(--fill)}.icon ha-icon{--mdc-icon-size:20px}
.green{background:#e1f6ef;color:#07795d}.gray{background:#f0f4f7;color:#536a80}.amber{background:#fff3dc;color:#9a5a06}.red{background:#ffebeb;color:#b52e37}.energy{display:block;width:100%;margin-top:20px;padding:0}.energy .spread{align-items:baseline}.energy b{font-size:30px;line-height:1.25;letter-spacing:-1px;color:#152a3f}.energy small{font-size:14px;color:#6b7b90;font-weight:500}.track{height:8px;background:#eaf0f4;border-radius:8px;overflow:hidden;margin:10px 0 8px}.track i{display:block;background:var(--fill);height:100%;border-radius:8px}.metrics{display:grid;grid-template-columns:1fr 1fr;gap:14px;margin:20px 0 16px}.metric{min-width:0;gap:10px}.metric ha-icon{color:var(--fill);--mdc-icon-size:21px}.metric div{display:grid}.metric strong{font-size:18px;font-weight:620}.metric span,.foot,.fine{color:var(--soft);font-size:12px}.metric:hover strong,.foot button:hover{color:var(--teal)}.foot{border-top:1px solid #edf1f5;padding-top:14px;gap:5px;flex-wrap:wrap}.foot button{font-size:13px}.foot b{font-weight:600;color:#263c53}.foot .warn{color:#a96810}.fine{margin-top:15px}.fine ha-icon{--mdc-icon-size:15px}.error{color:#aa3720;margin:12px 0}.hero button:hover{filter:brightness(1.2)}
@container (max-width:790px){main{padding:17px}.plan{padding:15px}.stamp,.minor{font-size:12px}.hero{padding:22px 24px}.metrics{gap:6px}.metric{gap:6px}.foot button{font-size:12px}.ring{right:5%;height:128px;width:128px}.ring b{font-size:33px}}
@container (max-width:650px){.plans{grid-template-columns:1fr;gap:12px}.stamp span,.section>.minor,.metric ha-icon{display:none}.hero{padding:20px}.ring{width:94px;height:94px;right:4%;top:47%}.ring b{font-size:26px}.ring b small{font-size:16px}.ring span{font-size:10px}.hero p{font-size:12px;max-width:65%}.hero h1{font-size:21px;max-width:67%}.hero .next{margin-top:22px;font-size:12px}.next strong{font-size:14px}.plan{padding:18px}.metric ha-icon{display:inline-flex}.section{margin-top:18px}.source{padding:3px 7px}.logo{width:30px;height:30px}.brand{font-size:20px}.fine{font-size:11px}main{padding:14px}.stamp{gap:4px}.hero .pill{font-size:11px}}
.clients{background:white;border:1px solid var(--line);border-radius:18px;padding:0 18px}
.client{display:grid;grid-template-columns:minmax(175px,1fr) minmax(0,1.35fr) auto;align-items:center;gap:14px;padding:17px 0}
.client+.client{border-top:1px solid var(--line)}.client .icon{background:#e9f3fa;color:#28698a;flex:none}
.client h3{font-size:15px}.client .minor{display:block;font-size:12px}.client-detail{font-size:13px;display:flex;gap:3px 14px;flex-wrap:wrap;color:#455b70}
.client-detail button:hover,.client h3:hover{color:var(--teal)}.client-detail .warn{color:#b52e37}
.clients-only .section{margin-top:0}
.monitor{display:flex;align-items:center;gap:12px;width:100%;margin-top:13px;border:1px solid #142c4310;border-radius:14px;padding:12px 15px;line-height:1.5}
.monitor>ha-icon{--mdc-icon-size:21px}.monitor b{font-weight:640}.monitor small{display:block;font-size:12px}
.monitor .details{display:flex;align-items:baseline;flex-wrap:wrap;gap:2px 12px}
.monitor .end{margin-left:auto;--mdc-icon-size:16px}.monitor.ok{padding:9px 13px;font-size:13px;background:#e1f2ef;color:#086658}
.check{font-size:13px;padding:10px 12px;gap:9px;border-radius:11px;margin-bottom:14px}
.check+.foot{border-top:0;padding-top:0}
.metric strong.dated{font-size:14px;white-space:normal;line-height:1.4}
.check>ha-icon{--mdc-icon-size:18px}.check .details{gap:1px 9px}
@container (max-width:480px){.monitor{gap:9px;padding:11px 12px}.monitor.ok{font-size:12px}.monitor .details{gap:2px 9px}.check{padding:10px}}
@container (max-width:580px){.client{grid-template-columns:1fr auto;gap:10px;padding:13px 0}.client-detail{grid-area:2/1/3/3;gap:5px 12px;font-size:12px}.clients{padding:0 13px}}
@container (max-width:380px){.stamp ha-icon,.source ha-icon{display:none}.hero{padding:16px}.ring{width:78px;height:78px}.hero h1{font-size:18px}main{padding:10px}.client .icon{display:none}}
:host([dark]){--ink:#e5f1f5;--soft:#acc0cd;--teal:#8eead2;--line:#334b5a;--blue:#81c8f4;background:#10212c}
:host([dark]) .plan,:host([dark]) .clients{background:#182f3e}
:host([dark]) .source{border-color:#436276;color:#bbd8e7}
:host([dark]) .count,:host([dark]) .track,:host([dark]) .gray{background:#2b4252;color:#cadeea}
:host([dark]) .green,:host([dark]) .monitor.ok{background:#183f3e;color:#84e9cb}
:host([dark]) .amber{background:#513b1f;color:#ffda93}
:host([dark]) .red{background:#582d37;color:#ffc3bd}
:host([dark]) .energy b,:host([dark]) .foot b{color:var(--ink)}
:host([dark]) .energy small,:host([dark]) .client-detail{color:var(--soft)}
:host([dark]) .error,:host([dark]) .client-detail .warn{color:#ffb9b0}
:host([dark]) .foot .warn{color:#ffd085}
:host([dark]) .plan{--fill:#53c9b1!important}
:host([dark]) .plan:nth-child(even){--fill:#a1afff!important}
:host([dark]) .plan .icon{background:#253e50}
:host([dark]) .foot{border-color:var(--line)}
.mast{flex-wrap:wrap;row-gap:6px}.mast>.row{max-width:100%;flex-wrap:wrap}
.mast .stamp{margin-inline-start:auto}
@container (max-width:320px){
  .mast .stamp{flex-basis:100%;justify-content:flex-end}.mast .stamp span{display:inline}
}
.report-action{display:flex;align-items:center;gap:6px;justify-content:center;min-height:40px;
  width:100%;color:var(--teal);border:1px solid var(--line);border-radius:12px;margin-top:12px;font-weight:600}
.report-action[aria-expanded="true"]{background:var(--teal);color:var(--card-background-color,#fff)}
.report-action ha-icon{--mdc-icon-size:18px}
.report{padding:14px;margin-top:9px;border:1px solid var(--line);border-radius:14px;overflow-wrap:anywhere;
  color:var(--ink);font-size:13px;line-height:1.6}
.report .spread{flex-wrap:wrap;gap:5px}.report h3{font-size:15px}.report p{margin-top:3px}
.report article{border-top:1px solid var(--line);padding-top:11px;margin-top:11px}
.report .issue{color:#975410;font-weight:600}.report .loot{color:var(--teal);font-weight:600}
:host([dark]) .report .issue{color:#ffcf89}
`;

const icon = name => '<ha-icon icon="mdi:'+name+'"></ha-icon>';
const esc = text => String(text).replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const formatTime = (s, seconds, timeZone) => isNaN(Date.parse(s)) ? "—" : new Date(s).toLocaleTimeString("zh-CN", {
  timeZone,hour:"2-digit",minute:"2-digit",...(seconds?{second:"2-digit"}:{})
});
const num = x=>x!=null && x!=="" && Number.isFinite(Number(x))?Number(x):null;
const healthCopy = {
  healthy:["ok","shield-check-outline","数据源正常","已读取有效快照"],
  checking:["amber","timer-sand","正在复查","暂缓计划核对"],
  service_error:["red","server-off","接口异常","请检查 AutoMAA 服务、证书和代理"],
  host_unreachable:["amber","lan-disconnect","Mac 可能离线","连接失败且主机传感器不可达，请检查电源和网络"],
  source_error:["amber","connection","无法确认连接","请检查服务和网络，当前缺少主机可达性信息"],
  auth_required:["red","key-outline","需要重新配对","请在 HA 中更新只读配对码"],
  file_error:["red","file-alert-outline","快照读取失败","请检查文件格式和导出程序"],
  stale:["amber","clock-alert-outline","快照已过期","超过 5 分钟没有有效更新，已暂停计划核对"],
  clock_skew:["amber","clock-alert-outline","快照时间异常","请检查设备时钟和快照生成顺序"],
  maintenance:["gray","wrench-outline","维护中","已暂停计划核对和提醒"],
  maintenance_unknown:["amber","help-circle-outline","维护状态未知","请检查维护开关或日历，提醒已暂停"]
};
const checkCopy = {
  unscheduled:["gray","calendar-blank-outline","暂无定时"],
  watching:["gray","calendar-clock-outline","等待计划时间"],
  grace:["gray","timer-sand","宽限期内"],
  deferred:["amber","clock-outline","任务占用，可能顺延"],
  unobserved:["amber","alert-outline","未观察到启动"],
  observed:["gray","information-outline","同方案已启动 · 触发方式未知"],
  uncertain:["gray","help-circle-outline","记录不足，暂不判断"]
};

const attentionCopy = {
  unconfirmed:"未确认作战",review:"需要人工核对",failed:"执行失败",interrupted:"运行中断",
  partial:"部分完成",notice:"已完成，有提醒",stale:"进度久未更新"
};
const loginCopy = {
  idle:"当前未见占用",soon:"10 分钟内有计划",busy:"任务占用中",running:"方案运行中",
  stopping:"正在停止",pending:"仍有计划待核对"
};

function advisory(id, states, stamp, topic) {
  const {state,attributes:a={}} = states[id] || {};
  if (!id) return "";
  const small = topic!=="login_hint";
  let title, tone="amber", image="alert-outline";
  const detail=[];
  const plan = n => "方案 " + String(num(n)).padStart(2,"0");
  if (topic==="attention") {
    if (!Object.hasOwn(attentionCopy,state)) return "";
    title=attentionCopy[state];
    if (state==="failed") tone="red";
    if (Array.isArray(a.reasons)) {
      for (const reason of a.reasons) {
        if (reason!==state && Object.hasOwn(attentionCopy, reason)) detail.push(attentionCopy[reason]);
      }
    }
  } else if (topic==="sanity_notice") {
    if (state!=="high" || !num(a.account_number) || num(a.observed)===null || !num(a.maximum)) return "";
    title="账号 " + num(a.account_number) + " · 实测 " + num(a.observed) + "/" + num(a.maximum);
    image="battery-clock-outline";
    detail.push(stamp(a.observed_at), "近期 " + (num(a.recent)??"—") + "/" + (num(a.accounts)??"—"), "下次定时至少 2 小时后");
  } else {
    if (!Object.hasOwn(loginCopy,state)) return "";
    title=loginCopy[state];
    image="calendar-clock-outline";
    if(state==="idle") tone="gray";
    if(["running","stopping"].includes(state) && num(a.active_plan)) {
      detail.push(plan(a.active_plan));
      if (num(a.active_account)) detail.push("账号 "+num(a.active_account));
    } else if (state==="soon" && num(a.next_plan)) {
      detail.push(plan(a.next_plan),stamp(a.next_at));
    }
    detail.push("无法检测手机登录");
  }
  if (a.queued===true) detail.push(a.quiet==="on" ? "静默中" : "等待静默状态恢复");
  return `<button class="monitor ${small?"check ":""}${tone}" data-entity="${esc(id)}">
    ${icon(image)}<span class="details"><b>${esc(title)}</b>${detail.length?`<small>${esc(detail.join(" · "))}</small>`:""}</span>
    <ha-icon class="end" icon="mdi:chevron-right"></ha-icon></button>`;
}

function monitorLine(id, states, time, plan = false) {
  const {state, attributes:a = {}} = states[id] || {};
  const list = plan ? checkCopy : healthCopy;
  if (!id || !Object.hasOwn(list,state)) return "";
  const [tone, image, text, note] = list[state];
  const detail = [];
  if (plan) {
    if (a.scheduled_at) detail.push("计划 " + time(a.scheduled_at));
    if (state==="observed" && a.observed_at) detail.push("启动 " + time(a.observed_at));
    if (["grace","unobserved"].includes(state) && num(a.grace_minutes))
      detail.push("宽限 " + num(a.grace_minutes) + " 分钟");
  } else {
    if (state==="checking" && num(a.failure_threshold))
      detail.push("连续异常 " + (num(a.consecutive_failures) ?? 0) + "/" + num(a.failure_threshold));
    detail.push(note);
    if (state!=="healthy" && a.last_valid_at) detail.push("上次有效 " + time(a.last_valid_at));
  }
  return `<button class="monitor ${plan?"check ":""}${tone}" data-entity="${esc(id)}">
    ${icon(image)}<span class="details"><b>${text}</b><small>${esc(detail.join(" · "))}</small></span>
    <ha-icon class="end" icon="mdi:chevron-right"></ha-icon></button>`;
}
const art = `<svg class="art" viewBox="0 0 800 235" preserveAspectRatio="xMidYMid slice" aria-hidden="true">
<defs>
<pattern id="dots" width="20" height="20" patternUnits="userSpaceOnUse"><circle cx="1" cy="1" r=".8" fill="#adf9e4" opacity=".3"/></pattern>
<linearGradient id="ridge" x1="0" x2="0" y1="0" y2="1"><stop stop-color="#52c4bd" stop-opacity=".45"/><stop offset="1" stop-color="#3d9bb0" stop-opacity=".06"/></linearGradient>
</defs>
<rect width="800" height="235" fill="url(#dots)"/>
<g fill="none" stroke="#83dacf" opacity=".22"><circle cx="605" cy="118" r="183"/><circle cx="605" cy="118" r="146"/><circle cx="605" cy="118" r="109" stroke-dasharray="3 7"/><path d="M605 0V235M0 118H800" stroke-dasharray="3 7"/></g>
<path d="M0 193L140 127 190 155 277 103 307 110 382 41 430 91 476 109 501 92 615 125 676 73 700 81 778 37 800 56V235H0" fill="url(#ridge)"/>
<path d="M0 193L140 127 190 155 277 103 307 110 382 41 430 91 476 109 501 92 615 125 676 73 700 81 778 37 800 56" fill="none" stroke="#9be4dc" opacity=".56"/>
<path d="M185 235L382 41 356 112 389 160 279 235M382 41L430 91 476 109 489 171 425 132M676 73L690 163 776 235 800 235 800 56 778 37 700 81" fill="#0a273c" opacity=".32"/>
<path d="M0 150L95 170 200 145 264 176 333 136 352 140 410 113 467 151 513 122 560 148 613 121 668 141 755 98 800 127V235H0" fill="#17445b"/>
<path d="M0 215L230 209 312 157 373 202 423 172 459 179 523 137 630 209 684 170 738 185 800 134V235H0" fill="#12374d"/>
<path d="M0 235L150 203 240 216 305 188 383 214 433 201 450 206 520 177 603 225 664 204 745 185 800 175V235" fill="#102a40"/>
<g fill="#86f5dd"><circle cx="382" cy="41" r="3"/><circle cx="382" cy="41" r="9" opacity=".18"/><circle cx="778" cy="37" r="2"/></g></svg>`;

const outcomes = {completed:"已完成",partial:"部分完成",failed:"失败",stopped:"已停止",interrupted:"已中断"};
const reportErrors = {
  file:"本地文件只有摘要，查看详情需只读 HTTPS 配对。",
  no_report:"本次运行没有报告详情。",report_gone:"本次报告已不可用，可能已移出近期历史。",
  no_history:"暂无已结束的运行。",incomplete_history:"记录不完整，无法确定最近一次。",
  control_granted:"当前设备有控制权限，请改用只读配对。",invalid_auth:"配对已失效，请重新配对。",
  invalid_report:"本次报告格式异常。",clock:"来源时钟异常，请检查设备时间。",
  source_changed:"数据来源已变化，刷新后再试。",unknown_plan:"未找到唯一的方案，刷新后再试。",
  forbidden:"配对无权查看报告，请检查授权。",invalid_tls:"HTTPS 证书验证失败，请检查配对地址。",
  stale:"快照已过期，稍后再试。",plan_changed:"方案顺序已变化，刷新后再试。",
  rate_limited:"查询过于频繁，稍后再试。"
};
const reportUnavailable="暂时无法读取报告，请检查连接和授权。";

function renderReport(data, stamp) {
  const result=Object.hasOwn(outcomes,data.outcome)?outcomes[data.outcome]:"";
  const notice=data.outcome==="completed" && data.needs_attention;
  const label=data.number==null?"历史方案":"方案 "+esc(data.number);
  const issue=data.problem?(Object.hasOwn(reportErrors,data.problem)?reportErrors[data.problem]:reportUnavailable):"";
  const lines=xs=>xs.map(esc).join("、");
  const detail=data.detail;
  return `<section class="report" aria-live="polite">
    <div class="spread"><h3>MAA 报告${result?" · "+label:""}</h3>
    <span class="minor">${data.source==="demo"?"模拟 · ":""}${data.updated_at?stamp(data.updated_at):""}</span></div>
    <p class="${notice||data.failed||data.unconfirmed?"issue":""}">${result}${notice?"，有提醒":""}${data.failed?" · 失败 "+esc(data.failed)+" 步":""}${data.unconfirmed?" · 未确认 "+esc(data.unconfirmed)+" 步":""}</p>
    ${issue?`<p class="minor">${issue}</p>`:""}
    ${!detail?"":`
      ${detail.carried?`<p>沿用之前的结果 · ${esc(detail.carried)} 个账号</p>`:""}
      ${detail.common_tasks.length?`<p>共同完成 · ${lines(detail.common_tasks)}</p>`:""}
      ${detail.accounts.map(row=>`<article>
        <div class="spread"><strong>账号 ${esc(row.number)} · ${esc(row.server)}</strong>
          <span>已处理 ${esc(row.resolved)}/${esc(row.total)} 步</span></div>
        ${row.alerts.map(s=>`<p class="issue">${esc(s)}</p>`).join("")}
        ${row.tasks.length?`<p>完成 · ${lines(row.tasks)}</p>`:""}
        ${row.battles.map(s=>`<p>${esc(s)}</p>`).join("")}
        ${row.drops.length?`<p class="loot">${row.drops.map(d=>esc(d.name)+" × "+esc(d.quantity)).join(" · ")}</p>`:""}
        ${row.hidden_drops?"<p class=\"minor\">其他掉落请在 Mac 查看</p>":""}
        ${row.sanity?`<p>结束理智 ${esc(row.sanity.current)}/${esc(row.sanity.maximum)} · 当时预计回满 ${stamp(row.sanity.full_at)}</p>`:""}
      </article>`).join("")}
      <p class="minor">按运行时编号显示。已处理包括无需执行和人工处理的步骤。</p>`}
    </section>`;
}
const clientNames = {mxu:"终末地 · MXU（实验）","maa-cli":"MAA CLI","maa-core":"MaaCore","maa-wpf":"MAA Windows"};
const clientStates = {idle:"空闲",running:"运行中",no_instance:"无实例",polling:"收到轮询",undetermined:"运行状态未知"};
const clientResults = {...outcomes,acknowledged:"命令回执成功",rejected:"命令回执失败",notice:"收到通知"};

function clientList(clients, states, time) {
  if (!clients.length) return "";
  const render = c => {
    const value = id => states[id]?.state;
    const current = value(c.integration_state);
    const valid = c.kind && Object.hasOwn(clientStates,current);
    const label = valid ? clientStates[current] : "不可用";
    const result = value(c.integration_result);
    const problem = valid && ["failed","interrupted","rejected"].includes(result);
    const color = problem ? "red" : valid && current==="running" ? "green" : "gray";
    const detail = [];
    const metric = (id, text, warn=false) => {
      if (id && valid) detail.push(`<button class="${warn?"warn":""}" data-entity="${esc(id)}">${esc(text)}</button>`);
    };
    const count = id => num(value(id)) ?? "—";
    if (c.kind==="mxu") {
      metric(c.connected, `连接 ${count(c.connected)}/${count(c.instances)}`);
      if (num(value(c.position))) metric(c.position, `第 ${count(c.position)}/${count(c.total)} 项`);
      else if (num(value(c.running))) metric(c.running, `运行 ${count(c.running)} 个实例`);
    }
    metric(c.completed, "完成 "+count(c.completed));
    metric(c.failed, "失败 "+count(c.failed),num(value(c.failed))>0);
    if (Object.hasOwn(clientResults,result)) metric(c.integration_result,clientResults[result],problem);
    if (c.kind==="maa-wpf") {
      if (time(value(c.notice_at))!=="—") metric(c.notice_at,"最近通知 "+time(value(c.notice_at)));
      if (!detail.length) metric(c.integration_state,"尚无任务结果");
    }
    const symbol = c.kind==="mxu" ? "layers-outline" : c.kind==="maa-wpf" ? "monitor" : "console";
    return `<div class="client">
      <button class="row" data-entity="${esc(c.integration_state)}">
        <span class="icon">${icon(symbol)}</span><div><h3>${clientNames[c.kind] || "MAA 客户端"}</h3>
        <span class="minor">${valid?"更新 "+time(value(c.generated),true):"等待新数据"}</span></div>
      </button>
      <div class="client-detail">${detail.join("")}</div>
      <button class="pill ${color}" data-entity="${esc(c.integration_state)}"><i class="dot"></i>${label}</button>
    </div>`;
  };
  return `<div class="section spread"><div class="row"><h2>MAA 客户端</h2><div class="count">${clients.length}</div></div><span class="minor">只读状态</span></div>
    <div class="clients">${clients.map(render).join("")}</div>`;
}
class AutoMAACard extends HTMLElement {
  constructor(){
    super();
    this.attachShadow({mode:"open"});
    this.shadowRoot.innerHTML="<style>"+css+"</style><main></main>";
    this.main=this.shadowRoot.querySelector("main");

    this.main.addEventListener("click", event => {
      const button=event.target.closest("button");
      if (button?.dataset.report) {
        this.toggleReport(button.dataset.report);
        return;
      }
      const entityId = button?.dataset.entity;
      if (!entityId || !this.ha.states[entityId]) return;
      this.dispatchEvent(new CustomEvent("hass-more-info", {
        detail: { entityId }, bubbles: true, composed: true
      }));
    });
  }

  static getStubConfig() { return { source: "auto" }; }

  static getConfigForm() {
    return { schema: [{
      name: "source", label: "数据来源", required: true,
      selector: { select: { mode: "dropdown", options: sources } }
    }] };
  }

  getCardSize() { return 12; }
  getGridOptions() { return { columns: 12, rows: "auto" }; }

  disconnectedCallback() {
    this.report=null;
    this.old=null;
    this.main.querySelector(".report")?.remove();
  }

  connectedCallback() {
    if (this.config && this.ha) this.draw();
  }

  async toggleReport(id) {
    if (!this.targets?.has(id) || !this.ha.user?.is_admin) return;
    if (this.report?.id===id) {
      this.report=null;
      this.draw();
      return;
    }
    const request=this.report={id,source:this.reportSource,layout:this.reportLayout,loading:true,
      number:this.ha.entities[id]?.translation_key==="number"?this.ha.states[id].state:null};
    this.draw();
    try {
      const {response}=await this.ha.callWS({type:"call_service",domain:"automaa",service:"get_report",
        service_data:{entity_id:id},return_response:true});
      if (request!==this.report) return;
      if (response?.source===request.source &&
          (!request.number || response.number==null || String(response.number)===request.number)) request.result=response;
    } catch {
      // Never display internal server errors or fall back to another source.
    }
    if (request!==this.report) return;
    request.loading=false;
    this.draw();
  }

  setConfig(config) {
    if (config.source !== undefined && !sources.some(s => s.value === config.source)) {
      throw new Error("请选择 auto、remote、file、ecosystem 或 demo 作为数据来源。");
    }
    this.config = config;
    this.report = null;
    this.old = null;
    if (this.ha) this.draw();
  }

  set hass(value) {
    const userChanged=this.ha?.user?.id!==value.user?.id || this.ha?.user?.is_admin!==value.user?.is_admin;
    if (userChanged) this.report=null;
    this.toggleAttribute?.("dark", value.themes?.darkMode ?? globalThis.matchMedia?.("(prefers-color-scheme: dark)")?.matches ?? false);
    const changed = userChanged || this.ha?.entities !== value.entities || this.ha?.devices !== value.devices ||
      this.ha?.config?.time_zone !== value.config?.time_zone;
    this.ha = value;
    if (!this.config) return;
    if (changed || !this.ids) {
      this.ids = Object.keys(value.entities ?? {}).filter(id => value.entities[id].platform === "automaa");
      this.old = null;
    }
    if (this.old && this.ids.every(id => this.old[id] === value.states[id])) return;
    this.draw();
  }

  draw() {
    const states = this.old = this.ha.states;
    const data = discover(this.ha.entities, states, this.config.source, this.ha.devices);
    this.targets=new Set();
    if (!data?.hub || data.source!==this.reportSource) this.report=null;
    this.reportSource=data?.source;
    if (!data) {
      this.main.innerHTML = '<h2>AutoMAA</h2><p role="status">暂未收到所选来源的状态。请检查 AutoMAA 集成及卡片的数据来源。</p>';
      return;
    }
    const { hub, source } = data;
    const zone = this.ha.config?.time_zone || "UTC";
    const time = (value, seconds = false) => formatTime(value, seconds, zone);
    const extra = clientList(data.clients, states, time);
    if (!hub) {
      const notice = data.primaryUnavailable ? '<p class="error" role="status">AutoMAA 状态暂不可用，其他客户端仍可单独查看。</p>' : "";
      this.main.innerHTML = `${notice}<div class="clients-only">${extra}</div>
        <div class="fine row">${icon("information-outline")}点击查看 HA 实体 · 时间按 ${esc(zone)} 显示</div>`;
      this.disableMissing(states);
      return;
    }
    const state=id=>states[id]?.state;
    const attr=id=>states[id]?.attributes||{};
    const v=id=>num(state(id))??"—";
    const index=p=>String(v(p.number)).padStart(2,"0");
    const status=state(hub.state);
    const online=["idle","running","busy","stopping"].includes(status);
    const plans = online ? data.plans : [];
    if (online && this.ha.user?.is_admin && typeof this.ha.callWS==="function") {
      this.targets.add(hub.state);
      for (const p of plans) this.targets.add(p.number);
    }
    // A hub response only carries public plan numbers. Discard it if their
    // meanings change, even when the hub entity itself has stayed available.
    this.reportLayout=JSON.stringify([
      this.ha.entities[hub.state]?.device_id,
      ...plans.map(p=>[p.number,this.ha.entities[p.number]?.device_id,state(p.number)])
    ]);
    if (this.report && (this.report.layout!==this.reportLayout || !this.targets.has(this.report.id) ||
        (this.report.number && state(this.report.id)!==this.report.number))) this.report=null;
    const date = new Intl.DateTimeFormat("en-US",{timeZone:zone,month:"numeric",day:"numeric",year:"numeric"});
    const ref = Date.parse(state(hub.generated));
    const stamp = value => {
      const ms = Date.parse(value);
      if (!Number.isFinite(ms)) return "—";
      const full = date.format(ms);
      if (Number.isFinite(ref) && date.format(ref)===full) return time(value);
      return (Number.isFinite(ref) && date.format(ref).slice(-4)===full.slice(-4) ? full.slice(0,-5) : full) + " " + time(value);
    };
    const monitoring = monitorLine(hub.source_health, states, stamp);
    const reportButton=(id,title)=>{
      if (!this.targets.has(id)) return "";
      const open=this.report?.id===id;
      let body="";
      if (open) {
        const result=this.report.result;
        if (this.report.loading) body='<p class="report" role="status">正在读取报告…</p>';
        else if (result) body=renderReport(result,stamp);
        else body=`<p class="report" role="status">${reportUnavailable}</p>`;
      }
      return `<button class="report-action" data-report="${esc(id)}" aria-expanded="${open}">
        ${icon(open?"chevron-up":"file-document-outline")}${open?"关闭报告":title}</button>${body}`;
    };

    const running = status === "running" || status === "stopping";
    const active = running && plans.find(p => state(p.number) === state(hub.active_plan));
    const progress = running ? num(state(hub.progress)) : null;
    const hasFailure = p => num(state(p.failed)) > 0 || state(p.outcome) === "failed";
    const needsReview = p => state(p.pending)==="on" || state(p.needs_review)==="on" ||
      attr(p.outcome).needs_attention===true || ["unconfirmed","review","notice"].includes(state(p.attention));
    const { accent, badge, title, note, symbol, label } = headline(
      status, active ? index(active) : null, plans.map(p => ({
          number: index(p), schedule: state(p.schedule_status),
        pending: needsReview(p),
        failed: hasFailure(p),
        outcome: state(p.outcome)
      }))
    );
    const units=(entity,ico,name)=>{
      const when=stamp(state(entity));
      return `<button class="metric" data-entity="${esc(entity)}">${icon(ico)}<div><span>${name}</span><strong class="${when.length>5?"dated":""}">${when}</strong></div></button>`;
    };
    const plan=(p,i)=>{
      const current=state(p.sanity), data=attr(p.sanity), cap=num(data.maximum);
        const flagged=needsReview(p),bad=hasFailure(p);
      const kind=active===p?"green":flagged?"amber":bad?"red":"gray";
      const pct=cap && num(current)!==null ? Math.max(0,Math.min(100,100*Number(current)/cap)) : 0;
      const coverage=attr(p.coverage);
      const tag=active===p?badge:flagged?"待核对":bad?"有失败":online?"空闲":"离线";
      return `<div class="plan" style="--tint:${i?"#eef2ff":"#e0f6ef"};--fill:${i?"#6276d6":"#139b85"}">
        <div class="spread">
          <button class="row" data-entity="${esc(p.number)}"><span class="icon">${icon(i?"layers-outline":"cube-outline")}</span><h3>方案 ${index(p)}</h3></button>
          <button class="pill ${kind}" data-entity="${esc(p.needs_review)}"><i class="dot"></i>${tag}</button>
        </div>
        <button class="energy" data-entity="${esc(p.sanity)}">
          <div class="spread"><span class="minor">预计理智${data.account_number?" · 账号 "+num(data.account_number):""}</span>
          <div><b>${v(p.sanity)}</b><small> / ${cap??"—"}</small></div></div>
          <div class="track"><i style="width:${pct}%"></i></div>
        </button>
        <div class="spread minor"><button data-entity="${esc(p.observed)}">实测 ${v(p.observed)} · ${time(data.observed_at)}</button>
          <button data-entity="${esc(p.coverage)}">有效读数 ${num(coverage.readings)??"—"}/${num(coverage.accounts)??"—"}</button></div>
        <div class="metrics">${units(p.full_at,"battery-clock-outline","预计回满")}${units(p.schedule,"calendar-clock-outline","下次定时")}</div>
          ${monitorLine(p.schedule_status, states, stamp, true)}
          ${advisory(p.attention, states, stamp, "attention")}
          ${advisory(p.sanity_notice, states, stamp, "sanity_notice")}
        <div class="foot spread"><button data-entity="${esc(p.outcome)}">上次运行 <b>${Object.hasOwn(outcomes,state(p.outcome))?outcomes[state(p.outcome)]:"未知"}</b></button>
          <div class="row"><button data-entity="${esc(p.failed)}" class="${bad?"warn":""}">失败 ${v(p.failed)}</button>
          <button data-entity="${esc(p.unconfirmed)}" class="${flagged?"warn":""}">未确认 ${v(p.unconfirmed)}</button></div></div>
        ${reportButton(p.number,"查看方案 "+index(p)+" 报告")}
      </div>`;
    };
    this.main.innerHTML=`
      <div class="spread mast">
        <div class="row"><div class="logo">${icon("robot-outline")}</div><div class="brand">AutoMAA</div><div class="pill source">${source==="remote"?icon("cloud-lock-outline")+"远程 HTTPS":source==="demo"?icon("flask-outline")+"内置演示":icon("file-document-outline")+"本地快照"}</div></div>
        <button class="stamp" data-entity="${esc(hub.generated)}">${icon("clock-outline")}<span>快照时间</span>${time(state(hub.generated),true)}</button>
      </div>
        ${!online && monitoring ? "" : `<div class="hero" style="--accent:${accent}">${art}
        <button class="pill" data-entity="${esc(hub.state)}"><i class="dot"></i>${badge}</button>
        <h1 aria-live="polite">${title}</h1><p>${note}</p>
          <button class="row next" data-entity="${esc(hub.next_run)}">${icon("calendar-clock-outline")}下次定时 <strong>${stamp(state(hub.next_run))}</strong></button>
        <button class="ring" data-entity="${esc(progress===null?hub.state:hub.progress)}">
          <svg viewBox="0 0 130 130" aria-hidden="true"><circle cx="65" cy="65" r="59" fill="none" stroke="#d1ffff22" stroke-width="7"/>
          <circle cx="65" cy="65" r="59" fill="none" stroke="var(--accent)" stroke-linecap="round" stroke-width="7" pathLength="100" stroke-dasharray="${progress??100} 100"/></svg>
          <div>${progress===null?`<b><ha-icon style="--mdc-icon-size:35px;color:var(--accent)" icon="mdi:${symbol}"></ha-icon></b><span>${label}</span>`:`<b>${progress}<small>%</small></b><span>运行进度</span>`}</div>
        </button>
        </div>`}
        ${monitoring}
        ${online ? advisory(hub.login_hint, states, stamp, "login_hint") : ""}
        ${reportButton(hub.state,"查看最近一次 MAA 报告")}
        <div class="section spread"><div class="row"><h2>方案概览</h2><div class="count">${plans.length}</div></div><span class="minor">优先显示各方案中最早回满的账号</span></div>
      <div class="plans">${plans.length ? plans.map(plan).join("") : "暂无可用方案"}</div>
      ${extra}
      <div class="fine row">${icon("information-outline")}点击指标查看 HA 实体 · 快照中的时间按 ${esc(zone)} 显示</div>`;

    this.disableMissing(states);
  }

  disableMissing(states) {
    for (const button of this.main.querySelectorAll("button[data-entity]")) {
      button.disabled = !states[button.dataset.entity];
    }
  }
}

if (!customElements.get("automaa-card")) {
  customElements.define("automaa-card", AutoMAACard);
  window.customCards = window.customCards || [];
  window.customCards.push({
    type: "automaa-card", name: "AutoMAA", preview: true,
    description: "自动发现 AutoMAA 方案和已接入的 MAA 客户端状态。"
  });
}
