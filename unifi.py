#!/usr/bin/env python3
"""unifi — small CLI for the UCG-Fiber (UniFi OS / UniFi Network) local API.

First run: `unifi setup` (interactive). Config: ~/.config/unifi/config.json
(chmod 600), or env vars UNIFI_HOST, UNIFI_API_KEY, UNIFI_USER, UNIFI_PASS,
UNIFI_SITE.
  {"host": "192.168.1.1", "api_key": "..."}            # preferred
  {"host": "192.168.1.1", "user": "...", "pass": "..."} # local admin login

Path shortcuts for `get/post/put/delete`:
  net:stat/sta        -> /proxy/network/api/s/<site>/stat/sta
  v2:firewall-policies-> /proxy/network/v2/api/site/<site>/firewall-policies
  int:sites           -> /proxy/network/integration/v1/sites
  /api/...            -> used as is
Write calls (post/put/delete) print the request and need --yes to execute.
"""
import argparse
import http.cookiejar
import json
import os
import ssl
import sys
import time
import urllib.error
import urllib.request

CFG_PATH = os.path.expanduser("~/.config/unifi/config.json")
SESSION_PATH = os.path.expanduser("~/.config/unifi/session.json")


def load_cfg():
    cfg = {"site": "default"}
    if os.path.exists(CFG_PATH):
        with open(CFG_PATH) as f:
            cfg.update(json.load(f))
    for k in ("host", "api_key", "user", "pass", "site"):
        v = os.environ.get("UNIFI_" + k.upper())
        if v:
            cfg[k] = v
    return cfg


class Client:
    def __init__(self, cfg):
        self.cfg = cfg
        self.base = "https://" + cfg["host"]
        self.site = cfg.get("site", "default")
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        self.jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(
            urllib.request.HTTPSHandler(context=ctx),
            urllib.request.HTTPCookieProcessor(self.jar),
        )
        self.csrf = None
        self._load_session()

    # --- session (cookie login) -------------------------------------------
    def _load_session(self):
        if self.cfg.get("api_key") or not os.path.exists(SESSION_PATH):
            return
        try:
            with open(SESSION_PATH) as f:
                s = json.load(f)
            if s.get("host") != self.cfg["host"] or s.get("expires", 0) < time.time():
                return
            self.csrf = s.get("csrf")
            c = http.cookiejar.Cookie(0, "TOKEN", s["token"], None, False, self.cfg["host"], False,
                                      False, "/", True, True, None, False, None, None, {})
            self.jar.set_cookie(c)
        except Exception:
            pass

    def _save_session(self):
        tok = next((c.value for c in self.jar if c.name == "TOKEN"), None)
        if not tok:
            return
        os.makedirs(os.path.dirname(SESSION_PATH), exist_ok=True)
        fd = os.open(SESSION_PATH, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump({"host": self.cfg["host"], "token": tok, "csrf": self.csrf,
                       "expires": time.time() + 3600}, f)

    def login(self):
        if not (self.cfg.get("user") and self.cfg.get("pass")):
            sys.exit("no credentials: set api_key or user/pass in " + CFG_PATH)
        self.jar.clear()
        body = {"username": self.cfg["user"], "password": self.cfg["pass"], "rememberMe": True}
        status, data, hdrs = self._raw("POST", "/api/auth/login", body, auth=False)
        if status != 200:
            sys.exit(f"login failed: HTTP {status} {data}")
        self.csrf = hdrs.get("X-Updated-CSRF-Token") or hdrs.get("X-CSRF-Token")
        self._save_session()

    # --- requests ------------------------------------------------------------
    def expand(self, path):
        if path.startswith("net:"):
            return f"/proxy/network/api/s/{self.site}/" + path[4:].lstrip("/")
        if path.startswith("v2:"):
            return f"/proxy/network/v2/api/site/{self.site}/" + path[3:].lstrip("/")
        if path.startswith("int:"):
            return "/proxy/network/integration/v1/" + path[4:].lstrip("/")
        if path.startswith("/"):
            return path
        return f"/proxy/network/api/s/{self.site}/" + path

    def _raw(self, method, path, body=None, auth=True):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.base + path, data=data, method=method)
        req.add_header("Accept", "application/json")
        if data is not None:
            req.add_header("Content-Type", "application/json")
        if auth and self.cfg.get("api_key"):
            req.add_header("X-API-KEY", self.cfg["api_key"])
        if auth and self.csrf:
            req.add_header("X-CSRF-Token", self.csrf)
        try:
            with self.opener.open(req, timeout=20) as r:
                status, raw, hdrs = r.status, r.read(), r.headers
        except urllib.error.HTTPError as e:
            status, raw, hdrs = e.code, e.read(), e.headers
        new_csrf = hdrs.get("X-Updated-CSRF-Token")
        if new_csrf:
            self.csrf = new_csrf
        try:
            parsed = json.loads(raw) if raw else None
        except ValueError:
            parsed = raw.decode(errors="replace")
        return status, parsed, hdrs

    def request(self, method, path, body=None):
        path = self.expand(path)
        if not self.cfg.get("api_key") and not any(c.name == "TOKEN" for c in self.jar):
            self.login()
        status, data, _ = self._raw(method, path, body)
        if status == 401 and not self.cfg.get("api_key"):
            self.login()
            status, data, _ = self._raw(method, path, body)
        if status >= 400:
            sys.exit(f"HTTP {status} {method} {path}\n{json.dumps(data, indent=2) if not isinstance(data, str) else data}")
        # classic API wraps in {"meta":..,"data":[..]}
        if isinstance(data, dict) and "meta" in data and "data" in data:
            if data["meta"].get("rc") != "ok":
                sys.exit(f"API error: {data['meta']}")
            return data["data"]
        return data

    def get(self, path):
        return self.request("GET", path)


