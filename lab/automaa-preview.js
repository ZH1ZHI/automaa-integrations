// Only this local lab wrapper can switch between simulated snapshots.
const icon = name => '<ha-icon icon="mdi:'+name+'"></ha-icon>';
const choices = {"运行中":"play-circle-outline","等待核对":"alert-circle-outline","续跑中":"play-pause","已完成":"check-circle-outline","作战失败":"close-circle-outline"};

const labStyles = `
:host{min-height:calc(100vh - 58px);border-radius:0}
.scene,.choice{display:flex;align-items:center}.scene{justify-content:space-between}
.scene{margin:20px 0 16px;gap:10px}.scene>span{font-weight:600;color:#465c72}.choices{display:flex;gap:4px;padding:4px;background:#e4ebf1;border-radius:12px}.choice{padding:6px 14px;border-radius:9px;color:#53667c;gap:6px;font-size:13px;font-weight:550;justify-content:center}.choice[aria-pressed=true]{background:white;color:#0b645e;box-shadow:0 1px 4px #1c3a5420}.choice[aria-pressed=false]:hover{background:#ffffff73}.choice ha-icon{--mdc-icon-size:16px}
@container (max-width:790px){.choice{padding:6px 10px}.choice ha-icon{display:none}}
@container (max-width:650px){.scene>span{display:none}.choices{width:100%}.choice{flex:1;padding:7px 1px;font-size:12px;white-space:nowrap}.scene{margin:15px 0 12px}}
@container (max-width:380px){.choice{font-size:11px}}
`;

customElements.whenDefined("automaa-card").then(() => {
  const AutoMAACard = customElements.get("automaa-card");
  class AutoMAAPreview extends AutoMAACard {
    constructor() {
      super();
      const style = document.createElement("style");
      style.textContent = labStyles;
      this.shadowRoot.append(style);
      this.main.addEventListener("click", async event => {
        const option = event.target.closest("button")?.dataset.scene;
        if (!Object.hasOwn(choices, option)) return;
        try {
          await this.ha.callService("input_select", "select_option",
            { entity_id: this.config.selector, option });
        } catch {
          const alert = this.main.querySelector("[role=alert]");
          if (alert) alert.textContent = "未能切换场景，请检查本机 HA 连接。";
        }
      });
    }

    set hass(value) {
      const selector = this.config?.selector;
      if (value.states[selector] !== this.old?.[selector]) this.old = null;
      super.hass = value;
    }

    draw() {
      const focus = this.shadowRoot.activeElement?.dataset?.scene;
      super.draw();
      const hero = this.main.querySelector(".hero");
      if (!hero) return;
      this.main.querySelector(".source").textContent = "模拟环境";
      const mode = this.ha.states[this.config.selector]?.state;
      hero.insertAdjacentHTML("beforebegin", `
      <div class="scene"><span>切换场景</span><div class="choices" role="group" aria-label="切换模拟场景">${Object.entries(choices).map(([s,ico])=>`<button class="choice" aria-pressed="${s===mode}" data-scene="${s}">${icon(ico)}${s}</button>`).join("")}</div></div>
      <div role="alert" class="error"></div>
      `);
      if (focus && Object.hasOwn(choices, focus)) {
        this.main.querySelector('[data-scene="' + focus + '"]')?.focus({preventScroll:true});
      }
    }
  }
  if (!customElements.get("automaa-preview")) customElements.define("automaa-preview", AutoMAAPreview);
});
