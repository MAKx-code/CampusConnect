/**
 * CampusConnect — app/static/js/contextual-tips.js
 * Milestone 10: Contextual feature tips
 *
 * Tips are non-blocking, dismissible overlays shown the first time a user
 * visits a key page.  Dismissal state is stored in localStorage only.
 * No sensitive data is written to localStorage.
 *
 * Usage in templates:
 *   Add data-tip-id="<stable-id>" to a container element.
 *   The script finds all such elements and shows those not yet dismissed.
 *
 * Tip IDs are stable strings defined here and in templates.
 * Adding a new tip requires only adding a data-tip-id attribute and
 * defining the tip content in TIPS below.
 */

'use strict';

(function () {

  /* ── Storage helpers (guard against unavailable / malformed storage) ─── */

  var LS_PREFIX = 'cc_tip_dismissed_';

  function isTipDismissed(tipId) {
    try {
      return localStorage.getItem(LS_PREFIX + tipId) === '1';
    } catch (e) { return true; /* fail-safe: treat as dismissed */ }
  }

  function dismissTip(tipId) {
    try { localStorage.setItem(LS_PREFIX + tipId, '1'); } catch (e) { /* unavailable */ }
  }

  /* ── Tip content registry ─────────────────────────────────────────────── */

  var TIPS = {
    'feed-welcome': {
      title:   'Campus Feed',
      message: 'Share updates, ask questions and celebrate achievements with your campus community. Only verified members can post.',
    },
    'teams-welcome': {
      title:   'Team Rooms',
      message: 'Create or join a Team Room to collaborate on projects. Leaders can invite members and assign a faculty mentor.',
    },
    'connections-welcome': {
      title:   'Connections',
      message: 'Send connection requests to peers you'd like to collaborate with. Connected users can message each other directly.',
    },
    'support-welcome': {
      title:   'Support',
      message: 'Need help? Submit a ticket here — anonymous submissions are welcome too. Staff will respond via email.',
    },
  };

  /* ── Render a tip bubble anchored to a target element ────────────────── */

  function renderTip(targetEl, tipId, tipData) {
    if (isTipDismissed(tipId)) return;

    var wrapper = document.createElement('div');
    wrapper.className  = 'cc-tip';
    wrapper.setAttribute('role', 'status');
    wrapper.setAttribute('aria-live', 'polite');
    wrapper.style.cssText = [
      'position:relative',
      'margin-bottom:12px',
      'background:var(--color-surface,#1e2130)',
      'border:1px solid var(--color-primary,#10b981)',
      'border-radius:8px',
      'padding:12px 40px 12px 14px',
      'font-size:13px',
      'color:var(--color-text,#e2e8f0)',
      'line-height:1.5',
    ].join(';');

    var title = document.createElement('strong');
    title.textContent = tipData.title + ' — ';
    title.style.color = 'var(--color-primary,#10b981)';

    var msg = document.createTextNode(tipData.message);

    var closeBtn = document.createElement('button');
    closeBtn.type = 'button';
    closeBtn.setAttribute('aria-label', 'Dismiss tip');
    closeBtn.style.cssText = [
      'position:absolute',
      'top:8px',
      'right:10px',
      'background:none',
      'border:none',
      'cursor:pointer',
      'font-size:16px',
      'line-height:1',
      'color:var(--color-text-muted,#94a3b8)',
      'padding:2px',
    ].join(';');
    closeBtn.textContent = '×';
    closeBtn.addEventListener('click', function () {
      dismissTip(tipId);
      wrapper.style.display = 'none';
    });

    wrapper.appendChild(title);
    wrapper.appendChild(msg);
    wrapper.appendChild(closeBtn);

    /* Insert before the target element */
    targetEl.parentNode.insertBefore(wrapper, targetEl);
  }

  /* ── Bootstrap on DOMContentLoaded ───────────────────────────────────── */

  function init() {
    var targets = document.querySelectorAll('[data-tip-id]');
    targets.forEach(function (el) {
      var tipId = el.getAttribute('data-tip-id');
      if (tipId && TIPS[tipId]) {
        renderTip(el, tipId, TIPS[tipId]);
      }
    });
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }

}());
