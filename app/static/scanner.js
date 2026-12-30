(() => {
  "use strict";
  const $ = id => document.getElementById("sc-"+id);
  const esc = a => String(a ?? "").replace(/[<>&"']/g, c => "&#"+c.charCodeAt(0)+";");
  const price = n => n==null?"—":Number(n).toLocaleString("en-IN",{minimumFractionDigits:2,maximumFractionDigits:2});
  const stamp = s => new Date(s*1000).toISOString();
  const clock = s => stamp(s).slice(11,16);
  const day = s => stamp(s).slice(0,10);
  const time = s => s ? s.slice(11,19) : "—";
  const dir = e => e.side==="bull"?"Bullish":"Bearish";
  const link = e => "/chart?"+new URLSearchParams({scan:e.key,symbol:e.symbol,day:day(e.raid)});
  const field = (title,value) => `<div><small>${esc(title)}</small>${esc(value)}</div>`;
  const warn = msg => { $("error").hidden=!msg; $("error").textContent=msg; };
  const api = async(path,options={}) => {
    const abort=new AbortController(), timer=setTimeout(()=>abort.abort(),20000);
    try {
      const res=await fetch("/api/scanner"+path,{...options,cache:"no-store",signal:abort.signal});
      if(!res.ok) throw new Error(res.status===409?"Incomplete candles for this case.":res.status===404?"No saved data for this case.":"Could not load the scanner. Check your connection and reload.");
      return await res.json();
    } finally {clearTimeout(timer);}
  };
  function spark(values,positive) {
    if(!values || values.length<2) return "";
    const lo=Math.min(...values), span=Math.max(...values)-lo||1;
    const pts=values.map((v,i)=>`${2+156*i/(values.length-1)},${36-32*(v-lo)/span}`).join(" ");
    return `<svg class="spark ${positive?"bull":"bear"}" viewBox="0 0 160 40" preserveAspectRatio="none" aria-hidden="true"><polyline fill="none" stroke="currentColor" stroke-width="2" points="${pts}"/></svg>`;
  }
  function plot(rows,e={},cut=null,daily=false) {
    if(!rows.length)return '<p>No closed candles at this interval.</p>';
    const hi=Math.max(...rows.map(r=>r[2])),lo=Math.min(...rows.map(r=>r[3]));
    const dx=528/rows.length, x=i=>14+dx*(i+.5), y=p=>18+(hi-p)*186/(hi-lo||1);
    let html='<div class="plot"><svg viewBox="0 0 630 240" role="img" aria-label="Candles in IST. Hover to see OHLC.">';
    for(let i=0;i<=4;i++) {
      const v=lo+(hi-lo)*i/4;
      html+=`<path d="M10 ${y(v)} H544" stroke="var(--border-strong)" opacity=".62"/><text x="620" y="${y(v)+4}" text-anchor="end" font-size="12" fill="var(--muted)">${price(v)}</text>`;
    }
    if(e.bottom!=null){
      const l=rows.findIndex(r=>r[0]===e.shift);
      if(l>=0)html+=`<rect x="${x(l)}" y="${y(e.top)}" width="${544-x(l)}" height="${Math.max(2,y(e.bottom)-y(e.top))}" fill="var(--accent)" opacity=".18"/>`;
    }
    for(const [v,col] of [[e.stop,"--neg"],[e.level,"--warn"],[e.reference,"--accent"],[e.target,"--pos"]]){
      if(v>=lo && v<=hi)html+=`<path d="M10 ${y(v)} H544" stroke="var(${col})" stroke-dasharray="4 4"/>`;
    }
    rows.forEach(([t,o,h,l,c],i)=>{
      const X=x(i),color=c>=o?"var(--pos)":"var(--neg)";
      const label=t===e.raid?(e.route==="Old gap"?"O":"R"):t===e.shift?"S":t===e.confirmed-300?"G":t===e.touch?"T":"";
      if(cut && t>=cut && (!i||rows[i-1][0]<cut))html+=`<path d="M${X-dx/2} 8V210" stroke="var(--accent)" stroke-dasharray="4 3"/>`;
      html+=`<g fill="${color}"><title>${day(t)} ${clock(t)} · O ${price(o)} H ${price(h)} L ${price(l)} C ${price(c)}</title><rect x="${X-dx/2}" y="7" width="${dx}" height="199" fill="transparent"/><path d="M${X} ${y(h)}V${y(l)}" stroke="${color}" stroke-width="1.3"/><rect x="${X-dx*.32}" y="${y(Math.max(o,c))}" width="${dx*.64}" height="${Math.max(1.3,Math.abs(y(o)-y(c)))}"/></g>`;
      if(label)html+=`<text x="${X}" y="${y(h)-5}" text-anchor="middle" font-size="12" font-weight="bold" fill="var(--accent)">${label}</text>`;
      if(i%Math.ceil(rows.length/6)===0)html+=`<text x="${Math.max(23,X)}" text-anchor="middle" y="228" fill="var(--muted)" font-size="12">${daily?day(t).slice(5):clock(t)}</text>`;
    });
    return html+"</svg></div>";
  }
  function watch([s,v]) {
    const ok=v.state==="Live";
    return `<div class="instrument"><div class="ticker"><strong>${esc(s)}<small>${esc(v.exchange)}</small></strong>
      <span class="state ${ok?"active":v.error?"issue":""}">${esc(v.state)}</span></div>
      <div class="ticker"><div><span class="quote">${price(v.price)}</span>
      ${v.change!=null?`<span class="${v.change>=0?"bull":"bear"}">${v.change>=0?"+":""}${price(v.change)} pts</span>`:v.price==null?'<span class="quiet">No close yet</span>':""}</div>${spark(v.trend,v.change>=0)}</div>
      ${v.saved?`<p>Saved on OPPO · ${esc(v.last.slice(0,10))} · ${time(v.last)} IST</p>`:
        `<p>Last close ${time(v.last)} · Last scan ${time(v.checked)}${v.scanMs!=null?` · ${v.scanMs} ms`:""}</p>`}
      ${v.error?`<p class="issue">${esc(v.error)}${v.retryAt?" · Next retry "+time(v.retryAt)+" IST":""}</p>`:""}</div>`;
  }
  let data=null, selected="", detailStamp="", requestId=0, detailId=0, reviewId=0;
  const url=new URLSearchParams(location.search);
  let view=url.has("journal")?"journal":url.has("history")?"history":"today";
  let sample="sample1";
  function empty(title,desc){
    return `<div class="empty"><h2>${esc(title)}</h2><p>${esc(desc)}</p><button data-view="review" class="plain">Try a saved replay →</button></div>`;
  }
  const model = e => e.variant==="context"?"Context":"Ep 3";
  function rationale(e){
    if(e.variant!=="context")return "";
    const c=e.context;
    const checks=e.checks.map(([label,ok,text])=>`<li><b class="${ok==null?"quiet":ok?"bull":"bear"}">${ok==null?"Info":ok?"Pass":"Fail"}</b><strong>${esc(label)}</strong><span>${esc(text)}</span></li>`).join("");
    return `<h3>Context decision · ${esc(e.route)}</h3>
      <div class="metrics">${field("Bias",c.bias)}${field(c.drawType,price(c.draw))}${field("Session open",price(e.open))}
      ${e.reference!=null?field(e.basis,price(e.reference))+field("Block open",price(e.ob))+field("Gap formed",e.gapMinutes+"m · "+clock(e.gapAt))+
        field("Boundary distance",price(e.risk)+" pts")+field("Room to target",e.rr.toFixed(2)+"R")+field("Study risk factor",e.riskFactor+"×"):""}</div>
      ${e.ob!=null?`<p>Block range · ${price(e.obLow)} – ${price(e.obHigh)} · midpoint ${price(e.obMid)}</p>`:""}
      ${c.note?`<p>Plan · ${esc(c.note)}</p>`:""}<ul class="ticks gates">${checks}</ul>
      ${e.touchMinute?`<p>Touch minute closed at ${clock(e.touchMinute)} IST</p>`:""}`;
  }
  function contextPanel(){
    const symbols=Array.from($("symbol").options).slice(1).map(o=>o.value).filter(s=>!$("symbol").value||s===$("symbol").value);
    const confirmed=data.events.filter(e=>symbols.includes(e.symbol)&&e.confirmed);
    const n=confirmed.filter(e=>e.variant==="context").length;
    const any=symbols.some(s=>data.context?.[s]);
    $("compare").textContent=data.day+" · Confirmations by index selection · Context "+(any?n:"—")+" / Episode 3 "+(confirmed.length-n);
    $("context").hidden=$("model").value==="ep3";
    if($("context").hidden)return;
    const html=symbols.map(s=>{
      const c=data.context?.[s],msg=data.contextStatus?.[s];
      const head=`<div class="row-top"><strong>${s}</strong><small class="quiet">${c?clock(c.asof)+" IST":"—"}</small></div>`;
      if(!c)return `<article>${head}<p>${esc(msg||"No Context record for this session")}</p></article>`;
      const levels=c.imbalances.map(a=>esc(a.name)+" "+esc(a.side)+" · "+price(a.lo)+" – "+price(a.hi)).join("<br>");
      return `<article>${head}
        <div><b class="${c.bias==="Bullish"?"bull":c.bias==="Bearish"?"bear":"quiet"}">${esc(c.bias)}</b> · ${esc(c.drawType)} ${c.draw?price(c.draw):""}${c.drawHit?" · reached":""}</div>
        <p>${esc(c.state)}${msg?" · "+esc(msg):""}</p>
        <details data-sym="${s}"><summary>Weekly and daily evidence</summary>
        <p>Week · ${esc(c.weekly)} · ${esc(c.weeklyReason)}<br>Day · ${esc(c.daily)} · ${esc(c.dailyReason)}<br>${esc(c.reason)} · ${esc(c.source)}</p>
        <p>Previous week · ${price(c.weekLow)} – ${price(c.weekHigh)}<br>Previous day · ${price(c.dayLow)} – ${price(c.dayHigh)}<br>Prior close · ${price(c.priorClose)}</p>
        ${levels?"<p>"+levels+"</p>":""}
        <p>Events · ${esc(c.calendar)}<br>${esc(c.news.join(" · ")||"No events listed")}<br>Stopped examples · ${c.losses}</p>
        ${c.note?"<p>Plan · "+esc(c.note)+"</p>":""}</details></article>`;
    }).join("");
    const panel=$("context");
    if(panel.dataset.last!==html){
      const opened=new Set(Array.from(panel.querySelectorAll("details[open]"),n=>n.dataset.sym));
      panel.innerHTML=html;panel.dataset.last=html;
      panel.querySelectorAll("details").forEach(n=>n.open=opened.has(n.dataset.sym));
    }
  }
  let planSeq=0;
  function setDraw(){
    $("draw").disabled=!["bull","bear"].includes($("bias").value);
    if($("draw").disabled)$("draw").value="";
  }
  async function prepare(save=false){
    const seq=++planSeq;
    const date=$("date").value,symbol=$("index").value;
    const target=$("result");
    $("planned").disabled=true;
    if(!date){target.textContent="Select a session.";return;}
    const opts={};
    if(save){
      const times=$("times").value.split(",").map(t=>t.trim()).filter(Boolean);
      if(times.length>16||times.some(t=>!/^([01]\d|2[0-3]):[0-5]\d$/.test(t))){
        target.textContent="Use up to 16 times in HH:MM format.";$("planned").disabled=false;return;
      }
      opts.method="POST";
      opts.headers={"Content-Type":"application/json","X-CSRF-Token":document.querySelector('meta[name="scanner-csrf"]').content};
      opts.body=JSON.stringify({bias:$("bias").value,draw:$("draw").value?Number($("draw").value):null,times,note:$("note").value,reviewed:$("reviewed").checked});
    }
    target.textContent=save?"Saving…":"Loading…";
    try{
      const {plan,locked}=await api("/plan?"+new URLSearchParams({day:date,symbol}),opts);
      if(planSeq!==seq)return;
      $("bias").value=plan.bias;$("draw").value=plan.draw??"";$("note").value=plan.note;
      $("times").value=plan.times.join(", ");$("reviewed").checked=plan.reviewed;
      $("planned").disabled=locked;setDraw();
      target.textContent=locked?"Locked for this session.":save?"Saved for "+symbol+" · "+date:"Scheduled events are limited to the bundled calendar and your additions.";
    }catch(err){
      if(planSeq===seq){
        target.textContent=save?"Could not save. Check the date, lock time and inputs.":"Plan unavailable. Check the scanner connection.";
        if(save)$("planned").disabled=false;
      }
    }
  }
  function initPlan(){
    if($("date").value)return;
    const t=new Date(data.today+"T00:00:00Z");
    const step=()=>t.setUTCDate(t.getUTCDate()+1);
    $("date").max=new Date(t.getTime()+31*86400000).toISOString().slice(0,10);
    if(data.now.slice(11,16)>="09:15")step();
    while([0,6].includes(t.getUTCDay()))step();
    $("date").value=t.toISOString().slice(0,10);
    if($("prep").open)prepare();
  }
  $("prep").ontoggle=()=>{if($("prep").open&&$("date").value)prepare();};
  $("plan").onsubmit=ev=>{ev.preventDefault();prepare(true);};
  $("date").onchange=$("index").onchange=()=>prepare();
  $("bias").onchange=setDraw;

  function render(){
    if(!data||!(view==="today"||view==="history"))return;
    initPlan();
    contextPanel();
    const events=data.events.filter(e=>
      (!$("model").value||(e.variant||"ep3")===$("model").value)&&
      (!$("symbol").value||e.symbol===$("symbol").value)&&(!$("side").value||e.side===$("side").value)&&
      (!$("stage").value||($("stage").value==="matches"?e.confirmed:e.stage===$("stage").value))
    ).sort((a,b)=>b.at-a.at || Number(!!b.confirmed)-Number(!!a.confirmed));
    const pick=events.find(e=>e.key===selected)||events.find(e=>e.confirmed && e.stage!=="Ended")||events[0];
    selected=pick?.key||"";
    const alerts=events.filter(e=>e.notified).length;
    $("count").textContent=events.filter(e=>e.confirmed).length+" confirmed · "+alerts+(alerts===1?" live alert":" live alerts");
    $("total").textContent=events.length+(events.length===1?" case":" cases");
    const html=events.map(e=>`<button class="item" data-key="${esc(e.key)}" aria-pressed="${selected===e.key}">
      <span class="row-top"><span><b>${esc(e.symbol)}</b><small class="quiet"> · ${model(e)} · </small><span class="${e.side}">${dir(e)}</span></span>
      <time>${clock(e.at+300)}</time></span>
      <span class="row-top" style="margin-top:8px"><span class="chip ${e.stage==="Confirmed"?"active":""}">${esc(e.stage)}</span>
      <span class="quiet">${esc(e.pool)} · ${price(e.level)}</span></span>
      <p>${esc(e.reason)}</p></button>`).join("");
    if(!pick){
      ++detailId;detailStamp="";
      $("rows").innerHTML=empty(data.events.length?"No matching cases":"No recorded cases",data.events.length?"Change your filters.":"Watch the instrument status for data availability.");
      if($("model").value==="context"){
        $("focus").innerHTML=`<div class="empty"><div class="eyebrow">Context · 5m</div><h2>What confirms a setup?</h2>
          <p>Start with a daily bias and an open objective. Look for a raid or an old gap test, a decisive swing close, then a fresh imbalance on the correct half of the move with at least 1R available.</p>
          <p>Local windows run from 09:30 to 11:30 and 13:30 to 15:00 IST. A return to the reference is recorded separately.</p></div>`;
        return;
      }
      $("focus").innerHTML=`<div class="empty"><div class="eyebrow">${esc(data.model)}</div><h2>What confirms a setup?</h2>
        <p>Price takes a resting level, crosses the opposing swing, then leaves a three-candle gap. The app checks the target and waits for candle three to close.</p>
        <p>Only fresh confirmations trigger alerts. A paused feed cannot confirm a new setup.</p></div>`;
      return;
    }
    if($("rows").dataset.last!==html||!$("rows").querySelector(".item")){
      $("rows").innerHTML=html;$("rows").dataset.last=html;
    }
    const sig=[selected,pick.at,data.status[pick.symbol]?.last,view].join("|");
    if(sig!==detailStamp){detailStamp=sig;detail(pick);}
  }
  async function detail(pick){
    const id=++detailId;
    $("focus").innerHTML='<div class="empty">Loading recorded candles…</div>';
    try{
      const {event:e,candles}=await api("/"+pick.key+"/detail");
      if(id!==detailId)return;
      const i=candles.findIndex(r=>r[0]===e.raid);
      const rows=candles.slice(Math.max(0,i-17),Math.max(i+27,candles.findIndex(r=>r[0]===e.at)+6));
      const timeline=e.trail.map(r=>`<li><time>${clock(r.at+300)}</time><b>${esc(r.stage)}</b><span>${esc(r.reason)}</span></li>`).join("");
      $("focus").innerHTML=`<div class="sc-bar"><div><div class="eyebrow">${esc(e.model)}</div><h2>${esc(e.symbol)} · ${dir(e)} · ${day(e.raid)}</h2></div><a href="${esc(link(e))}">ICT chart ↗</a></div>
      <div class="pad"><p>${e.route==="Old gap"?"O · old gap test":"R · raid"} &nbsp; S · shift &nbsp; G · confirmation &nbsp; T · touch</p>${plot(rows,e)}
      <div class="metrics">${field(e.pool+" level",price(e.level))}${field("Opposing swing",price(e.swingPrice))}${field("Gap",e.bottom?price(e.bottom)+" – "+price(e.top):"—")}
      ${e.confirmed?field("Reference",price(e.reference))+(e.variant==="context"?field("Stop boundary",price(e.stop)):field("Invalidating close", (e.side==="bull"?"Below ":"Above ")+price(e.extreme)))+field("First target",price(e.target)):""}</div>
      <ul class="ticks">${timeline}</ul>${rationale(e)}
      <p>${e.notified?"Alert recorded at "+time(e.notified)+" IST":e.confirmed?"Recorded as history · no live notification":"No confirmation alert"}</p>
      <div class="actions">${e.confirmed||e.stage==="Ended"?`<button class="primary" data-review="${esc(e.key)}">Review this setup</button>`:""}
      <a href="/chart?symbol=${e.symbol}">Latest chart ↗</a></div></div>`;
    }catch(e){if(id===detailId){detailStamp="";$("focus").textContent=e.message;}}
  }
  async function refresh(){
    const id=++requestId;
    try{
      const date=view==="history" ? $("day").value : "";
      let d=await api("?day="+date);
      if(id!==requestId)return;
      const choices=[...new Set([d.today,...d.days])];
      $("day").innerHTML=choices.map(x=>`<option>${x}</option>`).join("");
      $("day").value=d.day;
      if(view==="history"&&!date&&d.days.length && d.day!==d.days[0]){
        $("day").value=d.days[0];return refresh();
      }
      data=d;
      $("timing").textContent=d.day+" · "+(d.timing.map(t=>t.symbol+"  "+t.within+"/"+t.samples+
        " scans within 15 s · average data arrival "+t.arrival+" s after close · slowest scan "+t.worst+
        " ms"+(t.peak?" · app peak "+t.peak+" MB":"")).join(" / ")||"Waiting for uninterrupted live scans. Startup and catch-up are excluded.");
      $("asof").textContent="OPPO · "+d.now.slice(0,10)+" · "+time(d.now)+" IST";
      $("watch").innerHTML=Array.from($("symbol").options).slice(1)
        .map(o=>watch([o.value,d.status[o.value]])).join("");
      if(view==="today"||view==="history")warn("");
      render();
    }catch(e){
      if(id!==requestId)return;
      $("asof").textContent="Disconnected";
      $("watch").querySelectorAll(".state").forEach(n=>{n.textContent="Offline";n.className="state issue";});
      warn("OPPO unreachable · the last readings are stale. Reconnecting…");
    }
  }
  async function study(reveal=false,options){
    const id=++reviewId;
    const f=$("form");
    warn("");
    if(!options && !reveal){f.reset();$("study").textContent="Opening saved candles…";$("answer").hidden=true;f.hidden=true;}
    try{
      const r=await api("/"+sample+"/review"+(reveal?"?reveal=1":""),options);
      if(id!==reviewId)return;
      const e=r.case,c=r.comparison;
      const bars=r.after?r.candles.slice(-28).concat(r.after):r.candles;
      $("study").innerHTML=`<div class="eyebrow">${esc(r.symbol)} · ${day(r.cut)} · ${clock(r.cut)} IST</div>
        ${r.daily?"<h3>Daily context · before this session</h3>"+plot(r.daily,{},null,true):""}
        <h3>15m context · completed candles</h3>${plot(r.context)}
        <h3>5m · ${r.after?"dashed line at original cutoff":"frozen at cutoff"}</h3>${plot(bars,e,r.cut)}
        ${r.after&&!r.after.length?"<p>No later closed candles saved for this session.</p>":""}
        ${c?"<h3>2m comparison · through cutoff</h3>"+plot(c.detail):""}`;
      f.hidden=!!r.saved;
      $("answer").hidden=!r.saved;
      if(!r.saved)return;
      const note=r.saved;
      $("answer").innerHTML=`<div class="eyebrow">YOUR REVIEW · SAVED</div><h2>${esc(note.verdict)}</h2><p>${esc(note.reason)}</p>
        <details><summary>Your evidence</summary>${Object.entries(note.marks).map(([key,val])=>`<p>${esc(key)} · ${esc(val)}</p>`).join("")}</details>
        <h3>${esc(e.model)}</h3><h2>${e.confirmed?"Confirmed":"No setup"} · ${dir(e)}</h2>
        <p>${esc(e.reason)} · ${esc(e.pool)} ${price(e.level)}</p>
        ${e.shift?`<p>Close beyond swing · ${e.closeBeyond?"Yes":"No"}<br>App displacement filter · ${e.displacement?"Passed":"Did not pass"}</p>`:""}
        ${rationale(e)}<p>${esc(r.lesson)}</p><h3>Episode 3 comparison · 2m</h3>
        <p>${c.agrees?"Same outcome":"Different outcome"} on 2m for the same direction and trigger window. ${c.matches.length?"Confirmed at "+c.matches.map(clock).join(", ")+" IST.":"No 2m confirmation."} The 15m context is shown for review.</p>
        <p>Ep 3 · slides 4, 8, 48. The scanner adapts these intervals and filters for Indian indices.</p>
        <div class="actions">${r.after?"":'<button class="primary" id="sc-reveal">Reveal later candles</button>'}<a href="${esc(link(e))}">ICT chart ↗</a></div>`;
      if($("reveal"))$("reveal").onclick=()=>study(true);
    }catch(e){if(id===reviewId)warn(e.message);}
  }
  async function journal(){
    try{
      const j=await api("/journal");
      $("journal").innerHTML=j.entries.map(n=>`<article class="sc-pane pad"><div class="row-top"><h2>${n.key.startsWith("c1-")?"Context":"Ep 3"} · ${esc(n.symbol)} · ${day(n.cut)} ${clock(n.cut)} · ${esc(n.verdict)}</h2><button data-review="${esc(n.key)}">Open review</button></div><p>${esc(n.reason)}</p></article>`).join("")||empty("No saved reviews","Complete a blind replay to save your first assessment.");
    }catch(e){warn(e.message);}
  }
  function switchView(v,key){
    view=v;warn("");++reviewId;
    document.querySelectorAll(".sc-tabs button").forEach(b=>b.setAttribute("aria-pressed",String(b.dataset.view===v)));
    $("list").hidden=v!=="today"&&v!=="history";
    $("day").hidden=v!=="history";
    $("review").hidden=v!=="review";$("journal").hidden=v!=="journal";
    if(v==="review"){
      sample=key||$("sample").value||"sample1";
      $("sample").querySelector("[data-live]")?.remove();
      if(!sample.startsWith("sample")){
        const o=new Option("Recorded case",sample);o.dataset.live="1";$("sample").add(o);
      }
      $("sample").value=sample;study();
    } else if(v==="journal")journal();
    else {selected="";detailStamp="";if(v==="history")$("day").value="";}
    refresh();
  }
  $("sample").onchange=()=>{sample=$("sample").value;study();};
  $("day").onchange=()=>{selected="";refresh();};
  ["symbol","stage","side","model"].forEach(k=>$(k).onchange=render);
  document.getElementById("sc").addEventListener("click",ev=>{
    const b=ev.target.closest("button");if(!b)return;
    if(b.dataset.view)switchView(b.dataset.view);
    if(b.dataset.key){selected=b.dataset.key;render();if(innerWidth<841)$("focus").scrollIntoView({block:"start"});}
    if(b.dataset.review)switchView("review",b.dataset.review);
  });
  $("form").onsubmit=async ev=>{
    ev.preventDefault();
    const d=Object.fromEntries(new FormData(ev.target));
    const {verdict,reason,...marks}=d;
    if(!reason.trim()){warn("Add a reason first.");return;}
    const b=ev.target.querySelector("button");b.disabled=true;
    await study(false,{method:"POST",headers:{"Content-Type":"application/json","X-CSRF-Token":document.querySelector('meta[name="scanner-csrf"]').content},body:JSON.stringify({verdict,reason,marks})});
    b.disabled=false;
  };
  switchView(view);
  setInterval(()=>{if(!document.hidden)refresh();},8000);
  document.addEventListener("visibilitychange",()=>{if(!document.hidden)refresh();});
})();
