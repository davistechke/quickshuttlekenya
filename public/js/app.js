// ---------- Auth helpers ----------
function getToken() { return localStorage.getItem('carco_token'); }
function getUser() {
  try { return JSON.parse(localStorage.getItem('carco_user')); } catch { return null; }
}
function requireAuth() {
  if (!getToken()) window.location.href = '/login';
}
function logout() {
  localStorage.removeItem('carco_token');
  localStorage.removeItem('carco_user');
  window.location.href = '/login';
}

// ---------- API wrapper ----------
async function api(path, options = {}) {
  const headers = { 'Content-Type': 'application/json', ...(options.headers || {}) };
  const token = getToken();
  if (token) headers['Authorization'] = `Bearer ${token}`;

  const res = await fetch(`/api${path}`, { ...options, headers });
  let data = null;
  try { data = await res.json(); } catch { /* no body */ }

  if (res.status === 401) { logout(); throw new Error('Session expired'); }
  if (!res.ok) throw new Error((data && data.error) || `Request failed (${res.status})`);
  return data;
}

// ---------- Toast ----------
function toast(message, type = 'info') {
  const el = document.createElement('div');
  el.className = `toast ${type}`;
  el.textContent = message;
  document.body.appendChild(el);
  setTimeout(() => el.remove(), 3500);
}

// ---------- Formatting ----------
function fmtMoney(n) {
  return 'KSh ' + Number(n || 0).toLocaleString(undefined, { maximumFractionDigits: 2 });
}
function fmtTime(t) { return t; }
function todayStr() { return new Date().toISOString().slice(0, 10); }

// ---------- Boarding period ----------
// Day boarding: 6:00 AM – 6:00 PM. Night boarding: 6:00 PM – 7:00 AM (wraps past midnight).
function boardingPeriod(timeStr) {
  if (!timeStr) return '';
  const h = parseInt(String(timeStr).split(':')[0], 10);
  if (Number.isNaN(h)) return '';
  return (h >= 6 && h < 18) ? 'Day Boarding' : 'Night Boarding';
}
function boardingPeriodBadge(timeStr) {
  const period = boardingPeriod(timeStr);
  if (!period) return '';
  const cls = period === 'Day Boarding' ? 'badge-day' : 'badge-night';
  return `<span class="badge ${cls}">${period}</span>`;
}

// ---------- Back button (admin panel) ----------
// Goes to the previous admin page in this tab's history; falls back to Orders
// (the default landing page after login) if there isn't one.
function goBackAdmin() {
  if (window.history.length > 1) window.history.back();
  else window.location.href = '/orders';
}
function pageBackBtn() {
  return `<button type="button" class="btn-ghost btn-sm page-back-btn" onclick="goBackAdmin()" aria-label="Go back" style="margin-bottom:10px;padding:5px 10px">&larr; Back</button>`;
}

// ---------- Sidebar render ----------
function renderSidebar(active) {
  const user = getUser();
  if (!user) return '';
  const links = [
    { href: '/orders', label: 'Orders & Boarding', key: 'orders' },
    { href: '/trips', label: 'Trips', key: 'trips' },
    { href: '/parcels', label: 'Parcels', key: 'parcels' },
    { href: '/sales', label: 'Daily Sales', key: 'sales' },
    { href: '/report', label: 'Vehicle Report', key: 'report' },
  ];
  if (user.role === 'admin') {
    links.push(
      { href: '/admin', label: 'Dashboard', key: 'admin' },
      { href: '/stages', label: 'Stages', key: 'stages' },
      { href: '/staff', label: 'Staff Accounts', key: 'staff' },
      { href: '/customers', label: 'Customer Accounts', key: 'customers' },
      { href: '/fleet', label: 'Fleet', key: 'fleet' },
    );
  }
  return `
    <div class="mobile-topbar">
      <button type="button" class="hamburger-btn" onclick="toggleMenu()" aria-label="Open menu">
        <span></span><span></span><span></span>
      </button>
      <div class="mobile-topbar-brand">
        <img class="logo-img" src="/logo.png" alt="Quick Shuttle logo">
        <span class="mark">QUICK SHUTTLE</span>
      </div>
      ${themeToggleHtml(false)}
    </div>
    <div class="sidebar-backdrop" id="sidebarBackdrop" onclick="closeMenu()"></div>
    <aside class="sidebar" id="mobileSidebar">
      <button type="button" class="sidebar-close-btn" onclick="closeMenu()" aria-label="Close menu">&times;</button>
      <div class="brand">
        <img class="logo-img" src="/logo.png" alt="Quick Shuttle logo">
        <div class="mark">QUICK SHUTTLE</div>
        <div class="sub">BOOKING SYSTEM</div>
      </div>
      <nav>
        ${links.map(l => `<div class="nav-link ${l.key === active ? 'active' : ''}" onclick="window.location.href='${l.href}'">${l.label}</div>`).join('')}
      </nav>
      <div class="sidebar-footer">
        ${themeToggleHtml(true)}
        <div class="user-chip"><strong>${user.full_name}</strong>${user.role}</div>
        <button class="install-app-btn btn-ghost btn-sm" style="width:100%;display:none;margin-bottom:8px">Install App</button>
        <button class="btn-ghost btn-sm" style="width:100%" onclick="logout()">Sign out</button>
        <div class="sidebar-copyright">&copy; ${new Date().getFullYear()} Quick Shuttle</div>
      </div>
    </aside>
  `;
}

