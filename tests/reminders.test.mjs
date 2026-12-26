import {readFileSync} from "node:fs";
import test from "node:test";
import assert from "node:assert/strict";
import {createSession} from "../lab/reminders.js";
import {bindCopy} from "../lab/command_copy.js";

const html = readFileSync(new URL("../dist/astrbot-reminders-demo.html", import.meta.url), "utf8");
const data = JSON.parse(html.split('<script id="fixtures" type="application/json">')[1].split("</script>")[0]);

test("standalone private session with all 18 Watch types and 64 subscription states", () => {
  assert.match(html, /connect-src 'none'/);
  assert.doesNotMatch(html, /https?:\/\/|<script[^>]+src=|\.innerHTML|localStorage|sessionStorage|XMLHttpRequest|\bfetch\(|WebSocket|10001|10000|\.sqlite3|\.secret/);
  assert.equal(new Set(data.categories).size, 6);
  assert.equal(Object.keys(data.states).length, 64);
  assert.equal(data.events.length, 18);
  assert.match(data.digest, /【模拟】/);
  assert.match(data.digest, /快照内已结束 2 次/);
  assert.doesNotMatch(data.digest, /仅限手查/);
});

test("help is read-only and shows the settings instructions from the installed plugin", () => {
  const trial = createSession(data);
  const before = trial.send("MAA 16");
  const help = trial.send("/maa 提醒设置");
  for (const command of ["MAA 订阅 理智 异常", "MAA 日报 20:30", "MAA 取消日报", "MAA 退订"]) {
    assert.ok(help.includes(command));
  }
  assert.equal(before,trial.send("MAA 16"));
});

test("copying is explicit, write-only, and falls back to selection without sending", async () => {
  assert.match(html, /id="copy-command"/);
  assert.ok(!html.includes("/*COPY*/"));
  assert.doesNotMatch(html, /clipboard\s*\.\s*read|execCommand/);
  const copied = [], selected = [], copy = {}, note = {textContent:"idle"};
  const field = {
    value: "  MAA 订阅 异常 理智  ",
    focus() {}, select() { selected.push(this.value); },
    addEventListener(name,handler) { assert.equal(name, "input"); this.oninput = handler; }
  };
  const clear = bindCopy(field, copy, note, async text => { copied.push(text); });
  assert.equal(copied.length, 0);
  await copy.onclick();
  assert.deepEqual(copied, ["MAA 订阅 异常 理智"]);
  assert.match(note.textContent, /已复制/);
  assert.equal(field.value, "  MAA 订阅 异常 理智  ");
  clear();
  assert.equal(note.textContent, "idle");
  for (const value of ["", "你好", "MAA 日报\nMAA 退订"]) {
    field.value=value;
    await copy.onclick();
    assert.match(note.textContent,/填入/);
  }
  assert.equal(copied.length, 1);
  field.value="MAA 日报 20:30";
  bindCopy(field, copy, note, async () => { throw new Error("unsupported"); });
  await copy.onclick();
  assert.deepEqual(selected, [field.value]);
  assert.match(note.textContent, /手动复制/);
  let finish;
  note.textContent="idle";
  bindCopy(field,copy,note,()=>new Promise(resolve=>{finish=resolve;}));
  const click=copy.onclick();
  field.value="MAA 16";
  field.oninput();
  finish();
  await click;
  assert.equal(note.textContent,"idle");
});

test("all 1,152 event and category combinations agree with the packaged plugin", () => {
  for (const [key, state] of Object.entries(data.states)) {
    const trial = createSession(data);
    const selected = key ? key.split(" ") : [];
    if (selected.length) assert.equal(trial.send("MAA 订阅 " + selected.slice().reverse().join(" ")), state.confirm);
    assert.equal(trial.send("MAA 16"), state.status + "\n\n" + data.off);
    for (const event of data.events) {
      assert.equal(trial.notify(event), state.deliver.includes(event.kind) ? event.text : null);
    }
  }
});

test("previewing, changing and cancelling a daily digest do not change Watch topics", () => {
  const trial = createSession(data);
  assert.equal(trial.send("MAA 日报"), data.digest);
  assert.equal(trial.due(), null);
  assert.match(trial.send("/maa 订阅 理智 异常"), /异常、理智/);
  assert.match(trial.send("MAA 订阅"), /异常、理智/);
  assert.match(trial.send("MAA 日报 00:00"), /00:00/);
  assert.equal(trial.due(), data.digest);
  assert.equal(trial.due(), null);
  assert.match(trial.send("MAA 日报 23:59"), /23:59/);
  assert.equal(trial.due(), null);
  trial.nextDay();
  assert.equal(trial.due(), data.digest);
  trial.send("MAA 取消日报");
  assert.equal(trial.due(), null);
  assert.match(trial.send("MAA 16"), /异常、理智/);
  trial.send("MAA 日报 20:30");
  trial.send("MAA 取消提醒");
  assert.match(trial.send("MAA 提醒"), /尚未订阅[\s\S]+20:30/);
  assert.equal(trial.due(), data.digest);
  trial.send("MAA 订阅");
  assert.match(trial.send("MAA 订阅状态"), /类别 · 全部/);
  trial.send("MAA 退订");
  assert.deepEqual([trial.selection, trial.time, trial.due()], [[], null, null]);
});

test("invalid or irrelevant input never changes settings", () => {
  const trial = createSession(data);
  trial.send("MAA 订阅 恢复");
  trial.send("MAA 日报 09:15");
  const state = trial.send("MAA 16");
  for (const msg of ["MAA 日报 24:00", "MAA 日报 20:60", "MAA 日报 1:00", "MAA 日报 01:20 123"]) {
    assert.equal(trial.send(msg), data.badTime);
  }
  for (const msg of ["MAA 订阅 全部 理智", "MAA 订阅 test", "订阅 理智", "MAA 日报 12:30\nMAA 退订", "MAA 取消提醒 <svg>", "MAA 订阅 计划 异常 异常 异常 异常 异常 异常", "MAA 开始"]) {
    assert.equal(trial.send(msg), null);
    assert.equal(trial.send("MAA 16"), state);
  }
  assert.deepEqual(trial.selection, ["恢复"]);
  assert.equal(createSession(data).time, null);
});

test("all 1,440 Beijing times, including midnight, round trip without changing the demo clock", () => {
  const trial = createSession(data);
  for (let minute = 0; minute < 24 * 60; minute++) {
    const clock = [Math.floor(minute / 60), minute % 60].map(n=> String(n).padStart(2, "0")).join(":");
    assert.ok(trial.send("MAA 日报 " + clock).includes(clock));
    assert.ok(trial.send("MAA 日报状态").includes(clock));
    assert.ok(trial.send("MAA 16").includes(clock));
    assert.equal(trial.due(), minute ? null : data.digest);
  }
  assert.equal(trial.day, 1);
});

test("dashboard preview distinguishes disabled, ready and broken reminder services", () => {
  const page = readFileSync(new URL("../dist/astrbot-diagnostics-demo.html", import.meta.url), "utf8");
  const reports = JSON.parse(page.split("const reports=")[1].split(";\nconst select=")[0]);
  const level = (title, key) => reports[title]?.checks.find(row => row.key === key)?.level;
  assert.equal(level("连接正常", "watch"), "info");
  assert.equal(level("连接正常", "daily"), undefined);
  for (const key of ["watch", "daily"]) {
    assert.equal(level("提醒与日报已就绪", key), "ok");
    assert.equal(level("提醒与日报未就绪", key), "error");
  }
  assert.doesNotMatch(JSON.stringify(reports), /10000|10001|副号|https?:|\.sqlite3/);
});
