import test from "node:test";
import assert from "node:assert/strict";
import {discover, headline} from "../custom_components/automaa/www/model.js";

function fixture() {
  const entities = {}, states = {};
  function add(id, device, key, state, source, platform="automaa") {
    entities[id] = {platform, device_id:device, translation_key:key};
    states[id] = {state, attributes:source ? {automaa_source:source} : {}};
  }
  add("sensor.fake","other","state","idle","file","other");
  add("sensor.not_automaa","f","state","running","file");
  add("sensor.hub","d","state","idle","demo");
  add("sensor.alpha","1","number","2","file");
  add("sensor.altered_name","1","sanity","65");
  add("sensor.beta","2","number","1","file");
  add("sensor.sample","3","number","1","demo");
  add("sensor.removed","4","number","unavailable","file");
  return {entities,states,add};
}

test("auto selects the local file, never combines it with demo or other platforms",()=>{
  const {entities,states} = fixture();
  const x=discover(entities,states,"auto");
  assert.equal(x.hub.state,"sensor.not_automaa");
  assert.deepEqual(x.plans.map(p=>p.number),["sensor.beta","sensor.alpha"]);
  assert.equal(x.plans[1].sanity,"sensor.altered_name");
  assert.deepEqual(discover(entities,states,"demo").plans.map(p=>p.number),["sensor.sample"]);
});

test("an explicit missing source never silently changes to demo",()=>{
  const {entities,states}=fixture();
  delete entities["sensor.not_automaa"];
  assert.equal(discover(entities,states,"file"),null);
  assert.equal(discover(entities,states,"auto").source,"demo");
});

test("MAA report is user-triggered, admin-only and discarded on close or source change",async t=>{
  const registry=new Map();
  globalThis.HTMLElement=class {};
  globalThis.customElements={get:k=>registry.get(k),define:(k,v)=>registry.set(k,v)};
  globalThis.window={};
  t.after(()=>{delete globalThis.HTMLElement;delete globalThis.customElements;delete globalThis.window;});
  await import("../custom_components/automaa/www/automaa-card.js?report");
  const card=Object.create(registry.get("automaa-card").prototype);
  card.main={querySelectorAll:()=>[]};
  const {entities,states}=fixture();
  card.setConfig({source:"demo"});
  const calls=[];
  let resolve;
  const callWS=msg=>{calls.push(msg);return new Promise(r=>{resolve=r;});};
  const admin={entities,states,callWS,user:{id:"a",is_admin:true},config:{time_zone:"Asia/Shanghai"}};
  card.hass={...admin,user:{id:"n",is_admin:false}};
  assert.doesNotMatch(card.main.innerHTML,/data-report=/);
  card.hass=admin;
  assert.match(card.main.innerHTML,/class="spread mast"/);
  assert.match(card.main.innerHTML,/data-report="sensor.hub"/);
  assert.match(card.main.innerHTML,/data-report="sensor.sample"/);
  assert.equal(calls.length,0);
  const result={response:{source:"demo",number:1,outcome:"completed",needs_attention:true,
    updated_at:"2026-05-28T20:00:00Z",detail:{carried:1,common_tasks:["基建"],accounts:[
      {number:1,server:"官服",resolved:2,total:2,alerts:["连接异常","<img src=x>"],tasks:[],
       battles:["1-7 × 2"],drops:[{name:"固源岩",quantity:2}],hidden_drops:true,sanity:{current:10,maximum:135,
       full_at:"2026-05-29T01:00:00Z"},secret:"private-hidden-value"}
    ]}}};
  const first=card.toggleReport("sensor.sample");
  assert.deepEqual(calls,[{type:"call_service",domain:"automaa",service:"get_report",service_data:{entity_id:"sensor.sample"},return_response:true}]);
  assert.match(card.main.innerHTML,/正在读取/);
  resolve(result);
  await first;
  assert.match(card.main.innerHTML,/已完成，有提醒/);
  assert.match(card.main.innerHTML,/已处理 2\/2 步/);
  assert.match(card.main.innerHTML,/固源岩 × 2/);
  assert.match(card.main.innerHTML,/其他掉落请在 Mac 查看/);
  assert.match(card.main.innerHTML,/结束理智 10\/135/);
  assert.match(card.main.innerHTML,/09:00/);
  assert.doesNotMatch(card.main.innerHTML,/<img|private-hidden-value|secret/);
  assert.match(card.main.innerHTML,/&lt;img src=x&gt;/);
  card.hass={...admin,states:{...states}};
  assert.equal(calls.length,1);
  await card.toggleReport("sensor.sample");
  assert.doesNotMatch(card.main.innerHTML,/固源岩/);
  const reordered=card.toggleReport("sensor.sample");
  card.hass={...admin,states:{...states,"sensor.sample":{...states["sensor.sample"],state:"2"}}};
  resolve(result);
  await reordered;
  assert.doesNotMatch(card.main.innerHTML,/固源岩/);
  card.hass=admin;
  const moved={...admin,states:{...states,"sensor.sample":{...states["sensor.sample"],state:"2"}}};
  const hubInFlight=card.toggleReport("sensor.hub");
  card.hass=moved;
  resolve(result);
  await hubInFlight;
  assert.doesNotMatch(card.main.innerHTML,/固源岩|正在读取/);
  card.hass=admin;
  const hubOpen=card.toggleReport("sensor.hub");
  resolve(result);
  await hubOpen;
  assert.match(card.main.innerHTML,/固源岩/);
  card.hass=moved;
  assert.doesNotMatch(card.main.innerHTML,/固源岩/);
  card.hass=admin;
  const cancelled=card.toggleReport("sensor.hub");
  await card.toggleReport("sensor.hub");
  resolve(result);
  await cancelled;
  assert.doesNotMatch(card.main.innerHTML,/固源岩/);
  const pending=card.toggleReport("sensor.hub");
  card.hass={...admin,user:{id:"b",is_admin:false}};
  resolve(result);
  await pending;
  assert.doesNotMatch(card.main.innerHTML,/固源岩|data-report=/);
  card.hass=admin;
  const changed=card.toggleReport("sensor.hub");
  card.setConfig({source:"file"});
  resolve(result);
  await changed;
  assert.doesNotMatch(card.main.innerHTML,/固源岩/);
  const noDetail=card.toggleReport("sensor.not_automaa");
  resolve({response:{source:"file",outcome:"partial",number:1,problem:"file",detail:null}});
  await noDetail;
  assert.match(card.main.innerHTML,/本地文件只有摘要/);
  assert.match(card.main.innerHTML,/部分完成/);
  assert.doesNotMatch(card.main.innerHTML,/固源岩/);
});

