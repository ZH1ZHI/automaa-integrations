'use strict';
const byId = id => document.getElementById(id);
const capture = JSON.parse(byId('capture').textContent);
const answer = byId('answer');
const choices = byId('choices');
const questions = [
  ['现在能上号吗？', '现在能上号吗？'],
  ['哪个账号最早回满？', '谁最早回满？'],
  ['下次定时是什么时候？', '下次定时'],
  ['上次有漏结算吗？', '上次结算'],
  ['方案 1 掉了什么？', '方案 1 掉落'],
  ['其他客户端在跑吗？', '其他客户端'],
];
const outcomes = [['本轮结束','结束'],['本轮失败','失败'],['本轮中断','中断']];
const context = [
  '只表示本轮生成结束。测试通过与否还要看实际输出。',
  '保留失败状态，错误详情和工作目录留在本机。',
  '中断之前的操作可能已经生效，继续前先检查当前进度。',
];
function el(tag, text, kind) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (kind) node.className = kind;
  return node;
}
function time(value) {
  return new Date(Date.parse(value) + 8 * 3600000).toISOString().slice(11, 16);
}
function facts(rows) {
  const list = el('dl');
  for (const [key, value] of rows) {
    const pair = el('div', undefined, 'fact');
    pair.append(el('dt', key), el('dd', value));
    list.append(pair);
  }
  answer.append(list);
}
function meter(percent) {
  const box = el('div', undefined, 'meterbox');
  const head = el('div', undefined, 'row');
  head.append(el('span','当前进度'), el('strong',percent+'%'));
  const bar = el('div', undefined, 'meter');
  bar.setAttribute('aria-hidden','true');
  for (let i = 0; i < 10; i++) bar.append(el('i', undefined, i < Math.round(percent/10) ? 'on' : ''));
  box.append(head, bar);
  answer.append(box);
}
function lead(title, body) {
  answer.append(el('h2', title), el('p', body));
}
function note(value) {
  answer.append(el('div', value, 'info'));
}
function query(index) {
  const item = capture.queries[index];
  const data = item.result;
  byId('tool').textContent = item.name;
  const stamp = data.generated_at || data.clients['maa-cli'].generated_at;
  const date = new Date(Date.parse(stamp) + 8 * 3600000).toISOString().slice(5,10);
  byId('time').textContent = date + ' ' + time(stamp) + ' · UTC+8';
  byId('raw').textContent = JSON.stringify(item, null, 2);
  byId('toggle').textContent = '查看工具参数与返回值';
  if (index === 0) {
    const login = data.login;
    lead('建议先等这一轮结束', '方案 ' + login.active_plan + ' 正在使用账号 ' + login.active_account + '，现在登录可能会打断任务。');
    meter(data.progress_percent);
    facts([['下一次定时', time(login.next_at) + ' · 方案 ' + login.next_plan],
           ['需要核对', data.needs_review_count + ' 个方案']]);
    note('只看到了这份 AutoMAA 快照。其他设备是否占用账号仍需单独确认。');
  } else if (index === 1) {
    const first = data.readings[0];
    lead('预计 ' + time(first.full_at) + ' 最早回满', '方案 ' + first.plan + ' 的账号 ' + first.account + ' 最早。上次实测距样本时间已超过一小时，当前理智只能估算。');
    facts([['上次实测', time(first.observed_at) + ' · ' + first.observed + '/' + first.maximum],
           ['样本时刻估算', first.estimated + '/' + first.maximum],
           ['下一位预计回满', '账号 ' + data.readings[1].account + ' · ' + time(data.readings[1].full_at)]]);
    note('另有 ' + data.without_reading + ' 个账号没有理智读数，未参与排序。');
  } else if (index === 2) {
    const first = data.plans[0];
    lead('下一次定时在 ' + time(first.next_run_at), '方案 ' + first.plan + ' 排在第一位。它有待核对项，建议先看上一轮报告。');
    facts(data.plans.map(p => ['方案 ' + p.plan + ' · ' + p.accounts + ' 个账号', time(p.next_run_at) + (p.needs_review ? ' · 待核对' : ' · 已计划')]));
    note('定时是计划启动的时间。仅凭一份快照无法判断是否实际执行。');
  } else if (index === 3) {
    const r = data.report;
    lead(r.unconfirmed + ' 步结算待确认', '最近结束的是方案 ' + r.number + '。记录中缺少关卡结算确认，建议查看游戏内记录。');
    facts([['最近更新', time(r.updated_at)], ['作战记录', r.detail.accounts[0].battles[0]], ['明确失败', r.failed + ' 步']]);
    note('未确认和失败分开统计。没有结算记录时不能推断掉落。');
  } else if (index === 4) {
    const accounts = data.report.detail.accounts;
    const drops = account => account.drops.map(x => x.name + ' × ' + x.quantity.toLocaleString('zh-CN')).join('、');
    lead('方案 1 的上次掉落', '这份报告来自 ' + time(data.report.updated_at) + ' 已经结束的一轮，当前正在运行的任务尚未计入。');
    facts(accounts.map(a => ['账号 ' + a.number + ' · ' + a.battles[0], drops(a)]));
    note('演示版包含模拟明细。本机文件版仅能提供运行摘要。');
  } else {
    const c = data.clients;
    lead('MAA CLI 仍在运行', 'MaaCore 已结束一轮。Windows MAA 只收到了轮询，无法判断当前游戏状态。');
    facts([['MAA CLI', '运行中 · 已完成 ' + c['maa-cli'].completed + ' 项'],
           ['MaaCore', '完成 ' + c['maa-core'].completed + ' 项'],
           ['Windows MAA', '状态未知 · 仅收到轮询']]);
    note('各来源独立显示。不同客户端可能观察到同一次运行，完成数不相加。');
  }
}
function notice(index) {
  const {event_type, data, private_preview} = capture.notices[index];
  byId('tool').textContent = 'turn/completed';
  byId('time').textContent = data.status;
  lead('Codex ' + outcomes[index][0], context[index]);
  const chat = el('div', undefined, 'chat');
  chat.append(el('div','模拟 OneBot 私聊','component'), el('p', private_preview));
  answer.append(chat);
  note('只传状态、模拟标记和可用的耗时。对话正文、错误原文和会话编号均不转发。');
  byId('toggle').textContent = '查看 Home Assistant 事件';
  byId('raw').textContent = JSON.stringify({event_type, data}, null, 2);
}
const positions = [0, 0];
function select(isNotice, index) {
  positions[Number(isNotice)] = index;
  [...choices.children].forEach((button, n) => button.setAttribute('aria-pressed', String(n === index)));
  byId('details').open = false;
  byId('raw').scrollTop = 0;
  answer.replaceChildren();
  if (isNotice) notice(index); else query(index);
}
function mode(isNotice) {
  byId('queries').setAttribute('aria-pressed', String(!isNotice));
  byId('notices').setAttribute('aria-pressed', String(isNotice));
  byId('intro').textContent = isNotice ? '切换回合结果，预览模拟私聊与 Home Assistant 事件。' : '选一个问题，看看只读工具能确认哪些信息。';
  byId('lead').textContent = isNotice ? '选择回合状态' : '选择示例问题';
  byId('footLabel').textContent = isNotice ? '独立实验' : '离线预览';
  byId('footText').textContent = isNotice ? '安装查询插件不会启用提醒。本页不监听 Codex 会话，也不发送消息。' : '回答按演示包的工具结果编排，时间来自样本。本页不会读取你的文件、调用模型或启动游戏。';
  choices.classList.toggle('notices',isNotice);
  choices.replaceChildren();
  (isNotice ? outcomes : questions).forEach(([long, compact], index) => {
    const button = el('button', undefined, 'choice');
    button.append(el('span', String(index+1).padStart(2,'0'), 'idx'), el('span', long, 'long'), el('span', compact, 'compact'));
    button.setAttribute('aria-label',long);
    button.addEventListener('click', () => select(isNotice, index));
    choices.append(button);
  });
  select(isNotice, positions[Number(isNotice)]);
}
byId('version').textContent = 'Codex v' + capture.version;
byId('queries').addEventListener('click', () => mode(false));
byId('notices').addEventListener('click', () => mode(true));
mode(false);
