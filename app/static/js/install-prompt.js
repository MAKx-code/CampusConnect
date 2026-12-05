/**
 * CampusConnect — app/static/js/install-prompt.js
 * Milestone 10: PWA install prompt
 *
 * Behaviour
 * ─────────
 * 1. Capture and defer the beforeinstallprompt event globally.
 * 2. Show a non-intrusive install banner after the user has had a chance to
 *    explore the app (deferred — not shown on first page load).
 * 3. Show iOS-specific manual installation instructions on iOS Safari.
 * 4. Respect localStorage dismissal — do not re-show for 30 days after dismiss.
 * 5. If already running in standalone mode, never show the banner.
 * 6. All localStorage access is guarded; malformed or unavailable storage
 *    never breaks page functionality.
 *
 * Security
 * ────────
 * Only a boolean flag and a timestamp are written to localStorage.
 * No sensitive data, user IDs, or session tokens are stored here.
 */

'use strict';

(function () {

  /* ── Helpers ──────────────────────────────────────────────────────────── */

  function lsGet(key) {
    try { return localStorage.getItem(key); } catch (e) { return null; }
  }

  function lsSet(key, val) {
    try { localStorage.setItem(key, val); } catch (e) { /* unavailable */ }
  }

  function lsRemove(key) {
    try { localStorage.removeItem(key); } catch (e) { /* unavailable */ }
  }

  var DISMISSED_KEY    = 'cc_install_dismissed_at';
  var DISMISS_TTL_MS   = 30 * 24 * 60 * 60 * 1000; /* 30 days */
  var SHOW_DELAY_MS    = 45000; /* 45 s after page load — not intrusive */

  function isDismissed() {
    var ts = lsGet(DISMISSED_KEY);
    if (!ts) return false;
    var n = parseInt(ts, 10);
    if (isNaN(n)) { lsRemove(DISMISSED_KEY); return false; }
    return (Date.now() - n) < DISMISS_TTL_MS;
  }

  function dismiss() {
    lsSet(DISMISSED_KEY, String(Date.now()));
    var banner = document.getElementById('cc-install-banner');
    if (banner) banner.style.display = 'none';
  }

  /* ── Already installed? ───────────────────────────────────────────────── */

  var isStandalone =
    window.matchMedia('(display-mode: standalone)').matches ||
    (('standalone' in window.navigator) && window.navigator.standalone);

  if (isStandalone) return; /* Nothing to do */

  /* ── iOS detection ────────────────────────────────────────────────────── */

  var isIOS = /iphone|ipad|ipod/i.test(navigator.userAgent) && !window.MSStream;

  /* ── Build the shared banner element (created once, used by both paths) ─ */

  function buildBanner(message, btnText, onBtnClick) {
    if (isDismissed()) return;

    var banner = document.createElement('div');
    banner.id = 'cc-install-banner';
    banner.setAttribute('role', 'complementary');
    banner.setAttribute('aria-label', 'Install CampusConnect');
    banner.style.cssText = [
      'position:fixed',
      'bottom:0',
      'left:0',
      'right:0',
      'z-index:9999',
      'background:var(--color-surface,#1e2130)',
      'border-top:1px solid var(--color-border,#2d3148)',
      'padding:12px 16px',
      'display:flex',
      'align-items:center',
      'justify-content:space-between',
      'gap:12px',
      'flex-wrap:wrap',
      'font-size:14px',
      'color:var(--color-text,#e2e8f0)',
    ].join(';');

    var text = document.createElement('span');
    text.textContent = message;

    var actions = document.createElement('div');
    actions.style.cssText = 'display:flex;gap:8px;align-items:center;flex-shrink:0;';

    var installBtn = document.createElement('button');
    installBtn.className = 'btn btn--primary btn--sm';
    installBtn.textContent = btnText;
    installBtn.type = 'button';
    installBtn.addEventListener('click', function () {
      onBtnClick();
    });

    var closeBtn = document.createElement('button');
    closeBtn.className = 'btn btn--ghost btn--sm';
    closeBtn.textContent = 'Not now';
    closeBtn.type = 'button';
    closeBtn.setAttribute('aria-label', 'Dismiss install prompt');
    closeBtn.addEventListener('click', dismiss);

    actions.appendChild(installBtn);
    actions.appendChild(closeBtn);
    banner.appendChild(text);
    banner.appendChild(actions);
    document.body.appendChild(banner);
  }

  /* ── iOS path ─────────────────────────────────────────────────────────── */

  if (isIOS) {
    setTimeout(function () {
      if (isDismissed()) return;
      buildBanner(
        'Install CampusConnect: tap Share then "Add to Home Screen".',
        'Got it',
        dismiss
      );
    }, SHOW_DELAY_MS);
    return;
  }

  /* ── Chrome / Android path (beforeinstallprompt) ─────────────────────── */

  window.addEventListener('beforeinstallprompt', function (e) {
    e.preventDefault(); /* Prevent automatic mini-infobar */
    window.__ccInstallPrompt = e; /* Store for Help Centre and manual trigger */

    /* Fire event so other components (Help Centre) know the prompt is ready */
    try {
      window.dispatchEvent(new Event('cc:install-prompt-ready'));
    } catch (err) { /* IE11 safety */ }

    setTimeout(function () {
      if (isDismissed()) return;
      buildBanner(
        'Add CampusConnect to your home screen for quick access.',
        'Install',
        function () {
          var prompt = window.__ccInstallPrompt;
          if (!prompt) return;
          prompt.prompt();
          prompt.userChoice.then(function (result) {
            window.__ccInstallPrompt = null;
            /* If accepted, remove banner naturally; if dismissed, record it */
            if (result.outcome !== 'accepted') {
              dismiss();
            } else {
              var banner = document.getElementById('cc-install-banner');
              if (banner) banner.style.display = 'none';
            }
          });
        }
      );
    }, SHOW_DELAY_MS);
  });

  /* Clean up stored prompt if the app was installed externally */
  window.addEventListener('appinstalled', function () {
    window.__ccInstallPrompt = null;
    lsRemove(DISMISSED_KEY);
    var banner = document.getElementById('cc-install-banner');
    if (banner) banner.style.display = 'none';
  });

}());
