const $ = s => document.querySelector(s), $$ = s => [...document.querySelectorAll(s)];
const esc = s => String(s ?? '').replace(/[&<>"]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const fmt = n => Number(n).toLocaleString('en-IN', {maximumFractionDigits: 1});
// Distances from simulated/approximate locations get a "≈" and a tooltip
const km = (n, approx) => approx ? `<span class="approx" title="${esc(t('approx'))}">≈ ${fmt(n)} km</span>` : `${fmt(n)} km`;
const rupees = n => '₹' + Number(n).toLocaleString('en-IN', {maximumFractionDigits: 0});
const when = s => new Date(s.slice(0, 10) + 'T12:00:00').toLocaleDateString({en: 'en-IN', hi: 'hi-IN', pa: 'pa-IN'}[lang], {day: 'numeric', month: 'short'});
let lang = localStorage.lang || 'en', L = [], filter = 'all', mode = 'login', ME = null, current = null;
const t = k => (T[lang] && T[lang][k]) || T.en[k] || k;

function toast(m, bad) { const d = document.createElement('div'); d.className = 'toast' + (bad ? ' bad' : ''); d.textContent = m; $('#toasts').append(d); setTimeout(() => d.remove(), 4500); }
let csrf = null, editId = null;
async function api(path, method = 'GET', body, retried = false) {
  const fail = (msg, err) => { toast(msg, true); throw err || new Error(msg); };
  let r, j;
  try {
    if (method !== 'GET' && !csrf) csrf = (await (await fetch('/api/csrf')).json()).token;
    const headers = {'Content-Type': 'application/json'}; if (method !== 'GET') headers['X-CSRF-Token'] = csrf;
    r = await fetch('/api/' + path, {method, headers, body: body ? JSON.stringify(body) : undefined});
  } catch { fail(t('net_err')); }                       // offline / server down
  try { j = await r.json(); } catch { j = {}; }          // proxy error pages are not JSON
  if (j.csrf) csrf = j.csrf;
  if (r.status === 403 && j.code === 'csrf' && !retried) { csrf = null; return api(path, method, body, true); }
  if (!r.ok) {
    if (r.status === 401 && !['login', 'register'].includes(path)) showAuth();
    fail(j.error || t(r.status >= 500 ? 'server_err' : 'net_err'), new Error(j.error || 'HTTP ' + r.status));
  }
  return j;
}
function countUp(el, to) {
  if (matchMedia('(prefers-reduced-motion:reduce)').matches) return el.textContent = fmt(to);
  const t0 = performance.now(); (function f(n) { const p = Math.min((n - t0) / 900, 1); el.textContent = fmt(to * (1 - Math.pow(1 - p, 3))); if (p < 1) requestAnimationFrame(f); })(t0);
}

/* theme + language */
function setTheme(v) { document.documentElement.dataset.theme = v; localStorage.theme = v; $('#theme').textContent = v === 'dark' ? '☀' : '☾'; }
setTheme(localStorage.theme || (matchMedia('(prefers-color-scheme:light)').matches ? 'light' : 'dark'));
$('#theme').onclick = () => setTheme(document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark');
function applyLang() {
  document.documentElement.lang = lang; $('#lang').value = lang;
  $$('[data-i18n]').forEach(e => e.textContent = t(e.dataset.i18n));
  $$('[data-ph]').forEach(e => e.placeholder = t(e.dataset.ph));
  if (ME) { setRole(); route(); }
}
$('#lang').onchange = e => { lang = e.target.value; localStorage.lang = lang; applyLang(); };

/* auth + onboarding */
function setRole() {
  const f = ME.role === 'farmer';
  $('#navList').textContent = t(f ? 'nav_stubble' : 'nav_available'); $('#navBuyers').hidden = !f; $('#bPost').hidden = !f;
  $('#chips').innerHTML = (f ? ['all', 'open', 'matched', 'collected'] : ['all', 'eligible']).map(k => `<button data-f="${k}" class="${k === filter ? 'on' : ''}">${t(k)}</button>`).join('');
}
function showApp(me) {
  ME = me; $('#auth').hidden = true; $('#app').hidden = false; $('#nav').hidden = false; $('#session').hidden = false;
  $('#who').textContent = me.name; filter = 'all'; setRole(); route();
  if (!me.has_profile) $(me.role === 'farmer' ? '#dpFarmer' : '#dpBuyer').showModal();
}
function showAuth() { ME = null; $('#auth').hidden = false; $('#app').hidden = true; $('#nav').hidden = true; $('#session').hidden = true; }
$$('.tabs button').forEach(b => b.onclick = () => {
  mode = b.dataset.mode; $$('.tabs button').forEach(x => x.classList.toggle('on', x === b));
  $('#nameRow').hidden = $('#roleRow').hidden = mode === 'login'; $('#nameRow input').required = mode === 'register';
  const pw = $('#authForm [name=password]'); pw.minLength = mode === 'register' ? 12 : 1; pw.autocomplete = mode === 'register' ? 'new-password' : 'current-password'; pw.placeholder = mode === 'register' ? '12+ chars: Aa, 1, !' : '';
  $('#authBtn').dataset.i18n = mode; $('#authBtn').textContent = t(mode);
});
$('#authForm').onsubmit = async e => {
  e.preventDefault();
  try { await api(mode, 'POST', Object.fromEntries(new FormData(e.target))); e.target.reset(); showApp(await api('me')); } catch {}
};
$('#logout').onclick = async () => { await api('logout', 'POST'); showAuth(); };

/* views */
const tags = a => (a || []).map(x => `<span>${esc(x)}</span>`).join('');
const load = {
  async overview() {
    const [rows, crops, impact] = await Promise.all([api('overview'), api('crops'), api('impact')]);
    const Lt = rows.reduce((a, r) => a + r.listed, 0), P = rows.reduce((a, r) => a + r.placed, 0);
    $('#headline').textContent = t('headline').replace('{p}', fmt(P)).replace('{l}', fmt(Lt));
    countUp($('#tL'), Lt); countUp($('#tP'), P); countUp($('#tO'), Lt - P); countUp($('#tC'), impact.co2e_avoided_t); $('#tC').parentElement.title = t('co2_note');
    const max = Math.max(...rows.map(r => r.listed), 1);
    $('#districts').innerHTML = rows.map(r => `<li><span>${esc(r._id)}</span><div class="track"><div class="fill" style="width:${r.listed / max * 100}%"><i style="width:${r.placed / r.listed * 100}%"></i></div></div><span class="n">${fmt(r.placed)}/${fmt(r.listed)}</span></li>`).join('');
    const col = ['var(--accent)', 'var(--straw)', '#5B9BD5', '#C0699B'], tot = crops.reduce((a, c) => a + c.tonnes, 0) || 1; let acc = 0;
    $('#donut').style.background = `conic-gradient(${crops.map((c, i) => { const s = acc; acc += c.tonnes / tot * 100; return `${col[i % 4]} ${s}% ${acc}%`; }).join(',')})`;
    $('#legend').innerHTML = crops.map((c, i) => `<li><i style="background:${col[i % 4]}"></i>${t(c._id)} · ${fmt(c.tonnes)} t</li>`).join('');
  },
  async listings() { if (!ME.has_profile) return; L = await api('listings'); drawListings(); },
  async buyers() {
    if (ME.role !== 'farmer' || !ME.has_profile) return;
    const b = await api('buyers');
    $('#buyerCards').innerHTML = b.map(x => `<div class="glass card"><h3>${esc(x.company)}</h3><small>${t(x.type)} · ${esc(x.district)} · ${rupees(x.price_per_tonne)}/t</small>
      <div class="tags">${x.accepted_crops.map(c => `<span>${t(c)}</span>`).join('')}</div>
      <small>${fmt(x.required_tonnes)} t ${t('remaining')} · ${fmt(x.max_radius_km)} ${t('km')}</small>
      <span class="badge ${x.reaches ? '' : 'no'}">${km(x.distance_km, x.distance_approx)} · ${t(x.reaches ? 'reaches' : 'out_range')}</span></div>`).join('');
  },
  async pickups() {
    if (!ME.has_profile) return;
    const p = await api('pickups');
    $('#pickRows').innerHTML = p.length ? p.map(x => `<tr><td>${esc(x.farmer)}<small>${esc(x.village)}</small></td><td>${esc(x.buyer)}</td><td class="n">${fmt(x.quantity_tonnes)}</td><td class="n">${km(x.distance_km, x.distance_simulated)}</td><td class="n">${rupees(x.final_price)}</td><td>${when(x.scheduled_date)}</td>
      <td><span class="st ${x.status}">${t(x.status)}</span></td><td>${x.status === 'scheduled' && ME.role === 'buyer' ? `<button class="ghost" data-collect="${x._id}">${t('collect')}</button>` : ''}</td></tr>`).join('') : `<tr><td colspan="8">${t('empty')}</td></tr>`;
  }
};
function drawListings() {
  const f = ME.role === 'farmer', q = $('#q').value.toLowerCase();
  $('#listHead').innerHTML = f ? `<tr><th>${t('crop')}</th><th class="n">${t('tonnes')}</th><th class="n">${t('acreage')}</th><th>${t('pickup_date')}</th><th>${t('status')}</th><th></th></tr>`
    : `<tr><th>${t('farmer')}</th><th>${t('crop')}</th><th class="n">${t('tonnes')}</th><th class="n">${t('acreage')}</th><th>${t('pickup_date')}</th><th class="n">${t('distance')}</th><th>${t('machinery').split(',')[0].split('(')[0]}</th><th></th></tr>`;
  const rows = L.filter(r => (filter === 'all' || r.status === filter || (filter === 'eligible' && r.eligible)) && [r.farmer, r.village, r.district, r.crop_type].join(' ').toLowerCase().includes(q));
  $('#listRows').innerHTML = rows.length ? rows.map(r => f
    ? `<tr><td>${t(r.crop_type)}</td><td class="n">${fmt(r.quantity_tonnes)}</td><td class="n">${fmt(r.acreage)}</td><td>${when(r.pickup_date)}</td><td><span class="st ${r.status}">${t(r.status)}</span></td>
       <td class="n">${r.status === 'open' ? `<button class="ghost" data-find="${r._id}">${t('find')}</button> <button class="ghost" data-edit="${r._id}">${t('edit')}</button> <button data-del="${r._id}">${t('remove')}</button>` : ''}</td></tr>`
    : `<tr><td>${esc(r.farmer)}<small>${esc(r.village)}, ${esc(r.district)}</small></td><td>${t(r.crop_type)}</td><td class="n">${fmt(r.quantity_tonnes)}</td><td class="n">${fmt(r.acreage)}</td><td>${when(r.pickup_date)}</td><td class="n">${km(r.distance_km, r.distance_approx)}</td>
       <td><div class="tags">${tags(r.machinery)}</div></td><td>${r.eligible ? `<span class="badge">${t('eligible')}</span>` : ''}</td></tr>`).join('') : `<tr><td colspan="8">${t('empty')}</td></tr>`;
}
$('#q').oninput = drawListings;

const views = Object.keys(load);
function route() {
  const v = views.includes(location.hash.slice(1)) && !(location.hash === '#buyers' && ME.role !== 'farmer') ? location.hash.slice(1) : 'overview';
  views.forEach(x => { $('#' + x).hidden = x !== v; document.querySelector(`nav a[href="#${x}"]`).classList.toggle('on', x === v); });
  load[v]();
}
addEventListener('hashchange', () => { if (ME) route(); });

/* actions + dialogs */
document.addEventListener('click', async e => {
  const d = e.target.dataset;
  try {
    if (d.close !== undefined) e.target.closest('dialog').close();
    if (d.f) { filter = d.f; $$('#chips button').forEach(x => x.classList.toggle('on', x === e.target)); drawListings(); }
    if (d.find) {
      current = d.find; const r = await api(`listings/${d.find}/buyers`);
      $('#rank').innerHTML = r.length ? r.map(x => `<li><div><b>${esc(x.company)}</b><br><small>${t(x.type)} · ${esc(x.district)} · ${rupees(x.price_per_tonne)}/t · ${fmt(x.required_tonnes)} t ${t('remaining')}</small></div>
        <div class="n">${x.ml_ranked ? `<span class="score" title="${t('likely')}"><i style="width:${x.match_score}%"></i><b>${x.match_score}%</b></span><br>` : ''}<b>${km(x.distance_km, x.distance_approx)}</b><br><button class="primary" data-book="${x._id}">${t('choose')}</button></div></li>`).join('') : `<li>${t('no_buyers')}</li>`;
      $('#dRank').showModal();
    }
    if (d.book) { const r = await api(`listings/${current}/book`, 'POST', {buyer_id: d.book}); $('#dRank').close(); toast(`${r.buyer} · ${r.date}`); load.listings(); }
    if (d.edit) {
      const r = L.find(x => x._id === d.edit); editId = d.edit; const f = $('#editForm');
      f.quantity_tonnes.value = r.quantity_tonnes; f.pickup_date.value = String(r.pickup_date).slice(0, 10); f.pickup_date.min = new Date().toISOString().slice(0, 10);
      $('#dEdit').showModal();
    }
    if (d.del) { await api('listings/' + d.del, 'DELETE'); load.listings(); }
    if (d.collect) { await api(`pickups/${d.collect}/collect`, 'POST'); load.pickups(); }
    if (d.geo !== undefined) { const f = e.target.closest('form'); navigator.geolocation.getCurrentPosition(p => { f.lat.value = p.coords.latitude; f.lng.value = p.coords.longitude; toast('✓ ' + p.coords.latitude.toFixed(3) + ', ' + p.coords.longitude.toFixed(3)); }, () => toast('Location blocked. The district centre will be used.', true)); }
  } catch {}
});
$('#bPost').onclick = () => $('#dListing').showModal();
function bind(form, path, dlg, after, tweak) {
  $(form).onsubmit = async e => {
    e.preventDefault(); const data = Object.fromEntries(new FormData(e.target)); if (tweak) tweak(data);
    try { await api(path, 'POST', data); e.target.reset(); $(dlg).close(); toast('✓'); await after(); } catch {}
  };
}
const done = async () => { ME = {...ME, ...(await api('me'))}; setRole(); route(); };
$('#editForm').onsubmit = async e => {
  e.preventDefault();
  try { await api('listings/' + editId, 'PATCH', Object.fromEntries(new FormData(e.target))); $('#dEdit').close(); toast('✓'); load.listings(); } catch {}
};
api('config').then(c => { if (c.demo_emails && c.demo_emails.length) { const p = $('#demoHint'); p.textContent = 'Demo: ' + c.demo_emails.join(' · ') + ' (password: DEMO_PASSWORD in .env)'; p.hidden = false; } }).catch(() => {});
bind('#listingForm', 'listings', '#dListing', () => load.listings());
bind('#farmerForm', 'profile', '#dpFarmer', done);
bind('#buyerForm', 'profile', '#dpBuyer', done, d => { delete d.crop; d.accepted_crops = $$('#buyerForm [name=crop]:checked').map(c => c.value); });
const iso = new Date().toISOString().slice(0, 10);
$$('input[type=date]').forEach(i => i.min = iso);

/* animated background: smoke rising and turning green */
(() => {
  const c = $('#bg'), x = c.getContext('2d'), rm = matchMedia('(prefers-reduced-motion:reduce)').matches; let W, H, P;
  const size = () => { W = c.width = innerWidth; H = c.height = innerHeight; P = Array.from({length: Math.min(90, W / 14 | 0)}, () => ({x: Math.random() * W, y: Math.random() * H, r: 1 + Math.random() * 3.5, v: .15 + Math.random() * .45, p: Math.random() * 6.28})); };
  function draw() {
    x.clearRect(0, 0, W, H); const a = document.documentElement.dataset.theme === 'dark' ? .4 : .5;
    P.forEach(q => { const k = q.y / H; x.fillStyle = `rgba(${60 + 90 * k | 0},${170 - 20 * k | 0},${90 + 60 * k | 0},${a})`; x.beginPath(); x.arc(q.x, q.y, q.r, 0, 6.28); x.fill();
      if (!rm) { q.y -= q.v; q.x += Math.sin(q.p += .01) * .3; if (q.y < -10) { q.y = H + 10; q.x = Math.random() * W; } } });
    if (!rm) requestAnimationFrame(draw);
  }
  size(); addEventListener('resize', size); draw();
})();

api('districts').then(d => $$('.dsel').forEach(s => s.innerHTML = d.map(x => `<option>${x}</option>`).join('')));
applyLang();
api('me').then(r => r.name ? showApp(r) : showAuth());
