/* TouristSafe AI PWA bootstrap: service worker, install prompt, offline banner. */
(function () {
  'use strict';

  const isStandalone =
    (window.matchMedia && window.matchMedia('(display-mode: standalone)').matches) ||
    window.navigator.standalone === true;

  let deferredPrompt = null;
  let installButton = null;
  let offlineBanner = null;

  function ensureOfflineBanner() {
    if (offlineBanner) return offlineBanner;
    offlineBanner = document.createElement('div');
    offlineBanner.className = 'pwa-offline-banner';
    offlineBanner.setAttribute('role', 'status');
    offlineBanner.setAttribute('aria-live', 'polite');
    offlineBanner.innerHTML =
      '<i class="fa-solid fa-plug-circle-xmark" aria-hidden="true"></i>' +
      '<span>Offline mode — SOS alerts are queued locally and sync automatically when you reconnect. Call 112 if in immediate danger.</span>';
    document.body.appendChild(offlineBanner);
    return offlineBanner;
  }

  function updateConnectivity() {
    const banner = ensureOfflineBanner();
    if (navigator.onLine) {
      banner.classList.remove('show');
      document.documentElement.classList.remove('is-offline');
    } else {
      banner.classList.add('show');
      document.documentElement.classList.add('is-offline');
    }
  }

  function removeInstallButton() {
    if (installButton && installButton.parentNode) installButton.parentNode.removeChild(installButton);
    installButton = null;
  }

  function showInstallButton() {
    if (isStandalone || !deferredPrompt || installButton) return;
    installButton = document.createElement('button');
    installButton.type = 'button';
    installButton.className = 'pwa-install-btn';
    installButton.innerHTML = '<i class="fa-solid fa-circle-down" aria-hidden="true"></i><span>Install app</span>';
    installButton.setAttribute('aria-label', 'Install TouristSafe AI as an app');
    installButton.addEventListener('click', async function () {
      if (!deferredPrompt) return;
      const promptEvent = deferredPrompt;
      deferredPrompt = null;
      removeInstallButton();
      promptEvent.prompt();
      try {
        await promptEvent.userChoice;
      } catch (error) {
        /* user dismissed */
      }
    });
    document.body.appendChild(installButton);
  }

  if ('serviceWorker' in navigator) {
    window.addEventListener('load', function () {
      navigator.serviceWorker
        .register('/sw.js', { scope: '/' })
        .catch(function (error) {
          console.warn('TouristSafe service worker registration failed:', error);
        });
    });

    navigator.serviceWorker.addEventListener('message', function (event) {
      if (event.data && event.data.type === 'SYNC_OFFLINE_SOS' && window.TouristSafeOffline) {
        window.TouristSafeOffline.sync();
      }
    });
  }

  window.addEventListener('beforeinstallprompt', function (event) {
    event.preventDefault();
    deferredPrompt = event;
    showInstallButton();
  });

  window.addEventListener('appinstalled', function () {
    deferredPrompt = null;
    removeInstallButton();
  });

  window.addEventListener('online', updateConnectivity);
  window.addEventListener('offline', updateConnectivity);
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', updateConnectivity);
  } else {
    updateConnectivity();
  }

  window.TouristSafePWA = {
    get canInstall() {
      return !!deferredPrompt;
    },
    promptInstall() {
      if (installButton) installButton.click();
    },
  };
})();
