// This is the only clipboard action. No read, auto-send or deep link into QQ.
export function bindCopy(field, button, note, write = text => navigator.clipboard.writeText(text)) {
  const hint = note.textContent;
  let revision = 0;
  function clear() {
    revision++;
    note.textContent = hint;
  }
  field.addEventListener("input", clear);
  button.onclick = async () => {
    const input = field.value;
    const command = input.trim();
    if (!/^\/?maa[ \t]+\S/i.test(command) || /[\r\n]/.test(input)) {
      note.textContent = "请先填入一条 MAA 指令。";
      return;
    }
    const version = ++revision;
    const current = () => revision === version && field.value === input;
    try {
      await write(command);
      if (current()) note.textContent = "已复制，可粘贴到 QQ。";
    } catch {
      if (!current()) return;
      field.focus({preventScroll:true});
      field.select();
      note.textContent = "已选中，请手动复制。";
    }
  };
  return clear;
}
