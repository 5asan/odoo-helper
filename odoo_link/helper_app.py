"""Odoo Helper linked to Odoo, WITHOUT Claude.

Started by "Odoo Helper.bat" / "Odoo Helper.command" (assistant package) or "Connect to Odoo.bat" /
"Connect to Odoo.command" (odoo-helper website package). The same file is in both: the assistant is the master
copy, export_to_odoo_helper.py copies it into the odoo-helper repository (folder odoo_link/).

Opens the Odoo-linked Odoo Helper page (contacts, accounts, journals, Load from Odoo, Create draft in Odoo,
Dashboard) for anyone, with THEIR OWN database:
- databases already set up for the assistant (Claude Desktop settings) are offered directly;
- "N" connects a new database: address, database, login and API key (hidden while typing), tested first, then
  remembered on this computer (the user's app-data folder, never in the program folder).

The page runs on this computer only (127.0.0.1). Keep the window open while using it; closing it stops the link.
Needs only Python 3.10+ and openpyxl.
"""

from __future__ import annotations

import getpass
import glob
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

IS_WIN = sys.platform.startswith("win")
IS_MAC = sys.platform == "darwin"

if IS_MAC and not os.environ.get("SSL_CERT_FILE"):  # python.org's Mac Python has no web certificates
    try:
        import certifi

        os.environ["SSL_CERT_FILE"] = certifi.where()
    except ImportError:
        pass

from .entries import account_id, create_entry, journal_id, partner_id  # noqa: E402
from .excel import validate_entries  # noqa: E402
from .helper_link import HelperLink  # noqa: E402
from .odoo_client import OdooClient, OdooConfig  # noqa: E402

DATA_DIR = Path(os.environ.get("ODOO_OUTPUT_DIR") or Path.home() / "Documents" / "Odoo Assistant")


# ------------------------------------------------------------------ saved connections
def own_file() -> Path:
    """Databases connected here. Per Windows/Mac user, outside the program folder (so never in a zip)."""
    if IS_WIN:
        base = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming")
    elif IS_MAC:
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return base / "Odoo Helper" / "connections.json"


def _host(url: str) -> str:
    return url.split("//")[-1].strip("/").lower()


def _clean_url(url: str) -> str:
    url = url.strip()
    if url and not url.startswith("http"):
        url = "https://" + url
    return re.sub(r"/(odoo|web)/?$", "", url.rstrip("/")).lower()


def claude_config_files() -> list[Path]:
    """Claude Desktop's settings files (the assistant's databases are in there), if Claude is installed."""
    appdata, local, home = os.environ.get("APPDATA", ""), os.environ.get("LOCALAPPDATA", ""), str(Path.home())
    pats = [os.path.join(appdata, "Claude", "claude_desktop_config.json") if appdata else "",
            os.path.join(local, "Claude-Data", "*", "claude_desktop_config.json") if local else "",
            os.path.join(local, "Packages", "*Claude*", "LocalCache", "Roaming", "Claude",
                         "claude_desktop_config.json") if local else "",
            os.path.join(home, "Library", "Application Support", "Claude", "claude_desktop_config.json")]
    return [Path(x) for p in pats if p for x in glob.glob(p)]


def claude_connections() -> list[dict]:
    out = []
    for f in claude_config_files():
        try:
            servers = json.loads(f.read_text(encoding="utf-8")).get("mcpServers") or {}
        except (OSError, ValueError):
            continue
        for name, s in servers.items():
            env = (s or {}).get("env") or {} if isinstance(s, dict) else {}
            if env.get("ODOO_URL") and env.get("ODOO_API_KEY"):
                out.append({"name": name, "url": _clean_url(env["ODOO_URL"]), "db": env.get("ODOO_DB", ""),
                            "login": env.get("ODOO_LOGIN", ""), "key": env["ODOO_API_KEY"]})
    return out


def own_connections() -> list[dict]:
    f = own_file()
    try:
        data = json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}
    except (OSError, ValueError):
        return []
    return [c for c in data.get("connections", []) if c.get("url") and c.get("key")]


def save_own(conn: dict) -> None:
    f = own_file()
    conns = [c for c in own_connections()
             if (_host(c["url"]), c.get("db", "")) != (_host(conn["url"]), conn.get("db", ""))]
    conns.append(conn)
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps({"connections": conns}, indent=2, ensure_ascii=False), encoding="utf-8")


def all_connections() -> list[dict]:
    seen, out = set(), []
    for c in own_connections() + claude_connections():  # a database connected here wins (newest key)
        k = (_host(c["url"]), (c.get("db") or "").lower())
        if k not in seen:
            seen.add(k)
            out.append(c)
    return out


