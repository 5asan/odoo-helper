"""Odoo Helper linked to Odoo: shows the odoo-helper website on the user's own PC with Odoo's data.

The odoo-helper site (copied into helper_web/ by sync_odoo_helper.py) normally needs Contacts, Chart of Accounts
and Analytic Accounts uploaded by hand. Here a small web server inside the assistant serves that same site at
http://127.0.0.1:<port>/ and adds bridge.js, which loads those lists from Odoo through the assistant (the browser
can never reach Odoo itself: no API key in the page, and Odoo blocks other websites).

Safety: listens on 127.0.0.1 only; every /api call needs a random token that only the opened link carries;
only files the assistant was asked to open can be downloaded; it only READS from Odoo.
"""

from __future__ import annotations

import json
import re
import mimetypes
import secrets
import socket
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable
from urllib.parse import parse_qs, quote, urlparse

from . import helper_data
from .odoo_client import OdooClient

_HERE = Path(__file__).resolve().parent
# The assistant keeps the pages in helper_web/; the odoo-helper website package has them one folder up (its root).
WEB_DIR = _HERE / "helper_web" if (_HERE / "helper_web" / "index.html").exists() else _HERE.parent
BRIDGE_JS = _HERE / "helper_bridge.js"
PORTS = (47615, 47616, 47617, 47618, 0)  # a fixed port keeps the browser's saved settings; 0 = any free port
MAX_CONTACTS = 20000


def _plain(ex: Exception) -> str:
    """Odoo lookup errors without the hints meant for Claude ("Use find_partners first.")."""
    return re.sub(r"\s*Use \w+ (first|to pick the right one)\.", "", str(ex))


class _OwnPortServer(ThreadingHTTPServer):
    """A port nobody else uses. Windows otherwise lets a second program (e.g. a second copy of the assistant)
    listen on the same port, and the browser then reaches the wrong one ("link expired")."""
    allow_reuse_address = False
    daemon_threads = True

    def server_bind(self) -> None:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