test("reorder, newly added plans and unavailable data are reflected",()=>{
  const {entities,states,add}=fixture();
  states["sensor.alpha"].state="1";
  states["sensor.beta"].state="2";
  add("sensor.new","5","number","3","file");
  assert.deepEqual(discover(entities,states,"auto").plans.map(p=>p.number),
    ["sensor.alpha","sensor.beta","sensor.new"]);
  states["sensor.not_automaa"].state="unavailable";
  states["sensor.not_automaa"].attributes={};
  assert.equal(discover(entities,states,"file"),null);
});

test("idle or pending does not prove a successful run or a resumed task",()=>{
  assert.notEqual(headline("idle",null,[]).title,"计划已完成");
  assert.equal(headline("running","02",[{pending:true}]).badge,"运行中");
  assert.match(headline("idle",null,[{pending:true}]).title,/核对/);
  assert.match(headline("idle",null,[{failed:true}]).title,/失败/);
  assert.match(headline("unavailable",null,[]).title,/不可用/);
  assert.match(headline("stopping","01",[]).title,/停止/);
});

test("HA card picker registers one read-only card with an automatic source", async t => {
  const registry = new Map();
  globalThis.HTMLElement = class {};
  globalThis.customElements = {
    get: name => registry.get(name),
    define: (name, element) => registry.set(name, element)
  };
  globalThis.window = {};
  t.after(() => {
    delete globalThis.window;
    delete globalThis.customElements;
    delete globalThis.HTMLElement;
  });
  await import("../custom_components/automaa/www/automaa-card.js");
  await import("../custom_components/automaa/www/automaa-card.js?reload");
  const Card = registry.get("automaa-card");
  assert.deepEqual(window.customCards.map(item => item.type), ["automaa-card"]);
  assert.equal(Card.getStubConfig().source, "auto");
  const options = Card.getConfigForm().schema[0].selector.select.options;
  assert.deepEqual(options.map(o => o.value), ["auto", "remote", "file", "ecosystem", "demo"]);
  const card = Object.create(Card.prototype);
  card.main = { querySelectorAll: () => [] };
  card.setConfig({});
  const { entities, states, add } = fixture();
  add("sensor.end","client-a","integration_state","running","mxu");
  add("sensor.pos","client-a","position","2");
  add("sensor.total","client-a","total","3");
  add("sensor.done","client-a","completed","1");
  add("sensor.win","client-b","integration_state","polling","maa-wpf");
  add("sensor.winstatus","client-b","integration_result","acknowledged");
  card.hass = { entities, states };
  assert.match(card.main.innerHTML, /本地快照/);
  assert.match(card.main.innerHTML, /方案 02/);
  assert.match(card.main.innerHTML, /终末地/);
  assert.match(card.main.innerHTML, /第 2\/3 项/);
  assert.match(card.main.innerHTML, /命令回执成功/);
  assert.ok(card.main.innerHTML.indexOf("MAA Windows") < card.main.innerHTML.indexOf("终末地"));
  assert.match(card.main.innerHTML, /收到轮询/);
  assert.match(card.main.innerHTML, /data-entity="sensor.end"/);
  assert.doesNotMatch(card.main.innerHTML, /切换场景|data-scene/);
  card.setConfig({source:"ecosystem"});
  assert.match(card.main.innerHTML,/MAA Windows/);
  assert.doesNotMatch(card.main.innerHTML,/方案|预计理智|进度|已完成/);
  const changed={...states,"sensor.end":{state:"unavailable",attributes:{}},
    "sensor.winstatus":{state:"<img id='danger'>",attributes:{}}};
  card.hass={entities,states:changed,devices:{"client-a":{model_id:"mxu"}}};
  assert.match(card.main.innerHTML,/不可用/);
  assert.match(card.main.innerHTML,/终末地/);
  assert.doesNotMatch(card.main.innerHTML,/第 2\/3 项|danger/);
  card.setConfig({source:"auto"});
  card.hass={entities,states:{...states,"sensor.not_automaa":{state:"unavailable",attributes:{}}}};
  assert.match(card.main.innerHTML,/AutoMAA 状态暂不可用/);
  assert.match(card.main.innerHTML,/终末地/);
  card.hass={entities,states};
  card.setConfig({ source: "demo" });
  assert.match(card.main.innerHTML, /内置演示/);
  assert.doesNotMatch(card.main.innerHTML, /终末地/);
  assert.doesNotMatch(card.main.innerHTML, /方案 02/);
  card.setConfig({ source: "remote" });
  assert.match(card.main.innerHTML, /暂未收到/);
  assert.doesNotMatch(card.main.innerHTML, /内置演示/);
  add("sensor.check", "f", "source_health", "healthy", "file");
  add("sensor.generated","f","generated","2026-04-18T00:15:00Z");
  add("sensor.upcoming","2","schedule","2026-04-19T00:00:00Z");
  states["sensor.not_automaa"].state="idle";
  add("sensor.expected","2","schedule_status","unobserved");
  states["sensor.expected"].attributes={scheduled_at:"2026-04-18T00:00:00+00:00",grace_minutes:15};
  card.hass={entities:{...entities},states,config:{time_zone:"Asia/Shanghai"}};
  card.setConfig({source:"auto"});
  assert.match(card.main.innerHTML,/未观察到启动/);
  assert.match(card.main.innerHTML,/方案 01 未见启动/);
  assert.match(card.main.innerHTML,/4\/19 08:00/);
  assert.doesNotMatch(card.main.innerHTML,/最近运行已完成|当前空闲/);
  assert.match(card.main.innerHTML,/08:00/);
  assert.match(card.main.innerHTML,/15 分钟/);
  assert.match(card.main.innerHTML,/data-entity="sensor.expected"/);
  states["sensor.expected"]={state:"observed",attributes:{
    scheduled_at:"2026-04-18T00:00:00+00:00",observed_at:"2026-04-18T00:16:00+00:00",
    trigger:"<script>bad</script>"
  }};
  card.hass={entities:{...entities},states,config:{time_zone:"Asia/Shanghai"}};
  assert.match(card.main.innerHTML,/同方案已启动/);
  assert.match(card.main.innerHTML,/触发方式未知/);
  assert.match(card.main.innerHTML,/启动 08:16/);
  assert.doesNotMatch(card.main.innerHTML,/方案 01 未见启动|定时恢复|<script>bad/);
  states["sensor.expected"]={state:"unobserved",attributes:{
    scheduled_at:"2026-04-18T00:00:00+00:00",grace_minutes:15
  }};
  add("sensor.notice","2","sanity_notice","high");
  states["sensor.notice"].attributes={observed:122,maximum:135,account_number:2,
    observed_at:"2026-04-17T23:55:00Z",recent:1,accounts:2,queued:true,quiet:"on"};
  add("sensor.attention","2","attention","unconfirmed");
  states["sensor.attention"].attributes={reasons:["unconfirmed","review","<svg id='danger'>"],queued:true,quiet:"on"};
  add("sensor.login","f","login_hint","soon");
  states["sensor.login"].attributes={next_plan:2,next_at:"2026-04-18T00:23:00Z"};
  card.hass={entities:{...entities},states,config:{time_zone:"Asia/Shanghai"}};
  assert.match(card.main.innerHTML,/实测 122\/135/);
  assert.match(card.main.innerHTML,/07:55/);
  assert.match(card.main.innerHTML,/近期 1\/2/);
  assert.match(card.main.innerHTML,/静默中/);
  assert.match(card.main.innerHTML,/10 分钟内有计划/);
  assert.match(card.main.innerHTML,/方案 02 · 08:23/);
  assert.match(card.main.innerHTML,/未确认作战/);
  states["sensor.attention"]={state:"notice",attributes:{reasons:["notice"]}};
  card.hass={entities,states:{...states}};
  assert.match(card.main.innerHTML,/已完成，有提醒/);
  assert.doesNotMatch(card.main.innerHTML,/danger/);
  card.hass={entities,states:{...states,"sensor.login":{state:"running",attributes:{active_plan:1,active_account:2}}}};
  assert.match(card.main.innerHTML,/方案 01 · 账号 2/);
  assert.doesNotMatch(card.main.innerHTML,/可安全上号|手机已登录/);
  const lost={...states,"sensor.not_automaa":{state:"unavailable",attributes:{}},
    "sensor.check":{state:"host_unreachable",attributes:{automaa_source:"file"}}};
  card.hass={entities,states:lost};
  assert.match(card.main.innerHTML,/Mac 可能离线/);
  assert.match(card.main.innerHTML,/终末地/);
  assert.doesNotMatch(card.main.innerHTML,/内置演示|方案 02|未观察到启动|正在运行|任务占用中|实测 122|10 分钟内有计划|静默中/);
  card.hass={entities,states:{...lost,"sensor.check":{state:"<img id='danger'>",attributes:{automaa_source:"file"}}}};
  assert.doesNotMatch(card.main.innerHTML,/danger|内置演示/);
  assert.throws(() => card.setConfig({ source: "unknown" }));
});