# ------------------------------------------------------------------ asking
def ask_key() -> str:
    """Hidden key prompt. Says what was received, because a paste that did not work is invisible."""
    paste = "Cmd+V" if IS_MAC else "right-click or Ctrl+V"
    while True:
        key = re.sub(r"\s+", "", getpass.getpass(f"Your API key (hidden while typing: paste it with {paste}, then press Enter): "))
        if not key:
            print("Nothing was received. Copy the key again in Odoo, paste it here, then press Enter.")
            continue
        print(f"Key received: {len(key)} characters, ending in ...{key[-4:]}")
        if not re.fullmatch(r"[0-9a-fA-F]{40}", key):
            print("[WARNING] An Odoo API key is 40 letters/digits (0-9, a-f). This one looks different:")
            print("          maybe only part of it was copied.")
        return key


def connect(c: dict) -> OdooClient:
    return OdooClient(OdooConfig(url=c["url"], db=c.get("db", ""), login=c.get("login", ""),
                                 api_key=c["key"])).connect()


def explain(e: Exception, url: str) -> None:
    print(f"[FAILED] {e}")
    if "apikey" in str(e).lower() or "401" in str(e):
        print(f"Odoo did not accept the API key. Make a new key in {url} itself (your picture > My Profile >")
        print("Account Security > New API Key), with the same user as the login, and copy all of it.")


def new_connection() -> tuple[dict, OdooClient] | None:
    print("\n=== Connect an Odoo database ===")
    print("You need your own API key: in Odoo click your picture > My Profile > Account Security > New API Key.")
    while True:
        url = _clean_url(input("Odoo address (e.g. https://yourcompany.odoo.com): "))
        if url:
            break
    db = input("Database name (press Enter for automatic on odoo.com): ").strip()
    while True:
        login = input("Your Odoo login email: ").strip()
        if login:
            break
    conn = {"name": url.split("//")[-1].split(".")[0], "url": url, "db": db, "login": login, "key": ask_key()}
    while True:
        print("Connecting...")
        try:
            client = connect(conn)
            conn["db"] = client.config.db or db
            save_own(conn)
            print(f"[OK] Connected to database '{conn['db']}'. Saved on this computer for next time.")
            return conn, client
        except Exception as e:  # noqa: BLE001
            explain(e, url)
            if input("Paste the API key again (k), or stop (Enter)? ").strip().lower() != "k":
                return None
            conn["key"] = ask_key()


def choose() -> tuple[dict, OdooClient] | None:
    conns = all_connections()
    if not conns:
        return new_connection()
    print("\nWhich Odoo database?")
    for i, c in enumerate(conns, 1):
        print(f"  {i}. {_host(c['url'])}" + (f"  (database {c['db']})" if c.get("db") else ""))
    print("  N. Connect a NEW database")
    while True:
        ans = input("Your choice [1]: ").strip().lower() or "1"
        if ans == "n":
            return new_connection()
        if ans.isdigit() and 1 <= int(ans) <= len(conns):
            conn = conns[int(ans) - 1]
            print(f"Connecting to {_host(conn['url'])}...")
            try:
                return conn, connect(conn)
            except Exception as e:  # noqa: BLE001
                explain(e, conn["url"])
                print("Choose N to connect it again with a new API key.")
                continue
        print("Type a number from the list, or N.")


# ------------------------------------------------------------------ desktop shortcut (Windows)
def make_desktop_shortcut() -> None:
    """One time: an "Odoo Helper" shortcut on the desktop to the .bat that started this (OH_LAUNCHER)."""
    bat = os.environ.get("OH_LAUNCHER", "")
    if not IS_WIN or not bat or not Path(bat).is_file():
        return
    bat = bat.replace("'", "''")
    folder = str(Path(bat).parent).replace("'", "''")
    ps = ("$d=[Environment]::GetFolderPath('Desktop'); $l=Join-Path $d 'Odoo Helper.lnk';"
          "if(-not (Test-Path $l)){$s=(New-Object -ComObject WScript.Shell).CreateShortcut($l);"
          f"$s.TargetPath='{bat}'; $s.WorkingDirectory='{folder}'; $s.Save(); 'created'}}")
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, text=True, timeout=20)
        if "created" in r.stdout:
            print("[OK] Added an 'Odoo Helper' shortcut to your desktop for next time.")
    except Exception:  # noqa: BLE001  (no shortcut is not a problem)
        pass


# ------------------------------------------------------------------ main
def main() -> None:
    print("Odoo Helper (linked to Odoo)")
    print("----------------------------")
    got = choose()
    if not got:
        print("Nothing was opened.")
        return
    conn, client = got
    first = [client]  # the connection just tested; a new one is made only if the link asks again
    link = HelperLink(lambda: first.pop() if first else connect(conn),
                      create_entry=create_entry, validate=validate_entries,
                      resolve={"account": account_id, "partner": partner_id, "journal": journal_id},
                      data_dir=DATA_DIR)
    res = link.open(page="home")
    make_desktop_shortcut()
    print(f"\n[OK] Odoo Helper is open in your browser, linked to {_host(conn['url'])}.")
    if not res.get("opened_in_browser"):
        print(f"If the browser did not open, copy this address into it:\n{res['url']}")
    print("\nKeep this window open while you use Odoo Helper. Close it when you are done.")
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        pass


def run() -> None:
    try:
        main()
    except KeyboardInterrupt:
        print("\nStopped.")


if __name__ == "__main__":
    run()
