// Registers the service worker and wires up an "Install App" button
// (class="install-app-btn") wherever one exists on the page, plus a dismissible
// prompt modal that appears automatically when the browser says installing is possible.

if ('serviceWorker' in navigator) {
  window.addEventListener('load', () => {
    navigator.serviceWorker.register('/sw.js').catch(() => { /* offline support just won't be available */ });
  });
}

let deferredInstallPrompt = null;
const INSTALL_DISMISS_KEY = 'qs_install_dismissed_at';
const INSTALL_DISMISS_COOLDOWN_MS = 3 * 24 * 60 * 60 * 1000; // don't re-ask for 3 days after "Not now"

function installPromptDismissedRecently() {
  const last = Number(localStorage.getItem(INSTALL_DISMISS_KEY) || 0);
  return Date.now() - last < INSTALL_DISMISS_COOLDOWN_MS;
}

function showInstallModal() {
  if (document.getElementById('installModalBackdrop')) return;
  const backdrop = document.createElement('div');
  backdrop.className = 'modal-backdrop';
  backdrop.id = 'installModalBackdrop';
  backdrop.innerHTML = `
    <div class="modal install-modal">
      <div class="modal-body" style="text-align:center;padding:28px 24px">
        <img src="/logo.png" alt="Quick Shuttle" style="height:36px;width:auto;margin-bottom:14px">
        <h3 style="font-size:16px;margin-bottom:8px;text-transform:none;letter-spacing:0">Install Quick Shuttle</h3>
        <div style="color:var(--muted);font-size:13px;margin-bottom:20px">Add it to your home screen for faster access and offline support.</div>
        <div style="display:flex;gap:10px">
          <button type="button" class="btn-ghost" style="flex:1" id="installDismissBtn">Not now</button>
          <button type="button" class="btn-primary" style="flex:1" id="installConfirmBtn">Install</button>
        </div>
      </div>
    </div>
  `;
  document.body.appendChild(backdrop);
  document.getElementById('installConfirmBtn').addEventListener('click', async () => {
    backdrop.remove();
    await promptInstallApp();
  });
  document.getElementById('installDismissBtn').addEventListener('click', () => {
    localStorage.setItem(INSTALL_DISMISS_KEY, String(Date.now()));
    backdrop.remove();
  });
}

window.addEventListener('beforeinstallprompt', (e) => {
  e.preventDefault();
  deferredInstallPrompt = e;
  document.querySelectorAll('.install-app-btn').forEach((btn) => { btn.style.display = 'inline-flex'; });
  if (!installPromptDismissedRecently()) {
    setTimeout(showInstallModal, 1500);
  }
});

async function promptInstallApp() {
  if (!deferredInstallPrompt) return;
  deferredInstallPrompt.prompt();
  await deferredInstallPrompt.userChoice;
  deferredInstallPrompt = null;
  document.querySelectorAll('.install-app-btn').forEach((btn) => { btn.style.display = 'none'; });
}

window.addEventListener('appinstalled', () => {
  document.querySelectorAll('.install-app-btn').forEach((btn) => { btn.style.display = 'none'; });
  const backdrop = document.getElementById('installModalBackdrop');
  if (backdrop) backdrop.remove();
});

document.addEventListener('click', (e) => {
  if (e.target.closest('.install-app-btn')) promptInstallApp();
});