class HelperLink:
    def __init__(self, client_factory: Callable[[], OdooClient],
                 create_entry: Callable[..., dict] | None = None, validate: Callable[[list], list] | None = None,
                 resolve: dict[str, Callable] | None = None, data_dir: Path | None = None):
        self._factory = client_factory
        self._data_dir = data_dir          # where the user's own choices are kept (bank partner picks)
        self._resolve = resolve            # {"account"|"partner"|"journal": fn(client, text) -> Odoo id}
        self._create_entry = create_entry  # server._create_entry: one DRAFT journal entry
        self._validate = validate          # excel.validate_entries: balance / missing-field checks
        self._client: OdooClient | None = None
        self._lock = threading.Lock()
        self._cache: dict[int, dict] = {}
        self._files: dict[str, Path] = {}
        self.token = secrets.token_urlsafe(24)
        self.server: ThreadingHTTPServer | None = None
        self.port = 0

    # ------------------------------------------------------------------ Odoo
    def client(self) -> OdooClient:
        # Own connection: the web page runs in other threads than Claude's tool calls.
        if self._client is None:
            self._client = self._factory()
        return self._client

    def session(self) -> dict:
        with self._lock:
            c = self.client()
            return {"db": c.config.db, "url": c.config.url, "major": c.major_version,
                    "companies": [{"id": i, "name": n} for i, n in c.companies.items()],
                    "default_company": c.company_id}

    def master_data(self, company_id: int, refresh: bool = False) -> dict:
        with self._lock:
            if refresh or company_id not in self._cache:
                self._cache[company_id] = self._load(company_id)
            return self._cache[company_id]

    def _in_company(self, cid: int, fn: Callable[[OdooClient], Any]) -> Any:
        """Run fn with the link's own client switched to one company (one request at a time)."""
        with self._lock:
            c = self.client()
            if cid not in c.companies:
                raise ValueError("This Odoo user has no access to that company.")
            keep = c.company_id
            c.company_id = cid
            try:
                return fn(c)
            finally:
                c.company_id = keep

    def ecl_data(self, cid: int, as_of: str, codes: list[str] | None = None) -> dict:
        return self._in_company(cid, lambda c: helper_data.ecl_data(c, as_of, codes))

    def ecl_accounts(self, cid: int, as_of: str) -> list[dict]:
        return self._in_company(cid, lambda c: helper_data.ecl_accounts(c, as_of))

    def audit_data(self, cid: int, date_from: str, date_to: str) -> dict:
        return self._in_company(cid, lambda c: helper_data.audit_data(c, date_from, date_to))

    def dashboard(self, cid: int, today: str = "") -> dict:
        return self._in_company(cid, lambda c: helper_data.dashboard(c, today))

    def gl_data(self, cid: int, date_from: str, date_to: str) -> dict:
        return self._in_company(cid, lambda c: helper_data.gl_data(c, date_from, date_to))

    def bank_data(self, cid: int, journal: int, date_from: str, date_to: str, history: bool) -> dict:
        out = self._in_company(cid, lambda c: helper_data.bank_data(c, journal, date_from, date_to, history))
        if history:
            out["picks"] = self._picks().get(str(cid), [])
        return out

    # The user's own partner choices on the Bank page, per company: label -> partner. Kept on this PC.
    def _picks_file(self) -> Path:
        db = (self.client().config.db or "odoo").replace("/", "_")
        return (self._data_dir or Path.home() / "Documents" / "Odoo Assistant") / "Odoo Helper" / f"bank_partners_{db}.json"

    def _picks(self) -> dict:
        f = self._picks_file()
        try:
            return json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}
        except (OSError, ValueError):
            return {}

    def bank_learn(self, cid: int, items: list[dict]) -> dict:
        with self._lock:
            all_ = self._picks()
            mine = all_.setdefault(str(cid), [])
            norm = lambda x: " ".join(str(x or "").lower().split())  # noqa: E731
            for it in items[:500]:
                label, partner = norm(it.get("label")), str(it.get("partner") or "").strip()
                if not label:
                    continue
                mine[:] = [m for m in mine if norm(m["l"]) != label]   # the latest choice for a label wins
                if partner:
                    mine.append({"l": " ".join(str(it["label"]).split()), "p": partner, "pid": it.get("pid"),
                                 "a": it.get("amount")})
            del mine[:-5000]
            f = self._picks_file()
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(json.dumps(all_, ensure_ascii=False, indent=0), encoding="utf-8")
            return {"saved": len(mine)}

    def eosi_employees(self, cid: int, as_of: str, prov: str, lprov: str = "") -> dict:
        return self._in_company(cid, lambda c: helper_data.eosi_employees(c, as_of, prov, lprov))

    def create_entries(self, cid: int, entries: list[dict]) -> dict:
        """Create DRAFT journal entries (the user pressed the button and confirmed). All or nothing is checked
        first: if any entry is unbalanced or incomplete, nothing is created."""
        if not self._create_entry:
            raise ValueError("Creating entries is not available.")
        if not entries:
            raise ValueError("There is nothing to create.")
        if len(entries) > 50:
            raise ValueError("At most 50 entries at a time.")
        problems = self._validate(entries) if self._validate else []
        if problems:
            raise ValueError("Nothing was created: " + " ".join(problems))

        def run(c: OdooClient) -> dict:
            # First find every account, partner and journal, so a typo stops everything before anything is created.
            if self._resolve:
                bad = []
                for e in entries:
                    try:
                        if e.get("journal"):
                            e["journal"] = self._resolve["journal"](c, e["journal"])
                    except Exception as ex:  # noqa: BLE001
                        bad.append(_plain(ex))
                    for l in e["lines"]:
                        for k in ("account", "partner"):
                            if l.get(k) and not isinstance(l[k], int):
                                try:
                                    l[k] = self._resolve[k](c, l[k])
                                except Exception as ex:  # noqa: BLE001
                                    bad.append(_plain(ex))
                if bad:
                    return {"created": [], "error": "Nothing was created: " + " ".join(dict.fromkeys(bad))}
            done = []
            for e in entries:
                try:
                    done.append(self._create_entry(c, e["date"], e["lines"], e.get("ref", ""), e.get("journal")))
                except Exception as ex:  # noqa: BLE001
                    return {"created": done, "error": f"Entry '{e.get('ref', '')}' failed: {ex}"
                                                      + (" (the entries above it were created as drafts)" if done else "")}
            return {"created": done}
        return self._in_company(cid, run)

    def _load(self, cid: int) -> dict:
        c = self.client()
        if cid not in c.companies:
            raise ValueError("This Odoo user has no access to that company.")
        # Contacts: companies and people (not the persons under a company), shared or of this company.
        pdom = ["|", ["parent_id", "=", False], ["is_company", "=", True]] + c.company_domain("res.partner", cid, shared=True)
        partners = c.search_read("res.partner", pdom, ["name", "vat", "ref", "email"], limit=MAX_CONTACTS, order="name")
        adom = c.company_domain("account.account", cid)
        if c.has_field("account.account", "deprecated"):
            adom.append(["deprecated", "=", False])
        accounts = c.search_read("account.account", adom, ["code", "name", "account_type"], limit=5000, order="code")
        try:
            analytics = c.search_read("account.analytic.account",
                                      c.company_domain("account.analytic.account", cid, shared=True),
                                      ["name", "code", "plan_id"], limit=5000, order="name")
        except Exception:  # noqa: BLE001  (analytic app not installed / no access)
            analytics = []
        jdom = c.company_domain("account.journal", cid)
        journals = c.search_read("account.journal", jdom, ["name", "code", "type"], limit=500)
        s = lambda v: v or ""  # noqa: E731  (Odoo sends False for empty fields)
        return {
            "contacts": [{"name": p["name"], "vat": s(p.get("vat")), "ref": s(p.get("ref")),
                          "email": s(p.get("email")), "odoo_id": p["id"]} for p in partners if p.get("name")],
            "accounts": [{"code": s(a.get("code")), "name": a["name"], "type": s(a.get("account_type"))}
                         for a in accounts],
            "analytics": [{"name": a["name"], "code": s(a.get("code")),
                           "plan": a["plan_id"][1] if isinstance(a.get("plan_id"), (list, tuple)) else ""}
                          for a in analytics],
            "journals": [{"id": j["id"], "name": j["name"], "code": s(j.get("code")), "type": s(j.get("type"))}
                         for j in journals],
            "truncated": len(partners) >= MAX_CONTACTS,
        }

    # ------------------------------------------------------------------ server
    def start(self) -> None:
        if self.server:
            return
        if not (WEB_DIR / "index.html").exists():
            raise FileNotFoundError(f"The Odoo Helper files are missing in {WEB_DIR}. Reinstall the assistant.")
        handler = _make_handler(self)
        last: Exception | None = None
        for port in PORTS:
            try:
                self.server = _OwnPortServer(("127.0.0.1", port), handler)
                break
            except OSError as e:
                last = e
        if not self.server:
            raise OSError(f"Could not start the Odoo Helper page: {last}")
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, name="odoo-helper-link", daemon=True).start()

    def open(self, page: str = "bank", company_id: int | None = None, file_path: str = "",
             open_browser: bool = True, display_name: str = "") -> dict:
        self.start()
        q = f"t={self.token}"
        if company_id:
            q += f"&company={company_id}"
        name = ""
        if file_path:
            p = Path(file_path).expanduser()
            if not p.is_file():
                raise FileNotFoundError(f"File not found: {p}")
            fid = secrets.token_urlsafe(9)
            self._files[fid] = p
            name = display_name or p.name
            q += f"&file={fid}&name={quote(name)}"
        url = f"http://127.0.0.1:{self.port}/?{q}#{page}"
        opened = webbrowser.open(url) if open_browser else False
        return {"url": url, "opened_in_browser": opened, "file": name}


