/* Smart Leaflet Map: GPS consent, safe/risk/restricted zones, geofence alerts, heatmap, safe route & rescue tracking */
(function () {
  'use strict';
  const config = window.TOURISTSAFE_MAP || {};
  const mapEl = document.getElementById('map');
  if (!mapEl || typeof L === 'undefined') {
    if (mapEl) mapEl.innerHTML = '<div class="p-4 text-muted">Map library could not be loaded. Check your internet connection and reload.</div>';
    return;
  }

  const map = L.map('map', { zoomControl: true }).setView([config.lat || 26.9124, config.lng || 75.7873], 14);
  L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', {
    attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors',
    maxZoom: 19,
  }).addTo(map);

  const safeLayer = L.layerGroup().addTo(map);
  const riskLayer = L.layerGroup().addTo(map);
  const meLayer = L.layerGroup().addTo(map);
  const routeLayer = L.layerGroup().addTo(map);
  const heatLayerGroup = L.layerGroup();
  const rescueLayer = L.layerGroup().addTo(map);

  let meMarker = null;
  let accuracyCircle = null;
  let rescueMarker = null;
  let currentLat = config.lat || null;
  let currentLng = config.lng || null;
  let heatEnabled = false;

  function esc(value) {
    const div = document.createElement('div');
    div.textContent = value == null ? '' : String(value);
    return div.innerHTML;
  }

  function zonePopup(data, type) {
    const verified = data.verified_on && data.verified_on !== 'Not verified'
      ? `Last verified: ${esc(data.verified_on)}` : 'Not independently verified';
    const common = `<strong>${esc(data.name)}</strong><br>${esc(data.description)}<br>
      <span class="text-muted">Source: ${esc(data.source) || 'Not provided'}<br>${verified}</span>`;
    if (type === 'safe') {
      return `${common}<br>Category: <strong>${esc(data.category)}</strong><br>Address: ${esc(data.address) || '—'}<br>Phone: ${esc(data.phone) || 'Verify locally'}<br>Hours: ${esc(data.hours) || '—'}`;
    }
    const restrictedTag = data.is_restricted ? '<br><span style="color:#f87171;font-weight:700">RESTRICTED AREA</span>' : '';
    return `${common}${restrictedTag}<br>Level: <strong>${esc(data.level)}</strong><br>Advice: ${esc(data.advice)}`;
  }

  function loadZones() {
    fetch('/api/zones.json', { credentials: 'same-origin' })
      .then((r) => r.ok ? r.json() : Promise.reject(new Error('zones')))
      .then((data) => {
        (data.safe_zones || []).forEach((z) => {
          const iconCls = z.category === 'hospital' || z.category === 'clinic' ? 'fa-kit-medical' : (z.category === 'police' ? 'fa-shield-halved' : 'fa-shield-heart');
          L.circle([z.lat, z.lng], {
            radius: z.radius || 500, color: '#22c55e', fillColor: '#22c55e', fillOpacity: 0.12, weight: 1.5,
          }).bindPopup(zonePopup(z, 'safe')).addTo(safeLayer);
          L.marker([z.lat, z.lng], {
            icon: L.divIcon({
              className: 'zone-pin',
              html: `<div style="background:#16a34a;color:#fff;border-radius:50%;width:26px;height:26px;display:grid;place-items:center;box-shadow:0 2px 10px rgba(0,0,0,.45);border:2px solid #fff"><i class="fa-solid ${iconCls}" style="font-size:11px"></i></div>`,
              iconSize: [26, 26],
            }),
          }).bindPopup(zonePopup(z, 'safe')).addTo(safeLayer);
        });
        (data.risk_zones || []).forEach((z) => {
          const color = z.is_restricted ? '#a855f7' : (z.level === 'High' ? '#ef4444' : (z.level === 'Medium' ? '#f59e0b' : '#3b82f6'));
          L.circle([z.lat, z.lng], {
            radius: z.radius || 500, color: color, fillColor: color,
            fillOpacity: z.is_restricted ? 0.2 : 0.13, weight: z.is_restricted ? 2.5 : 1.5,
            dashArray: z.is_restricted ? '6,6' : null,
          }).bindPopup(zonePopup(z, 'risk')).addTo(riskLayer);
          L.marker([z.lat, z.lng], {
            icon: L.divIcon({
              className: 'zone-pin',
              html: `<div style="background:${color};color:#fff;border-radius:50%;width:26px;height:26px;display:grid;place-items:center;box-shadow:0 2px 10px rgba(0,0,0,.45);border:2px solid #fff"><i class="fa-solid ${z.is_restricted ? 'fa-ban' : 'fa-triangle-exclamation'}" style="font-size:11px"></i></div>`,
              iconSize: [26, 26],
            }),
          }).bindPopup(zonePopup(z, 'risk')).addTo(riskLayer);
        });
        const status = document.getElementById('zoneLoadStatus');
        if (status) status.textContent = `${data.safe_zones.length} safe, ${data.risk_zones.length} risk/restricted zones loaded (sample data)`;
      })
      .catch(() => {
        const status = document.getElementById('zoneLoadStatus');
        if (status) status.textContent = 'Zone data unavailable';
      });
  }

  function placeMe(lat, lng, accuracy) {
    currentLat = lat;
    currentLng = lng;
    if (accuracyCircle) meLayer.removeLayer(accuracyCircle);
    if (meMarker) meLayer.removeLayer(meMarker);
    accuracyCircle = L.circle([lat, lng], {
      radius: Math.min(accuracy || 30, 500), color: '#38bdf8', fillColor: '#3b82f6', fillOpacity: 0.14, weight: 1.5,
    }).addTo(meLayer);
    meMarker = L.marker([lat, lng]).bindPopup('Your current position').addTo(meLayer);
    map.setView([lat, lng], 14);
    const coordEl = document.getElementById('coordReadout');
    if (coordEl) coordEl.textContent = `${lat.toFixed(6)}, ${lng.toFixed(6)}`;
    const accEl = document.getElementById('accuracyReadout');
    if (accEl) accEl.textContent = accuracy ? `± ${Math.round(accuracy)} m` : 'not provided';
    const timeEl = document.getElementById('lastUpdateReadout');
    if (timeEl) timeEl.textContent = new Date().toLocaleTimeString();
  }

  function showMapMessage(text, tone) {
    const el = document.getElementById('mapMessage');
    if (!el) return;
    const cls = tone === true ? 'warn' : (tone || 'info');
    el.className = 'notice ' + cls;
    el.innerHTML = `<i class="fa-solid ${cls === 'danger' || cls === 'warn' ? 'fa-circle-exclamation' : 'fa-circle-info'}"></i><span>${text}</span>`;
  }

  function sendLocation(lat, lng, accuracy) {
    return fetch('/api/location/update', {
      method: 'POST', credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ latitude: lat, longitude: lng, accuracy: accuracy, source: 'gps' }),
    }).then((r) => r.json()).then((res) => {
      if (res && Array.isArray(res.geofence_alerts) && res.geofence_alerts.length) {
        const restricted = res.geofence_alerts.find((g) => g.is_restricted);
        const top = restricted || res.geofence_alerts[0];
        const msg = top.zone_type === 'safe'
          ? `Entered safe zone: ${esc(top.zone_name)}.`
          : `Geofence Alert (${esc(top.zone_type.toUpperCase())}): ${esc(top.zone_name)} — ${esc(top.advice || 'Stay alert.')}`;
        showMapMessage(msg, top.zone_type === 'safe' ? 'success' : 'danger');
      }
      return res;
    }).catch(() => ({ error: 'network' }));
  }

  const locateBtn = document.getElementById('locateBtn');
  if (locateBtn) locateBtn.addEventListener('click', () => {
    if (!navigator.geolocation) {
      const msg = 'Browser geolocation is not available.';
      showMapMessage(msg, 'warn');
      window.TouristSafeUI?.toast(msg, 'danger');
      return;
    }
    locateBtn.disabled = true;
    locateBtn.innerHTML = '<i class="fa-solid fa-spinner fa-spin"></i> Locating…';
    navigator.geolocation.getCurrentPosition(async (pos) => {
      const { latitude, longitude, accuracy } = pos.coords;
      placeMe(latitude, longitude, accuracy);
      const sharing = document.getElementById('sharingEnabled');
      if (sharing && sharing.value === 'true') {
        const result = await sendLocation(latitude, longitude, accuracy);
        if (result.error) showMapMessage(result.error, 'warn');
      }
      const hiddenLat = document.getElementById('sosLat');
      if (hiddenLat) { hiddenLat.value = latitude; document.getElementById('sosLng').value = longitude; document.getElementById('sosAcc').value = accuracy; }
      locateBtn.disabled = false;
      locateBtn.innerHTML = '<i class="fa-solid fa-crosshairs"></i> Use my current location';
    }, () => {
      locateBtn.disabled = false;
      locateBtn.innerHTML = '<i class="fa-solid fa-crosshairs"></i> Use my current location';
      showMapMessage('Location access was denied or unavailable. You can still call 112 (India) in danger.', 'warn');
    }, { enableHighAccuracy: true, timeout: 15000, maximumAge: 30000 });
  });

  // Heatmap toggle on /tourist/map
  const heatBtn = document.getElementById('toggleHeatmapBtn');
  if (heatBtn) {
    heatBtn.addEventListener('click', async () => {
      heatEnabled = !heatEnabled;
      if (!heatEnabled) {
        map.removeLayer(heatLayerGroup);
        heatBtn.classList.remove('btn-primary');
        heatBtn.classList.add('btn-soft');
        return;
      }
      heatBtn.classList.remove('btn-soft');
      heatBtn.classList.add('btn-primary');
      heatLayerGroup.clearLayers();
      try {
        const resp = await fetch('/api/tourist/heatmap.json', { credentials: 'same-origin' });
        const data = await resp.json();
        const pts = data.points || [];
        if (typeof L.heatLayer === 'function') {
          L.heatLayer(pts, { radius: 34, blur: 24, maxZoom: 16 }).addTo(heatLayerGroup);
        } else {
          pts.forEach(([la, ln, w]) => {
            L.circle([la, ln], {
              radius: 450 * (w + 0.5), color: 'transparent',
              fillColor: w > 0.7 ? '#ef4444' : '#f59e0b', fillOpacity: 0.25,
            }).addTo(heatLayerGroup);
          });
        }
        heatLayerGroup.addTo(map);
      } catch (e) {}
    });
  }

  // Safe Route Navigation (click destination or form inputs)
  const routeForm = document.getElementById('safeRouteMapForm');
  if (routeForm) {
    let pickMode = false;
    const pickBtn = document.getElementById('pickDestBtn');
    if (pickBtn) {
      pickBtn.addEventListener('click', () => {
        pickMode = !pickMode;
        pickBtn.textContent = pickMode ? 'Click map to set destination…' : 'Pick on map';
      });
    }
    map.on('click', (e) => {
      if (!pickMode) return;
      document.getElementById('destLat').value = e.latlng.lat.toFixed(6);
      document.getElementById('destLng').value = e.latlng.lng.toFixed(6);
      pickMode = false;
      if (pickBtn) pickBtn.textContent = 'Pick on map';
      routeForm.requestSubmit();
    });
    routeForm.addEventListener('submit', async (ev) => {
      ev.preventDefault();
      const sLat = currentLat || config.lat || 26.9124;
      const sLng = currentLng || config.lng || 75.7873;
      const eLat = parseFloat(document.getElementById('destLat').value);
      const eLng = parseFloat(document.getElementById('destLng').value);
      if (!Number.isFinite(eLat) || !Number.isFinite(eLng)) return;
      const resBox = document.getElementById('safeRouteResult');
      if (resBox) resBox.innerHTML = '<span class="small text-muted">Computing AI safest route…</span>';
      try {
        const resp = await fetch('/api/ai/safe-route', {
          method: 'POST', credentials: 'same-origin',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ start_lat: sLat, start_lng: sLng, end_lat: eLat, end_lng: eLng }),
        });
        const data = await resp.json();
        routeLayer.clearLayers();
        if (data.fastest_route) {
          L.polyline(data.fastest_route.waypoints, { color: '#f59e0b', weight: 3, dashArray: '6,8', opacity: 0.85 })
            .bindPopup(`Fastest route: ${data.fastest_route.distance_km} km · Risk ${data.fastest_route.risk_score}/100`).addTo(routeLayer);
        }
        if (data.safest_route) {
          const line = L.polyline(data.safest_route.waypoints, { color: '#22c55e', weight: 5, opacity: 0.92 })
            .bindPopup(`AI Safest route: ${data.safest_route.distance_km} km · Risk ${data.safest_route.risk_score}/100`).addTo(routeLayer);
          L.marker([eLat, eLng]).bindPopup('Destination').addTo(routeLayer);
          map.fitBounds(line.getBounds().pad(0.2));
        }
        if (resBox) {
          resBox.innerHTML = `<div class="notice success mt-2"><i class="fa-solid fa-route"></i><span>${esc(data.explanation)} (${data.risk_reduction_pct}% lower risk)</span></div>`;
        }
      } catch (e) {
        if (resBox) resBox.innerHTML = '<div class="notice warn mt-2">Route calculation failed.</div>';
      }
    });
  }

  // Live Rescue Team tracking marker (for alert_detail or rescue/incident_detail)
  function placeRescue(lat, lng, label) {
    if (!lat || !lng) return;
    if (rescueMarker) rescueLayer.removeLayer(rescueMarker);
    rescueMarker = L.marker([lat, lng], {
      icon: L.divIcon({
        className: 'rescue-pin',
        html: '<div style="background:#0ea5e9;color:#fff;border-radius:50%;width:30px;height:30px;display:grid;place-items:center;border:2px solid #fff;box-shadow:0 4px 14px rgba(14,165,233,.6)"><i class="fa-solid fa-truck-medical" style="font-size:12px"></i></div>',
        iconSize: [30, 30],
      }),
    }).bindPopup(esc(label || 'Assigned Rescue Unit')).addTo(rescueLayer);
  }
  if (config.rescueLat && config.rescueLng) {
    placeRescue(config.rescueLat, config.rescueLng, config.rescueLabel || 'Assigned Rescue Team');
  }
  if (config.alertId && typeof io !== 'undefined') {
    try {
      const sock = io();
      sock.on('rescue_location_update', (d) => {
        if (d.alert_id === config.alertId) {
          placeRescue(d.lat, d.lng, `${d.team_name} · ${d.distance_km} km (${d.eta_minutes} min ETA)`);
          const etaEl = document.getElementById('rescueEtaReadout');
          if (etaEl) etaEl.textContent = `${d.distance_km} km away · ~${d.eta_minutes} min ETA`;
        }
      });
    } catch (e) {}
  }

  const sharing = document.getElementById('sharingEnabled');
  if (sharing && sharing.value === 'true' && navigator.geolocation) {
    navigator.geolocation.getCurrentPosition((pos) => {
      placeMe(pos.coords.latitude, pos.coords.longitude, pos.coords.accuracy);
      sendLocation(pos.coords.latitude, pos.coords.longitude, pos.coords.accuracy);
    }, () => {}, { enableHighAccuracy: true, timeout: 12000 });
    setInterval(() => {
      navigator.geolocation.getCurrentPosition((pos) => sendLocation(pos.coords.latitude, pos.coords.longitude, pos.coords.accuracy), () => {}, { enableHighAccuracy: true, maximumAge: 30000 });
    }, 20000);
  } else if (config.lat && config.lng) {
    placeMe(config.lat, config.lng, config.accuracy);
  }

  loadZones();
})();