test("auto uses available clients alone instead of mixing in the built-in demo",()=>{
  const {entities,states,add}=fixture();
  delete entities["sensor.not_automaa"];
  add("sensor.core","4","integration_state","undetermined","maa-core");
  add("sensor.unknown","5","integration_state","idle","<tag>","other");
  const view=discover(entities,states);
  assert.equal(view.source,"ecosystem");
  assert.equal(view.clients.length,1);
  assert.equal(view.clients[0].kind,"maa-core");
  assert.equal(view.plans.length,0);
  delete states["sensor.core"];
  assert.equal(discover(entities,states).source,"ecosystem");
  assert.equal(discover(entities,states,"demo").clients.length,0);
  assert.equal(discover(entities,states,"remote"),null);
});

test("health preserves the registered primary source through loss and never supplies demo",()=>{
  const {entities, states, add}=fixture();
  add("sensor.remote","https","state","unavailable");
  add("sensor.health","https","source_health","source_error","remote");
  assert.equal(discover(entities,states).source,"remote");
  assert.equal(discover(entities,states,"remote").hub.source_health,"sensor.health");
  assert.equal(discover(entities,states,"file").source,"file");
  states["sensor.health"].attributes.automaa_source="demo";
  assert.equal(discover(entities,states),null);
});


test("prefer HTTPS and never show a sample when a registered source goes offline",()=>{
  const {entities, states, add}=fixture();
  add("sensor.remote","https","state","running","remote");
  add("sensor.plan","https-1","number","1","remote");
  const live=discover(entities, states);
  assert.equal(live.source,"remote");
  assert.deepEqual(live.plans.map(p=>p.number),["sensor.plan"]);
  assert.equal(discover(entities,states,"file").source,"file");
  states["sensor.remote"]={state:"unavailable",attributes:{}};
  assert.equal(discover(entities,states),null);
  assert.equal(discover(entities,states,"remote"),null);
  assert.equal(discover(entities,states,"demo").source,"demo");
  delete states["sensor.remote"];
  assert.equal(discover(entities,states),null);
});
