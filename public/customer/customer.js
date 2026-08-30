// Shared helpers for customer-facing pages. Customer accounts are optional — booking
// and tracking by reference/code always works as a guest. If a customer is signed in,
// papi() attaches their token so new bookings/parcels get linked to their account.
function getCustomerToken() { return localStorage.getItem('qs_customer_token'); }
function getCustomer() {
  try { return JSON.parse(localStorage.getItem('qs_customer')); } catch { return null; }
}
function setCustomerSession(token, customer) {
  localStorage.setItem('qs_customer_token', token);
  localStorage.setItem('qs_customer', JSON.stringify(customer));
}
function customerLogout() {
  localStorage.removeItem('qs_customer_token');
  localStorage.removeItem('qs_customer');
  window.location.href = '/customer/login';
}

async function papi(path, options = {}) {
  const headers = { 'Content-Type': 'application/json', ...(options.headers || {}) };
  const ctoken = getCustomerToken();
  if (ctoken) headers['Authorization'] = `Bearer ${ctoken}`;
  const res = await fetch(`/api/public${path}`, { ...options, headers });
  let data = null;
  try { data = await res.json(); } catch { /* no body */ }
  if (!res.ok && res.status !== 202) throw new Error((data && data.error) || `Request failed (${res.status})`);
  return data;
}

// Wrapper for the /api/customers endpoints (register/login/my-bookings/my-parcels).
async function capi(path, options = {}) {
  const headers = { 'Content-Type': 'application/json', ...(options.headers || {}) };
  const ctoken = getCustomerToken();
  if (ctoken) headers['Authorization'] = `Bearer ${ctoken}`;
  const res = await fetch(`/api/customers${path}`, { ...options, headers });
  let data = null;
  try { data = await res.json(); } catch { /* no body */ }
  if (res.status === 401 && path !== '/login') { localStorage.removeItem('qs_customer_token'); localStorage.removeItem('qs_customer'); }
  if (!res.ok) throw new Error((data && data.error) || `Request failed (${res.status})`);
  return data;
}

function fmtMoney(n) {
  return 'KSh ' + Number(n || 0).toLocaleString(undefined, { maximumFractionDigits: 2 });
}

// Support contact — shown when a customer searches and no trip is available.
const SUPPORT_PHONE_DISPLAY = '0769612624';
const SUPPORT_PHONE_WHATSAPP = '254769612624';
function supportContactHtml() {
  return `
    <div style="display:flex;gap:10px;justify-content:center;flex-wrap:wrap;margin-top:14px">
      <a class="btn btn-sm" href="tel:${SUPPORT_PHONE_DISPLAY}">Call ${SUPPORT_PHONE_DISPLAY}</a>
      <a class="btn btn-sm btn-primary" href="https://wa.me/${SUPPORT_PHONE_WHATSAPP}" target="_blank" rel="noopener">WhatsApp us</a>
    </div>
  `;
}

function toast(message, type = 'info') {
  const el = document.createElement('div');
  el.className = `toast ${type}`;
  el.textContent = message;
  document.body.appendChild(el);
  setTimeout(() => el.remove(), 4000);
}

async function fetchStages() {
  try { return await papi('/stages'); } catch { return []; }
}

// Goes to the previous page in this tab's history; falls back to Home if there
// isn't one (e.g. the page was opened directly, like from an SMS or bookmark).
function goBack() {
  if (window.history.length > 1) window.history.back();
  else window.location.href = '/';
}

function publicNav(title) {
  const c = getCustomer();
  const path = window.location.pathname;
  const isHome = path === '/' || path === '/customer/index' || path === '/customer/index.html';
  const acctHref = c ? '/customer/account' : '/customer/login';
  const links = [
    { href: '/', label: 'Home', key: 'home' },
    { href: '/customer/parcel', label: 'Send a Parcel', key: 'parcel' },
    { href: '/#track', label: 'Track a Parcel', key: 'track' },
    { href: acctHref, label: c ? 'My Account' : 'Sign in / Register', key: 'account' },
    { href: '/customer/about', label: 'About Us', key: 'about' },
    { href: '/customer/contact', label: 'Contact Us', key: 'contact' },
  ];
  const activeKey = path.includes('parcel') ? 'parcel'
    : path.includes('track') ? 'track'
    : path.includes('account') || path.includes('login') || path.includes('register') ? 'account'
    : path.includes('about') ? 'about'
    : path.includes('contact') ? 'contact'
    : path.includes('index') || path === '/' ? 'home' : '';
  return `
    <div class="public-nav">
      <div class="brand" style="border:none;padding:0;display:flex;flex-direction:row;align-items:center;gap:10px">
        ${!isHome ? `
          <button type="button" class="btn-ghost btn-sm public-back-btn" onclick="goBack()" aria-label="Go back" style="padding:6px 10px">
            &larr; Back
          </button>
        ` : ''}
        <img class="logo-img" src="/logo.png" alt="Quick Shuttle logo" style="margin-bottom:0">
        <div>
          <div class="mark">QUICK SHUTTLE</div>
          <div class="sub">${title || 'BOOKING SYSTEM'}</div>
        </div>
      </div>
      <div style="display:flex;align-items:center;gap:12px">
        ${themeToggleHtml(false)}
        <button class="install-app-btn btn-sm btn-primary" style="display:none">Install App</button>
        <a class="staff-link" href="${acctHref}">${c ? `Hi, ${c.full_name.split(' ')[0]}` : 'Sign in / Register'}</a>
        <button type="button" class="public-menu-btn" onclick="togglePublicMenu()" aria-label="Open menu">
          <span></span><span></span><span></span>
        </button>
      </div>
    </div>
    <div class="sidebar-backdrop" id="publicMenuBackdrop" onclick="closePublicMenu()"></div>
    <aside class="public-menu-panel" id="publicMenuPanel">
      <button type="button" class="public-menu-close" onclick="closePublicMenu()" aria-label="Close menu">&times;</button>
      ${links.map(l => `<div class="public-menu-link ${l.key === activeKey ? 'active' : ''}" onclick="window.location.href='${l.href}'">${l.label}</div>`).join('')}
      <div class="public-menu-footer">
        ${themeToggleHtml(true)}
        ${c ? `<button class="btn-ghost btn-sm" style="width:100%;margin-top:10px" onclick="customerLogout()">Sign out</button>` : ''}
        <a href="/login" style="display:block;text-align:center;margin-top:14px;font-size:11px;color:var(--muted)">Staff / Agent sign in</a>
      </div>
    </aside>
  `;
}

