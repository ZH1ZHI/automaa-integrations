import {readFileSync} from "node:fs";
import assert from "node:assert/strict";
import test from "node:test";
import {draft, menuItems, topics} from "../lab/pocket.js";
import {bindCopy} from "../lab/command_copy.js";

const read=path=>readFileSync(new URL(path, import.meta.url), "utf8");
const html=read("../dist/maa-command-card.html");
const menu=JSON.parse(html.split('<script id="menu" type="application/json">')[1].split("</script>")[0]);
const keyboard=JSON.parse(read("../examples/qq-keyboard.json")).keyboard.content.rows.flatMap(row=>row.buttons);

test("a portable file with no account, connectivity, storage, image or third-party dependencies",()=>{
  assert.ok(Buffer.byteLength(html)<48*1024);
  assert.match(html,/connect-src 'none'/);
  assert.match(html,/form-action 'none'/);
  assert.doesNotMatch(html,/https?:\/\/|<script[^>]+src=|\b(?:src|href|action)=["']|\.innerHTML|localStorage|sessionStorage|indexedDB|\.readText\(|document\.cookie|XMLHttpRequest|\bfetch\(|WebSocket|\.sqlite3|\.secret|\b\d{7,}\b/);
  assert.equal((html.match(/navigator\.clipboard\.writeText/g)||[]).length,1);
  assert.ok(html.includes('readonly') && html.includes('复制指令'));
  assert.ok(!html.includes("/*MODEL*/") && !html.includes("/*COPY*/"));
});

test("plain previews expose the same commands even if script tags are stripped",()=>{
  const plain=html.split('<div id="plain" class="fallback">')[1].split("</div>")[0];
  const items=[...plain.matchAll(/<li>(.+?)　<code>(.+?)<\/code><\/li>/g)].map(m=>[m[1],m[2]]);
  assert.deepEqual(items,menu);
  assert.ok(html.includes('<main id="app" hidden>'));
  assert.ok(!plain.includes("<button")&&!plain.includes("<script"));
});

test("each of the 16 numbered keys matches the read-only keyboard in order",()=>{
  assert.equal(menu.length,16);
  for(const [n,item] of menu.entries()){
    assert.deepEqual(item,[keyboard[n].render_data.label,keyboard[n].action.data]);
    const v=draft(menu,"menu", {index:n});
    assert.equal(v.command,item[1]);assert.equal(v.change,false);
    assert.doesNotMatch(v.command,/订阅|静默|取消/);
  }
  for(const index of [-1,16,2.5,null,'__proto__','1']) assert.equal(draft(menu,'menu',{index}).command,"");
});

test("extra text and image actions never imply an opt-in",()=>{
  assert.deepEqual(Object.keys(menuItems),["上号","出门","出门图","状态图","理智图","日报图","报告","报告图","日报","菜单","卡片","提醒设置","日报状态","静默预览"]);
  for(const key of ["报告","报告图"])assert.ok(html.includes('data-mode="'+key+'"'));
  for (const key of Object.keys(menuItems)){
    const v=draft(menu,"read",{key});assert.equal(v.command,"MAA "+key);assert.equal(v.change,false);
  }
  for(const key of ["订阅","静默 1","__proto__","toString","状态\nMAA 退订",null]) assert.equal(draft(menu,"read",{key}).command,"");
});

test("plan and account commands are unambiguous and use ASCII numbers only",()=>{
  for(const plan of ["1","9","10","100","999999"]){
    for(const mode of ["方案","出门","账号","报告","报告图"]){
      assert.equal(draft(menu,"plan",{mode,plan}).command,"MAA "+mode+" "+plan);
    }
    assert.deepEqual(draft(menu,"plan",{mode:"单个账号",plan,account:"8"}).command,"MAA 账号 "+plan+" 8");
  }
  for(const bad of ["","0"," 2","3 ","01","+2","2.0","4e5","５","1234567","1\n","1\nMAA 退订","1 2",null,{},false,undefined]){
    assert.equal(draft(menu,"plan",{mode:"方案",plan:bad}).command,"");
    assert.equal(draft(menu,"plan",{mode:"单个账号",plan:"1",account:bad}).command,"");
  }
  assert.equal(draft(menu,"plan",{mode:"订阅",plan:"2"}).command,"");
});

test("all 180 supported Watch lengths and explicit early release",()=>{
  for(let minute=1;minute<=180;minute++){
    const v=draft(menu,'quiet',{minutes:String(minute)});
    assert.equal(v.command,"MAA 静默 "+minute);assert.equal(v.change,true);
  }
  for(const minutes of ["", "0","00","01", "181", "1.0"," 7","5\n","1 2",null,1]){
    assert.equal(draft(menu,"quiet",{minutes}).command,"");
  }
  assert.equal(draft(menu,"end").command,"MAA 结束静默");
  assert.equal(draft(menu,"end").change,true);
});

test("63 explicit topic sets, no empty unsubscribe, no accidental all",()=>{
  assert.deepEqual([...topics],["异常","恢复","设备","理智","计划","通知"]);
  for(let mask=1;mask<64;mask++){
    const selected=topics.filter((_,i)=>mask&(1<<i));
    const v=draft(menu,'filter',{selected:[...selected].reverse()});
    assert.equal(v.command,"MAA 订阅 "+(mask===63?"全部":selected.join(" ")));
    assert.equal(v.change,true);
  }
  for(const selected of [[], ["恢复","恢复"],["全部"],["异常","外部"],["异常\nMAA 退订"],null,"异常",{}]) {
    assert.equal(draft(menu,'filter',{selected}).command,"");
  }
  assert.equal(draft(menu,'stopWatch').command,"MAA 取消提醒");
  assert.match(draft(menu,'stopWatch').tip,/清除/);
  assert.match(draft(menu,'stopWatch').tip,/日报/);
});

test("daily time is always Beijing HH:MM and cancel is kept separate from Watch",()=>{
  for(let i=0;i<1440;i++){
    const time=[Math.floor(i/60),i%60].map(n=>String(n).padStart(2,"0")).join(":");
    const v=draft(menu,'daily',{time});
    assert.equal(v.command,"MAA 日报 "+time);assert.equal(v.change,true);
    assert.match(v.tip,/北京/);
  }
  for (const time of ["00:0","24:00","00:60","-1:03","1:00","00:00\n","20:40:00",null]) assert.equal(draft(menu,"daily",{time}).command,"");
  assert.equal(draft(menu,'stopDaily').command,"MAA 取消日报");
  for(const unknown of ["stopAll","constructor","__proto__","",null]) assert.equal(draft(menu,unknown).command,"");
});

test("a pending copy is forgotten when the visible command changes or becomes invalid",async()=>{
  let complete,selected=0;
  const writes=[],field={value:"",addEventListener(){},select(){selected++},focus(){}};
  const note={textContent:"idle"},copy={};
  const reset=bindCopy(field,copy,note,s=>new Promise(resolve=>{writes.push(s);complete=resolve;}));
  field.value=draft(menu,"quiet",{minutes:"45"}).command;
  assert.deepEqual(writes,[]);
  const pending=copy.onclick();
  field.value=draft(menu,"quiet",{minutes:"181"}).command;reset();
  complete();await pending;assert.equal(note.textContent,"idle");
  await copy.onclick();assert.deepEqual(writes,["MAA 静默 45"]);assert.equal(selected,0);
});
