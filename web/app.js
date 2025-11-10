async function postJSON(url, data) {
  const res = await fetch(url, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(data)
  });
  if (!res.ok) {
    const t = await res.text();
    throw new Error(`Request failed: ${res.status} ${t}`);
  }
  return res.json();
}

function formToPayload(form) {
  const fd = new FormData(form);
  const crop = (fd.get('crop') || '').toString();
  const answers = {};
  for (const [k, v] of fd.entries()) {
    if (k === 'crop') continue;
    const val = (v || '').toString();
    if (val) answers[k] = val; // skip blanks
  }
  return { crop, answers };
}

function cfToPct(cf) { return `${Math.round(cf * 100)}%`; }

function renderResults(data) {
  const results = document.getElementById('results');
  const diagEl = document.getElementById('diagnoses');
  const explEl = document.getElementById('explanations');
  const recEl = document.getElementById('recommendations');

  if (!data || !data.diagnoses || data.diagnoses.length === 0) {
    results.hidden = false;
    diagEl.innerHTML = '<p>No diagnosis could be made. Please answer more fields.</p>';
    explEl.innerHTML = '';
    recEl.innerHTML = '';
    return;
  }

  // Diagnoses list
  const items = data.diagnoses.slice(0, 6).map((d, idx) => {
    const isTop = idx === 0;
    const cls = `diag-item${isTop ? ' top' : ''}`;
    return `<li class="${cls}"><span>${d.name.replaceAll('_',' ').replace(/\b\w/g,c=>c.toUpperCase())}</span><span class="badge">${cfToPct(d.cf)}</span></li>`;
  }).join('');
  diagEl.innerHTML = `<h3>Possible diagnoses</h3><ul class="diag-list">${items}</ul>`;

  // Explanations
  const rules = (data.triggered_rules || []).map(r => `<li><strong>${r.rule}</strong> — evidence: ${r.evidence}</li>`).join('');
  explEl.innerHTML = `<div class="rules"><h3>Explanations</h3><ul>${rules || '<li>(No specific rules triggered)</li>'}</ul></div>`;

  // Recommendations
  const recs = (data.recommendations || []).map(x => `<li>${x}</li>`).join('');
  recEl.innerHTML = `<div class="recs"><h3>Recommendations</h3><ul>${recs || '<li>Check soil moisture, observe pests/diseases, consider soil/leaf tests, consult local extension.</li>'}</ul></div>`;

  results.hidden = false;
  results.scrollIntoView({ behavior: 'smooth', block: 'start' });
}

document.getElementById('diagnose-form').addEventListener('submit', async (e) => {
  e.preventDefault();
  const btn = e.submitter || e.target.querySelector('.btn');
  const initial = btn.textContent;
  btn.disabled = true; btn.textContent = 'Analyzing…';
  try {
    const payload = formToPayload(e.target);
    if (!payload.crop) { alert('Please select a crop.'); return; }
    const data = await postJSON('/diagnose', payload);
    renderResults(data);
  } catch (err) {
    alert(err.message || 'Request failed');
  } finally {
    btn.disabled = false; btn.textContent = initial;
  }
});
