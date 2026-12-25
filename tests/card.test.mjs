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
  assert.deepEqual(options.map(o => o.value), ["auto", "remote", "file", "demo"]);
  const card = Object.create(Card.prototype);
  card.main = { querySelectorAll: () => [] };
  card.setConfig({});
  const { entities, states } = fixture();
  card.hass = { entities, states };
  assert.match(card.main.innerHTML, /本地快照/);
  assert.match(card.main.innerHTML, /方案 02/);
  assert.doesNotMatch(card.main.innerHTML, /切换场景|data-scene/);
  card.setConfig({ source: "demo" });
  assert.match(card.main.innerHTML, /内置演示/);
  assert.doesNotMatch(card.main.innerHTML, /方案 02/);
  card.setConfig({ source: "remote" });
  assert.match(card.main.innerHTML, /暂未收到/);
  assert.doesNotMatch(card.main.innerHTML, /内置演示/);
  assert.throws(() => card.setConfig({ source: "unknown" }));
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
