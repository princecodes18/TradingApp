"""Run Algo Trading as a single, phone-local process. No desktop .env or state."""
from __future__ import annotations
import base64
import os
import secrets
import sys
from pathlib import Path
from werkzeug.wrappers import Response

ROOT = Path(__file__).resolve().parent
if (ROOT / ".env").exists():
    raise RuntimeError("Remove the desktop environment file from the phone release.")
os.environ["PYTHON_DOTENV_DISABLED"] = "1"
from app import create_app
import protection, oppo_charts

def secret(directory, name):
    f = directory / name
    if not f.exists():
        with f.open("x", encoding="ascii") as w:
            w.write(secrets.token_urlsafe(24))
        f.chmod(0o600)
    value = f.read_text(encoding="ascii").strip()
    if len(value) < 24:
        raise RuntimeError("Invalid local secret file")
    return value


def build(state, offline=False):
    state.mkdir(exist_ok=True, parents=True, mode=0o700)
    for source in (ROOT/"seed").glob("IDX_I-*/????-??.csv"):
        dest = state/"cache"/source.parent.name/source.name
        if not dest.exists():
            dest.parent.mkdir(exist_ok=True, parents=True, mode=0o700)
            with dest.open("xb") as f:
                f.write(source.read_bytes())
    password = secret(state, "phone.key")
    auth = b"Basic " + base64.b64encode(("research:" + password).encode())
    site = create_app(
        DATA_DIR=state, TOKEN_FILE=state / "dhan_token.json",
        SECRET_KEY=secret(state, "session.key"), DEBUG=False, TESTING=False,
        LIVE_ROUTING=False, DHAN_CLIENT_ID="", DHAN_PIN="", DHAN_TOTP_SECRET="",
        PUBLIC_IP_URL="", DHAN_STATIC_IP="", SERVICES_AUTOSTART=False,
        FEED_ENABLED=not offline, NSE_ENABLED=not offline,
        DHAN_INSTRUMENTS_ENABLED=not offline, SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_NAME="a57session", SESSION_COOKIE_SAMESITE="Strict",
        TEMPLATES_AUTO_RELOAD=False,
    )
    guard = site.extensions["risk_guard"]
    guard.client_factory = lambda s: protection.Observer(s, base_url="https://api.dhan.co/v2",timeout=8)
    guard.enabled = False
    site.extensions["discipline"].enforce = False
    inner = site.wsgi_app

    def access(env, send):
        def reject(code, msg, extra=()):
            h = [("Cache-Control", "no-store"), *extra]
            return Response(msg + "\n", code, headers=h, mimetype="text/plain")(env, send)
        if env.get("REMOTE_ADDR") != "127.0.0.1":
            return reject(403, "Use the local address or private HTTPS link.")
        raw = env.get("HTTP_AUTHORIZATION", "").encode("latin1", "replace")
        if not secrets.compare_digest(raw, auth):
            return reject(401, "Enter your phone server password.", [
                ("WWW-Authenticate", 'Basic realm="A57 private app"')])
        env.pop("HTTP_AUTHORIZATION", None)
        if env.get("HTTP_SEC_FETCH_SITE") == "cross-site":
            return reject(403, "Open the address in a new tab.")
        if env.get("PATH_INFO","").rstrip("/") in {
                "/api/lab/live", "/discipline/enforce"
        }:
            return reject(403, "Order entry and discipline enforcement are disabled on OPPO.")
        def headers(status, original, exc_info=None):
            items = [(k, v) for k, v in original if k.lower() != "cache-control"]
            items.extend([("Cache-Control","private, no-store"),
                          ("X-Content-Type-Options","nosniff"),("Referrer-Policy","no-referrer"),
                          ("X-Frame-Options","DENY"),
                          ("Content-Security-Policy","frame-ancestors 'none'; base-uri 'self'")])
            return send(status, items, exc_info)
        return inner(env, headers)

    site.wsgi_app = access
    protection.attach(site,guard)
    import scanner
    pool, config = oppo_charts.attach(site,state)
    scanner.attach(site, state, pool, config)
    return site


def main():
    os.umask(0o077)
    state = Path("/root/a57-state")
    state.mkdir(mode=0o700, exist_ok=True)
    if sys.argv[1:] == ["password"]:
        print("Username: research\nServer password:", secret(state, "phone.key"))
        return
    if sys.argv[1:] == ["rotate"]:
        (state / "phone.key").unlink(missing_ok=True)
        secret(state, "phone.key")
        print("Restart the service and run the password command.")
        return
    if sys.argv[1:] == ["test"]:
        import tempfile
        import pandas, numpy, waitress, websockets, dhanhq
        with tempfile.TemporaryDirectory() as t:
            check = build(Path(t), offline=True)
            c = check.test_client()
            assert c.get("/login").status_code == 401
            login = ("research",secret(Path(t),"phone.key"))
            assert c.get("/lab").status_code == 401
            assert c.get("/lab", auth=login).status_code == 302
            assert c.get("/scanner", auth=login).status_code == 200
            assert c.get("/api/scanner",auth=login).status_code == 200
            assert c.get("/api/lab/backtest",auth=login).status_code == 404
            assert c.post("/api/lab/live",auth=login).status_code == 403
        print("Flask, the scanner, access check and Python imports passed.")
        return
    import fcntl
    from waitress import serve
    handle = (state / "process.lock").open("a")
    try:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        raise SystemExit("The app is already running.")
    site = build(state)
    services = [site.extensions[k] for k in ("risk_guard", "feed", "scanner")]
    try:
        for service in services:
            service.start()
        print("A57 app: http://127.0.0.1:5050/scanner", flush=True)
        serve(site, host="127.0.0.1", port=5050, threads=6, connection_limit=24,
              max_request_body_size=104857600, channel_timeout=360, expose_tracebacks=False)
    finally:
        for service in services:
            service.stop()
        handle.close()


if __name__ == "__main__":
    main()