// ---------- Public (customer) mobile menu ----------
function openPublicMenu() {
  const panel = document.getElementById('publicMenuPanel');
  const bd = document.getElementById('publicMenuBackdrop');
  if (!panel || !bd) return;
  panel.classList.add('open');
  bd.classList.add('open');
  document.body.classList.add('public-menu-open');
}
function closePublicMenu() {
  const panel = document.getElementById('publicMenuPanel');
  const bd = document.getElementById('publicMenuBackdrop');
  if (!panel || !bd) return;
  panel.classList.remove('open');
  bd.classList.remove('open');
  document.body.classList.remove('public-menu-open');
}
function togglePublicMenu() {
  const panel = document.getElementById('publicMenuPanel');
  if (!panel) return;
  panel.classList.contains('open') ? closePublicMenu() : openPublicMenu();
}
window.addEventListener('resize', () => {
  if (window.innerWidth > 760) closePublicMenu();
});

// Polls a checkout_request_id until the payment succeeds/fails or we give up.
// onUpdate(status) is called with 'success' | 'failed' | 'timeout' on completion.
async function pollPayment(checkoutRequestId, onUpdate, { intervalMs = 3000, maxAttempts = 40 } = {}) {
  let attempts = 0;
  const tick = async () => {
    attempts++;
    try {
      const res = await papi(`/payments/${checkoutRequestId}/status`);
      if (res.status === 'success' || res.status === 'failed' || res.status === 'cancelled') {
        onUpdate(res.status, res.mpesa_receipt);
        return;
      }
    } catch { /* keep polling — payment row may not exist for a moment */ }
    if (attempts >= maxAttempts) { onUpdate('timeout'); return; }
    setTimeout(tick, intervalMs);
  };
  tick();
}

// ---------- Footer (About / Contact / copyright) ----------
function footerHtml() {
  const year = new Date().getFullYear();
  return `
    <footer class="site-footer">
      <div class="site-footer-links">
        <a href="/customer/about">About Us</a>
        <a href="/customer/contact">Contact Us</a>
      </div>
      <div class="site-footer-copy">&copy; ${year} Quick Shuttle. All rights reserved.</div>
    </footer>
  `;
}

function injectFooter() {
  const shell = document.querySelector('.public-shell');
  if (!shell || document.querySelector('.site-footer')) return;
  shell.insertAdjacentHTML('beforeend', footerHtml());
}

// ---------- Floating WhatsApp button (site-wide) ----------
function injectWhatsappFloat() {
  if (document.querySelector('.whatsapp-float')) return;
  const a = document.createElement('a');
  a.className = 'whatsapp-float no-print';
  a.href = `https://wa.me/${SUPPORT_PHONE_WHATSAPP}`;
  a.target = '_blank';
  a.rel = 'noopener';
  a.setAttribute('aria-label', 'Chat with us on WhatsApp');
  a.innerHTML = '<svg viewBox="0 0 24 24" width="26" height="26" fill="currentColor"><path d="M17.47 14.38c-.29-.15-1.71-.85-1.98-.94-.27-.1-.46-.15-.66.14-.19.29-.75.94-.92 1.13-.17.19-.34.22-.63.08-.29-.15-1.22-.45-2.32-1.44-.86-.76-1.44-1.71-1.6-2-.17-.29-.02-.45.13-.6.13-.13.29-.34.44-.51.15-.17.19-.29.29-.48.1-.19.05-.36-.02-.51-.08-.15-.66-1.61-.91-2.2-.24-.58-.48-.5-.66-.51h-.56c-.19 0-.51.07-.78.36-.27.29-1.02 1-1.02 2.43 0 1.43 1.04 2.81 1.19 3 .15.19 2.05 3.13 4.96 4.39.69.3 1.23.48 1.65.61.69.22 1.32.19 1.82.11.55-.08 1.71-.7 1.95-1.37.24-.68.24-1.26.17-1.38-.07-.12-.26-.19-.55-.34z"/><path d="M12.02 2C6.5 2 2.02 6.48 2.02 12c0 1.86.5 3.6 1.38 5.1L2 22l5.05-1.32A9.95 9.95 0 0 0 12.02 22c5.52 0 10-4.48 10-10s-4.48-10-10-10zm0 18.2c-1.7 0-3.28-.5-4.6-1.36l-.33-.2-3 .78.8-2.92-.21-.3A8.18 8.18 0 0 1 3.82 12c0-4.53 3.68-8.2 8.2-8.2 4.53 0 8.2 3.67 8.2 8.2 0 4.52-3.67 8.2-8.2 8.2z"/></svg>';
  document.body.appendChild(a);
}

injectFooter();
injectWhatsappFloat();