# --- output helpers ------------------------------------------------------------

def out_json(obj):
    print(json.dumps(obj, indent=2, ensure_ascii=False, sort_keys=True))


def table(rows, cols):
    rows = [[("" if r.get(c) is None else str(r.get(c))) for c in cols] for r in rows]
    w = [max([len(c)] + [len(r[i]) for r in rows]) for i, c in enumerate(cols)]
    print("  ".join(c.upper().ljust(w[i]) for i, c in enumerate(cols)))
    for r in rows:
        print("  ".join(v.ljust(w[i]) for i, v in enumerate(r)))


def pick(obj, fields):
    if not fields:
        return obj
    keys = fields.split(",")
    if isinstance(obj, list):
        return [{k: o.get(k) for k in keys} for o in obj]
    return {k: obj.get(k) for k in keys}


def filt(rows, expr):
    """--where key=value[,key2=value2] (substring match, case-insensitive)."""
    if not expr:
        return rows
    conds = [e.split("=", 1) for e in expr.split(",")]
    return [r for r in rows if all(v.lower() in str(r.get(k, "")).lower() for k, v in conds)]


# --- named views -----------------------------------------------------------------
VIEWS = {
    # name: (path, table columns)
    "clients": ("net:stat/sta", ["hostname", "name", "ip", "mac", "network", "essid", "uptime"]),
    "known-clients": ("net:rest/user", ["name", "hostname", "mac", "use_fixedip", "fixed_ip", "network_id"]),
    "devices": ("net:stat/device", ["name", "model", "ip", "mac", "version", "state", "uptime"]),
    "networks": ("net:rest/networkconf", ["_id", "name", "purpose", "vlan", "ip_subnet", "dhcpd_enabled"]),
    "wlans": ("net:rest/wlanconf", ["_id", "name", "enabled", "security", "networkconf_id", "wlan_bands"]),
    "portfwd": ("net:rest/portforward", ["_id", "name", "enabled", "proto", "dst_port", "fwd", "fwd_port"]),
    "routes": ("net:rest/routing", ["_id", "name", "enabled", "static-route_network", "static-route_nexthop"]),
    "fw-policies": ("v2:firewall-policies", ["_id", "name", "enabled", "action", "index"]),
    "fw-zones": ("v2:firewall/zone", ["_id", "name", "zone_key"]),
    "fw-groups": ("net:rest/firewallgroup", ["_id", "name", "group_type", "group_members"]),
    "settings": ("net:get/setting", ["_id", "key"]),
    "health": ("net:stat/health", ["subsystem", "status", "num_user", "wan_ip", "isp_name"]),
    "dns-records": ("v2:static-dns", ["_id", "key", "record_type", "value", "enabled"]),
    "traffic-rules": ("v2:trafficrules", ["_id", "description", "enabled", "action", "matching_target"]),
    "sysinfo": ("net:stat/sysinfo", ["name", "version", "hostname", "timezone"]),
}

