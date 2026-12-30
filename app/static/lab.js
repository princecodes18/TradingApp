(() => {
  "use strict";
  const $ = id => document.getElementById(id);
  const root = $("lab"), dates = JSON.parse(root.dataset.dates), sim = $("sim");
  const field = name => sim.elements.namedItem(name);
  const form = el => Object.fromEntries(new FormData(el));
  const num = v => v == null ? "—" : v.toLocaleString("en-IN", { maximumFractionDigits: 4 });
  let tab = "backtest", paper = null, result = null, timer, busy = false;
  let liveTag = null, watchTimer, armed = false, priorCapital = null, revision = 0;
  function error(msg = "") {
    $("lab-error").textContent = msg;
    $("lab-error").hidden = !msg;
  }
  async function api(name, data) {
    const res = await fetch("/api/lab/" + name, data ? {
      method: "POST", headers: {"Content-Type":"application/json","X-CSRF-Token":root.dataset.csrf},
      body: JSON.stringify(data)
    } : {cache:"no-store"});
    const json = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(json.error || "Request failed. Check the session and reload.");
    return json;
  }
  function setDates() {
    const end = dates[field("symbol").value], d = new Date(end + "T00:00:00Z");
    d.setUTCDate(d.getUTCDate()-29);
    field("day").value = field("end").value = end;
    field("start").value = d.toISOString().slice(0,10);
  }
  function configure() {
    const isPaper = tab === "paper", isLive = tab === "live";
    $("real").hidden = !isLive;
    sim.hidden = isLive;
    $("lab-mode").textContent = !isLive ? "Simulation only" :
      root.dataset.enabled === "1" ? "Real orders enabled" : "Live routing off";
    for (const option of field("strategy").options) {
      option.hidden = option.disabled = option.value === (isPaper ? "transfer" : "manual");
    }
    if (field("strategy").selectedOptions[0]?.disabled) field("strategy").value = "range";
    const future = field("strategy").value === "transfer";
    if (future && priorCapital === null) {
      priorCapital = field("capital").value;
      field("capital").value = "";
    } else if (!future && priorCapital !== null) {
      field("capital").value = priorCapital;
      priorCapital = null;
    }
    const forward = isPaper && field("mode").value === "forward";
    sim.querySelectorAll("[data-for],[data-spot]").forEach(el => {
      el.hidden = (el.dataset.for && el.dataset.for !== tab) ||
        (el.hasAttribute("data-spot") && future) || (el.id === "replay-date" && forward);
      el.querySelectorAll("input,select").forEach(input => input.disabled = el.hidden);
    });
    $("future-note").hidden = !future;
    $("run").textContent = isPaper ? "Start paper session" : "Run backtest";
    $("lab-note").textContent = future ? "Local futures archive · Enter the equity to test." :
      forward ? "Use today’s closed Dhan candles. Keep this tab open to refresh." :
      "One-minute candles · " + (isPaper ? "Replay a complete cached trading day." : "Completed sessions only.");
  }
  function valueCell(parent, tag, text, cls = "") {
    const el = document.createElement(tag);
    el.className = cls;
    el.textContent = text;
    parent.append(el);
    return el;
  }
  function curve(r) {
    const svg = $("curve"), vals = r.curve;
    const min = Math.min(...vals), max = Math.max(...vals);
    const y = v => max === min ? 85 : 150 - 130*(v-min)/(max-min);
    svg.setAttribute("viewBox","0 0 1000 170");
    svg.setAttribute("preserveAspectRatio","none");
    svg.replaceChildren();
    function line(points, stroke, dash) {
      const el = document.createElementNS("http://www.w3.org/2000/svg","polyline");
      el.setAttribute("points",points);
      el.setAttribute("fill","none");
      el.setAttribute("vector-effect","non-scaling-stroke");
      el.setAttribute("stroke",stroke);
      el.setAttribute("stroke-width",dash ? "1" : "2.5");
      if (dash) el.setAttribute("stroke-dasharray","5 4");
      svg.append(el);
    }
    line("10," + y(vals[0]) + " 990," + y(vals[0]),"var(--muted)",true);
    if (vals.length>1) line(vals.map((v,i) => (10+980*i/(vals.length-1))+","+y(v)).join(" "),
      r.net<0 ? "var(--neg)" : "var(--pos)");
    $("curve-title").textContent = r.unit === "R" ? "Cumulative R by trade" : "Equity by closed trade";
    $("curve-end").textContent = "Start " + num(vals[0]) + " · Low " + num(min) +
      " · High " + num(max) + " · End " + num(vals.at(-1)) + " " + r.unit;
  }
  const keys = ["opened","side","entry","stop","target","closed","exit","reason","net"];
  function render() {
    const p = tab === "paper", r = p ? paper : result;
    $("work").hidden = !r || tab === "live";
    $("empty").hidden = Boolean(r) || tab === "live";
    $("empty").textContent = p ? "Start a replay or a forward session to track simulated positions." :
      "Run a backtest to see your equity curve and trade ledger.";
    if (!r || tab === "live") return;
    const cfg = r.config, signed = v => num(v) + " " + r.unit;
    const label = Array.from(field("strategy").options).find(o=>o.value===cfg.strategy).text;
    $("summary-title").textContent = cfg.symbol+" · "+label;
    $("session-state").textContent = p ? r.mode + " · " + r.time.replace("T"," ") +
      " IST · " + (r.done ? "Finished" : timer ? "Playing" : "Paused") :
      r.start+" – "+r.end+" · "+r.sessions+" sessions";
    $("controls").hidden = !p;
    if (p) {
      const pos = r.position;
      $("controls").querySelector(".lab-row").hidden = r.done;
      $("play").textContent = timer ? "Pause" : r.mode === "forward" ? "Resume updates" : "Play";
      $("controls").querySelectorAll("[data-action]").forEach(b => {
        const a = b.dataset.action;
        b.hidden = a==="step" && r.mode==="forward" && !!b.dataset.steps;
        if (a==="step" && !b.dataset.steps) b.textContent = r.mode==="forward" ? "Update" : "+1 min";
        b.disabled = a==="step" ? false : a==="cancel" ? !r.pending :
          !!r.pending || (a==="exit" ? !pos : !!pos || r.trades.length>=3);
      });
      const open = pos ? (r.price-pos.entry)*cfg.qty*(pos.side==="long"?1:-1) : 0;
      $("position").textContent = "Last "+num(r.price)+" · "+cfg.qty+(cfg.qty===1?" unit · ":" units · ")+
        (pos ? pos.side+" at "+num(pos.entry)+" · Stop "+num(pos.stop)+" · Target "+num(pos.target)+
          " · Open P&L before costs ₹"+num(open) : "Flat")+
        (r.pending ? " · Queued "+r.pending+" for "+(r.after?r.after.slice(11,16):"next open") :
          r.done ? " · Session closed" : " · Manual actions fill at next open");
    }
    $("metrics").replaceChildren();
    for (const [k,v] of [["Closed trades",r.trades.length],["Net result",signed(r.net)],
      ["Win rate",r.win==null?"—":num(r.win)+"%"],["Mean per trade",r.mean==null?"—":signed(r.mean)],
      ["Max drawdown",signed(r.drawdown)]]) {
      const tile = document.createElement("div");
      tile.className="risk-status-chip";
      valueCell(tile,"dt",k);
      valueCell(tile,"dd",v,k==="Net result" && r.net ? r.net>0?"pos":"neg":"");
      $("metrics").append(tile);
    }
    curve(r);
    $("outcomes").textContent = Object.entries(r.reasons||{}).map(([k,v])=>k+" "+v).join(" · ");
    $("fills").replaceChildren();
    for (const t of r.trades.slice().reverse()) {
      const row = $("fills").insertRow();
      keys.forEach(k=>valueCell(row,"td",k==="net"?signed(t[k]):["opened","closed"].includes(k) ?
        t[k].slice(0,16).replace("T"," ") : t[k],k==="net"?"num":""));
    }
    if(!r.trades.length) valueCell($("fills").insertRow(),"td","No closed trades.","muted").colSpan=9;
    $("export").disabled = !r.trades.length;
  }
  function pause() {clearInterval(timer); timer=null;}
  function play() {
    pause();
    if (paper && !paper.done) timer=setInterval(()=>paperAction("step"),paper.mode==="forward"?15000:650);
    render();
  }
  async function paperAction(action, extra={}) {
    if (busy) return;
    busy=true; error();
    try {
      const res=await api("paper",{...extra,action,version:paper?.version});
      paper=res.state;
      if (paper.done) pause();
      if (action==="start" && paper.mode==="forward") play();
    } catch(e) {pause(); error(e.message);}
    finally {busy=false;render();}
  }
  sim.onsubmit=async e=>{
    e.preventDefault();
    if(busy) return;
    const cfg=form(sim);
    if(tab==="paper"){
      if(paper && !confirm("Replace the current paper session and ledger? Export it first if needed."))return;
      pause();
      await paperAction("start",{...cfg,replace:!!paper});
      return;
    }
    busy=true;error();$("run").disabled=true;$("run").textContent="Running…";
    try {result={...await api("backtest",cfg),start:cfg.start,end:cfg.end};}
    catch(e){result=null;error(e.message);}
    finally{busy=false;$("run").disabled=false;configure();render();}
  };
  $("export").onclick=()=>{
    const r=tab==="paper"?paper:result;
    const csv=[keys.join(",")+ ",unit,symbol,strategy",...r.trades.map(t=>
      [...keys.map(k=>t[k]),r.unit,r.config.symbol,r.config.strategy].join(","))].join("\r\n");
    const a=document.createElement("a");
    a.href=URL.createObjectURL(new Blob(["\uFEFF",csv],{type:"text/csv;charset=utf-8"}));
    a.download=r.config.symbol+"-"+tab+".csv";a.click();
    setTimeout(()=>URL.revokeObjectURL(a.href),1000);
  };
  $("play").onclick=()=>{if(timer){pause();render();}else play();};
  $("controls").querySelectorAll("[data-action]").forEach(b=>b.onclick=()=>paperAction(
    b.dataset.action,{steps:Number(b.dataset.steps||1)}));
  field("symbol").onchange=setDates;
  sim.addEventListener("change",configure);
  root.querySelectorAll("[data-tab]").forEach(b=>b.onclick=async ()=>{
    if(busy || b.dataset.tab===tab) return;
    if(armed){error("Stop the live watch before changing tools.");return;}
    pause();error();tab=b.dataset.tab;
    root.querySelectorAll("[data-tab]").forEach(t=>{
      t.classList.toggle("btn-primary",t===b); t.setAttribute("aria-pressed",String(t===b));
    });
    configure();render();
    if(tab==="paper"){
      busy=true;
      try{paper=(await api("paper")).state;render();}catch(e){error(e.message);}finally{busy=false;}
    }
    if(tab==="live" && $("ticket")) history();
  });
  setDates();configure();render();

  if(!$("ticket")) return;
  const live=(action,data={})=>api("live",{action,tag:liveTag,...data});
  function resetWatch() {
    revision++;
    clearTimeout(watchTimer);armed=false;liveTag=null;
    $("preview").hidden=true;$("confirm-live").value="";$("ticket").hidden=false;
    $("arm").hidden=false;$("confirm-live").closest("label").hidden=false;
  }
  async function history(){
    try{
      const res=await live("status");
      $("recent").textContent=res.recent.map(o=>o.time.slice(11,19)+" · "+o.plan.symbol+
        " · "+o.status+" · "+(o.orderId||o.tag)).join("\n");
      if(res.watching&&!armed)$("watch").textContent="Existing watch armed. Stop it to start again.";
    }catch(e){error(e.message);}
  }
  $("ticket").oninput=resetWatch;
  $("ticket").onsubmit=async e=>{
    e.preventDefault();if(busy||armed)return;
    resetWatch();busy=true;error();
    const version=revision;
    try{
      const res=await live("preview",form($("ticket"))),p=res.plan;
      if(version!==revision)return;
      liveTag=res.tag;
      $("terms").textContent="Account •"+res.account+" · BUY "+p.qty+" "+p.symbol+" (NSE_EQ "+p.security_id+
        ") · Trigger above ₹"+p.trigger+" · LIMIT ₹"+p.entry+" · Stop ₹"+p.stop+" · Target ₹"+p.target+
        " · Notional ₹"+num(p.notional)+(p.notional>50000?" (above ₹50,000)":"")+
        " · Planned risk ₹"+num(p.risk)+" + estimated costs ₹"+num(p.charges)+
        ". Actual losses can be higher. Preview expires in 90 seconds.";
      $("preview").hidden=false;
    }catch(e){error(e.message);}finally{busy=false;}
  };
  async function poll(){
    if(!armed)return;
    const tag=liveTag;
    try{
      const res=await live("poll");
      if(res.waiting && armed && tag===liveTag){watchTimer=setTimeout(poll,15000);return;}
      if(res.order){
        resetWatch();$("watch").textContent="Submission status "+res.order.status+". Verify in Dhan.";
        history();
      }
    }catch(e){resetWatch();error(e.message+" Polling stopped. Check Dhan before any new order.");}
  }
  $("arm").onclick=async ()=>{
    if(busy||armed||!liveTag)return;
    busy=true;error();
    const version=revision;
    try{
      const res=await live("arm",{confirm:$("confirm-live").value});
      if(version!==revision)return;
      armed=true;$("ticket").hidden=true;$("arm").hidden=true;
      $("terms").textContent=$("terms").textContent.replace(" Preview expires in 90 seconds.","");
      $("confirm-live").closest("label").hidden=true;
      $("watch").textContent="Live watch armed until "+res.expires+" IST. Keep this tab open.";
      watchTimer=setTimeout(poll,15000);
    }catch(e){error(e.message);}finally{busy=false;}
  };
  $("disarm").onclick=async ()=>{
    resetWatch();error();$("watch").textContent="Stopping…";
    try{$("watch").textContent=(await live("stop")).message;history();}
    catch(e){error("Stop could not be verified. Check Dhan immediately.");}
  };
})();
