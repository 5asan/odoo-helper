"""Looking up accounts / partners / journals and creating ONE draft journal entry.

Shared by the assistant (server.py) and Odoo Helper's Odoo link (helper_link.py, also without Claude), so the
same checks apply everywhere. Only needs odoo_client.
"""

from __future__ import annotations

from typing import Any

from .odoo_client import OdooClient, OdooError


def account_id(c: OdooClient, account: Any) -> int:
    # Integers are Odoo ids; strings are account codes (e.g. "611000") or names.
    if isinstance(account, int):
        return account
    s = str(account).split("|")[0].split(" ")[0].strip()
    co = c.company_domain("account.account")
    for dom in ([["code", "=", s]], [["code", "=like", s + "%"]], [["name", "ilike", str(account)]]):
        r = c.search_read("account.account", dom + co, ["id", "code", "name"], limit=2)
        if len(r) == 1:
            return r[0]["id"]
        if len(r) > 1 and dom[0][1] == "=":
            return r[0]["id"]
    raise OdooError(f"Account not found or ambiguous in company {c.company_name!r}: {account!r}. "
                    "Use get_accounting_setup to pick the right one.")


def partner_id(c: OdooClient, partner: Any) -> int | bool:
    if not partner:
        return False
    if isinstance(partner, int):
        return partner
    co = c.company_domain("res.partner", shared=True)
    r = c.search_read("res.partner", [["name", "=ilike", partner]] + co, ["id"], limit=2) or \
        c.search_read("res.partner", [["name", "ilike", partner]] + co, ["id"], limit=2)
    if len(r) != 1:
        raise OdooError(f"Partner not found or ambiguous: {partner!r}. Use find_partners first.")
    return r[0]["id"]


def journal_id(c: OdooClient, journal: Any, jtype: str | None = None) -> int | None:
    co = c.company_domain("account.journal")
    if not journal:
        if not jtype:
            return None
        r = c.search_read("account.journal", [["type", "=", jtype]] + co, ["id"], limit=1)
        return r[0]["id"] if r else None
    if isinstance(journal, int):
        return journal
    r = c.search_read("account.journal", ["|", ["code", "=", journal], ["name", "ilike", journal]] + co,
                      ["id"], limit=2)
    if len(r) != 1:
        raise OdooError(f"Journal not found or ambiguous in company {c.company_name!r}: {journal!r}.")
    return r[0]["id"]


def create_entry(c: OdooClient, date: str, lines: list[dict], ref: str, journal: Any) -> dict:
    vals = {
        "move_type": "entry",
        "date": date,
        "ref": ref,
        "line_ids": [[0, 0, {
            "account_id": account_id(c, l["account"]),
            "partner_id": partner_id(c, l.get("partner")),
            "name": l.get("label") or ref,
            "debit": float(l.get("debit") or 0),
            "credit": float(l.get("credit") or 0),
            **({"analytic_distribution": l["analytic_distribution"]} if l.get("analytic_distribution") else {}),
        }] for l in lines],
    }
    jid = journal_id(c, journal, "general")
    if jid:
        vals["journal_id"] = jid
    move_id = c.create("account.move", vals)
    m = c.read("account.move", [move_id], ["name", "state", "amount_total", "company_id"])[0]
    return {"id": move_id, "number": m["name"], "state": m["state"], "total": m["amount_total"],
            "company": (m["company_id"][1] if isinstance(m["company_id"], (list, tuple)) else m["company_id"]), "link": c.record_url("account.move", move_id),
            "next": "Entry is in DRAFT. Ask the user if they want to post it."}
