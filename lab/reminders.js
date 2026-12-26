// Only replay precomputed private replies. No clock, network or persistence.
export function createSession(data) {
  let key = "", time = null, day = 1, last = 0;
  const daily = () => time ? data.status.replace("20:30", time) : data.off;
  return {
    get selection() { return key ? key.split(" ") : []; },
    get time() { return time; },
    get day() { return day; },
    notify(event) { return data.states[key].deliver.includes(event.kind) ? event.text : null; },
    nextDay() { day += 1; },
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
      if (["16", "订阅状态", "提醒"].includes(msg)) return data.states[key].status + "\n\n" + daily();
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
      } else {
        return null;
      }
      return data.states[key].confirm;
    }
  };
}
