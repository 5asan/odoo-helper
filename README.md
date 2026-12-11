# Odoo Helper

Browser tools for Odoo 19 Accounting. Everything runs locally in the browser; files are never uploaded.

## Run it
- **Team website:** https://5asan.github.io/odoo-helper/ (GitHub repository `odoo-helper`, GitHub Pages, branch `main`, root).
- **Locally:** double-click `index.html` (Chrome or Edge), or send `dist/OdooHelper.html` (one file) to someone.
- Internet is needed to load the PDF and Excel libraries from a CDN.

## Connect it to your own Odoo (optional)
The same files can also run **linked to Odoo**: contacts, chart of accounts, journals and analytics come straight
from your database (nothing to upload), plus "Load from Odoo", "Create draft in Odoo" buttons and a live Dashboard.

1. Extract the files to a folder (e.g. `C:\OdooHelper`).
2. Windows: double-click **`Connect to Odoo.bat`**. Mac: double-click **`Connect to Odoo.command`**
   (blocked? right-click it → Open → Open). Python 3.10+ is needed: if it is missing, the download page opens.
3. Type your Odoo address, database name (Enter = automatic on odoo.com), login email and **your own API key**
   (Odoo → your picture → My Profile → Account Security → New API Key). It is tested, then remembered on this
   computer only (your user's app-data folder), never in this folder.
4. Odoo Helper opens in your browser. Keep the black window open while you use it.
   Next time: the **Odoo Helper** shortcut on the desktop (Windows), then press Enter.

Odoo API access needs the Odoo Online **Custom** plan, Odoo.sh or a self-hosted Odoo. Entries are only created as
**drafts**, after you confirm on the page. The link runs on your computer only (127.0.0.1).
`odoo_link/` holds this part; it is copied from the Odoo AI Assistant (`export_to_odoo_helper.py` there),
so change it there, not here.

## Update the website
`site\` is a clone of the GitHub repository (signed in with GitHub CLI as 5asan). To publish:

    powershell -ExecutionPolicy Bypass -File publish.ps1 -Message "What changed"

It rebuilds `site\` and `dist\`, commits and pushes. The site updates within 1–2 minutes (refresh with Ctrl+F5).
Every publish is a commit, so any earlier version can be restored from the repository's history.

## Features
| Feature | Status |
|---|---|
| Bank statement (PDF/Excel/CSV) → Odoo file: Date, Label, Partner, Amount, Cumulative balance | Ready |
| Master data per company: Chart of Accounts, Contacts, Analytic Accounts | Ready |
| Multi-company + backup/share file | Ready |
| English / Arabic (RTL) | Ready |
| GL analysis (same label/ref on different accounts, duplicates) | Next |
| Outstanding payments/receipts reconciliation | Next |
| Vendor bills from PDFs/photos (OCR) | Later |

## Files
- `index.html` – page shell
- `css/app.css` – styles (light/dark, RTL)
- `js/i18n.js` – English/Arabic text
- `js/store.js` – browser storage (IndexedDB)
- `js/util.js` – number/date parsing, Excel/CSV read & write
- `js/masterdata.js` – Chart of Accounts / Contacts / Analytics import
- `js/bank.js` – bank statement converter
- `js/app.js` – navigation, companies, backup

## Notes
- Data is saved in the browser you use. To move it to another computer or teammate, use **Companies → Download backup** and **Import backup**.
- Scanned (image) PDF statements are not supported yet; they need OCR, which comes with the Vendor Bills feature.
