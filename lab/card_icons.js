// A few local outline glyphs stand in for HA's icon component in the exported file.
const glyphs={
  "cloud-lock-outline":"M12 18H6A5 5 0 1 1 7 8A7 7 0 0 1 20 10M14 14H22V21H14ZM16 14V12A2 2 0 0 1 20 12V14",
  "shield-check-outline":"M12 2L20 5V11Q20 18 12 22Q4 18 4 11V5ZM8 12L11 15L16 9",
  "check-circle-outline":"M22 12A10 10 0 1 1 2 12A10 10 0 1 1 22 12M7 12L10 15L17 8",
  "server-off":"M5 4H21V10H11M6 10H3V7M15 14H3V20H18M7 17H8M2 2L22 22",
  "key-outline":"M12 15A6 6 0 1 1 8 10L16 2H22V8H19V11H16ZM6 16V17",
  "timer-sand":"M5 3H19M5 21H19M7 3V8L17 16V21M17 3V8L7 16V21",
  "chevron-right":"M9 6L15 12L9 18",
  "chevron-up":"M6 15L12 9L18 15",
  "calendar-blank-outline":"M3 5H21V21H3ZM3 9H21M7 2V6M17 2V6",
  "lan-disconnect":"M5 8V5H10M14 5H19V8M5 16V19H10M14 19H19V16M9 9L15 15M15 9L9 15",
  "wrench-outline":"M13 3L17 7L21 4Q23 12 15 12L5 22L2 19L12 9Q10 6 13 3Z",
  "alert-circle-outline":"M22 12A10 10 0 1 1 2 12A10 10 0 1 1 22 12M12 6V13M12 16V17",
  "robot-outline":"M4 7H20V20H4ZM12 3V7M8 12V13M16 12V13M9 17H15M1 11V16M23 11V16",
  "console":"M4 5L11 12 4 19M13 19H21",
  "layers-outline":"M2 8L12 3 22 8 12 13ZM2 12L12 17 22 12M2 16L12 21 22 16",
  "monitor":"M3 4H21V17H3ZM12 17V21M8 21H16",
  "cube-outline":"M3 7L12 2 21 7V17L12 22 3 17ZM3 7L12 12 21 7M12 12V22",
  "file-document-outline":"M6 2H14L19 7V22H6ZM14 2V7H19M9 12H16M9 16H14",
  "calendar-clock-outline":"M3 5H20V10M3 5V20H10M3 9H20M7 2V6M16 2V6M22 16A5 5 0 1 1 12 16A5 5 0 1 1 22 16M17 14V16L19 17",
  "clock-outline":"M22 12A10 10 0 1 1 2 12A10 10 0 1 1 22 12M12 6V12L16 14",
  "information-outline":"M22 12A10 10 0 1 1 2 12A10 10 0 1 1 22 12M12 7V8M12 11V17",
  "battery-clock-outline":"M5 4H15V9M5 4V21H10M8 2H12M21 16A5 5 0 1 1 11 16A5 5 0 1 1 21 16M16 14V16L18 17",
  "check":"M4 12L10 18 21 6","close":"M5 5L19 19M5 19L19 5","pause":"M8 5V19M16 5V19",
  "alert-outline":"M12 3L22 21H2ZM12 9V14M12 17V18"
};
customElements.define("ha-icon",class extends HTMLElement{
  connectedCallback(){
    const glyph=glyphs[(this.getAttribute("icon")||"").slice(4)] || glyphs["information-outline"];
    this.innerHTML=`<svg aria-hidden="true" style="width:var(--mdc-icon-size,18px);height:var(--mdc-icon-size,18px)" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" stroke-width="1.75"><path d="${glyph}"/></svg>`;
  }
});
