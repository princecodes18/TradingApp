"""Dhan safety controls for the OPPO. Explicit, daily opt-in. No order entry."""
import json, os, re, time, secrets
from decimal import Decimal, InvalidOperation
from pathlib import Path
import requests
from flask import abort, request, redirect, flash, session
from app.dhan.client import DhanAPIError
from app.dhan.risk import DhanRiskClient
from app.risk_guard import MIN_LIMIT, MAX_LIMIT, WATCH_FROM, WATCH_TO

class Stop(Exception):
    pass

def rows(payload):
    if isinstance(payload,dict):
        payload=payload.get("data")
    if not isinstance(payload,list) or not all(isinstance(p,dict) for p in payload):
        raise Stop("Unrecognized Dhan response. Verify your account in Dhan.")
    return payload

def number(x):
    if x is None or isinstance(x,bool): raise Stop("Missing position data. Check Dhan.")
    try: n=Decimal(str(x))
    except (InvalidOperation,ValueError): raise Stop("Invalid position data. Check Dhan.") from None
    if not n.is_finite(): raise Stop("Non-finite position data. Check Dhan.")
    return n

def exposure(positions, account, *, pnl=False):
    count, total=0,Decimal(0)
    for p in rows(positions):
        if str(p.get("dhanClientId",account))!=account: raise Stop("Dhan account mismatch.")
        q=number(p.get("netQty"))
        if q!=int(q): raise Stop("Invalid position quantity.")
        if q: count+=1
        if pnl: total+=number(p.get("realizedProfit"))+number(p.get("unrealizedProfit"))
    return count,total

def pending(orders,account):
    active=[]
    for item in rows(orders):
        if str(item.get("dhanClientId",account))!=account: raise Stop("Order account mismatch.")
        state=str(item.get("orderStatus","")).upper()
        if state in {"TRADED","REJECTED","CANCELLED","CANCELED","EXPIRED"}: continue
        if state not in {"TRANSIT","PENDING","PART_TRADED","TRIGGERED","CONFIRM","OPEN","TRIGGER_PENDING"}:
            raise Stop("Unrecognized order state. Check orders in Dhan.")
        oid=str(item.get("orderId",""))
        if not re.fullmatch("[0-9]{1,40}",oid): raise Stop("Cannot validate order ID. Check Dhan.")
        active.append(oid)
    return active

def switch_state(value):
    text=" ".join(str(value or "").strip().upper().rstrip(".!").split())
    for prefix in ("","KILL SWITCH ","KILL SWITCH IS ","KILL SWITCH HAS BEEN ","KILL SWITCH IS ALREADY ","KILL SWITCH HAS BEEN ALREADY ","KILL SWITCH HAS BEEN SUCCESSFULLY ","KILL SWITCH SUCCESSFULLY "):
        if text in {prefix+"DEACTIVATE",prefix+"DEACTIVATED",prefix+"INACTIVE"}: return "DEACTIVATE"
        if text in {prefix+"ACTIVATE",prefix+"ACTIVATED",prefix+"ACTIVE"}: return "ACTIVATE"
    return None

class Observer(DhanRiskClient):
    def _send(self, method,path,body=None):
        if method!="GET": raise DhanAPIError("Blocked legacy risk action.")
        return super()._send(method,path,body)
    def get_positions(self):
        try:
            result=rows(self._get("/positions"))
            exposure(result,str(self.client_id),pnl=True)
            return result
        except Stop as exc:
            raise DhanAPIError(str(exc)) from None
    def kill_switch_status(self):
        raw=self._send("GET","/killswitch")
        return switch_state(raw.get("killSwitchStatus")) if isinstance(raw,dict) else None

class ExitOnly:
    """The only live mutations are broker exit-all, cancel residual orders and ACTIVATE."""
    def __init__(self,credentials):
        self.account=str(credentials.client_id)
        self.headers={"access-token":credentials.access_token,"client-id":self.account,
                      "Accept":"application/json","Content-Type":"application/json"}
    def call(self,method,path):
        if (method,path) not in {("GET","/positions"),("GET","/orders"),("GET","/killswitch"),
                                    ("DELETE","/positions"),("POST","/killswitch?killSwitchStatus=ACTIVATE")}:
            if method!="DELETE" or not re.fullmatch("/orders/[0-9]{1,40}",path):
                raise Stop("Unsupported Dhan action blocked.")
        try:
            r=requests.request(method,"https://api.dhan.co/v2"+path,headers=self.headers,
                               json={} if method=="POST" else None,timeout=(4,9),allow_redirects=False)
        except requests.RequestException:
            raise Stop("Dhan request timed out or failed. Outcome uncertain. Check Dhan now.") from None
        try: body=r.json()
        except ValueError: body=None
        details=body if isinstance(body,dict) else {}
        if (not 200<=r.status_code<300 or details.get("errorCode") or details.get("errorType") or
            str(details.get("status","")).lower() in {"failure","failed","error"}):
            code=str(details.get("errorCode",""))
            note=code if re.fullmatch(r"DH-\d+",code) else "HTTP "+str(r.status_code)
            if "invalid ip" in str(details).lower(): note+=" - public IP rejected"
            raise Stop("Dhan rejected a request ("+note+"). Check orders, positions and switch directly in Dhan.")
        return body
    def switch(self):
        payload=self.call("GET","/killswitch")
        return switch_state(payload.get("killSwitchStatus")) if isinstance(payload,dict) else None
    def positions(self):
        return exposure(self.call("GET","/positions"), self.account)[0]
    def orders(self):
        return pending(self.call("GET","/orders"),self.account)

