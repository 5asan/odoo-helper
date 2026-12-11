/* Odoo link for Odoo Helper (added by the Odoo AI Assistant, never part of the public website).
   Companies, Contacts, Chart of Accounts and Analytic Accounts come from Odoo through the assistant (or the
   "Odoo Helper" shortcut, odoo_helper_app.py) running on this PC, so nothing has to be uploaded by hand. A statement file the assistant was asked to open is loaded
   into the Bank page automatically. */
(async () => {
  const AR = () => LANG === 'ar';
  const T = (en, ar) => (AR() ? ar : en);
  const qs = new URLSearchParams(location.search);
  let token = qs.get('t');
  try {
    if (token) sessionStorage.setItem('oh_link_token', token);
    else token = sessionStorage.getItem('oh_link_token');
  } catch (e) { /* private window: the token stays in memory only */ }
  const want = { company: qs.get('company'), file: qs.get('file'), name: qs.get('name') };
  if (location.search) history.replaceState(null, '', location.pathname + location.hash);

  const deferred = !!window.OH_INIT_DEFERRED;
  const startPlain = () => (deferred ? App.init() : null);

  async function api(path) {
    const r = await fetch(path, { headers: { 'X-OH-Token': token || '' }, cache: 'no-store' });
    if (!r.ok) {
      let msg = r.statusText;
      try { msg = (await r.json()).error || msg; } catch (e) { /* not JSON */ }
      throw new Error(msg);
    }
    return r;
  }

  function badge(text, cls, withReload) {
    const right = document.querySelector('.topbar-right');
    if (!right) return;
    let el = document.getElementById('ohLink');
    if (!el) {
      el = document.createElement('span');
      el.id = 'ohLink';
      el.style.cssText = 'display:inline-flex;align-items:center;gap:6px';
      right.prepend(el);
    }
    el.innerHTML = `<span class="badge ${cls}" title="${U.esc(text)}">${U.esc(text)}</span>` +
      (withReload ? `<button class="btn ghost sm" id="ohReload" type="button">${T('Reload from Odoo', 'تحديث من أودو')}</button>` : '');
    const b = document.getElementById('ohReload');
    if (b) b.addEventListener('click', async () => {
      b.disabled = true;
      await loadOdoo(App.companyId, true);
      b.disabled = false;
      App.rerender();
      U.toast(T('Contacts, accounts and analytics reloaded from Odoo.', 'تم تحديث جهات الاتصال والحسابات والحسابات التحليلية من أودو.'));
    });
  }

  if (!token) {
    await startPlain();
    badge(T('Not linked to Odoo: open it from the assistant or the Odoo Helper shortcut', 'غير مرتبط بأودو: افتحه من المساعد أو من اختصار Odoo Helper'), 'soon', false);
    return;
  }

  // The first connection to Odoo can take several seconds: say so instead of showing an empty page.
  const main = document.getElementById('main');
  if (main) main.innerHTML = `<div class="card"><span class="spinner"></span> ${T('Connecting to Odoo and loading contacts…', 'جارٍ الاتصال بأودو وتحميل جهات الاتصال…')}</div>`;

  let session;
  try {
    session = await (await api('/api/session')).json();
  } catch (e) {
    await startPlain();
    badge(T('Odoo link expired: open Odoo Helper again (from the assistant or the Odoo Helper shortcut)',
      'انتهى الربط بأودو: افتح Odoo Helper مرة أخرى (من المساعد أو من اختصار Odoo Helper)'), 'soon', false);
    U.toast(e.message);
    return;
  }

  // Companies: the Odoo companies this user may access, plus any company typed by hand before.
  const odooCos = session.companies.map(c => ({ id: 'odoo-' + c.id, name: c.name, odoo: c.id }));
  const own = ((await Store.get('companies')) || []).filter(c => !String(c.id).startsWith('odoo-'));
  await Store.set('companies', [...odooCos, ...own]);
  const ids = new Set([...odooCos, ...own].map(c => c.id));
  const saved = await Store.get('activeCompany');
  const active = want.company && ids.has('odoo-' + want.company) ? 'odoo-' + want.company
    : (ids.has(saved) ? saved : 'odoo-' + session.default_company);
  await Store.set('activeCompany', active);

  const isOdoo = id => String(id).startsWith('odoo-');
  async function loadOdoo(id, refresh) {
    try {
      const d = await (await api(`/api/masterdata?company=${String(id).slice(5)}${refresh ? '&refresh=1' : ''}`)).json();
      App.data.contacts = d.contacts; App.data.accounts = d.accounts; App.data.analytics = d.analytics;
      App.data.journals = d.journals || [];
      if (d.truncated) U.toast(T('Only the first 20,000 contacts were loaded.', 'تم تحميل أول 20,000 جهة اتصال فقط.'));
    } catch (e) {
      App.data.contacts = []; App.data.accounts = []; App.data.analytics = [];
      U.toast(T('Could not load data from Odoo: ', 'تعذر تحميل البيانات من أودو: ') + e.message);
    }
  }

  const origLoad = App.loadCompanyData.bind(App);
  App.loadCompanyData = async function () {
    if (isOdoo(this.companyId)) return loadOdoo(this.companyId, false);
    return origLoad();
  };
  const origSave = App.saveData.bind(App);
  App.saveData = async function (type, rows) {
    if (isOdoo(this.companyId)) { this.data[type] = rows; return; }  // Odoo is the source: keep for this visit only
    return origSave(type, rows);
  };

  installPageTools();
  if (deferred) await App.init();
  else await App.switchCompany(active);
  badge(T(`Linked to Odoo: ${session.db}`, `مرتبط بأودو: ${session.db}`), 'ok', true);

  /* ================= Odoo tools on the report pages =================
     ECL: receivable ledger + trial balance from Odoo (only last year's ECL file is uploaded), provision entry.
     Indemnity: employees and last provision from Odoo, journal list, entries.
     TB by partner: ledger totals and Odoo's own Trial Balance per year from Odoo.
     Entries: accounts and journals picked from this company's lists; "Create in Odoo" makes DRAFT entries
     (after the user confirms), "Export" gives the Excel import file. */
  function installPageTools() {
    const OL = window.OdooLink = {
      cid: () => (isOdoo(App.companyId) ? +String(App.companyId).slice(5) : null),
      async get(path, params) {
        const q = new URLSearchParams(Object.assign({ company: OL.cid() }, params || {}));
        return (await api(`${path}?${q}`)).json();
      },
      async post(path, body) {
        const r = await fetch(path, { method: 'POST', cache: 'no-store',
          headers: { 'X-OH-Token': token || '', 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
        const d = await r.json().catch(() => ({ error: r.statusText }));
        if (!r.ok || d.error && !d.created) throw new Error(d.error || r.statusText);
        return d;
      },
      results: {},
    };
    const esc = s => U.esc(s == null ? '' : String(s));
    const fd = iso => U.fmtDate(iso, 'DD/MM/YYYY');
    const lastYear = () => new Date().getFullYear() - 1;
    const PKEY = 'oh_link_prefs';
    const prefs = k => { try { return (JSON.parse(localStorage.getItem(PKEY) || '{}')[App.companyId] || {})[k] || {}; } catch (e) { return {}; } };
    const savePrefs = (k, v) => {
      try {
        const all = JSON.parse(localStorage.getItem(PKEY) || '{}');
        (all[App.companyId] = all[App.companyId] || {})[k] = v;
        localStorage.setItem(PKEY, JSON.stringify(all));
      } catch (e) { /* ignore */ }
    };
    const accItems = () => (App.data.accounts || []).map(a => ({ value: `${a.code} ${a.name}`, sub: a.type || '' }));
    const accAC = el => el && U.attachAutocomplete(el, { items: accItems, empty: () => T('No accounts', 'لا توجد حسابات') });
    const journalItems = () => (App.data.journals || []).slice().sort((a, b) => (a.type !== 'general') - (b.type !== 'general'))
      .map(j => ({ value: j.code, sub: `${j.name} · ${j.type}` }));
    const journalAC = el => el && U.attachAutocomplete(el, { items: journalItems, empty: () => T('No journals', 'لا توجد يوميات') });
    const card = html => { const d = document.createElement('div'); d.className = 'card ol-card'; d.innerHTML = html; return d; };
    const after = (ref, el) => { if (ref && ref.parentNode) ref.parentNode.insertBefore(el, ref.nextSibling); };
    const tag = `<span class="badge ok" style="margin-inline-end:6px">Odoo</span>`;
    const busy = (btn, on, text) => { btn.disabled = on; if (on) { btn.dataset.t = btn.textContent; btn.textContent = text || T('Loading from Odoo…', 'جارٍ التحميل من أودو…'); } else if (btn.dataset.t) btn.textContent = btn.dataset.t; };
    const wrapMount = (obj, fn) => { const orig = obj.mount; obj.mount = function (root) { orig.call(this, root); try { if (OL.cid()) fn(root); } catch (e) { console.error(e); } }; };
    const nopP = l => (l.p == null ? Audit.io.NOP : l.p);

    // Odoo import rows (Date, Journal, Reference, Account, Partner, Label, Debit, Credit) -> entries for Odoo.
    function entriesFromAoa(aoa) {
      const out = [];
      for (const r of aoa.slice(1)) {
        if (r[0]) out.push({ date: U.parseDate(String(r[0]), 'DMY') || String(r[0]), journal: String(r[1] || ''), ref: String(r[2] || ''), lines: [] });
        const e = out[out.length - 1];
        if (!e) continue;
        e.lines.push({ account: String(r[3] || '').split(' ')[0], partner: String(r[4] || ''), label: String(r[5] || ''),
          debit: +r[6] || 0, credit: +r[7] || 0 });
      }
      return out;
    }
    function resultHtml(key) {
      const r = OL.results[key];
      if (!r) return '';
      const links = (r.created || []).map(x => `<li><a href="${esc(x.link)}" target="_blank" rel="noopener">${esc(x.number && x.number !== '/' ? x.number : T('Draft entry #', 'قيد مسودة #') + x.id)}</a> · ${esc(x.state)} · ${esc(x.total)}</li>`).join('');
      return `${links ? `<div class="notice ok" style="margin-top:10px">${T('Created in Odoo as DRAFT (review and post them in Odoo):', 'تم الإنشاء في أودو كمسودة (راجعها ثم رحّلها في أودو):')}<ul style="margin:6px 0 0">${links}</ul></div>` : ''}
        ${r.error ? `<div class="notice bad" style="margin-top:10px">${esc(r.error)}</div>` : ''}`;
    }
    async function createInOdoo(key, entries, btn) {
      const tot = entries.reduce((s, e) => s + e.lines.reduce((t, l) => t + l.debit, 0), 0);
      const ok = await U.ask({
        message: T(`Create ${entries.length} DRAFT journal entr${entries.length > 1 ? 'ies' : 'y'} in Odoo for ${App.company().name} (total debit ${tot.toLocaleString('en-US')})? Nothing is posted.`,
          `إنشاء ${entries.length} قيد كمسودة في أودو لشركة ${App.company().name} (إجمالي المدين ${tot.toLocaleString('en-US')})؟ لن يتم ترحيل أي قيد.`),
        okText: T('Create drafts', 'إنشاء المسودات'),
      });
      if (!ok) return;
      busy(btn, true, T('Creating in Odoo…', 'جارٍ الإنشاء في أودو…'));
      try { OL.results[key] = await OL.post('/api/create_entries', { company: OL.cid(), entries }); }
      catch (e) { OL.results[key] = { error: e.message }; }
      busy(btn, false);
      App.rerender();
    }
    // Excel in Odoo's journal-entry import format (same columns as the Indemnity page's export).
    async function exportAoa(name, aoa) {
      const res = await U.downloadXLSX(name, aoa, 'Journal Entries', [12, 10, 40, 30, 30, 40, 14, 14]);
      if (String(res).startsWith('unavailable')) U.copyDialog({ message: t('save_failed_msg'), text: U.toTSV(aoa), reason: String(res).split(':')[1] });
    }

    /* ---------- ECL ---------- */
    wrapMount(AgedECL, root => {
      const st = AgedECL._state;
      const first = (root.querySelector('#eclDrop') || root.querySelector('#eclAdd') || {}).closest?.('.card');
      const fromOdoo = st.files.filter(f => f.odoo);
      const y0 = (fromOdoo[0] && fromOdoo[0].to.slice(0, 4)) || String(lastYear());
      const years = []; for (let y = new Date().getFullYear(); y >= new Date().getFullYear() - 6; y--) years.push(y);
      const load = card(`<h3 style="margin-top:0">${tag}${T('Aged receivable from Odoo', 'أعمار الذمم المدينة من أودو')}</h3>
        <p class="muted small" style="margin-top:0">${T('The receivable ledger and the allowance balance come straight from Odoo. Upload only LAST YEAR\'s ECL file above (for the history and rates).',
          'دفتر الذمم المدينة ورصيد المخصص يأتيان مباشرة من أودو. ارفع فقط ملف ECL للسنة الماضية في الأعلى (للتاريخ والنسب).')}</p>
        <div class="row" style="align-items:flex-end;flex-wrap:wrap">
          <label class="field">${T('Year end', 'نهاية السنة')}<select id="olEclYear">${years.map(y => `<option value="${y}" ${String(y) === y0 ? 'selected' : ''}>31/12/${y}</option>`).join('')}</select></label>
          <button class="btn" id="olEclLoad" type="button">${T('Load from Odoo', 'تحميل من أودو')}</button>
          ${fromOdoo.length ? `<span class="muted small">${T('Loaded', 'تم التحميل')}: ${fromOdoo.map(f => esc(f.name)).join(' · ')}</span>` : ''}
        </div>
        <div id="olEclAccs" style="margin-top:12px"></div>`);
      after(first, load);

      // Which receivable accounts go into the ECL (e.g. not "Other receivables" or staff). Remembered per company.
      const accKey = y => `${OL.cid()}|${y}`;
      OL.eclAcc = OL.eclAcc || {};
      const chosen = list => {
        const saved = prefs('ecl').accounts;
        return new Set(Array.isArray(saved) ? saved.filter(c => list.some(a => a.code === c)) : list.filter(a => a.suggest).map(a => a.code));
      };
      const drawAccs = y => {
        const box = load.querySelector('#olEclAccs'), list = OL.eclAcc[accKey(y)];
        if (!box) return;
        if (!list) { box.innerHTML = `<span class="spinner"></span> <span class="muted small">${T('Loading the receivable accounts…', 'جارٍ تحميل حسابات الذمم…')}</span>`; return; }
        if (!list.length) { box.innerHTML = `<div class="notice warn">${T('No receivable accounts found in this company.', 'لا توجد حسابات ذمم مدينة في هذه الشركة.')}</div>`; return; }
        const on = chosen(list);
        const money = v => (+v || 0).toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 3 });
        box.innerHTML = `<b class="small">${T('Accounts in the report', 'الحسابات في التقرير')}</b>
          <span class="muted small"> · ${T('balance at', 'الرصيد في')} 31/12/${esc(y)}</span>
          <div style="display:grid;grid-template-columns:repeat(auto-fill,minmax(320px,1fr));gap:4px 16px;margin-top:6px">
          ${list.map(a => `<label style="display:flex;gap:6px;align-items:flex-start;cursor:pointer">
            <input type="checkbox" style="margin-top:2px;flex:none" data-eclacc="${esc(a.code)}" ${on.has(a.code) ? 'checked' : ''}>
            <span>${esc(a.code)} ${esc(a.name)} <span class="muted small">${money(a.balance)}${a.type !== 'asset_receivable' ? ' · ' + T('not Receivable type', 'ليس من نوع ذمم مدينة') : ''}</span></span></label>`).join('')}
          </div>
          <p class="muted small" style="margin:6px 0 0">${T('Ticked at first: trade receivables. Staff, related parties, other receivables, deposits and the ECL allowance are left out; tick or untick as needed (remembered for this company).',
            'المحدد مبدئياً: ذمم العملاء التجارية. ذمم الموظفين والأطراف ذات العلاقة والذمم الأخرى والتأمينات ومخصص الخسائر مستبعدة؛ حدّد أو ألغِ حسب الحاجة (يُحفظ لهذه الشركة).')}</p>`;
        box.querySelectorAll('[data-eclacc]').forEach(cb => cb.addEventListener('change', () => {
          const codes = [...box.querySelectorAll('[data-eclacc]:checked')].map(x => x.dataset.eclacc);
          savePrefs('ecl', Object.assign(prefs('ecl'), { accounts: codes }));
        }));
      };
      const fetchAccs = y => {
        if (OL.eclAcc[accKey(y)]) return drawAccs(y);
        drawAccs(y);
        OL.get('/api/ecl_accounts', { as_of: `${y}-12-31` })
          .then(list => { OL.eclAcc[accKey(y)] = list; })
          .catch(x => { OL.eclAcc[accKey(y)] = []; U.toast(T('Could not load the accounts: ', 'تعذر تحميل الحسابات: ') + x.message); })
          .finally(() => { if (document.body.contains(load)) drawAccs(y); });
      };
      fetchAccs(load.querySelector('#olEclYear').value);
      load.querySelector('#olEclYear').addEventListener('change', e => fetchAccs(e.target.value));

      load.querySelector('#olEclLoad').addEventListener('click', async e => {
        const y = load.querySelector('#olEclYear').value, asOf = `${y}-12-31`;
        const list = OL.eclAcc[accKey(y)];
        const codes = list ? [...chosen(list)] : [];
        if (list && list.length && !codes.length) { U.toast(T('Tick at least one account.', 'حدّد حساباً واحداً على الأقل.')); return; }
        busy(e.target, true);
        try {
          const d = await OL.get('/api/ecl_data', Object.assign({ as_of: asOf }, codes.length ? { accounts: codes.join(',') } : {}));
          st.files = st.files.filter(f => !f.odoo);
          if (d.gl) st.files.push(Object.assign({}, d.gl, { id: U.uid(), odoo: true, name: T(`Odoo receivable ledger to ${fd(asOf)}`, `دفتر الذمم من أودو حتى ${fd(asOf)}`),
            lines: d.gl.lines.map(l => Object.assign(l, { p: nopP(l) })) }));
          else U.toast(T('No receivable lines in Odoo up to this date.', 'لا توجد قيود ذمم مدينة في أودو حتى هذا التاريخ.'));
          st.files.push(Object.assign({}, d.tb, { id: U.uid(), odoo: true, name: T(`Odoo trial balance ${fd(asOf)}`, `ميزان المراجعة من أودو ${fd(asOf)}`) }));
          try {   // make the page use this year-end
            const all = JSON.parse(localStorage.getItem('oh_ecl_settings') || '{}');
            all[App.companyId] = Object.assign(all[App.companyId] || {}, { year: y });
            localStorage.setItem('oh_ecl_settings', JSON.stringify(all));
          } catch (x) { /* ignore */ }
          st.model = null; st.error = '';
        } catch (x) { st.error = T('Could not load from Odoo: ', 'تعذر التحميل من أودو: ') + x.message; }
        busy(e.target, false);
        App.rerender();
      });

      // Provision entry: the movement needed (ECL required − provision already recorded).
      const m = st.files.length ? AgedECL._model() : null;
      if (!m || m.empty || !m.required) return;
      const amt = Math.abs(m.required) / m.UNIT, up = m.required > 0;
      const p = prefs('ecl');
      // Defaults from this company's chart: the ECL allowance (balance sheet) and the ECL expense account.
      const ECL_RE = /expected credit|doubtful|impairment|\becl\b|خسائر ائتمانية|مشكوك/i;
      const guess = exp => (App.data.accounts || []).find(a => ECL_RE.test(a.name) && (a.type === 'expense') === exp);
      const label = a => (a ? `${a.code} ${a.name}` : '');
      const allowDefault = p.allow || (m.allow && ECL_RE.test(m.allow.name) ? label(m.allow) : label(guess(false)));
      const expDefault = p.exp || label(guess(true));
      const box = card(`<h3 style="margin-top:0">${tag}${T('Provision entry', 'قيد المخصص')}</h3>
        <p class="muted small" style="margin-top:0">${up ? T('Increase', 'زيادة') : T('Release', 'رد')} ${T('of the ECL provision as at', 'مخصص الخسائر الائتمانية كما في')} ${fd(m.asOf)}:
          <b>${amt.toLocaleString('en-US', { minimumFractionDigits: m.dec, maximumFractionDigits: m.dec })}</b></p>
        <div class="row" style="align-items:flex-end;flex-wrap:wrap">
          <label class="field">${T('Allowance account (credit when increasing)', 'حساب المخصص (دائن عند الزيادة)')}<input id="olEclAllow" value="${esc(allowDefault)}" style="width:280px"></label>
          <label class="field">${T('Expense account', 'حساب المصروف')}<input id="olEclExp" value="${esc(expDefault)}" style="width:280px"></label>
          <label class="field">${T('Journal', 'اليومية')}<input id="olEclJr" value="${esc(p.journal || 'MISC')}" style="width:110px"></label>
          <label class="field">${T('Date', 'التاريخ')}<input id="olEclDate" type="date" value="${esc(p.date && p.date.slice(0, 4) === m.year ? p.date : m.asOf)}"></label>
        </div>
        <div class="row" style="margin-top:10px">
          <button class="btn" id="olEclCreate" type="button">${T('Create draft entry in Odoo', 'إنشاء القيد كمسودة في أودو')}</button>
          <button class="btn ghost" id="olEclXlsx" type="button">${T('Export entry (Excel)', 'تصدير القيد (Excel)')}</button>
        </div>
        <div>${resultHtml('ecl')}</div>`);
      root.appendChild(box);
      const q = s => box.querySelector(s);
      accAC(q('#olEclAllow')); accAC(q('#olEclExp')); journalAC(q('#olEclJr'));
      const read = () => {
        const v = { allow: q('#olEclAllow').value.trim(), exp: q('#olEclExp').value.trim(), journal: q('#olEclJr').value.trim(), date: q('#olEclDate').value };
        savePrefs('ecl', v);
        return v;
      };
      const aoa = v => {
        const ref = T(`ECL provision as at ${fd(m.asOf)}`, `مخصص الخسائر الائتمانية كما في ${fd(m.asOf)}`);
        const a = Math.round(amt * m.UNIT) / m.UNIT;
        return [['Date', 'Journal', 'Reference', 'Journal Items/Account', 'Journal Items/Partner', 'Journal Items/Label', 'Journal Items/Debit', 'Journal Items/Credit'],
          [fd(v.date), v.journal, ref, up ? v.exp : v.allow, '', ref, a, 0],
          ['', '', '', up ? v.allow : v.exp, '', ref, 0, a]];
      };
      const need = v => { if (!v.allow || !v.exp) { U.toast(T('Choose both accounts first.', 'اختر الحسابين أولاً.')); return false; } return true; };
      q('#olEclCreate').addEventListener('click', e => { const v = read(); if (need(v)) createInOdoo('ecl', entriesFromAoa(aoa(v)), e.target); });
      q('#olEclXlsx').addEventListener('click', () => { const v = read(); if (need(v)) exportAoa(`ECL-entry-${U.safeName(App.company().name)}-${m.asOf}.xlsx`, aoa(v)); });
    });

    /* ---------- Indemnity ---------- */
    wrapMount(Indemnity, root => {
      const st = Indemnity._state;
      const first = root.querySelector('#eoDrop') && root.querySelector('#eoDrop').closest('.card');
      const load = card(`<h3 style="margin-top:0">${tag}${T('Employees from Odoo', 'الموظفون من أودو')}</h3>
        <p class="muted small" style="margin-top:0">${T('Running contracts (basic, allowances, joining date, unpaid leave) at the "As at" date below, and each employee\'s last provision from the provision account (found by itself, or choose it below). UAE: also annual leave taken and allocated (Time Off) and the last leave salary provision.',
          'العقود السارية (الأساسي والبدلات وتاريخ الالتحاق والإجازات بدون راتب) في تاريخ "كما في" أدناه، وآخر مخصص لكل موظف من حساب المخصص (يُوجد تلقائياً، أو اختره أدناه). الإمارات: أيضاً الإجازات السنوية المأخوذة والمخصصة (الإجازات) وآخر مخصص إجازات.')}</p>
        <button class="btn" id="olEoLoad" type="button">${T('Load employees from Odoo', 'تحميل الموظفين من أودو')}</button>`);
      after(first, load);
      // The page's own settings (provision / expense account) live in its localStorage entry per company.
      const eoCfg = patch => {
        try {
          const all = JSON.parse(localStorage.getItem('oh_eosi_settings') || '{}');
          all[App.companyId] = Object.assign(all[App.companyId] || {}, patch);
          localStorage.setItem('oh_eosi_settings', JSON.stringify(all));
        } catch (x) { /* ignore */ }
      };
      // Last provision of each employee = their balance on the EOS provision account up to the as-of date.
      // The account is found by itself (indemnity / end of service / EOS / gratuity) unless the user chose one.
      const takePrevious = (d, emps) => {
        const p = d.previous || {};
        if (p.missing) {
          st.prevInfo = null;
          st.error = T('The end-of-service provision account was not found. Choose it in "Provision account" below: each employee\'s last provision then loads by itself.',
            'لم يتم العثور على حساب مخصص نهاية الخدمة. اختره في "حساب المخصص" أدناه: يتم بعدها تحميل آخر مخصص لكل موظف تلقائياً.');
          return;
        }
        const cur = Indemnity._model().c;
        const patch = {};
        if (p.detected || !cur.provAcc) patch.provAcc = p.account_label;
        if (!cur.expAcc && p.expense_label) patch.expAcc = p.expense_label;
        if (Object.keys(patch).length) eoCfg(patch);
        const byPid = new Map(emps.map(x => [x.pid, x]));
        for (const e of st.emps) {
          const x = (e.pid && byPid.get(e.pid)) || emps.find(y => y.name === e.name);
          if (x) Object.assign(e, { prev: x.prev, prev_from: x.prev_from || '', prev_pid: x.prev_pid || null });
        }
        st.prevInfo = { file: `Odoo ${p.account_label}`, date: p.date, n: st.emps.filter(x => x.prev).length, of: st.emps.length };
        const fmt = v => v.toLocaleString('en-US', { maximumFractionDigits: 3 });
        const other = st.emps.filter(e => e.prev_from).map(e => `${e.name} ← ${e.prev_from}`);
        const left = p.unmatched || [];
        const notes = [];
        if (other.length) notes.push(T(`Taken from another contact with the same first and last name: ${other.join(' · ')}.`,
          `مأخوذ من جهة اتصال أخرى بنفس الاسم الأول والأخير: ${other.join(' · ')}.`));
        if (left.length) notes.push(T(`Not matched to any employee (left out; leavers?): ${left.map(x => `${x.partner} ${fmt(x.balance)}`).join(' · ')}. If one belongs to an employee, use Edit → Last provision.`,
          `غير مطابق لأي موظف (مستبعد؛ موظفون غادروا؟): ${left.map(x => `${x.partner} ${fmt(x.balance)}`).join(' · ')}. إذا كان أحدها لموظف، استخدم تعديل ← آخر مخصص.`));
        st.error = !p.split && p.total
          ? T(`The provision account ${p.account_label} has ${p.total.toLocaleString('en-US')} but not per employee (no partner on its lines): last provision per employee is left at 0; enter it if needed.`,
            `حساب المخصص ${p.account_label} رصيده ${p.total.toLocaleString('en-US')} لكن ليس حسب الموظف (بدون شريك على البنود): آخر مخصص لكل موظف = 0؛ أدخله إذا لزم.`)
          : p.detected ? T(`Last provision taken from ${p.account_label} (found automatically; change "Provision account" below if it is not the right one).`,
            `آخر مخصص مأخوذ من ${p.account_label} (تم إيجاده تلقائياً؛ غيّر "حساب المخصص" أدناه إذا لم يكن الصحيح).`) : '';
        if (notes.length) st.error = [st.error, ...notes].filter(Boolean).join(' ');
      };
      // UAE: leave salary provision account + each employee's last leave provision; the law follows the company's
      // country the first time (the user can still switch it).
      const takeLeave = d => {
        const cur = Indemnity._model().c;
        const patch = {};
        if (d.country === 'AE' && !cur.lawSet && cur.law !== 'uae') Object.assign(patch, { law: 'uae', days: 30 });
        const lp = d.leave_previous || {};
        if (!lp.missing) {
          if (lp.detected || !cur.lProvAcc) patch.lProvAcc = lp.account_label;
          if (!cur.lExpAcc && lp.expense_label) patch.lExpAcc = lp.expense_label;
        }
        if (Object.keys(patch).length) eoCfg(patch);
        const byPid = new Map((d.employees || []).map(x => [x.pid, x]));
        for (const e of st.emps) {
          const x = (e.pid && byPid.get(e.pid)) || (d.employees || []).find(y => y.name === e.name);
          if (x) Object.assign(e, { ltaken: x.ltaken, lalloc: x.lalloc, lprev: x.lprev });
        }
        if (Indemnity._model().c.law !== 'uae') return '';
        const notes = [];
        if (d.leave_types && d.leave_types.length) notes.push(T(`Annual leave taken${d.leave_allocations ? ' and allocated' : ''} from Odoo Time Off (${d.leave_types.join(', ')}).`,
          `الإجازات السنوية المأخوذة${d.leave_allocations ? ' والمخصصة' : ''} من إجازات أودو (${d.leave_types.join('، ')}).`));
        else notes.push(T('No annual leave type found in Odoo Time Off: leave days taken are 0; enter them per employee (Edit) if needed.',
          'لم يتم العثور على نوع إجازة سنوية في إجازات أودو: الأيام المأخوذة = 0؛ أدخلها لكل موظف (تعديل) إذا لزم.'));
        if (lp.missing) notes.push(T('The leave salary provision account was not found: choose it in Settings (Leave salary provision account); each employee\'s last leave provision then loads by itself.',
          'لم يتم العثور على حساب مخصص الإجازات: اختره في الإعدادات (حساب مخصص الإجازات)؛ يتم بعدها تحميل آخر مخصص إجازات لكل موظف تلقائياً.'));
        else if (!lp.split && lp.total) notes.push(T(`The leave provision account ${lp.account_label} has ${lp.total.toLocaleString('en-US')} but not per employee: last leave provision per employee is left at 0.`,
          `حساب مخصص الإجازات ${lp.account_label} رصيده ${lp.total.toLocaleString('en-US')} لكن ليس حسب الموظف: آخر مخصص إجازات لكل موظف = 0.`));
        else if (lp.detected) notes.push(T(`Last leave provision taken from ${lp.account_label} (found automatically).`, `آخر مخصص إجازات مأخوذ من ${lp.account_label} (تم إيجاده تلقائياً).`));
        if (lp.unmatched && lp.unmatched.length) notes.push(T(`Leave provision not matched to any employee (left out): ${lp.unmatched.map(x => `${x.partner} ${x.balance.toLocaleString('en-US', { maximumFractionDigits: 3 })}`).join(' · ')}.`,
          `مخصص إجازات غير مطابق لأي موظف (مستبعد): ${lp.unmatched.map(x => `${x.partner} ${x.balance.toLocaleString('en-US', { maximumFractionDigits: 3 })}`).join(' · ')}.`));
        return notes.join(' ');
      };
      const leaveAcc = () => (document.getElementById('eoLProvAcc') || {}).value || '';
      load.querySelector('#olEoLoad').addEventListener('click', async e => {
        const asOf = (root.querySelector('#eoDate') || {}).value || '';
        const prov = (root.querySelector('#eoProvAcc') || {}).value || '';
        busy(e.target, true);
        try {
          const d = await OL.get('/api/eosi_employees', { as_of: asOf, prov, lprov: leaveAcc() });
          if (!d.employees.length) throw new Error(T('No running contracts in Odoo for this company.', 'لا توجد عقود سارية في أودو لهذه الشركة.'));
          st.emps = d.employees.map(x => Object.assign({ id: U.uid() }, x));
          st.files = [T('Odoo HR contracts', 'عقود الموارد البشرية في أودو')];
          st.fromOdoo = App.companyId;
          takePrevious(d, d.employees);
          const ln = takeLeave(d);
          if (ln) st.error = [st.error, ln].filter(Boolean).join(' ');
        } catch (x) { st.error = T('Could not load from Odoo: ', 'تعذر التحميل من أودو: ') + x.message; }
        busy(e.target, false);
        App.rerender();
      });
      // Provision account or date changed after loading from Odoo: reload each employee's last provision.
      for (const id of ['#eoProvAcc', '#eoDate', '#eoLProvAcc']) {
        const el = root.querySelector(id);
        if (el) el.addEventListener('change', async () => {
          if (st.fromOdoo !== App.companyId || !st.emps.length) return;
          const prov = (document.getElementById('eoProvAcc') || {}).value || '';
          const asOf = (document.getElementById('eoDate') || {}).value || '';
          if (!prov.trim() && !leaveAcc().trim()) return;
          try {
            const d = await OL.get('/api/eosi_employees', { as_of: asOf, prov, lprov: leaveAcc() });
            if (prov.trim()) takePrevious(d, d.employees);
            const ln = takeLeave(d);
            if (ln) st.error = [st.error, ln].filter(Boolean).join(' ');
          } catch (x) { st.error = T('Could not load the last provision from Odoo: ', 'تعذر تحميل آخر مخصص من أودو: ') + x.message; }
          App.rerender();
        });
      }
      journalAC(root.querySelector('#eoJournal'));
      const xl = root.querySelector('#eoOdoo');
      if (!xl) return;
      const btn = document.createElement('button');
      btn.className = 'btn'; btn.type = 'button'; btn.id = 'olEoCreate'; btn.disabled = xl.disabled;
      btn.innerHTML = `${T('Create draft entries in Odoo', 'إنشاء القيود كمسودة في أودو')}`;
      xl.parentNode.insertBefore(btn, xl.nextSibling);
      const res = document.createElement('div'); res.innerHTML = resultHtml('eosi');
      after(xl.parentNode, res);
      btn.addEventListener('click', () => {
        // Employees loaded from Odoo carry their own contact id: use it instead of looking the name up.
        // The reversal of the last provision goes back to the contact the balance is on (it can be an older contact).
        // Leave salary reversals go back to the employee's own contact (the balance is read per contact).
        const pid = {}, prevPid = {};
        for (const e of st.emps) { if (e.pid) pid[e.name] = e.pid; prevPid[e.name] = e.prev_pid || e.pid; }
        const entries = entriesFromAoa(Indemnity._je());
        const kinds = Indemnity._jeKinds ? Indemnity._jeKinds() : entries.map((x, k) => ({ kind: k === 0 && Indemnity._model().prev ? 'rev' : 'new', part: 'eos' }));
        entries.forEach((e, k) => { for (const l of e.lines) {
          const kd = kinds[k] || {};
          const map = kd.kind === 'rev' && kd.part === 'eos' ? prevPid : pid;
          if (l.partner && map[l.partner]) l.partner = map[l.partner];
        } });
        createInOdoo('eosi', entries, btn);
      });
    });

    /* ---------- Bank: partners learned from Odoo's bank history and the user's own choices ----------
       Statements usually carry no names, so the label's specific words (account numbers, references, names)
       and the amount are matched against the team's past statement lines in Odoo that have a partner, and
       against what the user picked before on this page (saved on this PC, per company). */
    const BK = {};   // per Odoo company id: { promise, journals, items, exact, tokens, N, existing: {} }
    const normL = s => String(s || '').toLowerCase().replace(/\s+/g, ' ').trim();
    // Words of a label that can identify a partner. Left out: short words, short numbers (dates, invoice parts),
    // zero-padded cheque numbers (each payer's cheque book restarts), and yyyymmdd dates.
    const tokensOf = s => [...new Set((String(s || '').toLowerCase().match(/[a-z0-9؀-ۿ]+/g) || [])
      .filter(w => w.length >= 3 && !/^\d{1,5}$/.test(w) && !/^0{3,}\d*$/.test(w) && !/^20\d{6}$/.test(w)))];
    const amtKey = a => (Math.round((+a || 0) * 1000) / 1000).toFixed(3);
    const SUG = { min: 6, margin: 3, words: 2 };   // thresholds (checked on the companies' own history)
    const BANK_WORDS = new Set(('transfer transfers charge charges debit credit account accounts ipp inward outward vat value deposit '
      + 'cheque cheques chq post dated closed from the and for bank fee fees payment payments crt trf ref reference date amount '
      + 'kwd aed usd sar eur branch company llc wll general current salary salaries cash atm pos online mobile swift iban '
      + 'standing order instruction internal external local international outgoing incoming received paid return returned '
      + 'nbk kfh cbk byn boubyan burgan warba ahli gulf national kuwait dubai emirates enbd mashreq adcb fab rakbank '
      + 'final settlement refund security advance rent rental lease invoice inv pdc renewal '
      + 'تحويل رسوم ايداع إيداع سحب شيك حساب من الى إلى').split(/\s+/));
    const bankPrefs = () => prefs('bank');

    function indexBank(b) {
      const items = (b.history || []).map(h => Object.assign({ src: 'odoo' }, h))
        .concat((b.picks || []).map(x => Object.assign({ src: 'you' }, x)));
      b.N = items.length;
      b.exact = new Map(); b.tokens = new Map();
      const add = (k, it) => {
        const e = b.exact.get(k) || b.exact.set(k, new Map()).get(k);
        const x = e.get(it.p); e.set(it.p, { it: x ? x.it : it, n: (x ? x.n : 0) + 1 });
      };
      for (const it of items) {
        if (it.src === 'you') continue;
        add(normL(it.l) + '|' + amtKey(it.a), it); add(normL(it.l), it);
        for (const w of tokensOf(it.l)) {
          const tp = b.tokens.get(w) || b.tokens.set(w, { df: 0, parts: new Map() }).get(w);
          tp.df++; tp.parts.set(it.p, it);
        }
      }
      b.mine = new Map((b.picks || []).map(x => [normL(x.l), x]));
      b.amounts = new Map();   // partner -> set of amounts seen
      for (const it of items) (b.amounts.get(it.p) || b.amounts.set(it.p, new Set()).get(it.p)).add(amtKey(it.a));
    }

    function suggest(b, label, amount) {
      const mine = b.mine.get(normL(label));
      if (mine) return { p: mine.p, pid: mine.pid, src: 'you', why: T('Your earlier choice for this text', 'اختيارك السابق لهذا النص') };
      // Same text: with the same amount always; text alone only when it is specific (not "Final Settlement").
      const specific = tokensOf(label).some(w => /\d/.test(w) && w.length >= 6) || tokensOf(label).filter(w => !BANK_WORDS.has(w)).length >= 3;
      for (const k of specific ? [normL(label) + '|' + amtKey(amount), normL(label)] : [normL(label) + '|' + amtKey(amount)]) {
        const e = b.exact.get(k);
        // One partner only, and either a specific text or a pattern seen at least twice (e.g. "Bank Charges" 0.150).
        if (e && e.size === 1 && (specific || [...e.values()][0].n >= 2)) {
          const it = [...e.values()][0].it;
          return { p: it.p, pid: it.pid, src: 'odoo', why: T(`Same text in Odoo bank lines (${it.d || ''})`, `نفس النص في بنود البنك في أودو (${it.d || ''})`) };
        }
      }
      const score = new Map();
      const own = new Set(tokensOf(App.company().name));
      for (const w of tokensOf(label)) {
        const tp = b.tokens.get(w);
        // Only specific words count: not bank words, not the company's own name, not words found in many lines
        // (e.g. "charge", "transfer", the company's own name), and not words used for many partners.
        if (!tp || BANK_WORDS.has(w) || own.has(w) || tp.df > Math.max(3, b.N * 0.05) || tp.parts.size > 3) continue;
        const idf = Math.log(b.N / tp.df);
        for (const [p, it] of tp.parts) {
          const s = score.get(p) || score.set(p, { v: 0, words: [], it }).get(p);
          s.v += idf; s.words.push(w);
        }
      }
      for (const [p, s] of score) if ((b.amounts.get(p) || new Set()).has(amtKey(amount))) { s.v += 2; s.amt = true; }
      const ranked = [...score.entries()].sort((x, y) => y[1].v - x[1].v);
      const byAmount = () => {
        // Last resort: only ONE partner ever had exactly this amount (e.g. a tenant's rent). Weaker: says "check it".
        if (Math.abs(amount) < 100) return null;
        const who = [...b.amounts.entries()].filter(([, set]) => set.has(amtKey(amount))).map(([p]) => p);
        if (who.length !== 1) return null;
        const it = (b.history || []).find(h => h.p === who[0] && amtKey(h.a) === amtKey(amount)) || (b.picks || []).find(x => x.p === who[0]);
        return { p: who[0], pid: it && it.pid, src: 'odoo', weak: true,
          why: T(`Only ${who[0]} had exactly this amount before${it && it.d ? ' (' + it.d + ')' : ''}: check it`, `فقط ${who[0]} كان لديه هذا المبلغ بالضبط سابقاً${it && it.d ? ' (' + it.d + ')' : ''}: تحقق منه`) };
      };
      // (Tested on a real company's history: "same amount only" guessed wrong 5 times out of 7, so it is not used.)
      void byAmount;
      if (!ranked.length) return null;
      const [p, s] = ranked[0], second = ranked[1] ? ranked[1][1].v : 0;
      if (s.v < SUG.min || s.v - second < SUG.margin) return null;
      // Ordinary words alone ("fire", "safety") are not enough: an id-like word (6+ characters with digits) or SUG.words name words.
      if (!s.words.some(w => /\d/.test(w) && w.length >= 6) && s.words.length < SUG.words) return null;
      return { p, pid: s.it.pid, src: 'odoo', why: T(`Odoo bank history: matched on ${s.words.slice(0, 3).map(w => '"' + w + '"').join(', ')}${s.amt ? ' + same amount' : ''}`,
        `سجل البنك في أودو: تطابق ${s.words.slice(0, 3).map(w => '"' + w + '"').join('، ')}${s.amt ? ' + نفس المبلغ' : ''}`) };
    }

    function applyBank(st) {
      const b = BK[OL.cid()];
      if (!b || !b.exact || !st.rows) return;
      st.info.sugg = 0;
      for (const r of st.rows) {
        if (r.src === 'file' || r.src === 'manual') continue;
        const s = suggest(b, r.label, r.amount);
        if (s) { r.partner = s.p; r.pid = s.pid; r.src = s.src; r.why = s.why; st.info.sugg++; }
        else if (r.src === 'name') r.why = T('A contact\'s name is in the text (check it: it may be the payer, not the partner)', 'اسم جهة اتصال موجود في النص (تحقق: قد يكون الدافع وليس الشريك)');
      }
      markExisting(st);
    }

    // Lines already in Odoo (same bank journal, same date and amount): shown greyed and left out of the file.
    function markExisting(st) {
      const b = BK[OL.cid()], j = +bankPrefs().journal || 0;
      for (const r of st.rows) { r.inOdoo = false; r.skip = false; }
      if (!b || !j || !st.rows.length) return;
      const ds = st.rows.map(r => r.date).filter(Boolean).sort();
      const key = `${j}|${ds[0]}|${ds[ds.length - 1]}`;
      const ex = b.existing[key];
      if (!ex) {
        if (!b.loadingEx) {
          b.loadingEx = OL.get('/api/bank_data', { journal: j, from: ds[0], to: ds[ds.length - 1], history: 0 })
            .then(d => { b.existing[key] = d.existing || []; })
            .catch(e => { b.existing[key] = []; U.toast(T('Could not check Odoo for existing lines: ', 'تعذر فحص البنود الموجودة في أودو: ') + e.message); })
            .finally(() => { b.loadingEx = null; if (Bank._st().rows === st.rows) { markExisting(st); App.rerender(); } });
        }
        return;
      }
      const pool = new Map();
      for (const e of ex) { const k = e.d + '|' + amtKey(e.a); (pool.get(k) || pool.set(k, []).get(k)).push(e); }
      const skip = bankPrefs().skip !== false;
      st.info.inOdoo = 0;
      for (const r of st.rows) {
        const list = pool.get(r.date + '|' + amtKey(r.amount));
        if (list && list.length) {
          const e = list.shift();
          r.inOdoo = true; r.skip = skip; st.info.inOdoo++;
          r.inOdooTag = T('In Odoo', 'في أودو'); r.inOdooWhy = `${e.l}${e.p ? ' · ' + e.p : ''}`;
        }
      }
    }

    function loadBank(cid) {
      if (BK[cid]) return BK[cid].promise;
      const b = BK[cid] = { existing: {} };
      b.promise = OL.get('/api/bank_data', { history: 1 }).then(d => {
        Object.assign(b, d); indexBank(b);
        const st = Bank._st();
        if (OL.cid() === cid && st.rows.length) { applyBank(st); App.rerender(); }
        else if (OL.cid() === cid && App.view === 'bank') App.rerender();
      }).catch(e => { delete BK[cid]; U.toast(T('Could not load the bank history from Odoo: ', 'تعذر تحميل سجل البنك من أودو: ') + e.message); });
      return b.promise;
    }
    OL.bankHook = st => { const cid = OL.cid(); if (!cid) return; if (BK[cid] && BK[cid].exact) applyBank(st); else loadBank(cid); };
    OL._bank = { indexBank, suggest, SUG };   // for checking the matching quality

    // A partner typed or picked by the user: remember it for this text, and use it on the same text again.
    document.addEventListener('change', e => {
      const inp = e.target;
      if (!inp.matches || !inp.matches('.partner-cell input[data-f="partner"]') || !OL.cid()) return;
      const st = Bank._st(), r = st.rows[+inp.closest('tr').dataset.i];
      if (!r) return;
      const partner = inp.value.trim();
      const c = (App.data.contacts || []).find(x => x.name === partner);
      r.src = 'manual'; r.why = ''; r.pid = c ? c.odoo_id : null;
      const b = BK[OL.cid()];
      if (b && b.exact) {
        b.picks = (b.picks || []).filter(x => normL(x.l) !== normL(r.label));
        if (partner) b.picks.push({ l: r.label, p: partner, pid: r.pid, a: r.amount });
        indexBank(b);
        let more = 0;
        for (const o of st.rows) if (o !== r && o.src !== 'file' && o.src !== 'manual' && normL(o.label) === normL(r.label) && partner && o.partner !== partner) {
          o.partner = partner; o.pid = r.pid; o.src = 'you'; o.why = T('Your choice on another line with the same text', 'اختيارك على سطر آخر بنفس النص'); more++;
        }
        if (more) { U.toast(T(`Same partner filled on ${more} more line(s) with the same text.`, `تمت تعبئة نفس الشريك على ${more} سطر آخر بنفس النص.`)); App.rerender(); }
      }
      OL.post('/api/bank_learn', { company: OL.cid(), items: [{ label: r.label, partner, pid: r.pid, amount: r.amount }] })
        .catch(x => U.toast(T('Could not save your choice: ', 'تعذر حفظ اختيارك: ') + x.message));
    });

    wrapMount(Bank, root => {
      const cid = OL.cid(), b = BK[cid];
      if (!b || !b.exact) loadBank(cid);
      const st = Bank._st(), p = bankPrefs();
      const js = (b && b.journals) || [];
      const nOdoo = b && b.history ? b.history.length : 0, nYou = b && b.picks ? b.picks.length : 0;
      const box = card(`<h3 style="margin-top:0">${tag}${T('Partners and duplicates from Odoo', 'الشركاء والتكرار من أودو')}</h3>
        <p class="muted small" style="margin-top:0">${!b || !b.exact ? `<span class="spinner"></span> ${T('Loading the bank history from Odoo…', 'جارٍ تحميل سجل البنك من أودو…')}`
          : T(`Partners are suggested from ${nOdoo.toLocaleString('en-US')} past bank lines in Odoo and ${nYou.toLocaleString('en-US')} of your own choices. Every partner you pick is remembered for next time.`,
            `يتم اقتراح الشركاء من ${nOdoo.toLocaleString('en-US')} بند بنك سابق في أودو و${nYou.toLocaleString('en-US')} من اختياراتك. كل شريك تختاره يُحفظ للمرة القادمة.`)}</p>
        <div class="row" style="align-items:flex-end;flex-wrap:wrap">
          <label class="field">${T('Bank journal in Odoo (to find lines already imported)', 'يومية البنك في أودو (لإيجاد البنود المستوردة مسبقاً)')}
            <select id="olBkJr"><option value="">${T('— choose —', '— اختر —')}</option>${js.map(j => `<option value="${j.id}" ${String(j.id) === String(p.journal) ? 'selected' : ''}>${esc(j.name)}</option>`).join('')}</select></label>
          <label class="row" style="gap:6px"><input type="checkbox" id="olBkSkip" ${p.skip !== false ? 'checked' : ''}> ${T('Leave out lines already in Odoo', 'استبعاد البنود الموجودة في أودو')}</label>
        </div>
        ${st.rows.length ? `<div style="margin-top:10px">
          ${st.info.sugg ? `<div class="notice info">${T(`Partner suggested on ${st.info.sugg} line(s): purple mark = Odoo history, green = your earlier choice. Point at the partner to see why, and check them.`,
            `تم اقتراح الشريك على ${st.info.sugg} سطر: العلامة البنفسجية = سجل أودو، الخضراء = اختيارك السابق. مرّر المؤشر على الشريك لمعرفة السبب وتحقق منها.`)}</div>` : ''}
          ${p.journal && st.info.inOdoo ? `<div class="notice warn">${T(`${st.info.inOdoo} line(s) are already in Odoo (same date and amount in this journal)${p.skip !== false ? ': greyed and left out of the file' : ''}.`,
            `${st.info.inOdoo} سطر موجود مسبقاً في أودو (نفس التاريخ والمبلغ في هذه اليومية)${p.skip !== false ? ': باللون الباهت ومستبعد من الملف' : ''}.`)}</div>`
            : p.journal && !(b && b.loadingEx) ? `<div class="notice ok">✓ ${T('None of these lines are in this Odoo journal yet.', 'لا يوجد أي من هذه البنود في يومية أودو هذه بعد.')}</div>` : ''}
        </div>` : ''}`);
      const first = root.querySelector('.card');
      after(first, box);
      box.querySelector('#olBkJr').addEventListener('change', e => {
        savePrefs('bank', Object.assign(bankPrefs(), { journal: e.target.value }));
        if (st.rows.length) markExisting(st);
        App.rerender();
      });
      box.querySelector('#olBkSkip').addEventListener('change', e => {
        savePrefs('bank', Object.assign(bankPrefs(), { skip: e.target.checked }));
        if (st.rows.length) markExisting(st);
        App.rerender();
      });
    });

    /* ---------- Dashboard: treasury & rental, live from Odoo for the company chosen at the top ---------- */
    OL.recUrl = (model, id) => (session.major >= 18 ? `${session.url}/odoo/${model}/${id}`
      : `${session.url}/web#model=${model}&id=${id}&view_type=form&cids=${OL.cid()}`);
    const DB = { cid: null, data: null, loading: false, error: '', at: null };
    function loadDash() {
      const cid = OL.cid();
      if (!cid) return;
      DB.loading = true; DB.error = '';
      if (App.view === 'dashboard') App.rerender();
      OL.get('/api/dashboard').then(d => { if (OL.cid() === cid) { DB.data = d; DB.cid = cid; DB.at = new Date(); } })
        .catch(e => { DB.error = e.message; DB.cid = cid; DB.data = null; })
        .finally(() => { DB.loading = false; if (App.view === 'dashboard') App.rerender(); });
    }
    const STATUS_FD = { draft: ['Draft', 'مسودة', 'soon'], in_progress: ['In progress', 'جارية', 'ok'], to_close: ['To close', 'للإغلاق', 'warn'],
      closed: ['Closed', 'مغلقة', 'soon'], renewed: ['Renewed', 'مجددة', 'soon'], cancelled: ['Cancelled', 'ملغاة', 'soon'] };
    const STATUS_CT = { draft: ['Draft', 'مسودة', 'soon'], pending_approval: ['Pending approval', 'بانتظار الموافقة', 'warn'], approved: ['Approved', 'معتمد', 'ok'],
      active: ['Active', 'ساري', 'ok'], expired: ['Expired', 'منتهي', 'bad'], under_settlement: ['Under settlement', 'قيد التسوية', 'warn'],
      settled: ['Settled', 'مسوّى', 'soon'], renewed: ['Renewed', 'مجدد', 'soon'], cancelled: ['Cancelled', 'ملغى', 'soon'] };
    const st2 = (map, k) => { const x = map[k] || [k, k, 'soon']; return `<span class="badge ${x[2]}">${esc(T(x[0], x[1]))}</span>`; };
    const KIND = { bank: ['Bank & cash', 'البنوك والنقد'], deposits: ['Fixed deposit accounts', 'حسابات الودائع'],
      cheques: ['Cheques under collection', 'شيكات برسم التحصيل'], receivables: ['Receivables', 'الذمم المدينة'] };
    const dayDiff = (a, b) => Math.round((Date.parse(a + 'T00:00:00Z') - Date.parse(b + 'T00:00:00Z')) / 864e5);
    const monthName = ym => { const [y, m] = ym.split('-'); return new Date(Date.UTC(+y, +m - 1, 1)).toLocaleString(AR() ? 'ar' : 'en-GB', { month: 'short', timeZone: 'UTC' }) + ' ' + y.slice(2); };

    function dashHtml(d) {
      const dec = d.dec, cur = esc(d.currency);
      const money = v => (+v || 0).toLocaleString('en-US', { minimumFractionDigits: dec, maximumFractionDigits: dec });
      const big = v => (+v || 0).toLocaleString('en-US', { maximumFractionDigits: 0 });
      const sum = (rows, f) => rows.reduce((s, r) => s + (+f(r) || 0), 0);
      const acc = d.accounts || [];
      const of = k => acc.filter(a => a.kind === k);
      const fds = d.fixed_deposits && d.fixed_deposits.length ? d.fixed_deposits : null, live = fds ? fds.filter(f => ['in_progress', 'to_close'].includes(f.status)) : null;
      const pays = d.payments || [], overdue = pays.filter(p => p.due_date && p.due_date < d.today), upcoming = pays.filter(p => !(p.due_date && p.due_date < d.today));
      const kpi = (label, v, sub, cls) => `<div class="stat" style="min-width:170px;flex:1"><b style="font-size:20px" class="${cls || ''}">${big(v)}</b><span>${label}</span>${sub ? `<div class="muted small">${sub}</div>` : ''}</div>`;
      const invOpen = sum(d.invoices, r => r.open);
      const hasRent = !!(d.payments && (d.payments.length || (d.contracts || []).length));
      const kpis = [
        kpi(T('Bank & cash', 'البنوك والنقد'), sum(of('bank'), a => a.balance), `${of('bank').length} ${T('accounts', 'حسابات')}`),
        live ? kpi(T('Fixed deposits running', 'ودائع جارية'), sum(live, f => f.amount), `${live.length} ${T('deposits', 'ودائع')}`)
          : of('deposits').length ? kpi(T('Fixed deposits', 'الودائع الثابتة'), sum(of('deposits'), a => a.balance), '') : '',
        of('cheques').length ? kpi(T('Cheques under collection', 'شيكات برسم التحصيل'), sum(of('cheques'), a => a.balance), '') : '',
        kpi(T('Receivables', 'الذمم المدينة'), sum(of('receivables'), a => a.balance), `${of('receivables').length} ${T('accounts', 'حسابات')}`),
        hasRent ? kpi(T('Rent overdue', 'إيجارات متأخرة'), sum(overdue, p => p.remaining), `${overdue.length} ${T('payments', 'دفعات')}`, overdue.length ? 'neg' : '') : '',
        hasRent ? kpi(T('Rent due in 90 days', 'إيجارات مستحقة خلال 90 يوماً'), sum(upcoming, p => p.remaining), `${upcoming.length} ${T('payments', 'دفعات')}`) : '',
        kpi(T('Invoices still open (12 months)', 'فواتير مفتوحة (12 شهراً)'), invOpen, ''),
      ].join('');

      // Balances by account, with a bar against the largest one.
      // Bars compare accounts of the same type (cheques under collection would otherwise dwarf everything).
      const maxOf = k => Math.max(1, ...of(k).map(a => Math.abs(a.balance)));
      const maxB = {}; for (const k of Object.keys(KIND)) maxB[k] = maxOf(k);
      const balTable = `<div class="table-wrap"><table><thead><tr><th>${T('Type', 'النوع')}</th><th>${T('Account', 'الحساب')}</th><th class="num">${T('Balance', 'الرصيد')} (${cur})</th><th style="width:30%"></th></tr></thead><tbody>
        ${acc.map(a => `<tr><td class="muted small">${esc(T(...KIND[a.kind]))}</td><td>${esc(a.code)} ${esc(a.name)}</td><td class="num ${a.balance < 0 ? 'neg' : ''}">${money(a.balance)}</td>
          <td><div style="height:8px;border-radius:4px;background:var(--brand);opacity:.75;width:${(Math.abs(a.balance) / maxB[a.kind] * 100).toFixed(1)}%"></div></td></tr>`).join('')}
        </tbody></table></div>`;

      // Invoices by month: collected + still open = invoiced (stacked bars).
      const inv = d.invoices, maxI = Math.max(1, ...inv.map(m => m.invoiced)), W = 720, H = 220, P = 28, bw = (W - P) / inv.length;
      const bars = inv.map((m, i) => {
        const x = P + i * bw + bw * 0.18, w = bw * 0.64, hC = (m.collected / maxI) * (H - 50), hO = (m.open / maxI) * (H - 50);
        const tip = `${monthName(m.month)}: ${T('invoiced', 'مفوتر')} ${money(m.invoiced)} · ${T('collected', 'محصل')} ${money(m.collected)} · ${T('open', 'مفتوح')} ${money(m.open)} · ${m.count} ${T('invoices', 'فواتير')}`;
        return `<g><title>${esc(tip)}</title>
          <rect x="${x}" y="${H - 24 - hC}" width="${w}" height="${Math.max(hC, 0)}" fill="var(--ok)" rx="2"></rect>
          <rect x="${x}" y="${H - 24 - hC - hO}" width="${w}" height="${Math.max(hO, 0)}" fill="var(--warn)" rx="2"></rect>
          <text x="${x + w / 2}" y="${H - 8}" text-anchor="middle" font-size="11" fill="var(--muted)">${esc(monthName(m.month))}</text></g>`;
      }).join('');
      const invChart = `<svg viewBox="0 0 ${W} ${H}" style="width:100%;height:auto;display:block" role="img" aria-label="${esc(T('Customer invoices by month', 'فواتير العملاء حسب الشهر'))}">
        <line x1="${P}" x2="${W}" y1="${H - 24}" y2="${H - 24}" stroke="var(--border)"></line>${bars}</svg>
        <div class="row small" style="gap:14px;margin-top:6px"><span><span style="display:inline-block;width:10px;height:10px;border-radius:2px;background:var(--ok)"></span> ${T('Collected', 'محصل')}</span>
        <span><span style="display:inline-block;width:10px;height:10px;border-radius:2px;background:var(--warn)"></span> ${T('Still open', 'مفتوح')}</span>
        <span class="muted">${T('Point at a bar for the figures.', 'مرّر المؤشر على العمود لرؤية الأرقام.')} ${T('Total invoiced', 'إجمالي المفوتر')}: ${money(sum(inv, m => m.invoiced))}</span></div>`;

      // Fixed deposits: running ones first (soonest maturity first), the rest folded.
      let fdHtml = '';
      if (fds) {
        const row = f => {
          const left = f.maturity_date ? dayDiff(f.maturity_date, d.today) : null;
          const soon = left != null && left >= 0 && left <= 30 && ['in_progress', 'to_close'].includes(f.status);
          return `<tr><td>${esc(f.ref)}</td><td>${st2(STATUS_FD, f.status)}${soon ? ` <span class="badge warn">${T(`matures in ${left} d`, `تستحق خلال ${left} يوم`)}</span>` : ''}</td>
            <td>${esc(f.bank)}</td><td class="num">${money(f.amount)}</td><td class="num">${(+f.rate).toFixed(2)}%</td>
            <td>${esc(fd(f.value_date))}</td><td>${esc(fd(f.maturity_date))}</td><td class="num">${f.days}</td><td class="num">${money(f.interest)}</td></tr>`;
        };
        const head = `<thead><tr><th>${T('Deposit', 'الوديعة')}</th><th>${T('Status', 'الحالة')}</th><th>${T('Bank', 'البنك')}</th><th class="num">${T('Amount', 'المبلغ')}</th><th class="num">${T('Rate', 'النسبة')}</th>
          <th>${T('Value date', 'تاريخ البدء')}</th><th>${T('Maturity', 'الاستحقاق')}</th><th class="num">${T('Days', 'الأيام')}</th><th class="num">${T('Expected interest', 'الفائدة المتوقعة')}</th></tr></thead>`;
        const rest = fds.filter(f => !live.includes(f));
        fdHtml = `<div class="card" id="dbFd"><h2 style="margin-top:0">${T('Fixed deposits', 'الودائع الثابتة')}</h2>
          ${live.length ? `<div class="table-wrap"><table class="au-table">${head}<tbody>${live.slice().sort((a, b) => a.maturity_date.localeCompare(b.maturity_date)).map(row).join('')}
            <tr class="au-total"><td colspan="3">${T('Total running', 'إجمالي الجارية')}</td><td class="num">${money(sum(live, f => f.amount))}</td><td colspan="4"></td><td class="num">${money(sum(live, f => f.interest))}</td></tr></tbody></table></div>`
            : `<p class="muted">${T('No running deposits.', 'لا توجد ودائع جارية.')}</p>`}
          ${rest.length ? `<details style="margin-top:8px"><summary class="small">${T(`Closed, renewed and other deposits (${rest.length})`, `ودائع مغلقة ومجددة وغيرها (${rest.length})`)}</summary>
            <div class="table-wrap"><table>${head}<tbody>${rest.map(row).join('')}</tbody></table></div></details>` : ''}
          <p class="muted small" style="margin:6px 0 0">${T('Expected interest = amount × rate × days ÷ 360.', 'الفائدة المتوقعة = المبلغ × النسبة × الأيام ÷ 360.')}</p></div>`;
      }

      // Rental contracts: count per status, then ending soonest first.
      let ctHtml = '';
      if (d.contracts && d.contracts.length) {
        const cts = d.contracts, counts = {};
        for (const x of cts) counts[x.status] = (counts[x.status] || 0) + 1;
        const order = ['active', 'approved', 'under_settlement', 'expired', 'pending_approval', 'draft', 'renewed', 'settled'];
        const shown = cts.filter(x => !['renewed', 'settled'].includes(x.status)).sort((a, b) => order.indexOf(a.status) - order.indexOf(b.status) || (a.end || '').localeCompare(b.end || ''));
        const others = cts.filter(x => !shown.includes(x));
        const row = x => {
          const left = x.end ? dayDiff(x.end, d.today) : null;
          return `<tr><td><a href="${esc(OL.recUrl('forge.contract', x.id))}" target="_blank" rel="noopener">${esc(x.contract)}</a></td><td>${st2(STATUS_CT, x.status)}${x.overdue ? ` <span class="badge bad">${T('overdue', 'متأخر')}</span>` : ''}
            ${x.status === 'active' && left != null && left >= 0 && left <= 90 ? ` <span class="badge warn">${T(`ends in ${left} d`, `ينتهي خلال ${left} يوم`)}</span>` : ''}</td>
            <td>${esc(x.tenant)}</td><td>${esc(x.unit)}</td><td>${esc(x.property)}</td><td>${esc(fd(x.start))}</td><td>${esc(fd(x.end))}</td>
            <td class="num">${money(x.annual_rent)}</td><td class="num">${money(x.collected)}</td><td class="num ${x.remaining > 0 ? 'neg' : ''}">${money(x.remaining)}</td></tr>`;
        };
        const head = `<thead><tr><th>${T('Contract', 'العقد')}</th><th>${T('Status', 'الحالة')}</th><th>${T('Tenant', 'المستأجر')}</th><th>${T('Unit', 'الوحدة')}</th><th>${T('Property', 'العقار')}</th>
          <th>${T('Start', 'البداية')}</th><th>${T('End', 'النهاية')}</th><th class="num">${T('Annual rent', 'الإيجار السنوي')}</th><th class="num">${T('Collected', 'المحصل')}</th><th class="num">${T('Remaining', 'المتبقي')}</th></tr></thead>`;
        const nMgr = cts.filter(x => x.role === 'manager').length, nOwn = cts.length - nMgr;
        ctHtml = `<div class="card" id="dbContracts"><h2 style="margin-top:0">${T('Rental contracts', 'عقود الإيجار')} <span class="muted small">(${cts.length})</span></h2>
          <p class="muted small" style="margin:0 0 8px">${T(`Contracts this company manages (${nMgr}) or owns through the contract's "Companies" list (${nOwn}).`,
            `عقود تديرها هذه الشركة (${nMgr}) أو تملكها عبر قائمة "الشركات" في العقد (${nOwn}).`)}</p>
          <div class="row" style="gap:6px;margin-bottom:10px">${order.filter(k => counts[k]).map(k => `${st2(STATUS_CT, k)} <b class="small">${counts[k]}</b>`).join(' &nbsp; ')}</div>
          ${shown.length ? `<div class="table-wrap"><table>${head}<tbody>${shown.map(row).join('')}</tbody></table></div>` : ''}
          ${others.length ? `<details style="margin-top:8px"><summary class="small">${T(`Renewed and settled contracts (${others.length})`, `عقود مجددة ومسواة (${others.length})`)}</summary>
            <div class="table-wrap"><table>${head}<tbody>${others.map(row).join('')}</tbody></table></div></details>` : ''}</div>`;
      }

      // Open rent payments: overdue first, then the next 90 days.
      let payHtml = '';
      if (hasRent) {
        const METHOD = { cash: ['Cash', 'نقداً'], cheque: ['Cheque', 'شيك'], bank_transfer: ['Transfer', 'تحويل'], card: ['Card', 'بطاقة'] };
        const row = p => {
          const late = p.due_date && p.due_date < d.today ? dayDiff(d.today, p.due_date) : 0;
          return `<tr><td>${esc(fd(p.due_date))}${late ? ` <span class="badge bad">${T(`${late} d late`, `متأخر ${late} يوم`)}</span>` : ''}</td><td>${esc(p.tenant)}</td><td>${esc(p.unit)}</td><td>${esc(p.category)}</td>
            <td class="num">${money(p.amount)}</td><td class="num">${money(p.paid)}</td><td class="num"><b>${money(p.remaining)}</b></td>
            <td>${esc(T(...(METHOD[p.method] || [p.method, p.method])))}${p.cheque_held ? ` <span class="badge ok">${T('cheque held', 'شيك مستلم')}</span>` : ''}</td>
            <td class="small muted">${esc(p.invoice_status === 'invoiced' ? T('Invoiced', 'مفوتر') : p.invoice_status === 'not_invoiced' ? T('Not invoiced', 'غير مفوتر') : '')}</td><td class="small muted">${esc(p.contract)}</td></tr>`;
        };
        const head = `<thead><tr><th>${T('Due', 'الاستحقاق')}</th><th>${T('Tenant', 'المستأجر')}</th><th>${T('Unit', 'الوحدة')}</th><th>${T('Type', 'النوع')}</th><th class="num">${T('Amount', 'المبلغ')}</th>
          <th class="num">${T('Paid', 'المدفوع')}</th><th class="num">${T('Remaining', 'المتبقي')}</th><th>${T('Method', 'الطريقة')}</th><th>${T('Invoice', 'الفاتورة')}</th><th>${T('Contract', 'العقد')}</th></tr></thead>`;
        const part = (title, rows) => rows.length ? `<h3 style="margin:12px 0 6px">${title} <span class="muted small">(${rows.length} · ${money(sum(rows, p => p.remaining))})</span></h3>
          <div class="table-wrap" style="max-height:420px;overflow:auto"><table>${head}<tbody>${rows.map(row).join('')}</tbody></table></div>` : '';
        payHtml = `<div class="card" id="dbPayments"><h2 style="margin-top:0">${T('Open rent payments', 'دفعات الإيجار المفتوحة')}</h2>
          <p class="muted small" style="margin-top:0">${T('Valid incoming contract payments not fully paid, due up to 90 days from today.', 'دفعات العقود الواردة السارية غير المسددة بالكامل، المستحقة حتى 90 يوماً من اليوم.')}</p>
          ${part(T('Overdue', 'متأخرة'), overdue)}${part(T('Due in the next 90 days', 'مستحقة خلال 90 يوماً'), upcoming)}
          ${!pays.length ? `<p class="muted">${T('Nothing open.', 'لا يوجد شيء مفتوح.')}</p>` : ''}</div>`;
      }

      return `<div class="card"><div class="stats" style="margin:0">${kpis}</div></div>
        <div class="card" id="dbBalances"><h2 style="margin-top:0">${T('Balances by account', 'الأرصدة حسب الحساب')}</h2>${acc.length ? balTable : `<p class="muted">${T('No bank or receivable accounts found.', 'لا توجد حسابات بنوك أو ذمم.')}</p>`}</div>
        <div class="card" id="dbInvoices"><h2 style="margin-top:0">${T('Customer invoices, last 12 months', 'فواتير العملاء، آخر 12 شهراً')}</h2>${invChart}</div>
        ${fdHtml}${ctHtml}${payHtml}`;
    }

    Views.dashboard = {
      render() {
        const d = DB.cid === OL.cid() ? DB.data : null;
        const when = DB.at ? DB.at.toLocaleTimeString(AR() ? 'ar' : 'en-GB', { hour: '2-digit', minute: '2-digit' }) : '';
        return `<div class="page-head"><h1>${T('Dashboard', 'لوحة المعلومات')}</h1>
            <p class="muted">${esc(App.company().name)} · ${T('treasury and rental figures, live from Odoo', 'أرقام الخزينة والإيجارات مباشرة من أودو')}${d ? ` · ${T('as at', 'كما في')} ${esc(fd(d.today))}, ${T('read at', 'قُرئت الساعة')} ${esc(when)} · ${esc(d.currency)}` : ''}</p></div>
          ${!OL.cid() ? `<div class="notice warn">${T('Choose an Odoo company at the top.', 'اختر شركة من أودو في الأعلى.')}</div>` : `
          <div class="row" style="margin-bottom:12px"><button class="btn ghost" id="dbRefresh" type="button" ${DB.loading ? 'disabled' : ''}>${T('Refresh from Odoo', 'تحديث من أودو')}</button>
            ${DB.loading ? `<span class="spinner"></span> <span class="muted small">${T('Reading Odoo…', 'جارٍ القراءة من أودو…')}</span>` : ''}</div>
          ${DB.error && DB.cid === OL.cid() ? `<div class="notice bad">${T('Could not load from Odoo: ', 'تعذر التحميل من أودو: ')}${esc(DB.error)}</div>` : ''}
          ${d ? dashHtml(d) : ''}`}`;
      },
      mount(root) {
        const b = root.querySelector('#dbRefresh');
        if (b) b.addEventListener('click', loadDash);
        if (OL.cid() && DB.cid !== OL.cid() && !DB.loading) loadDash();
      },
    };

    /* ---------- GL Analysis ---------- */
    // Link to an entry in Odoo (Odoo 17: /web#…; Odoo 18+: /odoo/<model>/<id>).
    OL.moveUrl = id => (session.major >= 18 ? `${session.url}/odoo/account.move/${id}`
      : `${session.url}/web#model=account.move&id=${id}&view_type=form&cids=${OL.cid()}`);
    // Correcting entries the user queued with "Fix" (per company).
    OL.fixes = {};
    const fixList = () => (OL.fixes[App.companyId] = OL.fixes[App.companyId] || []);
    OL.fixLabel = l => (fixList().some(f => f.lid === l.lid) ? T('✓ In fix list', '✓ في قائمة التصحيح') : T('Fix', 'تصحيح'));
    const r3 = v => Math.round(v * 1000) / 1000;

    // The usual account of a finding = the most used account that is not marked odd.
    function usualAccount(g) {
      const best = (g.chips || []).filter(c => !c.odd).sort((a, b) => b.n - a.n)[0];
      return best ? best.name : '';
    }
    document.addEventListener('click', e => {
      const b = e.target.closest && e.target.closest('[data-fix]');
      if (!b || !GL._state.odoo) return;
      const l = GL._state.lines.find(x => x.n === +b.dataset.fix);
      if (!l || fixList().some(f => f.lid === l.lid)) return;
      const g = GL._group(+b.dataset.fixg) || {};
      fixList().push({ lid: l.lid, mid: l.mid, move: l.move, date: l.date, label: l.label, partner: l.partner, pid: l.pid, ad: l.ad,
        from: l.accName || l.account, fromCode: l.code || String(l.account).split(' ')[0], amt: r3(l.debit - l.credit),
        to: usualAccount(g) === (l.accName || l.account) ? '' : usualAccount(g), on: l.date });
      b.textContent = OL.fixLabel(l);
      drawTray();
    });

    function fixEntries(list, journal) {
      return list.map(f => {
        const ref = T(`Correction of ${f.move}`, `تصحيح ${f.move}`);
        const label = `${ref}: ${f.label}`.slice(0, 250);
        const partner = f.pid || f.partner || '';
        const base = { partner, label };
        if (f.ad) base.analytic_distribution = f.ad;   // move the analytic amounts too
        return { date: f.on, journal, ref, lines: [
          Object.assign({}, base, { account: f.to.split(' ')[0], debit: Math.max(f.amt, 0), credit: Math.max(-f.amt, 0) }),
          Object.assign({}, base, { account: f.fromCode, debit: Math.max(-f.amt, 0), credit: Math.max(f.amt, 0) }),
        ] };
      });
    }
    function fixAoa(list, journal) {
      const out = [['Date', 'Journal', 'Reference', 'Journal Items/Account', 'Journal Items/Partner', 'Journal Items/Label', 'Journal Items/Debit', 'Journal Items/Credit']];
      fixEntries(list, journal).forEach((e, k) => e.lines.forEach((l, i) =>
        out.push([i ? '' : fd(e.date), i ? '' : journal, i ? '' : e.ref, l.account, list[k].partner, l.label, l.debit, l.credit])));
      return out;
    }

    function drawTray() {
      const root = document.getElementById('main');
      let box = document.getElementById('olFixTray');
      const list = fixList();
      if (!list.length && !OL.results.gl) { if (box) box.remove(); return; }
      if (!box) {
        box = card('');
        box.id = 'olFixTray';
        const anchor = root.querySelector('.gl-checks');
        after(anchor ? anchor.closest('.card') : root.lastElementChild, box);
      }
      const p = prefs('glfix');
      const money = v => Math.abs(v).toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 3 });
      box.innerHTML = `<h3 style="margin-top:0">${tag}${T('Fix list: correcting entries', 'قائمة التصحيح: قيود التصحيح')} (${list.length})</h3>
        <p class="muted small" style="margin-top:0">${T('Each line is moved from the account used to the right account (same partner, label and analytics). Choose the right account and the date (default: the original date; use an open period).',
          'كل سطر يُنقل من الحساب المستخدم إلى الحساب الصحيح (نفس الشريك والبيان والتحليل). اختر الحساب الصحيح والتاريخ (الافتراضي: التاريخ الأصلي؛ استخدم فترة مفتوحة).')}</p>
        ${list.length ? `<div class="table-wrap"><table>
          <thead><tr><th>${t('gl_h_move')}</th><th>${t('h_label')}</th><th>${t('h_partner')}</th><th class="num">${T('Amount', 'المبلغ')}</th>
            <th>${T('From account', 'من حساب')}</th><th>${T('To account', 'إلى حساب')}</th><th>${t('h_date')}</th><th></th></tr></thead>
          <tbody>${list.map((f, i) => `<tr>
            <td dir="ltr"><a href="${esc(OL.moveUrl(f.mid))}" target="_blank" rel="noopener">${esc(f.move)}</a></td>
            <td>${esc(f.label)}</td><td>${esc(f.partner)}</td>
            <td class="num">${money(f.amt)} ${f.amt >= 0 ? T('Dr', 'مدين') : T('Cr', 'دائن')}</td>
            <td>${esc(f.from)}</td>
            <td><input data-fto="${i}" value="${esc(f.to)}" placeholder="${T('Choose account', 'اختر الحساب')}" style="width:240px"></td>
            <td><input data-fon="${i}" type="date" value="${esc(f.on)}"></td>
            <td><button class="btn ghost sm" type="button" data-frm="${i}">×</button></td></tr>`).join('')}
          </tbody></table></div>
          <div class="row" style="align-items:flex-end;margin-top:10px;flex-wrap:wrap">
            <label class="field">${T('Journal', 'اليومية')}<input id="olFixJr" value="${esc(p.journal || 'MISC')}" style="width:110px"></label>
            <button class="btn" id="olFixCreate" type="button">${T(`Create ${list.length} correcting draft${list.length > 1 ? 's' : ''} in Odoo`, `إنشاء ${list.length} قيد تصحيح كمسودة في أودو`)}</button>
            <button class="btn ghost" id="olFixXlsx" type="button">${T('Export (Excel)', 'تصدير (Excel)')}</button>
            <button class="btn ghost" id="olFixClear" type="button">${T('Clear list', 'مسح القائمة')}</button>
          </div>` : ''}
        <div>${resultHtml('gl')}</div>`;
      const q = s => box.querySelector(s);
      box.querySelectorAll('[data-fto]').forEach(inp => {
        accAC(inp);
        inp.addEventListener('change', () => { list[+inp.dataset.fto].to = inp.value.trim(); });
      });
      box.querySelectorAll('[data-fon]').forEach(inp => inp.addEventListener('change', () => { list[+inp.dataset.fon].on = inp.value; }));
      box.querySelectorAll('[data-frm]').forEach(b => b.addEventListener('click', () => { list.splice(+b.dataset.frm, 1); App.rerender(); }));
      if (!list.length) return;
      journalAC(q('#olFixJr'));
      const ready = () => {
        const jr = q('#olFixJr').value.trim();
        savePrefs('glfix', { journal: jr });
        const bad = list.filter(f => !f.to || f.to.split(' ')[0] === f.fromCode);
        if (bad.length) { U.toast(T(`Choose a different "To account" for ${bad.map(f => f.move).join(', ')}.`, `اختر "إلى حساب" مختلفاً لـ ${bad.map(f => f.move).join('، ')}.`)); return null; }
        return jr;
      };
      q('#olFixCreate').addEventListener('click', async e => {
        const jr = ready(); if (jr == null) return;
        const before = OL.results.gl;
        await createInOdoo('gl', fixEntries(list, jr), e.target);
        const r = OL.results.gl;
        if (r !== before && r && r.created && r.created.length && !r.error) { list.length = 0; App.rerender(); }
      });
      q('#olFixXlsx').addEventListener('click', () => { const jr = ready(); if (jr != null) exportAoa(`GL-corrections-${U.safeName(App.company().name)}.xlsx`, fixAoa(list, jr)); });
      q('#olFixClear').addEventListener('click', () => { list.length = 0; delete OL.results.gl; App.rerender(); });
    }

    wrapMount(GL, root => {
      const st = GL._state;
      const first = root.querySelector('.card');
      const p = prefs('gl');
      const y = new Date().getFullYear();
      const d0 = p.from || `${y}-01-01`, d1 = p.to || new Date().toISOString().slice(0, 10);
      const load = card(`<h3 style="margin-top:0">${tag}${T('Journal items from Odoo', 'القيود من أودو')}</h3>
        <p class="muted small" style="margin-top:0">${T('All posted journal items of the period come straight from Odoo: no export to upload. Entry numbers open the entry in Odoo, and odd lines get a "Fix" button.',
          'كل القيود المرحّلة في الفترة تأتي مباشرة من أودو: بدون رفع ملف. رقم القيد يفتحه في أودو، والأسطر الشاذة لها زر "تصحيح".')}</p>
        <div class="row" style="align-items:flex-end;flex-wrap:wrap">
          <label class="field">${T('From', 'من')}<input type="date" id="olGlFrom" value="${esc(d0)}"></label>
          <label class="field">${T('To', 'إلى')}<input type="date" id="olGlTo" value="${esc(d1)}"></label>
          <button class="btn" id="olGlLoad" type="button">${T('Load from Odoo', 'تحميل من أودو')}</button>
        </div>`);
      if (first) first.parentNode.insertBefore(load, first.nextSibling); else root.appendChild(load);
      load.querySelector('#olGlLoad').addEventListener('click', async e => {
        let from = load.querySelector('#olGlFrom').value, to = load.querySelector('#olGlTo').value;
        if (!from || !to) return;
        if (from > to) [from, to] = [to, from];
        savePrefs('gl', { from, to });
        busy(e.target, true);
        try {
          const d = await OL.get('/api/gl_data', { from, to });
          if (!d.lines.length) throw new Error(T('No posted journal items in this period.', 'لا توجد قيود مرحّلة في هذه الفترة.'));
          const H = ['Date', 'Journal Entry', 'Journal', 'Account', 'Partner', 'Product', 'Label', 'Reference', 'Analytic', 'Debit', 'Credit'];
          Object.assign(st, { odoo: true, fileName: `Odoo · ${App.company().name} · ${fd(from)} – ${fd(to)}`, rows: [H], headerIdx: 0, headers: H,
            map: { date: 0, move: 1, journal: 2, account: 3, partner: 4, product: 5, label: 6, ref: 7, analytic: 8, debit: 9, credit: 10, amount: -1 },
            lines: d.lines.map((l, n) => Object.assign(l, { n })), grouped: false, error: '', result: null, query: '', status: 'idle' });
          GL._setDec(d.dec);
          GL._analyse();
          OL.fixes[App.companyId] = []; delete OL.results.gl;
        } catch (x) { st.error = T('Could not load from Odoo: ', 'تعذر التحميل من أودو: ') + x.message; }
        busy(e.target, false);
        App.rerender();
      });
      drawTray();
    });

    /* ---------- TB by partner ---------- */
    wrapMount(Audit, root => {
      if (!root.querySelector('[data-report="tb"].active')) return;
      const st = Audit._state;
      const first = (root.querySelector('#auDrop') || root.querySelector('#auXlsx') || root.querySelector('[data-rm]') || {}).closest?.('.card');
      const fromOdoo = st.files.filter(f => f.odoo && f.kind === 'gl');
      const ny = new Date().getFullYear(), years = []; for (let y = ny; y >= ny - 8; y--) years.push(y);
      const p = prefs('tb');
      const a0 = p.from || String(lastYear()), a1 = p.to || String(lastYear());
      const opt = sel => years.map(y => `<option value="${y}" ${String(y) === sel ? 'selected' : ''}>${y}</option>`).join('');
      const load = card(`<h3 style="margin-top:0">${tag}${T('From Odoo', 'من أودو')}</h3>
        <p class="muted small" style="margin-top:0">${T('Ledger totals per account and partner, and Odoo\'s own Trial Balance of each year to check against: no exports to upload.',
          'مجاميع الدفتر حسب الحساب والشريك، وميزان المراجعة من أودو لكل سنة للمطابقة: بدون رفع ملفات.')}</p>
        <div class="row" style="align-items:flex-end;flex-wrap:wrap">
          <label class="field">${T('From year', 'من سنة')}<select id="olTbFrom">${opt(a0)}</select></label>
          <label class="field">${T('To year', 'إلى سنة')}<select id="olTbTo">${opt(a1)}</select></label>
          <button class="btn" id="olTbLoad" type="button">${T('Load from Odoo', 'تحميل من أودو')}</button>
          ${fromOdoo.length ? `<span class="muted small">${T('Loaded', 'تم التحميل')}: ${fd(fromOdoo[0].from)} – ${fd(fromOdoo[0].to)}</span>` : ''}
        </div>`);
      after(first, load);
      load.querySelector('#olTbLoad').addEventListener('click', async e => {
        let y0 = load.querySelector('#olTbFrom').value, y1 = load.querySelector('#olTbTo').value;
        if (y0 > y1) [y0, y1] = [y1, y0];
        savePrefs('tb', { from: y0, to: y1 });
        busy(e.target, true, T('Loading from Odoo (Odoo\'s Trial Balance takes a few seconds per year)…', 'جارٍ التحميل من أودو (ميزان أودو يأخذ بضع ثوانٍ لكل سنة)…'));
        try {
          const d = await OL.get('/api/audit_data', { from: `${y0}-01-01`, to: `${y1}-12-31` });
          st.files = st.files.filter(f => !f.odoo);
          st.files.push(Object.assign({}, d.gl, { id: U.uid(), odoo: true, name: T(`Odoo ledger ${y0}–${y1}`, `دفتر أودو ${y0}–${y1}`),
            lines: d.gl.lines.map(l => Object.assign(l, { p: nopP(l) })) }));
          for (const tb of d.tbs) st.files.push(Object.assign({}, tb, { id: U.uid(), odoo: true, name: T(`Odoo Trial Balance ${tb.to.slice(0, 4)}`, `ميزان أودو ${tb.to.slice(0, 4)}`) }));
          if (d.groups.length) { st.storedGroups = d.groups; await Store.set(`co:${App.companyId}:groups`, d.groups); }
          st.model = null; st.tab = null; st.error = d.warning || '';
        } catch (x) { st.error = T('Could not load from Odoo: ', 'تعذر التحميل من أودو: ') + x.message; }
        busy(e.target, false);
        App.rerender();
      });
    });
  }

  // A statement file sent by the assistant: open the Bank page and drop the file on it.
  if (want.file) {
    try {
      const blob = await (await api('/api/file/' + encodeURIComponent(want.file))).blob();
      const file = new File([blob], want.name || 'statement', { type: blob.type });
      if (App.view !== 'bank') { history.replaceState(null, '', '#bank'); App.go('bank'); }
      const fresh = document.getElementById('bkNew');
      if (fresh) fresh.click();
      const drop = document.getElementById('bkDrop');
      if (!drop) throw new Error('Bank page not found');
      const dt = new DataTransfer();
      dt.items.add(file);
      drop.dispatchEvent(new DragEvent('drop', { dataTransfer: dt, bubbles: true, cancelable: true }));
    } catch (e) {
      U.toast(T('Could not open the statement file: ', 'تعذر فتح ملف الكشف: ') + e.message);
    }
  }
})();
