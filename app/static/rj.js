(() => {
  "use strict";
  const $ = id => document.getElementById(id);
  const csrf = $("lab").dataset.csrf;
  const num = n => n == null ? "—" : Number(n).toLocaleString("en-IN", {maximumFractionDigits: 2});
  function error(msg = "") { $("lab-error").textContent = msg; $("lab-error").hidden = !msg; }
  async function request(url, options) {
    const r = await fetch(url, options);
    const data = await r.json().catch(() => ({error: "No response."}));
    if (!r.ok || data.error) throw new Error(data.error || "Request failed.");
    return data;
  }
  // textContent only, so stored text is never parsed as HTML
  function row(body, values) {
    const tr = body.insertRow();
    values.forEach(v => { tr.insertCell().textContent = typeof v === "number" ? num(v) : (v ?? "—"); });
  }
  const pct = v => v == null ? null : (v * 100).toFixed(1) + "%";

  async function show(id) {
    error();
    const r = await request("/api/rj/runs/" + encodeURIComponent(id));
    const c = r.config, unit = r.unit;
    $("rj-report").hidden = false;
    $("rj-title").textContent = c.symbol + " · " + c.strategy + " · " + r.start + " to " + r.end;
    $("rj-sample").textContent = "Variants tried on this strategy and symbol: " + r.variants +
      ". In-sample ends " + r.split + ". " + r.sessions + " sessions, results in " + unit + ". " +
      (r.all.small_sample ? "Small sample (under 30 trades): treat every ratio as noise. " : "") + r.status;
    const o = r.option;
    $("rj-option").hidden = !o;
    if (o) {
      const why = Object.entries(o.skipped).map(([k, v]) => k + ": " + v).join(", ") || "none";
      $("rj-option").textContent = "ATM option prices. Priced " + o.priced + " trades at quantity " + o.qty +
        ". Not priced: " + why + "." + (o.dropped_index_net == null ? "" :
        " Index result of the trades whose strike left the band: ₹" + num(o.dropped_index_net) + ". A large positive figure means winners fell out of the downloaded strikes.");
    }
    const body = $("rj-summary"); body.replaceChildren();
    [["All", r.all], ["In-sample", r.insample], ["Out-of-sample", r.outsample]].forEach(([k, s]) =>
      row(body, [k, s.trades, s.net, s.gross, pct(s.win_rate), s.profit_factor, s.expectancy, s.max_drawdown]));
    $("rj-reasons").replaceChildren(); $("rj-trades").replaceChildren();
    Object.entries(r.reasons).forEach(([k, v]) => row($("rj-reasons"), [k, v]));
    r.trades.slice().reverse().forEach(t => row($("rj-trades"), [t.opened, t.side + (t.strike ? " " + t.kind + " " + t.strike : ""), t.entry, t.exit, t.reason, t.net]));
  }

  async function refresh(select) {
    const box = $("rj-runs");
    const {runs} = await request("/api/rj/runs");
    box.replaceChildren();
    runs.forEach(r => {
      const o = document.createElement("option");
      o.value = r.id;
      o.textContent = r.created.replace("T", " ") + " · " + r.symbol + " " + r.strategy + " · " + r.trades + " trades · net " + num(r.net) + " " + r.unit;
      box.append(o);
    });
    if (!runs.length) { const o = document.createElement("option"); o.textContent = "No runs yet"; box.append(o); $("rj-report").hidden = true; return; }
    box.value = select || runs[0].id;
    await show(box.value);
  }

  $("rj-runs").addEventListener("change", e => show(e.target.value).catch(err => error(err.message)));
  $("rj-run").addEventListener("submit", async e => {
    e.preventDefault(); error();
    if (!e.target.reportValidity()) return;
    const btn = e.target.querySelector("button"); btn.disabled = true;
    try {
      const r = await request("/api/rj/run", {method: "POST",
        headers: {"Content-Type": "application/json", "X-CSRF-Token": csrf},
        body: JSON.stringify(Object.fromEntries(new FormData(e.target)))});
      await refresh(r.run.id);
    } catch (err) { error(err.message); } finally { btn.disabled = false; }
  });
  refresh().catch(err => error(err.message));
})();
