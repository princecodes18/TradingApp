(() => {
  "use strict";
  const el = id => document.getElementById(id);
  const api = "/api/ict-options";
  const fmt = n => n == null ? "—" : typeof n === "number" ?
    n.toLocaleString("en-IN", {maximumFractionDigits: 2}) : n;
  const set = (id, value) => { el(id).textContent = value; };
  let samples = [], auto = false, busy = false, position = null, serial = 0;
  const history = () => el("mode").value === "history";
  const contract = p => p.symbol+" "+p.expiry+" · "+p.strike+" "+p.kind;
  function error(message = "") {
    set("error", message);
    el("error").hidden = !message;
  }
  function row(id, values) {
    const tr = el(id).insertRow();
    for (const v of values) tr.insertCell().textContent = fmt(v);
  }
  function chips(id, values) {
    el(id).replaceChildren();
    for (const [label, v] of Object.entries(values)) {
      const box = document.createElement("div");
      box.className = "risk-status-chip";
      for (const [tag, text] of [["dt", label], ["dd", fmt(v)]]) {
        const node = document.createElement(tag);
        node.textContent = text;
        box.append(node);
      }
      el(id).append(box);
    }
  }
  function controls() {
    for (const id of ["mode","execution","symbol","bias","model"]) el(id).disabled = busy || auto;
    el("scan").disabled = busy || auto;
    el("auto").disabled = busy;
    el("close").disabled = !position || busy;
    set("auto", auto ? "Stop new paper entries" : "Start automatic paper trading");
    set("watch",busy ? "Checking Dhan…" : auto ? "Automatic · every 15s" :
      position ? "Monitoring the open position" : "Automatic entries off");
  }
  function account(a) {
    position = a.position;
    chips("ledger",{"Realized equity ₹":a.equity,"Today ₹":a.daily,"Next risk cap ₹":a.budget,
      "Open lots":position ? 1 : 0, "Marked P&L ₹": position?.marked_net});
    set("holding",(position ? contract(position)+" · "+position.lot+" units at ₹"+fmt(position.entry)+
      " · premium stop ₹"+fmt(position.premium_stop)+" · spot stop "+fmt(position.signal.stop)+
      " · target "+fmt(position.signal.target)+" · keep this page open" : "Flat")+
      (a.unresolved?.length ? " · "+a.unresolved.length+" unresolved exits excluded from P&L" : ""));
    el("trades").replaceChildren();
    for (const r of [...a.trades].reverse()) row("trades",[r.day,contract(r),r.opened.slice(11),
      r.entry,r.exit,r.charges,r.net,r.reason]);
    if (!a.trades.length) row("trades",["No completed paper trades"]);
    controls();
  }
  function render(v) {
    el("decision").hidden = !v;
    if (!v) return;
    set("headline", v.historical ? "Historical retest · "+v.signal.kind : v.status);
    set("time",v.day+" · "+v.asof+" IST");
    const s = v.signal;
    chips("prices",{"Spot":v.spot,"Equilibrium":s?.midpoint,"Spot stop":s?.stop,
      "Liquidity target":s?.target,"Spot reward / risk":s?.rr,"Block open":s?.block,"Retest level":s?.level});
    el("trace").replaceChildren();
    for (const t of v.setups) row("trace",[t.kind,t.sweep ? t.swept.join(" + ")+" · "+t.sweep : null,
      t.mss,t.shift,t.gap?.map(fmt).join(" – "),t.confirmed,t.trigger,v.historical && t.state==="Ready" ? "Observed" : t.state]);
    set("levels",Object.entries(v.levels).map(([k,n])=>k+" "+fmt(n)).join("  ·  ")+
      (v.crossed?.length ? " · Already crossed "+v.crossed.join(", ") : ""));
    el("strikes").hidden = !v.candidates;
    if (!v.candidates) return;
    const pick = v.selected;
    set("choice",pick ? (v.historical ? "Provisional · " : "Paper selection · ")+contract(pick) : "No eligible strike");
    el("quotes").replaceChildren();
    for (const q of v.candidates) row("quotes",[q.strike,q.category+" "+q.kind,q.delta,
      q.close ?? (fmt(q.bid)+" / "+fmt(q.ask)),q.spread,q.oi,q.volume,q.lot,q.risk,
      pick?.strike===q.strike ? "✓ "+q.reason : q.reason]);
    set("ticket",pick ? "Estimated entry ₹"+fmt(pick.entry)+" · premium stop ₹"+fmt(pick.premium_stop)+
      " · one lot ₹"+fmt(pick.debit)+" · planned risk ₹"+fmt(pick.risk)+
      (pick.sid ? " · Dhan ID "+pick.sid : "") : "No fallback to a different expiry.");
  }
  async function request(path, opts) {
    const response = await fetch(api+path, opts);
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || "Could not load data.");
    return data;
  }
  async function refresh() {
    const n = ++serial;
    render(null);
    error();
    el("actions").hidden = history();
    el("bias-field").hidden = history();
    el("archive-field").hidden = !history();
    set("message",history() ? "Historical Dhan closes, estimated delta and no order book. Provisional strikes cannot open positions." :
      "Waiting for a completed spot retest. Scan once previews an entry. Open positions are monitored while this page is active.");
    if (!history()) return;
    el("sample").replaceChildren();
    try {
      const data = await request("/examples/"+el("symbol").value+"/"+el("execution").value+"/"+el("model").value);
      if (n !== serial) return;
      samples = data.reverse();
      samples.forEach((r,i)=>el("sample").add(new Option(r.day+" · "+r.asof+" "+r.signal.kind,String(i))));
      if (!samples.length) set("message","No saved matches for this combination. Try the one-minute settings or switch to Today.");
      render(samples[0]);
    } catch(e) { error(e.message); }
  }
  async function poll(action) {
    if (busy) return;
    busy = true;
    controls();
    error();
    try {
      const body = {action,symbol:el("symbol").value,execution:Number(el("execution").value),bias:el("bias").value,model:el("model").value};
      const r = await request("",{method:"POST",headers:{"Content-Type":"application/json",
        "X-CSRF-Token":el("ict-desk").dataset.csrf},body:JSON.stringify(body)});
      account(r.account);
      if (!history()) {
        set("message",r.view.status+" · "+new Date().toLocaleTimeString("en-IN",{timeZone:"Asia/Kolkata"})+" IST");
        render(r.view.levels ? r.view : null);
      }
    } catch(e) {
      auto = false;
      if (!history()) render(null);
      error(e.message+" Automatic entries paused.");
      try { account(await request("")); } catch { error("Cannot verify paper account. Refresh before continuing."); }
    } finally { busy = false; controls(); }
  }
  for (const id of ["symbol","mode","execution","bias","model"]) el(id).onchange = refresh;
  el("sample").onchange = () => render(samples[Number(el("sample").value)]);
  el("scan").onclick = () => poll("scan");
  el("auto").onclick = () => { auto = !auto; controls(); if (auto) poll("paper"); };
  el("close").onclick = () => { auto = false; poll("close"); };
  setInterval(()=>{ if (auto || position) poll(auto ? "paper" : "scan"); },15000);
  refresh();
  request("").then(account).catch(e=>error(e.message));
})();
