"""End-to-end checks for the public preview and the clean phone package."""
import hashlib
import io
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import demo
import phone
import scanner
import oppo_charts
from tools.build_phone import build, ROOT


class Portfolio(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        for module,name in ((scanner,"ist_now"),(scanner,"practice"),(scanner,"EXAMPLES"),(oppo_charts,"ist_now")):
            cls.addClassCleanup(setattr,module,name,getattr(module,name))
        offline = patch("requests.sessions.Session.request",side_effect=AssertionError("Network access"))
        cls.network = offline.start()
        cls.addClassCleanup(offline.stop)
        state = Path(temp.name)
        cls.site = demo.create_demo(state)
        cls.site.testing = True
        cls.login = ("research",phone.secret(state,"phone.key"))

    def setUp(self):
        self.c = self.site.test_client()

    def get(self,url):
        return self.c.get(url,auth=self.login)

    def test_preview(self):
        self.assertEqual(self.c.get("/scanner").status_code,401)
        self.assertEqual(self.c.get("/scanner",auth=self.login,environ_overrides={"REMOTE_ADDR":"192.0.2.1"}).status_code,403)
        self.assertIn(b"OFFLINE DEMO",self.get("/scanner").data)
        self.assertEqual(self.get("/api/feed/status").get_json()["state"],"off")
        self.assertFalse(self.get("/api/scanner/alerts").get_json())
        for route in ["/api/positions","/api/risk/status","/api/market/context"]:
            self.assertEqual(self.get(route).status_code,403)
        with self.c.session_transaction() as session:
            csrf=session["_csrf"]
        for url in ["/chart/source","/risk/kill","/risk/settings","/login","/api/lab/live","/discipline/enforce"]:
            r=self.c.post(url,auth=self.login,headers={"X-CSRF-Token":csrf})
            self.assertEqual(r.status_code,403,url)
        self.network.assert_not_called()

    def test_cases(self):
        d=self.get("/api/scanner").get_json()
        self.assertEqual(len(d["context"]),3)
        self.assertTrue(any(e["key"].startswith("e1-") for e in d["events"]))
        results={e["symbol"]:e for e in d["events"] if e.get("variant")=="context" and e.get("confirmed")}
        self.assertEqual(results["NIFTY"]["reason"],"Target reached after touch")
        self.assertEqual(results["BANKNIFTY"]["reason"],"Boundary reached")
        self.assertNotIn("SENSEX",results)
        for e in results.values():
            base="/api/scanner/"+e["key"]
            trail=self.get(base+"/detail").get_json()["event"]["trail"]
            self.assertIn("Confirmed",[stage["stage"] for stage in trail])
            self.assertEqual(self.get(base+"/chart").get_json()["scanner"]["key"],e["key"])
        for i in (1,2,3):
            exercise=self.get(f"/api/scanner/sample{i}/review?reveal=1").get_json()
            self.assertNotIn("case",exercise)
            self.assertNotIn("after",exercise)
            self.assertEqual(exercise["candles"][-1][0]+300,exercise["cut"])

    def test_chart_and_gallery(self):
        for symbol in demo.SYMBOLS:
            r=self.get("/api/ict/chart?tf=3m&symbol="+symbol).get_json()
            self.assertEqual(r["provider"],"saved")
            self.assertTrue(r["candles"])
            self.assertFalse(r["live"])
        for page in ("research","markets"):
            self.assertEqual(self.get("/"+page).status_code,200)
            with self.get("/example/"+page+".png") as image:
                self.assertTrue(image.data.startswith(b"\x89PNG"))
        self.network.assert_not_called()


class Distribution(unittest.TestCase):
    def test_clean_build(self):
        with tempfile.TemporaryDirectory() as tmp:
            target=Path(tmp)/"A57App"
            digest=build(target)
            self.assertRaises(FileExistsError,build,target)
            self.assertEqual(digest,build(Path(tmp)/"second"))
            payload=(target/"app.tar.gz").read_bytes()
            self.assertEqual(hashlib.sha256(payload).hexdigest(),digest)
            self.assertEqual(set(p.name for p in target.iterdir()),{"a57","app.tar.gz","setup.sh"})
            self.assertIn(digest,(target/"setup.sh").read_text("utf8"))
            with tarfile.open(fileobj=io.BytesIO(payload)) as bundle:
                files=set(bundle.getnames())
                self.assertIn("context_service.py",files)
                self.assertIn("phone.py",files)
                self.assertIn(".claude/skills/ict-smc-algo/scripts/ict_primitives.py",files)
                self.assertFalse(any(n.startswith(("data/","seed/","tmp/")) or n.endswith((".pub",".key",".csv",".db")) for n in files))
                self.assertTrue(all(item.isfile() for item in bundle))
                for name in files:
                    if name.endswith(".py"):
                        compile(bundle.extractfile(name).read(),name,"exec")
