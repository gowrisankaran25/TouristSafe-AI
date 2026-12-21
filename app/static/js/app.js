/* Shared UI behaviour, CSRF fetch wrapper, animated KPIs & offline SOS sync */
(function () {
  'use strict';

  // Attach X-CSRFToken automatically to all same-origin state-changing fetch() calls.
  const csrfMeta = document.querySelector('meta[name="csrf-token"]');
  const csrfToken = csrfMeta ? csrfMeta.getAttribute('content') : '';
  if (csrfToken && typeof window.fetch === 'function') {
    const nativeFetch = window.fetch.bind(window);
    window.fetch = function (input, init) {
      const opts = init ? Object.assign({}, init) : {};
      const method = (opts.method || 'GET').toUpperCase();
      const url = typeof input === 'string' ? input : (input && input.url) || '';
      const sameOrigin = !url.startsWith('http') || url.startsWith(window.location.origin);
      if (sameOrigin && ['POST', 'PUT', 'PATCH', 'DELETE'].includes(method)) {
        const headers = new Headers(opts.headers || {});
        if (!headers.has('X-CSRFToken')) headers.set('X-CSRFToken', csrfToken);
        opts.headers = headers;
      }
      return nativeFetch(input, opts);
    };
  }

  // Offline SOS Queue Manager
  const QUEUE_KEY = 'touristsafe_offline_sos_v1';
  function getOfflineQueue() {
    try {
      return JSON.parse(localStorage.getItem(QUEUE_KEY) || '[]');
    } catch (e) {
      return [];
    }
  }
  function saveOfflineQueue(list) {
    try { localStorage.setItem(QUEUE_KEY, JSON.stringify(list)); } catch (e) {}
  }
  async function syncOfflineQueue() {
    if (!navigator.onLine) return { synced: 0 };
    const queue = getOfflineQueue();
    if (!queue.length) return { synced: 0 };
    try {
      const resp = await fetch('/api/emergency/sync-offline', {
        method: 'POST', credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ events: queue }),
      });
      if (resp.ok) {
        const data = await resp.json();
        // Remove only events the server accepted. Rejected/invalid events stay
        // queued so an SOS is never silently lost during synchronisation.
        const acceptedIds = new Set(
          (data.accepted_event_ids || (data.synced || []).map((item) => item.client_event_id).filter(Boolean))
            .map(String)
        );
        const remaining = queue.filter((event) => !acceptedIds.has(String(event.client_event_id || '')));
        saveOfflineQueue(remaining);
        const result = Object.assign({ remaining: remaining.length }, data);
        window.dispatchEvent(new CustomEvent('touristsafe:offline-synced', { detail: result }));
        return result;
      }
    } catch (e) {}
    return { synced: 0 };
  }
  window.TouristSafeOffline = {
    getQueue: getOfflineQueue,
    queueSOS(payload) {
      const queue = getOfflineQueue();
      queue.push(Object.assign({
        client_event_id: 'off-' + Date.now() + '-' + Math.random().toString(36).slice(2, 8),
        queued_at: new Date().toISOString(),
      }, payload));
      saveOfflineQueue(queue);
      // Ask the service worker to retry as soon as connectivity returns.
      if ('serviceWorker' in navigator && 'SyncManager' in window) {
        navigator.serviceWorker.ready
          .then((registration) => registration.sync.register('touristsafe-sos-sync'))
          .catch(() => {});
      }
      return queue.length;
    },
    sync: syncOfflineQueue,
  };

  document.addEventListener('DOMContentLoaded', function () {
    const sidebar = document.getElementById('sidebar');
    const backdrop = document.getElementById('sidebarBackdrop');
    const toggle = document.getElementById('sidebarToggle');

    // Keep Leaflet base tiles in sync with the application theme.
    function syncMapThemes() {
      const dark = !(window.TouristSafeTheme && window.TouristSafeTheme.isLight);
      document.querySelectorAll('.map-shell').forEach((shell) => {
        shell.classList.toggle('map-dark-tiles', dark);
      });
      document.querySelectorAll('[id$="MapThemeBtn"]').forEach((button) => {
        button.innerHTML = dark
          ? '<i class="fa-solid fa-sun me-1"></i>Light Map'
          : '<i class="fa-solid fa-moon me-1"></i>Dark Map';
      });
    }
    syncMapThemes();
    window.addEventListener('touristsafe:themechange', syncMapThemes);

    function closeSidebar() {
      if (sidebar) sidebar.classList.remove('open');
      if (backdrop) backdrop.classList.remove('show');
      document.body.classList.remove('nav-open');
    }
    if (toggle && sidebar && backdrop) {
      toggle.addEventListener('click', () => {
        const open = sidebar.classList.toggle('open');
        backdrop.classList.toggle('show', open);
        document.body.classList.toggle('nav-open', open);
      });
      backdrop.addEventListener('click', closeSidebar);
      sidebar.querySelectorAll('a').forEach((link) => link.addEventListener('click', closeSidebar));
      document.addEventListener('keydown', (event) => {
        if (event.key === 'Escape') closeSidebar();
      });
      window.addEventListener('resize', () => {
        if (window.innerWidth >= 992) closeSidebar();
      });
    }

    // Network indicator & automatic offline SOS sync
    const netPill = document.getElementById('networkStatusPill');
    function updateNetworkUI() {
      if (netPill) {
        if (navigator.onLine) {
          netPill.className = 'net-pill';
          netPill.innerHTML = '<i class="fa-solid fa-wifi me-1"></i>Online';
        } else {
          netPill.className = 'net-pill offline';
          netPill.innerHTML = '<i class="fa-solid fa-triangle-exclamation me-1"></i>Offline Mode';
        }
      }
      if (navigator.onLine) syncOfflineQueue();
    }
    window.addEventListener('online', updateNetworkUI);
    window.addEventListener('offline', updateNetworkUI);
    updateNetworkUI();

    // Auto-dismiss non-danger flash messages.
    document.querySelectorAll('.app-alert:not(.alert-danger)').forEach((el) => {
      setTimeout(() => {
        const instance = window.bootstrap && bootstrap.Alert.getOrCreateInstance(el);
        if (instance) instance.close();
      }, 6500);
    });

    // Deletion / destructive action confirmation via non-blocking dark-glass modal.
    document.querySelectorAll('[data-confirm]').forEach((form) => {
      form.addEventListener('submit', (event) => {
        if (form.dataset.confirmed === 'true') {
          delete form.dataset.confirmed;
          return;
        }
        event.preventDefault();
        const message = form.dataset.confirm || 'Are you sure you want to proceed?';
        if (window.TouristSafeUI && typeof window.TouristSafeUI.confirm === 'function') {
          window.TouristSafeUI.confirm('Confirm Action', message, () => {
            form.dataset.confirmed = 'true';
            form.submit();
          });
        } else if (window.confirm(message)) {
          form.dataset.confirmed = 'true';
          form.submit();
        }
      });
    });

    // Enable the SOS submit button only after explicit confirmation.
    const sosForm = document.getElementById('sosForm');
    if (sosForm) {
      const confirmBox = document.getElementById('sosConfirm');
      const button = document.getElementById('sosSubmit');
      const sync = () => { if (button && confirmBox) button.disabled = !confirmBox.checked; };
      if (confirmBox) confirmBox.addEventListener('change', sync);
      sync();
    }

    // Animated numeric stat counters
    document.querySelectorAll('.stat-value[data-count]').forEach((el) => {
      const target = Number(el.dataset.count);
      if (!Number.isFinite(target) || target <= 0) return;
      const start = performance.now();
      const dur = 500;
      const step = (now) => {
        const p = Math.min(1, (now - start) / dur);
        el.textContent = Math.round(target * p);
        if (p < 1) requestAnimationFrame(step);
      };
      requestAnimationFrame(step);
    });

    // Copy-to-clipboard helper.
    document.querySelectorAll('[data-copy]').forEach((button) => {
      button.addEventListener('click', async () => {
        try {
          await navigator.clipboard.writeText(button.dataset.copy);
          const orig = button.innerHTML;
          button.innerHTML = '<i class="fa-solid fa-check"></i> Copied';
          setTimeout(() => { button.innerHTML = orig; }, 1600);
        } catch (e) {}
      });
    });
  });
})();