class Safety:
    def __init__(self,guard,factory=ExitOnly,sleep=time.sleep):
        self.g=guard
        self.factory=factory
        self.sleep=sleep
        self.file=Path(guard.dir)/"oppo-loss.json"
        self.message=""
        self.last_sample=None
        self.state={}
        self.last_attempt=None
        if self.file.exists():
            try:
                saved=json.loads(self.file.read_text())
                if (isinstance(saved,dict) and saved.get("on") is True and
                    type(saved["limit"]) is int and MIN_LIMIT<=saved["limit"]<=MAX_LIMIT and
                    isinstance(saved["account"],str) and saved["date"]==self.today()):
                    self.state=saved
                    self.g.loss_limit=saved["limit"]
                    if saved.get("latched"): self.message="Stop already triggered. Verify the actual account in Dhan."
            except (OSError,ValueError,KeyError,TypeError):
                self.message="Could not load the OPPO protection setting. Check it before trading."

    def today(self): return self.g.clock().date().isoformat()

    def save(self,s):
        tmp=self.file.with_suffix(".new")
        with tmp.open("w",encoding="utf8") as f:
            json.dump(s,f); f.flush(); os.fsync(f.fileno())
        os.replace(tmp,self.file)
        self.state=s

    def bound(self,client_id):
        s=self.state
        return bool(s.get("on") and s.get("account")==str(client_id) and s.get("date")==self.today())

    def status(self):
        t=self.g.tokens.load()
        armed=bool(t and self.bound(t.client_id))
        now=self.g.clock()
        active=now.weekday()<5 and WATCH_FROM<=now.time()<=WATCH_TO
        fresh=bool(self.last_sample is not None and 0<=time.monotonic()-self.last_sample<=18)
        if not t: mode="Signed out"
        elif not armed: mode="Off"
        elif self.state.get("latched"): mode="Triggered • verify Dhan"
        elif not active: mode="Outside watch hours"
        elif not fresh or not self.g.running or self.g.error: mode="Waiting for fresh P&L"
        else: mode="Watching today"
        note=self.message if not self.state or armed else "Protection is off for this account or date."
        return dict(oppo_state=mode,oppo_note=note,oppo_armed=armed,
                    oppo_ok=mode=="Watching today",oppo_limit=self.state.get("limit") if armed else None)

    def set_limit(self,t,enabled,limit):
        if not self.g.busy.acquire(False): raise Stop("An exit is running. Check Dhan.")
        try:
            if enabled:
                if not MIN_LIMIT<=limit<=MAX_LIMIT: raise Stop("Use a loss limit between Rs 500 and Rs 100,000.")
                if self.bound(t.client_id) and self.state.get("latched"): raise Stop("Already triggered. Check Dhan directly.")
                self.save({"date":self.today(),"account":str(t.client_id),"on":True,"limit":limit,"latched":False})
                self.g.loss_limit=limit
            else:
                self.save({})
            self.message="OPPO limit saved for today. Verify the watching status." if enabled else "OPPO monitor off. Existing Dhan settings are unchanged."
            self.last_sample=None
            self.g._event("info",self.message)
        finally: self.g.busy.release()

    def sample(self,client,positions,now,expected):
        if expected is not self.state or not self.bound(client.client_id) or expected.get("latched"): return
        observed=self.g.clock()
        if now.weekday()>=5 or not WATCH_FROM<=now.time()<=WATCH_TO or not WATCH_FROM<=observed.time()<=WATCH_TO:return
        if not 0<=(observed-now).total_seconds()<=15:
            self.last_sample=None
            self.message="Old P&L response ignored. Waiting for a fresh poll."
            return
        if self.message.startswith("Old P&L"):self.message=""
        _,pnl=exposure(positions,str(client.client_id),pnl=True)
        self.last_sample=time.monotonic()
        if pnl<=-expected["limit"]:
            self.fire(str(client.client_id),automatic=True,expected=expected)

    def fire(self,account,automatic=False,expected=None):
        if not self.g.busy.acquire(False): return False
        try:
            current=self.g.tokens.load()
            if not current or str(current.client_id)!=account: raise Stop("Session changed. Check Dhan directly.")
            if automatic and (self.state is not expected or not self.bound(account) or self.state.get("latched")): return False
            if self.last_attempt is not None and time.monotonic()-self.last_attempt<20:
                self.message="Previous stop is recent. Check Dhan before repeating."
                return False
            self.last_attempt=time.monotonic()
            if self.bound(account):
                self.save({**self.state,"latched":True})
            self.message="Loss limit reached." if automatic else "Manual stop confirmed."
            self.g._event("kill",self.message)
            self.g.step="checking open positions"
            b=self.factory(current)
            # A single native Exit All request avoids submitting offsetting buy/sell orders twice.
            if b.positions():
                self.g.step="requesting Exit All from Dhan"
                b.call("DELETE","/positions")
                self.g.step="waiting for positions to close"
                for _ in range(15):
                    self.sleep(1)
                    if b.positions()==0: break
                else: raise Stop("Positions remain open. Check fills and handle remaining exposure in Dhan now.")
            self.g.step="checking remaining orders"
            # Only cancel remaining live day orders after positions are flat.
            for oid in b.orders():
                if b.positions(): raise Stop("Position changed during the stop. Check Dhan now.")
                b.call("DELETE","/orders/"+oid)
            for _ in range(6):
                if not b.orders(): break
                self.sleep(1)
            else: raise Stop("Pending orders remain. Review Dhan now.")
            if b.positions() or b.orders(): raise Stop("Account no longer flat. Check Dhan now.")
            self.g.step="verifying trading lock"
            flag=b.switch()
            if flag!="ACTIVATE":
                b.call("POST","/killswitch?killSwitchStatus=ACTIVATE")
                for _ in range(4):
                    flag=b.switch()
                    if flag=="ACTIVATE":break
                    self.sleep(1)
            self.g.kill_switch=flag
            if flag!="ACTIVATE" or b.positions() or b.orders():
                raise Stop("Dhan did not confirm both a flat account and active kill switch. Check Dhan now.")
            self.g.pending_orders=0
            self.message="Dhan confirmed the kill switch and no open positions or pending orders at "+self.g.clock().strftime("%H:%M:%S")+" IST."
            self.g._event("kill",self.message)
            return True
        except Exception as exc:
            if self.bound(account): self.state={**self.state,"latched":True}
            why=str(exc) if isinstance(exc,Stop) else "Unexpected broker or storage error."
            self.message="STOP NOT VERIFIED. "+why+" Check Dhan now. No automatic repeat."
            self.g._event("error",self.message)
            return False
        finally:
            self.g.step=""
            self.g.busy.release()

