// Private data is obtained only through Home Assistant's authenticated connection.
const labels = {
  new_session_created: "Sign-in",
  invalid_auth_detected: "Rejected",
  new_source_ip: "New IP",
  ip_ban_added: "Ban added",
  ip_ban_removed: "Ban removed",
};
const PAGE_SIZE = 20;
const group = row => row.kind.startsWith("ip_ban_") ? "ban" : row.kind;
const place = row => [row.city, row.region, row.country].filter(Boolean).join(", ");
const network = row => [row.network_organization, row.asn].filter(Boolean).join(" · ");
const client = row => [row.client, row.operating_system].filter(Boolean).join(" on ");
const origin = row => row.scope === "local" ? "Local network" :
  row.scope === "special" ? "Special-use address" : place(row) || "Location unavailable";
const mapped = r => r.scope === "public" && [r.latitude, r.longitude].every(
  x => typeof x === "string" && x.trim() && Number.isFinite(Number(x))
) && Math.abs(+r.latitude) <= 90 && Math.abs(+r.longitude) <= 180;
const point = row => row.latitude + "," + row.longitude;

function el(tag, text, className) {
  const node = document.createElement(tag);
  if (text != null) node.textContent = text;
  if (className) node.className = className;
  return node;
}

function renderRecord(row, format) {
  const record = el("details");
  const summary = el("summary");
  const time = el("time", format.format(new Date(row.time)));
  time.dateTime = row.time;
  const account = el("span", row.ip, "ip");
  account.append(el("small", row.username || row.client_host || client(row) || ""));
  const address = el("span", origin(row));
  address.append(el("small", network(row)));
  const type = el("span", labels[row.kind], "badge " + group(row));
  if (row.new_ip) type.append(" + new IP");
  summary.append(time, type, account, address);
  const dl = el("dl");
  const fields = [
    ["Event time (UTC)", row.time], ["Account", row.username],
    ["Address", row.ip], ["Scope", row.scope], ["Hostname", row.hostname],
    ["OAuth app host", row.client_host], ["Client", client(row)], ["Route", row.request_path],
    ["Previous IP history", row.new_ip == null ? null : row.new_ip ? "First seen" : "Recognized"],
    ["Rejected from IP in prior hour (including this event)", row.source_invalid_auth_requests_1h],
    ["Network", network(row)], ["Approximate location", place(row)],
    ["Network time zone", row.timezone],
  ];
  for (const [label, value] of fields) {
    if (value == null || value === "") continue;
    const field = el("div");
    field.append(el("dt", label), el("dd", value));
    dl.append(field);
  }
  record.append(summary, dl);
  return record;
}