# collections included in `backup`
BACKUP = ["networks", "wlans", "portfwd", "routes", "fw-policies", "fw-zones", "fw-groups",
          "settings", "known-clients", "dns-records", "traffic-rules"]


def cmd_view(c, a):
    path, cols = VIEWS[a.cmd]
    data = c.get(path)
    if isinstance(data, list):
        data = filt(data, a.where)
    if a.cmd == "settings" and a.key:
        data = [s for s in data if s.get("key") == a.key]
        if len(data) == 1:
            data = data[0]
    if a.json or a.fields or not isinstance(data, list):
        out_json(pick(data, a.fields))
    else:
        table(data, cols)


def write_call(c, method, path, body, yes):
    full = c.expand(path)
    print(f"{method} {full}", file=sys.stderr)
    if body is not None:
        print(json.dumps(body, indent=2, ensure_ascii=False), file=sys.stderr)
    if not yes:
        print("dry run — add --yes to apply", file=sys.stderr)
        return
    out_json(c.request(method, path, body))


def read_body(s):
    if s is None:
        return None
    if s == "-":
        return json.load(sys.stdin)
    if s.startswith("@"):
        with open(s[1:]) as f:
            return json.load(f)
    return json.loads(s)


def cmd_raw(c, a):
    method = a.cmd.upper()
    body = read_body(getattr(a, "body", None))
    if method == "GET":
        data = c.get(a.path)
        if isinstance(data, list):
            data = filt(data, a.where)
        out_json(pick(data, a.fields))
    else:
        write_call(c, method, a.path, body, a.yes)


def cmd_patch(c, a):
    """GET object, merge fields, show diff, PUT back."""
    path = c.expand(a.path)
    cur = c.get(path)
    if isinstance(cur, list):
        if len(cur) != 1:
            sys.exit(f"expected one object at {path}, got {len(cur)}")
        cur = cur[0]
    changes = read_body(a.body)
    new = dict(cur)
    new.update(changes)
    for k, v in changes.items():
        print(f"  {k}: {json.dumps(cur.get(k), ensure_ascii=False)} -> {json.dumps(v, ensure_ascii=False)}",
              file=sys.stderr)
    write_call(c, "PUT", path, new if a.full else changes, a.yes)


def cmd_set(c, a):
    """Change a site setting section: unifi set <key> '{"field":...}'"""
    cur = [s for s in c.get("net:get/setting") if s.get("key") == a.key]
    if not cur:
        sys.exit(f"no setting with key {a.key}")
    cur = cur[0]
    changes = read_body(a.body)
    for k, v in changes.items():
        print(f"  {a.key}.{k}: {json.dumps(cur.get(k))} -> {json.dumps(v)}", file=sys.stderr)
    write_call(c, "PUT", f"net:rest/setting/{a.key}/{cur['_id']}", changes, a.yes)


def cmd_devcmd(c, a):
    body = {"cmd": a.action, "mac": a.mac.lower()} if a.mac else {"cmd": a.action}
    write_call(c, "POST", f"net:cmd/{a.manager}", body, a.yes)


