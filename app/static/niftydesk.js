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
  const post = (url, body) => request(url, {method: "POST",
    headers: {"Content-Type": "application/json", "X-CSRF-Token": csrf}, body: JSON.stringify(body)});
  // textContent only: imported file text is never parsed as HTML
  function row(body, values) {
    const tr = body.insertRow();
    values.forEach(v => { tr.insertCell().textContent = typeof v === "number" ? num(v) : (v ?? "—"); });
  }
  const list = text => text.split(",").map(s => s.trim()).filter(Boolean).map(Number);

  function form(id, handler) {
    const el = $(id);
    if (!el) return;
    el.addEventListener("submit", async e => {
      e.preventDefault();
      error();
      if (!el.reportValidity()) return;
      try { await handler(el); } catch (err) { error(err.message); }
    });
  }

  form("nd-select", async el => {
    const f = Object.fromEntries(new FormData(el));
    const r = await post("/api/nd/select", {...f, unlisted: list(f.unlisted), unpriced: list(f.unpriced)});
    $("nd-note").textContent = r.note;
    $("nd-rows").replaceChildren(); $("ours-rows").replaceChildren();
    r.nd.forEach(c => row($("nd-rows"), [c.bucket, c.strike, c.eligible ? "Yes" : "No", c.reason]));
    r.ours.forEach(c => row($("ours-rows"), [c.bucket, c.strike]));
  });

  form("nd-size", async el => {
    const f = Object.fromEntries(new FormData(el));
    const r = await post("/api/nd/size", {...f, include_expiry: f.include_expiry === "true"});
    const box = $("nd-order");
    box.replaceChildren();
    const items = r.order ? [["Lots", r.order.lots], ["Quantity", r.order.qty], ["Entry ₹", r.order.entry],
      ["Stop ₹", r.order.stop], ["Planned loss ₹", r.order.risk], ["Budget ₹", r.order.budget],
      ["Cash needed ₹", r.order.required]] : [["No order", r.reason]];
    for (const [k, v] of items) {
      const chip = document.createElement("div"), dt = document.createElement("dt"), dd = document.createElement("dd");
      chip.className = "risk-status-chip"; dt.textContent = k; dd.textContent = typeof v === "number" ? num(v) : v;
      chip.append(dt, dd); box.append(chip);
    }
  });
})();
