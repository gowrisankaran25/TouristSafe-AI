/* AI risk prediction UI */
(function () {
  'use strict';
  const form = document.getElementById('riskForm');
  if (!form) return;
  const resultBox = document.getElementById('riskResult');
  const loading = document.getElementById('riskLoading');

  function badgeClass(category) {
    return category === 'High' ? 'high' : (category === 'Medium' ? 'medium' : 'low');
  }

  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    const lat = parseFloat(document.getElementById('riskLat').value);
    const lng = parseFloat(document.getElementById('riskLng').value);
    if (!Number.isFinite(lat) || !Number.isFinite(lng)) {
      resultBox.innerHTML = '<div class="notice warn">Enter valid coordinates.</div>';
      return;
    }
    resultBox.innerHTML = '';
    loading.classList.remove('d-none');
    try {
      const response = await fetch('/api/risk/predict', {
        method: 'POST', credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ latitude: lat, longitude: lng }),
      });
      const data = await response.json();
      loading.classList.add('d-none');
      if (!response.ok) { resultBox.innerHTML = `<div class="notice warn">${data.error || 'Prediction failed'}</div>`; return; }
      const reasons = data.reasons.map((r) => `<li>${r}</li>`).join('');
      const tips = data.recommendations.map((r) => `<li>${r}</li>`).join('');
      const anomaly = data.anomaly && data.anomaly.unusual
        ? '<div class="notice warn mt-3"><i class="fa-solid fa-circle-exclamation"></i><span>Unusual movement pattern detected for this account. Verify that it is really you.</span></div>' : '';
      resultBox.innerHTML = `
        <div class="card-soft p-4">
          <div class="d-flex flex-wrap justify-content-between align-items-center gap-3">
            <div class="risk-score-wrap">
              <div class="risk-score-circle" style="--pct:${data.risk_score}">
                <div class="risk-score-inner"><strong>${data.risk_score}</strong><span>/100</span></div>
              </div>
              <div>
                <div class="text-muted small mb-1">Estimated relative risk</div>
                <h3 class="mb-1">${data.risk_category} Risk</h3>
                <span class="badge-soft ${badgeClass(data.risk_category)}">Model confidence ${(data.confidence * 100).toFixed(0)}%</span>
              </div>
            </div>
            <button class="btn btn-sm btn-outline-primary" data-copy="${data.risk_category} Risk ${data.risk_score}/100"><i class="fa-regular fa-copy"></i> Copy</button>
          </div>
          <hr class="my-4">
          <div class="row g-4">
            <div class="col-md-6">
              <h6 class="section-title"><i class="fa-solid fa-list-check"></i> Why this estimate</h6>
              <ul class="reason-list">${reasons}</ul>
            </div>
            <div class="col-md-6">
              <h6 class="section-title"><i class="fa-solid fa-lightbulb"></i> Safety recommendations</h6>
              <ul class="reason-list">${tips}</ul>
            </div>
          </div>
          ${anomaly}
          <div class="notice warn mt-3"><i class="fa-solid fa-circle-info"></i><span>${data.disclaimer}</span></div>
          <div class="text-muted small mt-3">Coordinates analysed: ${data.latitude}, ${data.longitude} · Trained: ${data.trained_at ? data.trained_at.slice(0, 10) : '—'}</div>
        </div>`;
      resultBox.querySelectorAll('[data-copy]').forEach((b) => b.addEventListener('click', async () => {
        await navigator.clipboard.writeText(b.dataset.copy).catch(() => {});
      }));
    } catch (err) {
      loading.classList.add('d-none');
      resultBox.innerHTML = '<div class="notice warn">Unable to reach the AI service. Please try again.</div>';
    }
  });

  const useMyLocation = document.getElementById('useMyRiskLocation');
  if (useMyLocation) useMyLocation.addEventListener('click', () => {
    if (!navigator.geolocation) {
      window.TouristSafeUI?.toast('Browser geolocation unavailable.', 'danger');
      return;
    }
    navigator.geolocation.getCurrentPosition((pos) => {
      document.getElementById('riskLat').value = pos.coords.latitude.toFixed(6);
      document.getElementById('riskLng').value = pos.coords.longitude.toFixed(6);
      form.requestSubmit();
    }, () => {
      window.TouristSafeUI?.toast('Location access denied. Enter coordinates manually.', 'danger');
    }, { enableHighAccuracy: true });
  });

  // Run an initial prediction with the page's coordinates.
  if (form.dataset.auto === 'true') form.requestSubmit();
})();