// ---------- Mobile menu ----------
function openMenu() {
  const sb = document.getElementById('mobileSidebar');
  const bd = document.getElementById('sidebarBackdrop');
  if (!sb || !bd) return;
  sb.classList.add('open');
  bd.classList.add('open');
  document.body.classList.add('menu-open');
}
function closeMenu() {
  const sb = document.getElementById('mobileSidebar');
  const bd = document.getElementById('sidebarBackdrop');
  if (!sb || !bd) return;
  sb.classList.remove('open');
  bd.classList.remove('open');
  document.body.classList.remove('menu-open');
}
function toggleMenu() {
  const sb = document.getElementById('mobileSidebar');
  if (!sb) return;
  sb.classList.contains('open') ? closeMenu() : openMenu();
}
window.addEventListener('resize', () => {
  if (window.innerWidth > 760) closeMenu();
});

// ---------- Floating WhatsApp button (site-wide, staff side) ----------
const APP_SUPPORT_PHONE_WHATSAPP = '254769612624';
function injectWhatsappFloatStaff() {
  if (document.querySelector('.whatsapp-float')) return;
  const a = document.createElement('a');
  a.className = 'whatsapp-float no-print';
  a.href = `https://wa.me/${APP_SUPPORT_PHONE_WHATSAPP}`;
  a.target = '_blank';
  a.rel = 'noopener';
  a.setAttribute('aria-label', 'Chat with us on WhatsApp');
  a.innerHTML = '<svg viewBox="0 0 24 24" width="26" height="26" fill="currentColor"><path d="M17.47 14.38c-.29-.15-1.71-.85-1.98-.94-.27-.1-.46-.15-.66.14-.19.29-.75.94-.92 1.13-.17.19-.34.22-.63.08-.29-.15-1.22-.45-2.32-1.44-.86-.76-1.44-1.71-1.6-2-.17-.29-.02-.45.13-.6.13-.13.29-.34.44-.51.15-.17.19-.29.29-.48.1-.19.05-.36-.02-.51-.08-.15-.66-1.61-.91-2.2-.24-.58-.48-.5-.66-.51h-.56c-.19 0-.51.07-.78.36-.27.29-1.02 1-1.02 2.43 0 1.43 1.04 2.81 1.19 3 .15.19 2.05 3.13 4.96 4.39.69.3 1.23.48 1.65.61.69.22 1.32.19 1.82.11.55-.08 1.71-.7 1.95-1.37.24-.68.24-1.26.17-1.38-.07-.12-.26-.19-.55-.34z"/><path d="M12.02 2C6.5 2 2.02 6.48 2.02 12c0 1.86.5 3.6 1.38 5.1L2 22l5.05-1.32A9.95 9.95 0 0 0 12.02 22c5.52 0 10-4.48 10-10s-4.48-10-10-10zm0 18.2c-1.7 0-3.28-.5-4.6-1.36l-.33-.2-3 .78.8-2.92-.21-.3A8.18 8.18 0 0 1 3.82 12c0-4.53 3.68-8.2 8.2-8.2 4.53 0 8.2 3.67 8.2 8.2 0 4.52-3.67 8.2-8.2 8.2z"/></svg>';
  document.body.appendChild(a);
}
injectWhatsappFloatStaff();
