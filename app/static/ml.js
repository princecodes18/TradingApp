(() => {
  "use strict";
  const $ = id => document.getElementById(id);
  const form = $("ml-settings"), first = form.elements.namedItem("first");
  let report, released = false;
  const number = n => n == null ? "—" : n.toLocaleString("en-IN",{maximumFractionDigits:2});
  function error(msg="") {
    $("lab-error").textContent=msg;
    $("lab-error").hidden=!msg;
  }
  async function request(url,options) {
    const r=await fetch(url,options);
    const data=await r.json().catch(()=>({error:"No response. Check your saved runs."}));
    if(!r.ok || data.error)throw new Error(data.error);
    return data;
  }
  async function coverage(){
    error();
    const month=first.value;
    $("options-study").hidden=true;
    try {
      const c=await request("/api/ml/coverage?first="+encodeURIComponent(month));
      if(first.value!==month)return;
      released=c.released;
      $("options-study").hidden=!c.options_reports.length;
      for(const phase of ["walk","final"])
        $("options-"+phase).hidden=!c.options_reports.includes(phase);
      $("windows").replaceChildren();
      for(const [label,start,end] of [["Training",0,12],["Walk-forward",12,21],["Reserved",21,24]]){
        const box=document.createElement("div");
        box.className="risk-status-chip";
        const dt=document.createElement("dt"),dd=document.createElement("dd");
        const n=c.months.slice(start,end).filter(m=>c.present.includes(m)).length;
        dt.textContent=label+" · "+n+"/"+(end-start)+" files";
        dd.textContent=c.months[start]+" – "+c.months[end-1];
        box.append(dt,dd);$("windows").append(box);
      }
      $("coverage").textContent=released?"Final window released. Load the saved report.":c.present.length===24?
        "All monthly files present. Data checks run before training.":
        "Found "+c.present.length+" of 24 monthly contract files. Put NIFTY tapes in data/ml/NIFTY. Walk-forward requires the first 21.";
      $("walk").disabled=released;
      $("release").disabled=released;
    }catch(e){error(e.message);}
  }
  function row(id,vals){
    const tr=$(id).insertRow();
    vals.forEach(v=>{tr.insertCell().textContent=typeof v==="string"?v:number(v);});
  }
  function render(){
    if(!report)return;
    $("report").hidden=false;
    const optionsOnly=!!report.receipt.options_only;
    const futures=Array.from($("account").options).find(o=>o.value==="Futures");
    futures.disabled=optionsOnly;
    if(optionsOnly && $("account").value==="Futures")$("account").value="Options";
    const results=report.results.filter(r=>r.method===$("method").value && r.multiple===Number($("multiple").value));
    const r=results.find(a=>a.account===$("account").value);
    const folds=report.folds;
    $("phase").textContent=(report.phase==="final"?"Frozen evaluation":"Walk-forward")+" · "+
      folds[0].month+" – "+folds.at(-1).month;
    $("download").href="/api/ml/report/"+report.receipt.first+"/"+(optionsOnly?"options-":"")+report.phase;
    if(optionsOnly)$("phase").textContent+=" · Dhan options only";
    $("sample").textContent="Starting capital ₹"+number(r.capital)+" · "+folds.length+
      " months · "+r.periods.All.sessions+" sessions · Undefined statistics appear as —";
    ["comparison","periods","ledger","folds","benchmarks"].forEach(k=>$(k).replaceChildren());
    const gaps=Object.entries(report.skipped[r.multiple]).map(([key,n])=>key+" "+n);
    $("skips").textContent=(optionsOnly?"Missing prices during a position trigger an exit at the next observed open of the same strike. ":"")+"Candidate skips · "+(gaps.join(" · ")||"None")+
      ". Verify coverage against the exchange calendar. Missing entire days cannot be detected from prices alone.";
    folds.forEach(f=>row("folds",[f.month,f.trained_through,f.futures,f.options,report.sessions[f.month]]));
    for(const a of report.results.filter(a=>a.account===r.account&&a.multiple===r.multiple)){
      const p=a.periods.All;
      row("benchmarks",[a.method,p.trades,p.net,p.drawdown,p.sharpe,p.costs]);
    }
    for(const [period,p] of Object.entries(r.periods).sort(([a],[b])=>a==="All"?-1:b==="All"?1:a.localeCompare(b))){
      const group=period.includes("-W")?"Weekly":period.includes("day")?"Expiry":"Monthly";
      if(period==="All"||group===$("group").value)
        row("periods",[period,p.sessions,p.trades,p.gross,p.costs,p.net,p.drawdown,p.sharpe,p.win_rate,p.profit_factor,p.expectancy]);
    }
    for(const a of results){
      const p=a.periods.All;
      row("comparison",[a.account,p.trades,p.net,p.drawdown,p.costs]);
    }
    for(const t of r.trades.slice().reverse())row("ledger",[t.date,t.category,t.expiry,t.strike||null,t.side,t.lot,t.predicted_net,
      t.entry_time+" · "+number(t.entry),t.exit_time+" · "+number(t.exit),t.reason,t.net]);
    if(!r.trades.length)row("ledger",["No trades"]);
  }
  async function run(phase) {
    if(!form.reportValidity())return;
    const body=Object.fromEntries(new FormData(form));
    if(phase==="final" && !confirm("Release the reserved three months once? This locks the window before reading final prices. A data error also consumes the release."))return;
    error();
    const controls=document.querySelectorAll("#ml-settings button,#ml-settings input,#options-study button");
    controls.forEach(el=>el.disabled=true);
    $("coverage").textContent="Processing monthly data…";
    try{
      report=phase.startsWith("options-")?await request("/api/ml/report/"+body.first+"/"+phase):
        phase==="saved"?await request("/api/ml/report/"+body.first+"/"+(released?"final":"walk")):
        await request("/api/ml/run",{method:"POST",headers:{"Content-Type":"application/json","X-CSRF-Token":$("lab").dataset.csrf},
          body:JSON.stringify({...body,phase,release:phase==="final"})});
      if(phase==="saved" || phase.startsWith("options-")){
        for(const [key,v] of Object.entries(report.receipt.config)){
          form.elements.namedItem(key).value=key.endsWith("_stop")?Number((v*100).toFixed(6)):v;
        }
      }
      render();
    }catch(e){$("report").hidden=true;await coverage();error(e.message);return;}
    finally{controls.forEach(el=>el.disabled=false);}
    await coverage();
  }
  first.onchange=coverage;
  form.oninput=()=>{$("report").hidden=true;};
  form.onsubmit=e=>{e.preventDefault();run("walk");};
  $("release").onclick=()=>run("final");
  $("saved").onclick=()=>run("saved");
  for(const phase of ["options-walk","options-final"])$(phase).onclick=()=>run(phase);
  $("report").onchange=render;
  coverage();
})();
