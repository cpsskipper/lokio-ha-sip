// From https://github.com/n-IA-hane/esphome-intercom
// If my work has helped you, please consider a donation.
// Your support helps me maintain this project and build new ones.
// https://github.com/sponsors/n-IA-hane

const VERSION = (() => { try { return new URL(import.meta.url).searchParams.get("v") || "dev"; } catch (_) { return "dev"; } })();
const { normaliseDashboardConfig, dashboardTranslate, dashboardSections, dashboardIconKey, validDashboardIcon, parseDashboardRoster } = await import(`./voip-stack-dashboard-model.js?v=${encodeURIComponent(VERSION)}`);
const { VoipEntityIds } = await import(`./voip-stack-entity-ids.js?v=${encodeURIComponent(VERSION)}`);
const { voipStackTranslate } = await import(`./voip-stack-i18n.js?v=${encodeURIComponent(VERSION)}`);

const { voipStackEngine } = await import(`./voip-stack-engine.js?v=${encodeURIComponent(VERSION)}`);
const { ensureNativeForm } = await import(`./voip-stack-form.js?v=${encodeURIComponent(VERSION)}`);

class VoipStackDashboardCardEditor extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._config = {};
    this._devices = [];
    this._entityIds = new VoipEntityIds();
    this._error = "";
  }

  connectedCallback() { void ensureNativeForm().then(() => this._render()); }

  _t(text) { return dashboardTranslate(this._hass?.language, text, (value) => voipStackTranslate(this._hass, value)); }
  setConfig(config) { this._config = normaliseDashboardConfig(config); this._render(); }
  set hass(hass) {
    const changed = this._hass?.connection !== hass?.connection;
    const languageChanged = this._hass?.language !== hass?.language;
    this._hass = hass;
    this._entityIds.update(hass, () => this._catalogChanged());
    if (changed || languageChanged || !this.shadowRoot.childElementCount) this._render();
  }

  _load() {
    return this._entityIds.refresh(this._hass, () => this._catalogChanged());
  }

  _catalogChanged() {
    this._devices = this._entityIds.devices.filter((device) => {
      const kind = String(device.kind || device.endpoint_type || (device.browser_client ? "browser" : "esphome"));
      return device.device_id && ["browser", "sip_account", "sip_account", "esphome"].includes(kind);
    });
    this._error = this._entityIds.error;
    this._render();
  }

  _changed(key, value) {
    const config = { ...this._config };
    if (value) config[key] = value; else delete config[key];
    this._config = config;
    this.dispatchEvent(new CustomEvent("config-changed", { detail: { config }, bubbles: true, composed: true }));
  }

  _formChanged(event) {
    const values = event.detail?.value;
    if (!values || typeof values !== "object") return;
    const config = { ...this._config };
    let changed = false;
    for (const key of ["device_id", "title", "extensions_title", "call_popup", "show_header_call", "show_contacts", "show_extension_count"]) {
      if (!Object.hasOwn(values, key) || values[key] === (this._config[key] ?? "")) continue;
      changed = true;
      if (typeof values[key] === "boolean" || values[key]) config[key] = values[key]; else delete config[key];
    }
    const icons = {...config.icons};
    for (const [field, key] of this._iconFields || []) {
      if (!Object.hasOwn(values, field)) continue;
      const icon = values[field] || "";
      if (icon === (icons[key] || "")) continue;
      if (validDashboardIcon(icon)) icons[key] = icon;
      else if (!icon) delete icons[key];
      else continue;
      changed = true;
    }
    config.icons = icons;
    if (!changed) return;
    this._config = config;
    this._render();
    this.dispatchEvent(new CustomEvent("config-changed", { detail: { config }, bubbles: true, composed: true }));
  }

  _render() {
    const root = this.shadowRoot;
    if (!this._form) {
      const form = this._form = document.createElement("ha-form");
      form.style.cssText = "display:block;padding:14px";
      form.addEventListener("value-changed", event => this._formChanged(event));
      const hint = this._hint = document.createElement("p");
      hint.style.cssText = "color:var(--error-color);padding:0 14px";
      const retry = this._retry = document.createElement("ha-button");
      retry.textContent = this._t("Reload phones");
      retry.addEventListener("click", () => { this._error = ""; this._load(); });
      const add = document.createElement("div");
      add.style.cssText = "padding:0 14px 14px;display:grid;gap:8px";
      const key = this._iconKeyInput = document.createElement("ha-textfield");
      const icon = this._iconInput = document.createElement("ha-textfield");
      const button = this._iconAdd = document.createElement("ha-button");
      button.addEventListener("click", () => {
        const id = String(key.value || "").trim();
        const value = String(icon.value || "").trim();
        if (!id || !validDashboardIcon(value)) { icon.invalid = true; return; }
        icon.invalid = false;
        this._config = {...this._config, icons:{...this._config.icons,[id]:value}};
        key.value = icon.value = "";
        this._render();
        this.dispatchEvent(new CustomEvent("config-changed", {detail:{config:this._config},bubbles:true,composed:true}));
      });
      add.append(key, icon, button);
      root.append(form, hint, retry, add);
    }
    const options = [{ value: "", label: this._t("Choose a phone") },
      ...this._devices.map(device => ({ value: device.device_id,
        label: `${device.name || device.device_id}${device.extension ? ` (${device.extension})` : ""}` }))];
    const selected = this._config.device_id || "";
    if (selected && !this._devices.some(device => device.device_id === selected)) {
      options.push({ value: selected, label: this._t("Missing phone") });
    }
    this._form.hass = this._hass;
    const labels = {device_id:"Calling phone",title:"Title (optional)",extensions_title:"Extensions title",
      call_popup:"Call popup",show_header_call:"Show active call in header",show_contacts:"Show Contacts section",
      show_extension_count:"Show extension count"};
    const schema = [
      { name:"device_id", required:true, selector:{select:{options,mode:"dropdown"}} },
      { name:"title", selector:{text:{}} },
      { name:"call_popup", selector:{boolean:{}} },
      { name:"show_header_call", selector:{boolean:{}} },
      { name:"show_contacts", selector:{boolean:{}} },
      { name:"extensions_title", selector:{text:{}} },
      { name:"show_extension_count", selector:{boolean:{}} },
    ];
    const data = {device_id:selected,title:this._config.title || "",extensions_title:this._config.extensions_title || "",
      call_popup:this._config.call_popup,show_header_call:this._config.show_header_call,
      show_contacts:this._config.show_contacts,show_extension_count:this._config.show_extension_count};
    const phones = voipStackEngine.phoneStateSnapshot()?.phones || new Map();
    const roster = parseDashboardRoster(this._hass?.states?.[this._entityIds.phonebook]?.attributes?.roster_json);
    const sections = dashboardSections(phones, roster, selected);
    const entries = new Map();
    for (const phone of [...sections.internals,...sections.contacts,...(sections.owner ? [sections.owner] : []),...this._devices]) {
      const key = dashboardIconKey(phone);
      if (key && !entries.has(key)) entries.set(key, phone.name || key);
    }
    for (const key of Object.keys(this._config.icons || {})) if (!entries.has(key)) entries.set(key,key);
    this._iconFields = new Map();
    let index = 0;
    for (const [key,label] of entries) {
      const field = "icon_" + index++;
      this._iconFields.set(field,key);
      labels[field] = `${this._t("Subscriber icons")}: ${label}${key !== label ? " (" + key + ")" : ""}`;
      schema.push({name:field,selector:{icon:{}}});
      data[field] = this._config.icons?.[key] || "";
    }
    this._form.computeLabel = field => this._t(labels[field.name] || field.name);
    this._form.schema = schema;
    this._form.data = data;
    this._iconKeyInput.label = this._t("Icon key");
    this._iconInput.label = this._t("Icon (mdi:...)");
    this._iconAdd.textContent = this._t("Add icon");
    this._hint.hidden = !this._error;
    this._hint.textContent = this._error;
    this._retry.hidden = !this._error;
  }

}

if (!customElements.get("voip-stack-dashboard-card-editor")) {
  customElements.define("voip-stack-dashboard-card-editor", VoipStackDashboardCardEditor);
}

