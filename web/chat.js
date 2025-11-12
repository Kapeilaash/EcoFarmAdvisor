const chatEl = document.getElementById('chat');
const chatEndEl = document.getElementById('chat-end');
const form = document.getElementById('answer-form');
const input = document.getElementById('answer-input');

let sessionId = null;
let waiting = false;

function atBottom() {
  if (!chatEl) return true;
  const threshold = 32; // px tolerance
  return chatEl.scrollTop + chatEl.clientHeight >= chatEl.scrollHeight - threshold;
}

function scrollToBottom(smooth = true) {
  if (chatEndEl && chatEndEl.scrollIntoView) {
    chatEndEl.scrollIntoView({ behavior: smooth ? 'smooth' : 'auto', block: 'end' });
  } else if (chatEl) {
    chatEl.scrollTop = chatEl.scrollHeight;
  }
}

// no button variant: no visibility updates needed

function addMsg(text, cls='bot') {
  const div = document.createElement('div');
  div.className = `msg ${cls}`;
  div.textContent = text;
  // Insert before sentinel so #chat-end remains the last child
  if (chatEndEl && chatEndEl.parentElement === chatEl) {
    chatEl.insertBefore(div, chatEndEl);
  } else {
    chatEl.appendChild(div);
  }
  // only auto-scroll if user is already near bottom
  // always auto-scroll to latest message (buttonless UX)
  scrollToBottom();
}

function addCard(html, cls='diag') {
  const div = document.createElement('div');
  div.className = `msg ${cls}`;
  div.innerHTML = html;
  if (chatEndEl && chatEndEl.parentElement === chatEl) {
    chatEl.insertBefore(div, chatEndEl);
  } else {
    chatEl.appendChild(div);
  }
  scrollToBottom();
}

async function start() {
  const res = await fetch('/dialogue/start', { method: 'POST' });
  const data = await res.json();
  sessionId = data.session_id;
  addMsg('👋 Hi, I am EcoFarm Advisor. Let’s go step by step.');
  addMsg(data.question.prompt);
  // ensure initial state is scrolled to bottom
  scrollToBottom(false);
}

async function sendAnswer(ans) {
  if (!sessionId) return;
  waiting = true;
  const res = await fetch('/dialogue/answer', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ session_id: sessionId, answer: ans })
  });
  const data = await res.json();
  waiting = false;
  if (data.error) { addMsg('⚠️ ' + data.error, 'error'); return; }
  if (data.completed) {
    if (data.diagnoses && data.diagnoses.length) {
      const top = data.top || {};
      const namePretty = (top.name||'').replace(/_/g,' ').replace(/\b\w/g,c=>c.toUpperCase());
      const raw = Math.round(((top.raw_cf!=null?top.raw_cf:top.cf)||0)*100);
      const adj = Math.round(((top.adjusted_cf!=null?top.adjusted_cf:top.cf)||0)*100);
      const miss = top.missing_critical||0;
      const skip = top.skipped_critical||0;
      const alts = (data.alternatives||[])
        .map(a=>`${a.name.replace(/_/g,' ')} (${Math.round(a.cf*100)}%)`).join(', ');
      const reasoning = (data.reasoning||[])
        .map(r=> r.cf ? `<li>${r.rule} ⇒ ${Math.round(r.cf*100)}%</li>`
                       : (r.evidence? `<li>${r.rule} (${r.evidence})</li>` : ''))
        .join('');
      const recs = (data.recommendations||[])
        .map(line=>`<li>${line}</li>`)
        .join('');

      const narrative = (data.narrative||'').trim();
      const html = `
        <div class="card">
          <h2>✅ Diagnosis complete: ${namePretty}</h2>
          <div class="kv">
            <div class="label">Confidence</div>
            <div class="value">raw <strong>${raw}%</strong> | adjusted <strong>${adj}%</strong></div>
            ${ (miss||skip) ? `<div class="label">Uncertainty</div><div class="value">missing critical ${miss}, skipped critical ${skip}</div>` : '' }
            ${ alts ? `<div class="label">Alternatives</div><div class="value">${alts}</div>` : '' }
          </div>
          ${ reasoning ? `<div class="section"><div class="section-title">Reasoning</div><ul>${reasoning}</ul></div>` : '' }
          ${ recs ? `<div class="section"><div class="section-title">Recommendations</div><ul>${recs}</ul></div>` : '' }
          ${ narrative ? `<div class="section"><div class="section-title">Summary</div><div class="narrative">${narrative.replace(/\n/g,'<br>')}</div></div>` : '' }
          <div class="footer">Thank you for using EcoFarm Advisor 🌾</div>
        </div>`;
      addCard(html,'diag');
      // final scroll to show completed card
      scrollToBottom();
    } else {
      addMsg('No diagnosis could be made with current answers.', 'diag');
      scrollToBottom();
    }
    form.remove();
    return;
  }
  if (data.partial_diagnoses && data.partial_diagnoses.length) {
    const summary = data.partial_diagnoses.slice(0,3).map(d => `${d.name}:${Math.round(d.cf*100)}%`).join(' | ');
    addMsg(`Current possible: ${summary}`);
  }
  if (data.question) addMsg(data.question.prompt);
}

form.addEventListener('submit', async (e) => {
  e.preventDefault();
  if (waiting) return;
  const val = input.value.trim();
  if (!val) return;
  addMsg(val, 'user');
  input.value='';
  await sendAnswer(val.toLowerCase());
  // post-send nudge to bottom (in case network delay appended multiple items)
  scrollToBottom();
});

// buttonless variant: no scroll event wiring needed

start();