def attach(site,guard):
    from itsdangerous import URLSafeTimedSerializer,BadData
    signer=URLSafeTimedSerializer(site.secret_key,salt="oppo-risk-v1")
    p=Safety(guard)
    site.extensions["oppo_protection"]=p
    guard.oppo=p
    def form_id(t):
        return [str(t.client_id),p.today(),session.setdefault("oppo_nonce",secrets.token_hex(16))]
    def ticket():
        t=guard.tokens.load()
        return signer.dumps(form_id(t)) if t else ""
    site.jinja_env.globals.update(oppo_ticket=ticket,oppo_status=p.status)
    def verify():
        t=guard.tokens.load()
        try: data=signer.loads(request.form.get("ticket",""),max_age=12*3600)
        except BadData: abort(400,"Reload the dashboard before confirming.")
        if not t or data!=form_id(t) or not guard.running: abort(409,"Refresh the dashboard and check your Dhan login.")
        session.pop("oppo_nonce",None)
        return t
    def settings():
        t=verify()
        try:
            enable=request.form.get("enabled")=="on"
            val=request.form.get("loss_limit","")
            if enable and not re.fullmatch(r"[0-9]{1,6}",val): raise Stop("Enter the limit as whole rupees.")
            if request.form.get("approve")!="yes":raise Stop("Confirm the change first.")
            p.set_limit(t,enable,int(val) if enable else 0)
            flash(p.message,"info")
        except (Stop,OSError) as e: flash(str(e) if isinstance(e,Stop) else "Setting not saved. Check phone storage.","error")
        return redirect("/#risk",303)
    def kill():
        t=verify()
        if request.form.get("confirm")!="yes" or request.form.get("exit_now")!="yes": abort(400,"Explicit confirmation required.")
        ok=p.fire(str(t.client_id))
        flash(p.message if not guard.busy.locked() else "Another stop is running. Check Dhan.","success" if ok else "error")
        return redirect("/#risk",303)
    site.view_functions["risk.risk_settings"]=settings
    site.view_functions["risk.risk_kill"]=kill
    site.view_functions["risk.risk_status"]=lambda:{**guard.snapshot(),**p.status(),"net":None}
