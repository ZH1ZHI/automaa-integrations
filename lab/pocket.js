// A command can be selected and copied, never submitted from this page.
export const topics = ["异常","恢复","设备","理智","计划","通知"];
export const menuItems = {
  "上号":"看占用和未来 10 分钟的计划。无法判断手机是否在线。",
  "出门":"看近期实测理智，估算回满另用「回满顺序」。",
  "出门图":"合看运行冲突和各方案近期最高实测读数。",
  "状态图":"把当前接入的各来源状态放在一张图里。",
  "理智图":"查看回满顺序和理智估算。",
  "日报图":"查看今天的汇总，不订阅定时日报。",
  "报告":"查看 AutoMAA 最近一次已结束的运行。会按需读取账号提醒、结算和掉落。",
  "报告图":"用图片查看单次运行，需留意的账号排在前面。",
  "日报":"只查看一次文字日报。",
  "菜单":"查看文字菜单，默认 120 秒内可回复一次编号。",
  "卡片":"查看图片菜单，图片本身不能填入 QQ 输入框。",
  "提醒设置":"查看个人提醒指令的用法。",
  "日报状态":"查询自己的每日推送时间。",
  "静默预览":"查看暂存的提醒，保持原来的静默截止时间。"
};

export function draft(menu, action, fields={}) {
  const read = (command,tip) => ({command,tip,change:false});
  const change = (tail,tip) => ({command:"MAA "+tail,tip,change:true});
  const invalid = (tip="请选择一条可用的指令。") => read("",tip);
  const positive = s => typeof s==="string" && /^[1-9][0-9]{0,5}$/.test(s);
  const {key,index,mode,plan,account,minutes,time,selected}=fields;
  switch(action) {
    case "menu": {
      if (!Number.isInteger(index) || index<0 || index>=menu.length) return invalid();
      const [label,command]=menu[index];
      return read(command,label+" · 使用授权好友私聊。");
    }
    case "read":
      return typeof key==="string" && Object.hasOwn(menuItems,key)
        ? read("MAA "+key,menuItems[key]) : invalid();
    case "plan":
      if(!positive(plan)) return invalid("方案序号需填 1 至 6 位正整数，首位不能是 0。");
      if(mode==="单个账号"){
        if(!positive(account)) return invalid("请填账号序号 1 至 999999，不填真实账号。");
        return read("MAA 账号 "+plan+" "+account,"方案 "+plan+" 中第 "+account+" 个账号的理智读数。");
      }
      if(mode==="报告"||mode==="报告图")return read("MAA "+mode+" "+plan,"只查方案 "+plan+" 最近一次已结束的运行。");
      if(!["方案","出门","账号"].includes(mode)) return invalid();
      return read("MAA "+mode+" "+plan,mode==="出门"?"仅查看该方案近期最高实测读数。":
        mode==="账号"?"列出该方案的账号序号和理智读数。":"查看指定方案的当前状态与计划。");
    case "quiet":
      if(!positive(minutes) || Number(minutes)>180) return invalid("请输入 1 到 180 的整数分钟。");
      return change("静默 "+minutes,"已订阅 Watch 的好友可用。重新设置从发送时计时，日报照常。");
    case "end":
      return change("结束静默","提前恢复 Watch 提醒。有匹配的积压时合并成一份摘要。");
    case "filter": {
      if(!Array.isArray(selected)||!selected.length) return invalid("请选择至少一类。清空选择不会退订。");
      const ordered=topics.filter(t=>selected.includes(t));
      if(ordered.length!==selected.length) return invalid();
      const value=ordered.length===topics.length?"全部":ordered.join(" ");
      return change("订阅 "+value,"更新 Watch 订阅，替换原分类。移除的分类会清除对应待发项。");
    }
    case "daily":
      if(typeof time!=="string" || !/^(?:[01][0-9]|2[0-3]):[0-5][0-9]$/.test(time))
        return invalid("请填写有效的北京时间，使用 24 小时制。");
      return change("日报 "+time,"按北京时间每天推送。需管理员先开启日报，无需 Watch。");
    case "stopWatch":
      return change("取消提醒","清除 Watch 订阅、静默及待发提醒。已设置的日报保留。");
    case "stopDaily":
      return change("取消日报","关闭每日定时推送，保留 Watch 订阅。");
    default:
      return invalid();
  }
}
