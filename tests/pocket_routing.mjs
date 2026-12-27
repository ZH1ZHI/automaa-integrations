// Optional integration test. The child install uses synthetic identities, a temporary
// profile and the local chat harness, which rejects outgoing connections.
import {fileURLToPath} from "node:url";
import {join} from "node:path";
import {readFileSync} from "node:fs";
import assert from "node:assert/strict";
import {spawnSync} from "node:child_process";
import {draft,menuItems,topics} from "../lab/pocket.js";

const root=fileURLToPath(new URL("../",import.meta.url));
if(process.argv.length!==3) throw Error("Pass the AstrBot Python executable");
const python=process.argv[2];
const html=readFileSync(join(root,"dist","maa-command-card.html"),"utf8");
const menu=JSON.parse(html.split('<script id="menu" type="application/json">')[1].split("</script>")[0]);
const cases=[];
function check(type,d={},match=""){
  const r=draft(menu,type,d);
  assert.ok(/^MAA [^\r\n]{1,54}$/.test(r.command),r.command);
  assert.ok(!r.command.includes("http")&&!r.command.includes("退出"));
  cases.push({type,d,match,cmd:r.command});
}
for(let index=0;index<menu.length;index++)check("menu",{index});
for(const key of Object.keys(menuItems))check("read",{key});
for(const mode of ["方案","账号","单个账号","出门","报告","报告图"]){
  for(const plan of ["1","2"])check("plan",{plan,account:plan==="1"?"2":"1",mode},'【模拟】');
}
for(let m=1;m<=63;m++)check("filter",{selected:topics.filter((_,k)=>m&(1<<k))},"已订阅 AutoMAA 私聊提醒");
for(let n=1;n<=180;n++)check("quiet",{minutes:String(n)},"Watch 已静默");
check("read",{key:"静默预览"},"暂无待合并的提醒");
check("end",{},"Watch 已恢复");
for(let i=0;i<1440;i++){
  const time=[Math.floor(i/60),i%60].map(n=>String(n).padStart(2,"0")).join(":");
  check("daily",{time},"日报 · 每天 "+time);
}
check("menu",{index:15},"23:59");
check("stopWatch",{},"已退订 AutoMAA 提醒");
check("read",{key:"日报状态"},"23:59");
check("stopDaily",{},"已关闭每日推送");
check("menu",{index:15},"尚未订阅");
// A single process exercises successive changes. No delays, sockets or QQ login.
const wire=cases.map(c=>c.cmd).concat(["退出",""]).join("\n");
const r=spawnSync(python,["-I","-B",join(root,"tools","onebot_lab.py"),"--chat"],{cwd:root, input:wire, encoding:"utf8",timeout:180000,maxBuffer:8*1024*1024});
if(r.error)throw r.error;
assert.equal(r.status,0,"Offline command runner stopped. Check the AstrBot environment.");
const parts=r.stdout.replaceAll("\r\n","\n").split("私聊 › ").slice(1,-1);
assert.equal(parts.length,cases.length);
const counts={};
for(const [i,c] of cases.entries()){
  let reply=parts[i].trim();
  assert(reply.length>0&&reply.includes(c.match),i+" "+c.cmd+" "+reply.slice(0,100));
  assert(!reply.includes("插件没有回复")&&!reply.includes("发送 MAA 菜单 查看\n或试试 MAA 状态"),c.cmd+" -> "+reply);
  if(c.type==="filter"){
    if(c.d.selected.length===6)assert(reply.includes("类别 · 全部"));
    else for(const topic of topics)assert.equal(reply.includes(topic),c.d.selected.includes(topic),reply);
  }
  if(i===cases.length-1)assert(reply.includes("日报未开启"),reply);
  assert(!reply.includes("http:")&&!reply.includes("https:")&&!reply.includes("private-fixture"));
  counts[c.type]=(counts[c.type]||0)+1;
}
console.log(JSON.stringify({status:"passed",count:cases.length,commands:new Set(cases.map(c=>c.cmd)).size,counts}));