def cmd_backup(c, a):
    os.makedirs(a.dir, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    dest = os.path.join(a.dir, stamp)
    os.makedirs(dest)
    for name in BACKUP:
        try:
            data = c.get(VIEWS[name][0])
        except SystemExit as e:
            print(f"skip {name}: {e}", file=sys.stderr)
            continue
        with open(os.path.join(dest, name + ".json"), "w") as f:
            json.dump(data, f, indent=2, ensure_ascii=False, sort_keys=True)
        print(f"{name}: {len(data) if isinstance(data, list) else 1}")
    print(dest)


def default_gateway():
    import subprocess
    try:
        if sys.platform == "darwin":
            o = subprocess.run(["route", "-n", "get", "default"], capture_output=True, text=True).stdout
            for line in o.splitlines():
                if "gateway:" in line:
                    return line.split(":", 1)[1].strip()
        else:
            o = subprocess.run(["ip", "route", "show", "default"], capture_output=True, text=True).stdout
            parts = o.split()
            if "via" in parts:
                return parts[parts.index("via") + 1]
    except Exception:
        pass
    return None


def probe(host):
    """Return the console's public /api/system info, or None."""
    c = Client({"host": host, "site": "default"})
    try:
        status, data, _ = c._raw("GET", "/api/system", auth=False)
    except Exception:
        return None
    return data if status == 200 and isinstance(data, dict) else None


def cmd_setup(c, a):
    import getpass
    cur = load_cfg() if os.path.exists(CFG_PATH) else {}
    print("UniFi CLI setup — config will be written to", CFG_PATH)

    guess = cur.get("host") or default_gateway() or "192.168.1.1"
    host = input(f"Console host/IP [{guess}]: ").strip() or guess
    info = probe(host)
    if info:
        print(f"  found: {info.get('name')} ({info.get('hardware', {}).get('shortname', '?')})")
    else:
        print("  warning: no UniFi OS console answered at https://%s/api/system" % host)
        if input("  continue anyway? [y/N]: ").strip().lower() != "y":
            sys.exit(1)

    print("\nAuth method:\n"
          "  1) API key (recommended) — UniFi OS: Settings → Control Plane → Integrations → Create API Key\n"
          "  2) Local admin username/password (account without 2FA)")
    method = input("Choose [1]: ").strip() or "1"
    cfg = {"host": host, "site": input("Site name [default]: ").strip() or "default"}
    if method == "2":
        cfg["user"] = input("Username: ").strip()
        cfg["pass"] = getpass.getpass("Password: ")
    else:
        cfg["api_key"] = getpass.getpass("API key (hidden): ").strip()

    print("\nTesting…")
    test = Client(cfg)
    if os.path.exists(SESSION_PATH):
        os.remove(SESSION_PATH)
    try:
        si = test.get("net:stat/sysinfo")
        si = si[0] if isinstance(si, list) and si else si
        print(f"  OK: Network {si.get('version')} on {si.get('hostname') or si.get('name')}")
    except SystemExit as e:
        print(f"  failed: {e}")
        if input("Save config anyway? [y/N]: ").strip().lower() != "y":
            sys.exit(1)

    os.makedirs(os.path.dirname(CFG_PATH), mode=0o700, exist_ok=True)
    fd = os.open(CFG_PATH, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(cfg, f, indent=2)
    os.chmod(CFG_PATH, 0o600)
    print("Saved", CFG_PATH)


LOG_CLASSES = ["all", "critical", "device-alert", "client-alert", "admin-activity",
               "update-alert", "threat-alert"]


def render_log(e):
    """Fill {PLACEHOLDERS} in message_raw with parameter names."""
    if e.get("updates") is not None and e.get("meta"):  # settings audit entry
        m = e["meta"]
        who = (e.get("admin") or {}).get("name") or m.get("actor", "?")
        what = f"{m.get('collection')} '{m.get('display_property_value') or m.get('id')}'"
        ch = "; ".join(f"{u.get('property_path') or u.get('property')}: {json.dumps(u.get('old_value'))} -> "
                       f"{json.dumps(u.get('new_value'))}" for u in e["updates"])
        return f"{who} {e.get('operation', 'changed').lower()} {what}" + (f": {ch}" if ch else "")
    msg = e.get("message") or e.get("message_raw") or e.get("title_raw") or ""
    params = e.get("parameters") or {}

    def sub(m):
        k = m.group(1)
        v = params.get(k) or e.get(k.lower())  # admin-activity keeps them top-level
        if isinstance(v, dict):
            v = v.get("name") or v.get("id")
        return str(v).lower() if k == "PLATFORM" and v else str(v or m.group(0))
    import re
    return re.sub(r"\{([A-Z0-9_]+)\}", sub, msg)


def cmd_logs(c, a):
    now = int(time.time() * 1000)
    body = {"timestampFrom": now - int(a.hours * 3600 * 1000), "timestampTo": now,
            "pageSize": max(a.limit, 1000) if a.where else a.limit, "pageNumber": 0}
    res = c.request("POST", f"v2:system-log/{a.cls}", body)
    rows = res.get("data", []) if isinstance(res, dict) else res
    rows = filt(rows, a.where)[:a.limit]
    if a.json:
        return out_json(rows)
    for e in rows:
        ts = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(e.get("timestamp", 0) / 1000))
        print(f"{ts}  {e.get('severity', ''):<8} {e.get('event') or e.get('key', ''):<28} {render_log(e)}")


def cmd_whoami(c, a):
    auth = "api_key" if c.cfg.get("api_key") else "user/pass"
    print(f"host={c.cfg['host']} site={c.site} auth={auth}")
    out_json(c.get("net:stat/sysinfo"))


def main():
    p = argparse.ArgumentParser(prog="unifi", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)

    def common(sp):
        sp.add_argument("--json", action="store_true", help="raw JSON instead of table")
        sp.add_argument("--fields", help="comma list of fields to keep")
        sp.add_argument("--where", help="filter key=substr[,key=substr]")

    for name, (path, _) in VIEWS.items():
        sp = sub.add_parser(name, help=f"list {path}")
        common(sp)
        if name == "settings":
            sp.add_argument("key", nargs="?", help="setting key, e.g. mgmt, dpi, ips, ntp")
        sp.set_defaults(fn=cmd_view)

    sp = sub.add_parser("logs", help="system log (events, alerts, admin activity)")
    sp.add_argument("cls", nargs="?", default="all", choices=LOG_CLASSES)
    sp.add_argument("--hours", type=float, default=24, help="look back N hours (default 24)")
    sp.add_argument("--limit", type=int, default=50)
    sp.add_argument("--where", help="filter key=substr, e.g. event=WIRED")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(fn=cmd_logs)

    sp = sub.add_parser("get", help="GET any path (see shortcuts)")
    sp.add_argument("path")
    sp.add_argument("--fields")
    sp.add_argument("--where")
    sp.set_defaults(fn=cmd_raw)
    for m in ("post", "put", "delete"):
        sp = sub.add_parser(m, help=f"{m.upper()} any path (dry run unless --yes)")
        sp.add_argument("path")
        sp.add_argument("body", nargs="?", help="JSON, @file.json or - for stdin")
        sp.add_argument("--yes", action="store_true")
        sp.set_defaults(fn=cmd_raw)

    sp = sub.add_parser("patch", help="merge fields into one object and PUT it (shows diff)")
    sp.add_argument("path", help="e.g. net:rest/wlanconf/<id>")
    sp.add_argument("body", help='JSON with changed fields, e.g. \'{"enabled":false}\'')
    sp.add_argument("--full", action="store_true", help="PUT whole merged object (v2 endpoints need this)")
    sp.add_argument("--yes", action="store_true")
    sp.set_defaults(fn=cmd_patch)

    sp = sub.add_parser("set", help="change site setting section, e.g. set ntp '{...}'")
    sp.add_argument("key")
    sp.add_argument("body")
    sp.add_argument("--yes", action="store_true")
    sp.set_defaults(fn=cmd_set)

    sp = sub.add_parser("cmd", help="device/client command, e.g. cmd devmgr restart <mac>")
    sp.add_argument("manager", choices=["devmgr", "stamgr", "sitemgr", "evtmgr"])
    sp.add_argument("action", help="restart, adopt, block-sta, unblock-sta, kick-sta, power-cycle, ...")
    sp.add_argument("mac", nargs="?")
    sp.add_argument("--yes", action="store_true")
    sp.set_defaults(fn=cmd_devcmd)

    sp = sub.add_parser("backup", help="dump config collections to JSON files")
    sp.add_argument("--dir", default=os.path.join(os.path.dirname(os.path.realpath(__file__)), "backups"))
    sp.set_defaults(fn=cmd_backup)

    sp = sub.add_parser("setup", help="interactive first-time setup (host + credentials)")
    sp.set_defaults(fn=cmd_setup)

    sp = sub.add_parser("whoami", help="check connection/auth")
    sp.set_defaults(fn=cmd_whoami)

    a = p.parse_args()
    if a.cmd == "setup":
        return cmd_setup(None, a)
    cfg = load_cfg()
    if not cfg.get("host"):
        sys.exit("not configured — run `unifi setup` first")
    a.fn(Client(cfg), a)


if __name__ == "__main__":
    try:
        main()
    except (KeyboardInterrupt, EOFError):
        print("\naborted", file=sys.stderr)
        sys.exit(130)
