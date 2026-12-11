"""Version-adaptive Odoo client.

- Odoo 19+ : uses the new JSON-2 API  (POST /json/2/<model>/<method>, Bearer API key)
- Odoo 17/18: uses the classic XML-RPC API (/xmlrpc/2/object, execute_kw)

Both are exposed through one interface:
    client.call(model, method, ids=None, **kwargs)
    client.search_read(...), client.create(...), client.write(...)
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
import xmlrpc.client
from dataclasses import dataclass, field
from typing import Any


class OdooError(Exception):
    """Error returned by Odoo (validation error, access error, ...)."""


@dataclass
class OdooConfig:
    url: str
    db: str = ""
    login: str = ""
    api_key: str = ""
    force_api: str = ""  # "json2" | "xmlrpc" | "" (auto)

    def __post_init__(self) -> None:
        self.url = self.url.strip().rstrip("/")
        # People often paste the web-client address (".../odoo" or ".../web").
        for suffix in ("/odoo", "/web"):
            if self.url.endswith(suffix):
                self.url = self.url[: -len(suffix)]
        if not self.db and ".odoo.com" in self.url:
            # Odoo Online: database name is normally the sub-domain.
            self.db = self.url.split("//", 1)[-1].split(".", 1)[0]


@dataclass
class OdooClient:
    config: OdooConfig
    version_info: dict = field(default_factory=dict)
    api: str = ""  # "json2" or "xmlrpc"
    uid: int | None = None
    # Multi-company: every company the user may access, and the "active" one.
    # All calls run with allowed_company_ids = [active, *others], so reads see
    # every company and new records go to the active company (Odoo's rule).
    companies: dict[int, str] = field(default_factory=dict)
    company_id: int | None = None

    # ------------------------------------------------------------------ setup
    def connect(self) -> "OdooClient":
        self.version_info = self._detect_version()
        major = self.major_version
        if self.config.force_api:
            self.api = self.config.force_api
        else:
            self.api = "json2" if major >= 19 else "xmlrpc"

        if not self.config.api_key:
            raise OdooError("ODOO_API_KEY is missing in the configuration.")

        if self.api == "xmlrpc":
            if not (self.config.db and self.config.login):
                raise OdooError("ODOO_DB and ODOO_LOGIN are required for Odoo 17/18.")
            common = xmlrpc.client.ServerProxy(f"{self.config.url}/xmlrpc/2/common", allow_none=True)
            uid = common.authenticate(self.config.db, self.config.login, self.config.api_key, {})
            if not uid:
                raise OdooError("Login failed: check ODOO_LOGIN / ODOO_API_KEY / ODOO_DB.")
            self.uid = uid
        else:
            # JSON-2: the API key identifies the user. Ask Odoo who we are.
            ctx = self.call("res.users", "context_get")
            self.uid = ctx.get("uid") if isinstance(ctx, dict) else None
            if not self.uid:
                users = self.call(
                    "res.users", "search_read",
                    domain=[["login", "=", self.config.login]] if self.config.login else [],
                    fields=["id"], limit=1,
                )
                self.uid = users[0]["id"] if users else None
        self._load_companies()
        return self

    def _load_companies(self) -> None:
        if not self.uid:
            return
        u = self.read("res.users", [self.uid], ["company_id", "company_ids"])[0]
        ids = u.get("company_ids") or []
        recs = self.read("res.company", ids, ["name"]) if ids else []
        self.companies = {r["id"]: r["name"] for r in recs}
        default = u.get("company_id")
        self.company_id = default[0] if isinstance(default, (list, tuple)) and default else (ids[0] if ids else None)

    @property
    def company_name(self) -> str:
        return self.companies.get(self.company_id or 0, "")

    def find_company(self, company: Any) -> int:
        """Company id from an id or a (partial) name."""
        if isinstance(company, int) or (isinstance(company, str) and company.strip().isdigit()):
            cid = int(company)
            if cid in self.companies:
                return cid
        else:
            s = str(company).strip().lower()
            exact = [i for i, n in self.companies.items() if n.lower() == s]
            start = [i for i, n in self.companies.items() if n.lower().startswith(s)]
            part = [i for i, n in self.companies.items() if s in n.lower()]
            for hits in (exact, start, part):
                if len(hits) == 1:
                    return hits[0]
            if len(part) > 1:
                opts = ", ".join(f"{self.companies[i]} (id {i})" for i in part)
                raise OdooError(f"{company!r} matches several companies: {opts}. Ask the user which one, "
                                "then use the full name or the id.")
        names = ", ".join(f"{n} (id {i})" for i, n in self.companies.items())
        raise OdooError(f"Company {company!r} is not one this Odoo user can work in (or the name matches "
                        f"several). This user can use: {names}. Access to other companies is set by an "
                        "Odoo administrator, not by the assistant.")

    def set_company(self, company: Any) -> int:
        self.company_id = self.find_company(company)
        return self.company_id

    def _context(self) -> dict:
        if not self.companies:
            return {}
        others = [i for i in self.companies if i != self.company_id]
        return {"allowed_company_ids": ([self.company_id] if self.company_id else []) + others}

    def _detect_version(self) -> dict:
        try:
            common = xmlrpc.client.ServerProxy(f"{self.config.url}/xmlrpc/2/common", allow_none=True)
            return common.version()
        except Exception:
            # XML-RPC may be removed in future versions -> assume modern Odoo.
            return {"server_version": "unknown (assumed 19+)", "server_version_info": [19, 0, 0]}

    @property
    def major_version(self) -> int:
        info = self.version_info.get("server_version_info") or [0]
        try:
            return int(info[0])
        except (TypeError, ValueError):
            # saas versions look like "saas~17.2"
            return int(str(info[0]).split("~")[-1].split(".")[0])

    # ------------------------------------------------------------------- core
    def call(self, model: str, method: str, ids: list[int] | None = None, **kwargs: Any) -> Any:
        ctx = self._context()
        if ctx:
            kwargs["context"] = {**ctx, **(kwargs.get("context") or {})}
        if self.api == "json2":
            return self._call_json2(model, method, ids, kwargs)
        return self._call_xmlrpc(model, method, ids, kwargs)

    def _call_json2(self, model: str, method: str, ids, kwargs) -> Any:
        body = dict(kwargs)
        if ids is not None:
            body["ids"] = ids
        headers = {
            "Content-Type": "application/json; charset=utf-8",
            "Authorization": f"bearer {self.config.api_key}",
            "User-Agent": "odoo-ai-assistant",
        }
        if self.config.db:
            headers["X-Odoo-Database"] = self.config.db
        req = urllib.request.Request(
            f"{self.config.url}/json/2/{model}/{method}",
            data=json.dumps(body).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=300) as resp:
                raw = resp.read().decode("utf-8")
                return json.loads(raw) if raw else None
        except urllib.error.HTTPError as e:
            raw = e.read().decode("utf-8", "replace")
            try:
                err = json.loads(raw)
                msg = err.get("message") or raw
            except json.JSONDecodeError:
                msg = raw[:500]
            raise OdooError(f"Odoo error ({e.code}) on {model}.{method}: {msg}") from None

    def call_json(self, model: str, method: str, ids: list[int] | None = None,
                  companies: list[int] | None = None, timeout: int = 300, **kwargs: Any) -> Any:
        """Like call(), but over JSON so answers may contain empty (None) values, which
        XML-RPC cannot carry (needed for Odoo's financial reports).
        companies: limit the call to these companies (default: all allowed, active first)."""
        ctx = {"allowed_company_ids": companies} if companies else self._context()
        kwargs["context"] = {**ctx, **(kwargs.get("context") or {})}
        if self.api == "json2":
            return self._call_json2(model, method, ids, kwargs)
        args: list = [ids] if ids is not None else []
        body = {"jsonrpc": "2.0", "method": "call", "params": {
            "service": "object", "method": "execute_kw",
            "args": [self.config.db, self.uid, self.config.api_key, model, method, args, kwargs]}}
        req = urllib.request.Request(f"{self.config.url}/jsonrpc", data=json.dumps(body).encode("utf-8"),
                                     headers={"Content-Type": "application/json", "User-Agent": "odoo-ai-assistant"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            res = json.loads(resp.read().decode("utf-8"))
        if res.get("error"):
            data = res["error"].get("data") or {}
            raise OdooError(f"Odoo error on {model}.{method}: {data.get('message') or res['error'].get('message')}")
        return res.get("result")

    def _call_xmlrpc(self, model: str, method: str, ids, kwargs) -> Any:
        args: list = []
        if ids is not None:
            args.append(ids)
        # create() must receive its values positionally on Odoo 17.
        if method == "create" and "vals_list" in kwargs:
            args.append(kwargs.pop("vals_list"))
        obj = xmlrpc.client.ServerProxy(f"{self.config.url}/xmlrpc/2/object", allow_none=True)
        try:
            return obj.execute_kw(self.config.db, self.uid, self.config.api_key, model, method, args, kwargs)
        except xmlrpc.client.Fault as f:
            msg = f.faultString.strip().splitlines()[-1] if f.faultString else str(f)
            if "cannot marshal None" in msg:
                # The method ran (and Odoo committed it); it simply returned nothing, which XML-RPC
                # cannot send back. Many buttons do this.
                return None
            raise OdooError(f"Odoo error on {model}.{method}: {msg}") from None

    # ---------------------------------------------------------------- helpers
    def search_read(self, model: str, domain=None, fields=None, limit: int = 80,
                    order: str | None = None, offset: int = 0) -> list[dict]:
        kw: dict[str, Any] = {"domain": domain or [], "limit": limit, "offset": offset}
        if fields:
            kw["fields"] = fields
        if order:
            kw["order"] = order
        return self.call(model, "search_read", **kw)

    def search_count(self, model: str, domain=None) -> int:
        return self.call(model, "search_count", domain=domain or [])

    def group_totals(self, model: str, domain: list, groupby: list[str], sum_fields: list[str],
                     limit: int | None = None) -> list[dict]:
        """Let Odoo add up records per group (like a pivot table), so we never download raw lines.
        Returns [{<groupby field>: value, <sum field>: total, "count": n}, ...]."""
        if self.major_version >= 19:
            try:  # Odoo 19 replaced read_group with formatted_read_group.
                kw: dict[str, Any] = {"domain": domain, "groupby": groupby,
                                      "aggregates": [f"{f}:sum" for f in sum_fields] + ["__count"]}
                if limit:
                    kw["limit"] = limit
                res = self.call(model, "formatted_read_group", **kw)
                return [{**{g: r.get(g) for g in groupby},
                         **{f: r.get(f"{f}:sum") or 0.0 for f in sum_fields},
                         "count": r.get("__count", 0)} for r in res]
            except OdooError:
                pass
        kw = {"domain": domain, "fields": [f"{f}:sum" for f in sum_fields], "groupby": groupby, "lazy": False}
        if limit:
            kw["limit"] = limit
        res = self.call(model, "read_group", **kw)
        return [{**{g: r.get(g) for g in groupby},
                 **{f: r.get(f) or 0.0 for f in sum_fields},
                 "count": r.get("__count", 0)} for r in res]

    def read(self, model: str, ids: list[int], fields=None) -> list[dict]:
        kw = {"fields": fields} if fields else {}
        return self.call(model, "read", ids=ids, **kw)

    def create(self, model: str, vals: dict) -> int:
        res = self.call(model, "create", vals_list=[vals])
        return res[0] if isinstance(res, list) else res

    def write(self, model: str, ids: list[int], vals: dict) -> bool:
        return self.call(model, "write", ids=ids, vals=vals)

    def fields_get(self, model: str) -> dict:
        return self.call(
            model, "fields_get",
            attributes=["string", "type", "required", "readonly", "help", "selection", "relation"],
        )

    def has_field(self, model: str, fname: str, _cache: dict = {}) -> bool:  # noqa: B006
        key = (self.config.url, model)
        if key not in _cache:
            _cache[key] = set(self.call(model, "fields_get", attributes=["type"]).keys())
        return fname in _cache[key]

    def company_domain(self, model: str, company_id: int | None = None, shared: bool = False) -> list:
        """Domain that keeps only records of one company (default: the active one).
        shared=True also keeps records with no company (shared by all companies).
        Handles company_id (Odoo 17 accounts, journals, taxes) and company_ids (Odoo 18+ accounts)."""
        cid = company_id or self.company_id
        if not cid:
            return []
        if self.has_field(model, "company_ids"):
            return [["company_ids", "in", [cid]]]
        if self.has_field(model, "company_id"):
            return [["company_id", "in", [cid, False]]] if shared else [["company_id", "=", cid]]
        return []

    def record_url(self, model: str, rec_id: int) -> str:
        if self.major_version >= 18:
            return f"{self.config.url}/odoo/{model}/{rec_id}"
        cids = f"&cids={self.company_id}" if self.company_id else ""
        return f"{self.config.url}/web#model={model}&id={rec_id}&view_type=form{cids}"
