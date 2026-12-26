// Only replay precomputed private replies. No clock, network or persistence.
export function createSession(data) {
  let key = "", time = null, day = 1, last = 0;
  let hold = 0, held = [], ready = null;
  const quiet = data.quiet;
  const daily = () => time ? data.status.replace("20:30", time) : data.off;
  function preview() {
    if (!held.length) return quiet.empty;
    const lines = ["Watch 静默摘要", "共 " + held.length + " 条"];
    for (const [topic,icon] of Object.entries(quiet.icons)) {
      const count = held.filter(e => e.topic === topic).length;
      if (count) lines.push(icon + " " + topic + " " + count + " 条");
    }
    lines.push("", "最近收到 · 当时状态", held.slice(-2).reverse().map(e=>e.text).join("\n\n"), "", "MAA 8 查当前异常");
    return lines.join("\n");
  }
  function expire() {
    const result = held.length ? preview() : null;
    hold = 0;
    held = [];
    return result;
  }
  function status() {
    let text = data.states[key].status;
    if (hold) {
      text = text.replace("待送达 0 条","待送达 " + held.length + " 条");
      text += "\n" + quiet.deadlines[hold-1] + "\n北京时间 · 仅 Watch";
    }
    return text + "\n\n" + daily();
  }
  return {
    get selection() { return key ? key.split(" ") : []; },
    get time() { return time; },
    get day() { return day; },
    get hold() { return hold; },
    get held() { return held.length; },
    takeSummary() { const result = ready; ready = null; return result; },
    expire,
    notify(event) {
      if (!data.states[key].deliver.includes(event.kind)) return null;
      if (!hold) return event.text;
      held.push(event);
      return null;
    },
    nextDay() { day += 1; return expire(); },
    due() {
      if (!time || day === last) return null;
      last = day;
      return data.digest;
    },
    send(input) {
      if (/[\r\n]/.test(input)) return null;
      const line = input.trim().replace(/[ \t]+/g, " ");
      if (!/^\/?maa /i.test(line)) return null;
      const msg = line.slice(line.indexOf(" ") + 1);
      if (msg === "提醒设置") return data.help;
      if (["16", "订阅状态", "提醒"].includes(msg)) return status();
      if (["静默", "静默预览", "结束静默"].includes(msg) || msg.startsWith("静默 ")) {
        if (!key) return quiet.ignored;
        if (msg === "静默预览") return preview();
        if (msg === "结束静默") {
          if (!hold) return quiet.inactive;
          ready = expire();
          return quiet.end;
        }
        const value = msg.slice(3);
        if (!/^[1-9][0-9]{0,2}$/.test(value) || Number(value)>180) return quiet.guide;
        hold = Number(value);
        return quiet.confirm.replace(quiet.deadlines[44],quiet.deadlines[hold-1]);
      }
      if (msg === "日报状态") return daily();
      if (msg === "日报") return data.digest;
      if (msg.startsWith("日报 ")) {
        const value = msg.slice(3);
        if (!/^(?:[01]\d|2[0-3]):[0-5]\d$/.test(value)) return data.badTime;
        time = value;
        return data.confirm.replace("20:30", time);
      }
      if (["退订", "取消订阅", "取消提醒", "取消日报"].includes(msg)) {
        const replies = [];
        if (msg !== "取消日报") {
          key = "";
          hold = 0;
          held = [];
          ready = null;
          replies.push(data.cancel);
        }
        if (msg !== "取消提醒") {
          time = null;
          last = 0;
          replies.push(data.stop);
        }
        return replies.join("\n\n");
      }
      if (msg === "订阅" || msg === "订阅 全部") {
        if (!key || msg !== "订阅") key = data.categories.join(" ");
      } else if (msg.startsWith("订阅 ")) {
        const topics = msg.slice(3).split(" ");
        if (topics.length > 6 || topics.some(t => !data.categories.includes(t))) return null;
        key = data.categories.filter(t => topics.includes(t)).join(" ");
        held = held.filter(event => data.states[key].deliver.includes(event.kind));
      } else {
        return null;
      }
      return data.states[key].confirm;
    }
  };
}
