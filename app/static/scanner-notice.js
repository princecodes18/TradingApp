(() => {
  "use strict";
  if(window.self!==window.top)return;
  let busy=false;
  const seen={};
  async function check() {
    if(busy || document.hidden)return;
    busy=true;
    try {
      const response=await fetch("/api/scanner/alerts",{cache:"no-store"});
      if(!response.ok)return;
      const list=await response.json();
      for(const item of list) {
        const ctx=item.variant==="context", key=ctx?"ict-seen-ctx1":"ict-seen-v1";
        let last=seen[key]||0;
        try { last=Math.max(last,Number(localStorage.getItem(key))||0); } catch {}
        if(item.id<=last)continue;
        seen[key]=last=item.id;
        try { localStorage.setItem(key,String(last)); } catch {}
        let tray=document.getElementById("ict-toasts");
        if(!tray) {
          tray=document.createElement("aside");
          tray.id="ict-toasts";tray.setAttribute("role","status");
          tray.style.cssText="position:fixed;bottom:16px;right:16px;z-index:1000;max-width:min(340px,90vw);display:grid;gap:6px";
          document.body.append(tray);
        }
        const a=document.createElement("a");
        a.href="/chart?"+new URLSearchParams({scan:item.key,symbol:item.symbol,day:item.alert.slice(0,10)});
        a.style.cssText="font:14px/1.5 system-ui;padding:14px;border-radius:10px;background:#302249;color:#fff;border:1px solid #c6aaf6;box-shadow:0 4px 24px #0003";
        a.textContent=item.symbol+" · "+(item.side==="bull"?"Bullish":"Bearish")+(ctx?" Context":" Ep3")+" confirmed · "+new Date(item.confirmed*1000).toISOString().slice(11,16)+" IST · Review chart ↗";
        tray.append(a);setTimeout(()=>a.remove(),16000);
      }
    } catch {} finally { busy=false; }
  }
  check();setInterval(check,5000);document.addEventListener("visibilitychange",check);
})();
