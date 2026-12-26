// Resolve registry metadata instead of assuming entity IDs or translated names.
const order = ["maa-cli", "maa-core", "maa-wpf", "mxu"];
export function discover(entities, states, requested = "auto", registry = {}) {
  const devices = new Map();
  for (const [id, entity] of Object.entries(entities ?? {})) {
    const { platform, device_id: device, translation_key: key } = entity;
    if (platform !== "automaa" || !device || !key) continue;
    // Retain a registered hub during reloads even when it has no current state.
    if (!states[id] && key !== "state" && key !== "integration_state") continue;
    if (!devices.has(device)) devices.set(device, Object.create(null));
    devices.get(device)[key] = id;
  }
  const sourceFor = id => states[id]?.attributes?.automaa_source;
  const groups = [...devices.values()];
  const hubs = groups.filter(g => g.state);
  const hubSource = g => {
    const fallback = sourceFor(g.source_health);
    return sourceFor(g.state) ?? (["remote","file"].includes(fallback) ? fallback : null);
  };
  // Keep the registered client visible when its current snapshot has expired.
  const clients = requested === "auto" || requested === "ecosystem"
    ? groups.filter(g => g.integration_state).map(g => {
        const device = entities[g.integration_state].device_id;
        const kind = sourceFor(g.integration_state) ?? registry?.[device]?.model_id;
        return { ...g, kind: order.includes(kind) ? kind : null };
      }).sort((a,b) => order.indexOf(a.kind) - order.indexOf(b.kind))
    : [];
  const clientsOnly = clients.length ? { source:"ecosystem", hub:null, plans:[], clients } : null;
  if (requested === "ecosystem") return clientsOnly;
  // An unavailable HA sensor may lose its attributes. Never substitute sample data.
  if (requested === "auto" && hubs.some(g => !hubSource(g))) {
    return clientsOnly && { ...clientsOnly, primaryUnavailable:true };
  }
  const source = requested === "auto"
    ? ["remote", "file", "demo"].find(kind => hubs.some(g => hubSource(g) === kind))
    : requested;
  const hub = hubs.find(g => hubSource(g) === source);
  if (!source || !hub || (source === "demo" && clients.length)) return clientsOnly;
  const number = p => Number(states[p.number]?.state);
  const plans = groups.filter(p => p.number && sourceFor(p.number) === source && number(p) > 0)
    .sort((a,b) => number(a) - number(b));
  return { source, hub, plans, clients };
}

export function headline(status, active, results) {
  const pending = results.some(p=>p.pending);
  const failed = results.some(p=>p.failed);
  const base = {accent:"#72efd1", badge:"空闲", title:"当前空闲", note:"请查看各方案最近一次运行的结果。",symbol:"pause", label:"空闲"};
  if (status==="stopping") return {...base,badge:"停止中",title:"正在停止任务",note:"等待当前任务完成清理。"};
  if (status==="running") return {...base,badge:"运行中",
    title:active ? "方案 "+active+" 正在运行" : "任务运行中",
    note:pending?"有未确认的作战结果，请查看下方记录。":"可在下方查看各方案的理智与结果。"};
  if (status==="busy") return {...base,badge:"忙碌",title:"任务占用中",note:"当前没有进度信息。",symbol:"timer-sand",label:"等待更新"};
  if (status!=="idle") return {accent:"#b6c5cc",badge:"离线",title:"状态不可用",note:"等待快照恢复。",symbol:"connection",label:"等待更新"};
  const missed = results.filter(p=>p.schedule==="unobserved");
  if (missed.length) return {badge:"待查看",accent:"#ffd694",
    title:missed.length===1 ? "方案 "+missed[0].number+" 未见启动" : missed.length+" 个方案未见启动",
    note:"已过宽限期，请查看运行记录。",symbol:"alert-outline",label:"待查看"};
  if (pending) return {badge:"待核对",accent:"#ffd694",title:"有待核对的事项",note:"请在 Mac 上查看对应方案的记录。",symbol:"alert-outline",label:"等待核对"};
  if (failed) return {badge:"有失败",accent:"#ffb3a9",title:"有步骤执行失败",note:"请查看下方各方案的失败和未确认步骤数。",symbol:"close",label:"有失败"};
  if (results.length && results.every(p=>p.outcome==="completed"))
    return {...base,title:"最近运行已完成",note:"所有方案的最近一次运行均已完成。",symbol:"check",label:"已完成"};
  return base;
}