def _make_handler(link: HelperLink):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args: Any) -> None:  # keep Claude's log clean
            pass

        def _send(self, code: int, body: bytes, ctype: str, extra: dict | None = None) -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def _json(self, code: int, obj: Any) -> None:
            self._send(code, json.dumps(obj, ensure_ascii=False, default=str).encode("utf-8"),
                       "application/json; charset=utf-8")

        def _allowed(self) -> bool:
            # Only this PC's own address (blocks other websites trying to reach it via DNS tricks).
            host = (self.headers.get("Host") or "").split(":")[0]
            return host in ("127.0.0.1", "localhost")

        def _token_ok(self) -> bool:
            # A custom header: other websites can't send it (the browser would ask first, and we never agree).
            return secrets.compare_digest(self.headers.get("X-OH-Token", ""), link.token)

        def do_GET(self) -> None:  # noqa: N802
            if not self._allowed():
                return self._send(403, b"Forbidden", "text/plain")
            u = urlparse(self.path)
            if u.path.startswith("/api/"):
                if not self._token_ok():
                    return self._json(403, {"error": "This link has expired. Open Odoo Helper again (from the assistant or the Odoo Helper shortcut)."})
                return self._api(u.path, parse_qs(u.query))
            return self._static(u.path)

        def do_POST(self) -> None:  # noqa: N802
            if not self._allowed() or not self._token_ok():
                return self._json(403, {"error": "This link has expired. Open Odoo Helper again (from the assistant or the Odoo Helper shortcut)."})
            if self.headers.get("Content-Type", "").split(";")[0] != "application/json":
                return self._json(415, {"error": "JSON expected."})
            try:
                n = int(self.headers.get("Content-Length") or 0)
                if n > 5_000_000:
                    return self._json(413, {"error": "Too big."})
                body = json.loads(self.rfile.read(n) or b"{}")
                if self.path == "/api/bank_learn":
                    return self._json(200, link.bank_learn(int(body["company"]), body.get("items") or []))
                if self.path == "/api/create_entries":
                    return self._json(200, link.create_entries(int(body["company"]), body["entries"]))
                return self._json(404, {"error": "Unknown request."})
            except Exception as e:  # noqa: BLE001
                return self._json(400, {"error": str(e)})

        def _api(self, path: str, q: dict) -> None:
            one = lambda k, d="": q.get(k, [d])[0]  # noqa: E731
            try:
                if path == "/api/ecl_data":
                    codes = [x for x in one("accounts").split(",") if x.strip()]
                    return self._json(200, link.ecl_data(int(one("company", "0")), one("as_of"), codes or None))
                if path == "/api/ecl_accounts":
                    return self._json(200, link.ecl_accounts(int(one("company", "0")), one("as_of")))
                if path == "/api/audit_data":
                    return self._json(200, link.audit_data(int(one("company", "0")), one("from"), one("to")))
                if path == "/api/bank_data":
                    return self._json(200, link.bank_data(int(one("company", "0")), int(one("journal", "0") or 0),
                                                          one("from"), one("to"), one("history", "1") == "1"))
                if path == "/api/dashboard":
                    return self._json(200, link.dashboard(int(one("company", "0")), one("today")))
                if path == "/api/gl_data":
                    return self._json(200, link.gl_data(int(one("company", "0")), one("from"), one("to")))
                if path == "/api/eosi_employees":
                    return self._json(200, link.eosi_employees(int(one("company", "0")), one("as_of"), one("prov"), one("lprov")))
                if path == "/api/session":
                    return self._json(200, link.session())
                if path == "/api/masterdata":
                    cid = int(q.get("company", ["0"])[0])
                    return self._json(200, link.master_data(cid, refresh=q.get("refresh", ["0"])[0] == "1"))
                if path.startswith("/api/file/"):
                    p = link._files.get(path.rsplit("/", 1)[-1])
                    if not p or not p.is_file():
                        return self._json(404, {"error": "File not found."})
                    ctype = mimetypes.guess_type(p.name)[0] or "application/octet-stream"
                    return self._send(200, p.read_bytes(), ctype)
                return self._json(404, {"error": "Unknown request."})
            except Exception as e:  # noqa: BLE001
                return self._json(500, {"error": str(e)})

        def _static(self, path: str) -> None:
            name = path.lstrip("/") or "index.html"
            if name == "bridge.js":
                body = BRIDGE_JS.read_bytes()
                return self._send(200, body, "text/javascript; charset=utf-8")
            f = (WEB_DIR / name).resolve()
            if f.parent != WEB_DIR.resolve() or not f.is_file() or f.suffix.lower() not in (".html", ".js", ".css"):
                return self._send(404, b"Not found", "text/plain")
            body = f.read_bytes()
            if name == "index.html":
                # Load the Odoo link after app.js (app.js no longer starts the app by itself, see below).
                body = body.replace(b'<script src="app.js"></script>',
                                    b'<script src="app.js"></script>\n<script src="bridge.js"></script>', 1)
            elif name == "app.js":
                # bridge.js loads companies and master data from Odoo first, then calls App.init().
                body = body.rstrip()
                if body.endswith(b"App.init();"):
                    body = body[: -len(b"App.init();")] + b"window.OH_INIT_DEFERRED = true; /* App.init() is called by bridge.js */\n"
            ctype = {".html": "text/html", ".js": "text/javascript", ".css": "text/css"}[f.suffix.lower()]
            return self._send(200, body, ctype + "; charset=utf-8")

    return Handler