class IPAccessPanel extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({mode: "open"});
    this.$ = id => this.shadowRoot.getElementById(id);
    this.rows = [];
    this.page = 0;
    this.focusPoint = null;
    this.epoch = 0;
    this.fit = false;
    // All interpolated event values are rendered with textContent.
    this.shadowRoot.innerHTML = `
      <header>
        <ha-menu-button id="menu"></ha-menu-button>
        <h1>IP Access</h1>
        <span id="status" role="status">Connecting...</span>
        <button id="refresh" aria-label="Refresh activity" title="Refresh activity">
          <ha-icon icon="mdi:refresh"></ha-icon>
        </button>
      </header>
      <main hidden id="body">
        <div id="warning" role="status" hidden></div>
        <section id="stats" aria-label="Current monitoring summary"></section>
        <div class="filters">
          <input id="search" type="search" placeholder="Search IP, user, network or place" aria-label="Search events">
          <select id="event" aria-label="Event type">
            <option value="">All events</option>
            <option value="new_session_created">Sign-ins</option>
            <option value="invalid_auth_detected">Rejected requests</option>
            <option value="new_source_ip">New IPs</option>
            <option value="ban">Ban changes</option>
          </select>
          <select id="range" aria-label="Time range">
            <option value="1">Last 24 hours</option><option value="7" selected>Last 7 days</option>
            <option value="0">All retained</option>
          </select>
          <select id="scope" aria-label="Network scope">
            <option value="">All networks</option><option value="public">Public</option>
            <option value="local">Local</option><option value="special">Special-use</option>
          </select>
          <button id="reset">Reset</button>
        </div>
        <section class="map-card">
          <div class="map-column">
            <div class="heading"><h2>Access map</h2><span id="coverage"></span>
              <button id="fit" hidden>Fit points</button>
            </div>
            <div class="map" id="map" role="group" aria-label="Approximate public IP locations">
              <div class="land"></div><div id="pins"></div>
              <div id="empty-map" hidden></div>
            </div>
            <div class="legend">
              <span class="new_session_created">Sign-in</span><span class="invalid_auth_detected">Rejected</span>
              <span class="new_source_ip">New IP</span><span class="ban">Ban change</span>
            </div>
          </div>
          <div class="side">
            <h2>Public origins</h2>
            <div id="locations"></div>
            <p id="caption"></p>
          </div>
        </section>
        <section class="log">
          <div class="heading"><h2>Activity log</h2><span id="count" aria-live="polite"></span>
            <button id="clear" hidden></button>
          </div>
          <div class="columns"><span>Time</span><span>Event</span><span>Source</span><span>Location and network</span></div>
          <div id="records"></div>
          <div class="foot"><span id="retention"></span>
            <div><button id="prev">Previous</button><span id="page"></span><button id="next">Next</button></div>
          </div>
        </section>
        <footer>Sign-ins are newly issued sessions. Rejections can include expired credentials.
          Locations reflect network exits, including VPNs and proxies. Map data by Natural Earth.</footer>
      </main>`;
    const style = el("link");
    style.rel = "stylesheet";
    style.href = new URL("panel.css", import.meta.url).href;
    this.shadowRoot.prepend(style);
    this.$("fit").onclick = () => {
      this.fit = !this.fit;
      this.render();
    };
    this.$("refresh").onclick = () => this.load();
    for (const id of ["search", "range", "event", "scope"]) {
      this.$(id).oninput = () => this.selectPoint(null);
    }
    this.$("reset").onclick = () => {
      this.fit = false;
      for (const id of ["search", "scope", "event"]) this.$(id).value = "";
      this.$("range").value = "7";
      this.selectPoint(null);
    };
    this.$("prev").onclick = () => this.turn(-1);
    this.$("next").onclick = () => this.turn(1);
    this.$("clear").onclick = () => this.selectPoint(null);
    this.visible = () => {
      if (!document.hidden) this.load();
    };
  }

  set hass(hass) {
    const changed = this.ha?.connection !== hass.connection ||
      this.ha?.user?.id !== hass.user?.id || this.ha?.user?.is_admin !== hass.user?.is_admin ||
      this.ha?.connected !== hass.connected;
    this.ha = hass;
    if (changed) {
      this.clearData();
      this.load();
    }
  }

  connectedCallback() {
    document.addEventListener("visibilitychange", this.visible);
    this.load();
  }

  disconnectedCallback() {
    document.removeEventListener("visibilitychange", this.visible);
    this.clearData();
  }

  clearData() {
    clearTimeout(this.timer);
    this.epoch++;
    this.busy = false;
    this.info = null;
    this.rows = [];
    this.page = 0;
    this.focusPoint = null;
    this.$("body").hidden = true;
    for (const id of ["locations", "records", "pins", "stats", "clear", "count", "caption", "coverage"]) {
      this.$(id).replaceChildren();
    }
    this.$("search").value = "";
    this.$("refresh").disabled = false;
  }

  async load() {
    if (!this.ha || !this.isConnected || this.busy || document.hidden) return;
    clearTimeout(this.timer);
    if (!this.ha.user?.is_admin || this.ha.connected === false) {
      this.$("status").textContent = this.ha.connected === false ? "Offline" : "Admin required";
      return;
    }
    let epoch = this.epoch;
    this.busy = true;
    this.$("refresh").disabled = true;
    try {
      const msg = {type: "ip_access/activity"};
      if (this.info) msg.version = this.info.version;
      const {rows, ...info} = await this.ha.callWS(msg);
      if (epoch !== this.epoch) return;
      if (rows) this.rows = rows.sort((a, b) => Date.parse(b.time) - Date.parse(a.time));
      const changed = JSON.stringify(info) !== JSON.stringify(this.info);
      this.info = info;
      const timeZone = this.ha.config.time_zone;
      this.format = new Intl.DateTimeFormat(this.ha.language, {
        timeZone, month: "short", day: "numeric", hour: "numeric", minute: "2-digit", second: "2-digit",
      });
      this.$("status").textContent = "Updated " + new Date().toLocaleTimeString(
        this.ha.language, {timeZone, hour: "numeric", minute: "2-digit"}
      );
      this.$("body").hidden = false;
      if (changed) this.summary();
      if (rows || changed || this.cutoffDue <= Date.now()) this.render();
    } catch (err) {
      if (epoch !== this.epoch) return;
      this.clearData();
      epoch = this.epoch;
      this.$("status").textContent = err?.code === "not_found" ? "Dashboard disabled" : "Activity unavailable";
    } finally {
      if (this.epoch === epoch && this.isConnected) {
        this.busy = false;
        this.$("refresh").disabled = false;
        this.timer = setTimeout(() => this.load(), 30000);
      }
    }
  }

  summary() {
    const info = this.info;
    const alerts = [];
    if (info.recording === false) alerts.push("Recording paused. Saved events still expire.");
    if (!info.healthy) alerts.push("Monitoring is unavailable. Showing saved events.");
    if (info.warnings_enabled === false) alerts.push("System Log events are off. Rejected requests are not being monitored.");
    this.$("warning").hidden = !alerts.length;
    this.$("warning").textContent = alerts.join(" ");
    this.$("stats").replaceChildren(...[
      ["Source IPs · 24h", info.sources_24h, "mdi:ip-network-outline"],
      ["Rejected · 24h", info.invalid_24h, "mdi:shield-alert-outline"],
      ["Issued sessions", info.sessions, "mdi:account-key-outline"],
      ["Blocked IPs", info.blocked, "mdi:shield-lock-outline"],
    ].map(([label, value, icon]) => {
      const tile = el("div");
      const glyph = el("ha-icon");
      glyph.setAttribute("icon", icon);
      tile.append(glyph, el("span", label), el("strong", value ?? "Unknown"));
      return tile;
    }));
    this.$("retention").textContent = (info.truncated ? "Log reached its limit. " : "") +
      "Up to " + info.limit.toLocaleString() + " events · " + info.days + (info.days === 1 ? " day" : " days") +
      " · " + this.ha.config.time_zone;
  }

  turn(delta) {
    this.page += delta;
    this.render();
    this.$("count").scrollIntoView({block: "nearest"});
  }

  selectPoint(key) {
    this.page = 0;
    this.focusPoint = key === this.focusPoint ? null : key;
    this.render();
    if (this.focusPoint) this.$("clear").focus({preventScroll: true});
  }

  render() {
    if (!this.info) return;
    const event = this.$("event").value;
    const scope = this.$("scope").value;
    const q = this.$("search").value.trim().toLowerCase();
    const days = Math.min(this.info.days, +this.$("range").value || this.info.days);
    const span = days * 86400000;
    const now = Date.now();
    this.cutoffDue = Infinity;
    const matches = this.rows.filter(row => {
      const stamp = Date.parse(row.time);
      if (!(stamp >= now - span)) return false;
      this.cutoffDue = Math.min(this.cutoffDue, stamp + span);
      if (scope && row.scope !== scope) return false;
      if (event && event !== group(row) && !(event === "new_source_ip" && row.new_ip)) return false;
      return !q || Object.values(row).join(" ").toLowerCase().includes(q);
    });
    this.drawMap(matches);
    const shown = this.focusPoint ? matches.filter(row => point(row) === this.focusPoint) : matches;
    this.$("count").textContent = shown.length + (shown.length === 1 ? " event" : " events");
    const total = Math.max(1, Math.ceil(shown.length / PAGE_SIZE));
    this.page = Math.min(total - 1, Math.max(0, this.page));
    const start = this.page * PAGE_SIZE;
    const records = this.$("records");
    const expanded = new Set([...records.querySelectorAll("details[open]")].map(node => node.dataset.key));
    records.replaceChildren(...shown.slice(start, start + PAGE_SIZE).map(row => {
      const node = renderRecord(row, this.format);
      node.dataset.key = [row.time, row.kind, row.ip].join("/");
      node.open = expanded.has(node.dataset.key);
      return node;
    }));
    if (!shown.length) records.append(el("p", this.rows.length ?
      "No events match these filters." : "No events recorded yet. Only events observed while recording appear here."));
    this.$("page").textContent = (this.page + 1) + " / " + total;
    this.$("prev").disabled = this.page === 0;
    this.$("next").disabled = this.page === total - 1;
  }

  drawMap(rows) {
    const groups = new Map();
    let count = 0;
    for (const row of rows) {
      if (!mapped(row)) continue;
      count++;
      const key = point(row);
      if (!groups.has(key)) groups.set(key, []);
      groups.get(key).push(row);
    }
    if (!groups.has(this.focusPoint)) this.focusPoint = null;
    const pins = this.$("pins");
    const list = this.$("locations");
    // Preserve the aspect ratio of the offline equirectangular base map.
    const points = [...groups.values()].map(hits => hits[0]);
    const x = row => (+row.longitude + 180) / 3.6;
    const y = row => (90 - row.latitude) / 1.8;
    const extent = axis => {
      const positions = points.map(axis);
      return [Math.min(...positions), Math.max(...positions)];
    };
    let zoom = 1, left = 0, top = 0;
    if (this.fit && points.length) {
      const [west, east] = extent(x);
      const [north, south] = extent(y);
      zoom = Math.max(1, Math.min(16, 78 / (east - west), 68 / (south - north)));
      const offset = center => Math.min(0, Math.max(100 - zoom * 100, 50 - center * zoom));
      left = offset((west + east) / 2);
      top = offset((north + south) / 2);
    }
    const land = this.$("map").querySelector(".land");
    land.style.transform = "translate(" + left + "%," + top + "%) scale(" + zoom + ")";
    this.$("fit").hidden = !points.length;
    this.$("fit").textContent = this.fit ? "World view" : "Fit points";
    pins.replaceChildren();
    list.replaceChildren();
    for (const [key, hits] of [...groups].sort((a, b) => b[1].length - a[1].length)) {
      const first = hits[0];
      const name = place(first) || key;
      const breakdown = [...new Set(hits.map(group))].map(kind => {
        const total = hits.filter(row => group(row) === kind).length;
        return (kind === "ban" ? "Ban change" : labels[kind]) + " " + total;
      });
      const label = name + " · " + breakdown.join(", ");
      const selected = key === this.focusPoint;
      const pin = el("button", hits.length, "pin " + group(first));
      pin.style.left = (left + x(first) * zoom) + "%";
      pin.style.top = (top + y(first) * zoom) + "%";
      pin.style.setProperty("--size", Math.min(40, 19 + Math.log2(hits.length) * 4) + "px");
      pin.title = label;
      pin.setAttribute("aria-label", label);
      // A segmented ring keeps mixed event types visible at shared exits.
      let pos = 0;
      const stops = [];
      for (const kind of new Set(hits.map(group))) {
        const next = pos + 100 * hits.filter(r => group(r) === kind).length / hits.length;
        stops.push("var(--" + kind + ") " + pos + "% " + next + "%");
        pos = next;
      }
      pin.style.setProperty("--ring", "conic-gradient(" + stops.join(",") + ")");
      const item = el("button");
      const dot = el("i");
      dot.style.background = "conic-gradient(" + stops.join(",") + ")";
      item.append(dot, el("span", name), el("b", hits.length));
      item.setAttribute("aria-label", label);
      item.title = label;
      for (const button of [pin, item]) {
        button.setAttribute("aria-pressed", selected);
        button.onclick = () => this.selectPoint(key);
      }
      pins.append(pin);
      list.append(item);
    }
    const clear = this.$("clear");
    clear.hidden = !this.focusPoint;
    clear.textContent = this.focusPoint ? "Clear location filter" : "";
    const unmapped = rows.filter(r => r.scope === "public" && !mapped(r)).length;
    this.$("coverage").textContent = count + " of " + rows.length + " mapped";
    this.$("empty-map").hidden = count > 0;
    this.$("empty-map").textContent = this.info.map_enabled ? "No mapped events in this view" : "Location lookup is off";
    if (!groups.size) list.append(el("p", "No public coordinates in this view."));
    this.$("caption").textContent = (this.info.map_enabled ?
      "Choose a location to filter the log. " : "Select public events in Configure > IP location & DNS to map future events. ") +
      unmapped + " public without coordinates · " + (rows.length - count - unmapped) + " local or special-use.";
  }
}

if (!customElements.get("ip-access-panel")) customElements.define("ip-access-panel", IPAccessPanel);
