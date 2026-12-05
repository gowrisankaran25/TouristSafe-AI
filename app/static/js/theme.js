/* TouristSafe AI — persistent dark / light / system theme controller */
(function () {
  'use strict';

  const STORAGE_KEY = 'touristsafe-theme';
  const VALID_PREFERENCES = ['dark', 'light', 'system'];
  const CYCLE_ORDER = ['dark', 'light', 'system'];
  const root = document.documentElement;
  const media = window.matchMedia ? window.matchMedia('(prefers-color-scheme: light)') : null;

  function storedPreference() {
    try {
      const value = localStorage.getItem(STORAGE_KEY);
      return VALID_PREFERENCES.indexOf(value) !== -1 ? value : null;
    } catch (e) {
      return null;
    }
  }

  function systemTheme() {
    return media && media.matches ? 'light' : 'dark';
  }

  function resolveTheme(preference) {
    return preference === 'system' ? systemTheme() : preference;
  }

  let preference = storedPreference() || 'dark';
  let current = resolveTheme(preference);

  function chartTheme() {
    const light = current === 'light';
    return {
      color: light ? '#475569' : '#a1a1aa',
      borderColor: light ? 'rgba(15, 23, 42, 0.10)' : 'rgba(255, 255, 255, 0.12)',
      titleColor: light ? '#0f172a' : '#f4f4f5',
      primary: light ? '#2563eb' : '#e4e4e7',
      primarySoft: light ? 'rgba(37, 99, 235, 0.16)' : 'rgba(255, 255, 255, 0.16)',
      accent: light ? '#0284c7' : '#a1a1aa',
      accentSoft: light ? 'rgba(14, 165, 233, 0.16)' : 'rgba(255, 255, 255, 0.12)',
      categories: light
        ? ['#2563eb', '#f59e0b', '#22c55e', '#8b5cf6', '#64748b']
        : ['#e4e4e7', '#f59e0b', '#22c55e', '#a1a1aa', '#71717a'],
    };
  }

  function syncChartDefaults() {
    const chart = window.Chart;
    if (!chart) return;
    const colors = chartTheme();
    chart.defaults.color = colors.color;
    chart.defaults.borderColor = colors.borderColor;
    if (chart.instances) {
      Object.values(chart.instances).forEach((instance) => {
        try { instance.update('none'); } catch (e) {}
      });
    }
  }

  function syncControls() {
    document.querySelectorAll('[data-theme-set]').forEach((button) => {
      const active = button.getAttribute('data-theme-set') === preference;
      button.classList.toggle('active', active);
      button.setAttribute('aria-pressed', String(active));
    });

    const dark = current === 'dark';
    const next = CYCLE_ORDER[(CYCLE_ORDER.indexOf(preference) + 1) % CYCLE_ORDER.length];
    document.querySelectorAll('[data-theme-toggle]').forEach((button) => {
      button.setAttribute('aria-label', 'Theme: ' + preference + '. Activate to switch to ' + next + ' theme.');
      button.setAttribute('title', 'Theme: ' + preference + ' (click for ' + next + ')');
      const icon = button.querySelector('[data-theme-icon]');
      if (icon) {
        const iconName = preference === 'system' ? 'fa-circle-half-stroke' : (dark ? 'fa-sun' : 'fa-moon');
        icon.className = 'fa-solid ' + iconName;
      }
      const label = button.querySelector('[data-theme-label]');
      if (label) label.textContent = preference.charAt(0).toUpperCase() + preference.slice(1);
    });
  }

  function applyTheme(nextPreference, persist) {
    preference = VALID_PREFERENCES.indexOf(nextPreference) !== -1 ? nextPreference : 'dark';
    current = resolveTheme(preference);
    root.setAttribute('data-theme', current);
    root.setAttribute('data-bs-theme', current);
    root.style.colorScheme = current;
    const meta = document.querySelector('meta[name="theme-color"]');
    if (meta) meta.setAttribute('content', current === 'light' ? '#f5f8fd' : '#0a0a0b');
    if (persist) {
      try { localStorage.setItem(STORAGE_KEY, preference); } catch (e) {}
    }
    syncControls();
    syncChartDefaults();
    window.dispatchEvent(new CustomEvent('touristsafe:themechange', {
      detail: { theme: current, preference: preference },
    }));
  }

  function cycleTheme() {
    const index = CYCLE_ORDER.indexOf(preference);
    applyTheme(CYCLE_ORDER[(index + 1) % CYCLE_ORDER.length], true);
  }

  // Apply before first paint to avoid a theme flash.
  applyTheme(preference, false);

  window.TouristSafeTheme = {
    get current() { return current; },
    get preference() { return preference; },
    get isLight() { return current === 'light'; },
    chartTheme,
    set(theme) { applyTheme(theme, true); },
    setPreference(theme) { applyTheme(theme, true); },
    toggle: cycleTheme,
    cycle: cycleTheme,
  };

  document.addEventListener('click', function (event) {
    const setButton = event.target.closest('[data-theme-set]');
    if (setButton) {
      event.preventDefault();
      applyTheme(setButton.getAttribute('data-theme-set'), true);
      return;
    }
    const toggle = event.target.closest('[data-theme-toggle]');
    if (toggle) {
      event.preventDefault();
      cycleTheme();
    }
  });

  document.addEventListener('DOMContentLoaded', function () {
    syncControls();
    syncChartDefaults();
  });

  if (media && typeof media.addEventListener === 'function') {
    media.addEventListener('change', function () {
      if (preference === 'system') applyTheme('system', false);
    });
  }
})();
