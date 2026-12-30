"""Run with python -m tests.guardsmoke from the repository root. Uses an isolated temporary directory."""
import tempfile,sys
from pathlib import Path
from unittest.mock import patch
from types import SimpleNamespace
from datetime import datetime
import phone,protection
with tempfile.TemporaryDirectory() as t, patch("requests.sessions.Session.request",side_effect=AssertionError("Offline test")):
    root=Path(t)
    site=phone.build(root,offline=True)
    c=site.test_client()
    login=("research",phone.secret(root,"phone.key"))
    assert c.get("/chart/source").status_code==401
    assert c.get("/chart/source",auth=login).status_code==200
    assert c.get("/chart",auth=login).status_code==200
    assert c.post("/risk/kill",auth=login).status_code==400
    assert c.post("/api/lab/live",auth=login).status_code==403
    assert c.post("/discipline/enforce",auth=login).status_code==403
    g=site.extensions["risk_guard"]
    p=g.oppo
    assert not p.state and not g.enabled
    g.clock=lambda:datetime(2026,12,28,11,0)
    token=SimpleNamespace(client_id="demo")
    g.tokens=SimpleNamespace(load=lambda:token)
    actions=[]
    class Fake:
        def __init__(self,t):self.flat=False;self.lock=False
        def positions(self):return int(not self.flat)
        def orders(self):return []
        def switch(self):return "ACTIVATE" if self.lock else "DEACTIVATE"
        def call(self,m,path):
            actions.append((m,path))
            if m=="DELETE":self.flat=True
            elif self.flat:self.lock=True
    p.factory=Fake
    p.sleep=lambda n:None
    p.set_limit(token,True,2500)
    for v in (-2499,-2500,-2501):
        p.sample(token,[dict(realizedProfit=v,netQty=1,unrealizedProfit=0)],g.clock(),p.state)
        if v==-2499:assert not actions
    assert actions==[("DELETE","/positions"),("POST","/killswitch?killSwitchStatus=ACTIVATE")]
    assert g.kill_switch=="ACTIVATE" and p.state["latched"]
    print("Offline checks passed. Authentication, entry block and simulated loss stop.",flush=True)
