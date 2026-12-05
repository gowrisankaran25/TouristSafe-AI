/* Realtime admin command-center map, rescue markers, heatmap & Socket.IO alerts */
(function () {
  'use strict';
  if (typeof io === 'undefined') return;
  const socket = io();
  socket.emit('subscribe_admin');

  function escapeHtml(value) {
    const div = document.createElement('div');
    div.textContent = value == null ? '' : String(value);
    return div.innerHTML;
  }

  function toast(message, isDanger) {
    const box = document.getElementById('liveToastBox');
    if (!box) return;
    const el = document.createElement('div');
    el.className = 'notice ' + (isDanger ? 'danger' : 'info');
    el.innerHTML = `<i class="fa-solid ${isDanger ? 'fa-tower-broadcast' : 'fa-circle-info'}"></i><span>${message}</span>`;
    box.prepend(el);
    setTimeout(() => el.remove(), 14000);
  }

  const markers = {};
  const rescueMarkers = {};
  const mapEl = document.getElementById('adminMap');
  let map = null;
  const heatGroup = typeof L !== 'undefined' ? L.layerGroup() : null;
  let heatOn = false;

  if (mapEl && typeof L !== 'undefined') {
    map = L.map('adminMap').setView([26.9124, 75.7873], 12);
    L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', {
      attribution: '&copy; OpenStreetMap contributors', maxZoom: 19,
    }).addTo(map);
  }

  function updateCount() {
    const count = document.getElementById('liveCount');
    if (count) count.textContent = Object.keys(markers).length;
  }

  function markerKey(data) { return data.id != null ? data.id : data.user_id; }

  function placeMarker(data) {
    if (!map || !data.lat || !data.lng) return;
    const key = markerKey(data);
    if (key == null) return;
    if (markers[key]) map.removeLayer(markers[key]);
    const accuracy = data.accuracy ? `± ${Math.round(data.accuracy)} m` : 'accuracy unknown';
    markers[key] = L.marker([Number(data.lat), Number(data.lng)])
      .bindPopup(`<strong>${escapeHtml(data.name)}</strong><br><span class="text-muted">Shared with consent · ${accuracy}</span>`)
      .addTo(map);
    updateCount();
  }

  function placeRescueMarker(t) {
    if (!map || !t.lat || !t.lng) return;
    const key = t.id || t.team_id;
    if (!key) return;
    if (rescueMarkers[key]) map.removeLayer(rescueMarkers[key]);
    rescueMarkers[key] = L.marker([Number(t.lat), Number(t.lng)], {
      icon: L.divIcon({
        className: 'rescue-pin',
        html: '<div style="background:#0ea5e9;color:#fff;border-radius:50%;width:28px;height:28px;display:grid;place-items:center;border:2px solid #fff;box-shadow:0 3px 12px rgba(14,165,233,.6)"><i class="fa-solid fa-truck-medical" style="font-size:11px"></i></div>',
        iconSize: [28, 28],
      }),
    }).bindPopup(`<strong>${escapeHtml(t.name)}</strong> (${escapeHtml(t.team_code)})<br>Status: ${escapeHtml(t.availability || 'Active')}`).addTo(map);
  }

  function removeMarker(data) {
    const key = markerKey(data);
    if (key != null && markers[key]) {
      map.removeLayer(markers[key]);
      delete markers[key];
      updateCount();
    }
  }

  function refreshLocations() {
    fetch('/api/admin/locations.json', { credentials: 'same-origin' })
      .then((r) => r.ok ? r.json() : {})
      .then((data) => {
        const tourists = data.tourists || [];
        const activeIds = new Set(tourists.map(markerKey));
        Object.keys(markers).forEach((key) => {
          if (!activeIds.has(Number(key)) && !activeIds.has(key)) removeMarker({ id: key });
        });
        tourists.forEach(placeMarker);
        (data.rescue_teams || []).forEach(placeRescueMarker);
        const tbody = document.getElementById('liveTableBody');
        if (tbody) {
          tbody.innerHTML = tourists.map((t) => `<tr><td><strong>${escapeHtml(t.name)}</strong><br><span class="text-muted">@${escapeHtml(t.username)}</span></td><td>${Number(t.lat).toFixed(5)}, ${Number(t.lng).toFixed(5)}</td><td>${t.accuracy ? '±' + Math.round(t.accuracy) + ' m' : '—'}</td><td>${t.updated_at ? new Date(t.updated_at).toLocaleTimeString() : '—'}</td></tr>`).join('') || '<tr><td colspan="4" class="text-muted">No tourists are currently sharing location.</td></tr>';
        }
        updateCount();
      }).catch(() => {});
  }

  const heatBtn = document.getElementById('toggleAdminHeatmapBtn');
  if (heatBtn && map && heatGroup) {
    heatBtn.addEventListener('click', async () => {
      heatOn = !heatOn;
      if (!heatOn) {
        map.removeLayer(heatGroup);
        heatBtn.classList.remove('btn-primary');
        heatBtn.classList.add('btn-soft');
        return;
      }
      heatBtn.classList.remove('btn-soft');
      heatBtn.classList.add('btn-primary');
      heatGroup.clearLayers();
      try {
        const res = await fetch('/api/admin/heatmap.json', { credentials: 'same-origin' });
        const d = await res.json();
        (d.alert_points || []).forEach(([la, ln, w]) => {
          L.circle([la, ln], { radius: 480, color: 'transparent', fillColor: '#ef4444', fillOpacity: 0.28 * w }).addTo(heatGroup);
        });
        (d.tourist_points || []).forEach(([la, ln]) => {
          L.circle([la, ln], { radius: 280, color: 'transparent', fillColor: '#38bdf8', fillOpacity: 0.18 }).addTo(heatGroup);
        });
        heatGroup.addTo(map);
      } catch (e) {}
    });
  }

  if (mapEl) refreshLocations();
  setInterval(refreshLocations, 25000);

  socket.on('sos_alert', (data) => {
    toast(`<strong>New SOS ${escapeHtml(data.incident_id)}</strong> (${escapeHtml(data.category || 'general')} / ${escapeHtml(data.severity || 'High')}) — ${escapeHtml(data.tourist)}. <a href="${escapeHtml(data.link)}">Open incident</a>`, true);
    try {
      const AudioCtx = window.AudioContext || window.webkitAudioContext;
      if (AudioCtx) {
        const ctx = new AudioCtx();
        const osc = ctx.createOscillator();
        osc.frequency.value = 880;
        osc.connect(ctx.destination);
        osc.start();
        setTimeout(() => { osc.stop(); ctx.close(); }, 250);
      }
    } catch (e) {}
  });
  socket.on('sos_escalated', (d) => toast(`<strong>ESCALATED L${escapeHtml(d.level)}:</strong> ${escapeHtml(d.incident_id)} requires immediate attention.`, true));
  socket.on('geofence_restricted', (d) => toast(`<strong>Restricted Area Entry:</strong> ${escapeHtml(d.tourist)} entered ${escapeHtml(d.zone_name)}.`, true));
  socket.on('assignment_rejected', (d) => toast(`<strong>Assignment Declined:</strong> ${escapeHtml(d.team)} declined ${escapeHtml(d.incident_id)} (${escapeHtml(d.reason)}).`, true));
  socket.on('rescue_team_moved', placeRescueMarker);
  socket.on('location_update', placeMarker);
  socket.on('location_stopped', removeMarker);
  socket.on('incident_update', (data) => toast(`Incident ${escapeHtml(data.incident_id)} is now ${escapeHtml(data.status)}.`, false));
})();
