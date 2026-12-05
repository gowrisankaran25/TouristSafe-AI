/* Multilingual AI Safety & Voice Assistant (Text + Web Speech STT/TTS) */
(function () {
  'use strict';
  const form = document.getElementById('chatForm');
  if (!form) return;
  const input = document.getElementById('chatInput');
  const windowEl = document.getElementById('chatWindow');
  const sendBtn = document.getElementById('chatSend');
  const voiceBtn = document.getElementById('voiceMicBtn');
  const speakToggle = document.getElementById('voiceSpeakToggle');
  const langSelect = document.getElementById('chatLanguage');

  const LANG_LOCALE = { en: 'en-IN', hi: 'hi-IN', ta: 'ta-IN', te: 'te-IN', bn: 'bn-IN' };

  function escapeHtml(text) {
    const div = document.createElement('div');
    div.textContent = text || '';
    return div.innerHTML.replace(/\n/g, '<br>');
  }

  function speakText(text) {
    if (!speakToggle || !speakToggle.checked || !('speechSynthesis' in window)) return;
    try {
      window.speechSynthesis.cancel();
      const utter = new SpeechSynthesisUtterance(text.replace(/\*\*/g, ''));
      utter.lang = LANG_LOCALE[langSelect.value] || 'en-IN';
      utter.rate = 1.0;
      window.speechSynthesis.speak(utter);
    } catch (e) {}
  }

  function appendBubble(role, text, intent, entryId) {
    const bubble = document.createElement('div');
    bubble.className = 'chat-bubble ' + role;
    bubble.innerHTML = escapeHtml(text) + (intent ? `<small>${intent}</small>` : '');
    if (role === 'bot' && entryId) {
      const feedback = document.createElement('div');
      feedback.className = 'chat-feedback';
      feedback.innerHTML =
        '<button type="button" title="Helpful" aria-label="Helpful"><i class="fa-regular fa-thumbs-up"></i></button>' +
        '<button type="button" title="Not helpful" aria-label="Not helpful"><i class="fa-regular fa-thumbs-down"></i></button>';
      feedback.querySelectorAll('button').forEach((button, index) => {
        button.addEventListener('click', async () => {
          await fetch('/api/chat/feedback', {
            method: 'POST', credentials: 'same-origin',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ id: entryId, helpful: index === 0 }),
          }).catch(() => {});
          feedback.innerHTML = '<small>Thanks for your feedback.</small>';
        });
      });
      bubble.appendChild(feedback);
    }
    windowEl.appendChild(bubble);
    windowEl.scrollTop = windowEl.scrollHeight;
  }

  async function send(message) {
    if (!message.trim()) return;
    appendBubble('user', message, '');
    input.value = '';
    sendBtn.disabled = true;
    try {
      const response = await fetch('/api/chat', {
        method: 'POST', credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ message: message, language: langSelect.value }),
      });
      const data = await response.json();
      if (response.ok) {
        appendBubble('bot', data.response + '\n\n' + data.disclaimer, data.intent, data.id);
        speakText(data.response);
        const suggestions = document.getElementById('chatSuggestions');
        suggestions.innerHTML = data.suggestions.map((s) => `<button type="button" class="suggestion-chip">${escapeHtml(s)}</button>`).join('');
        suggestions.querySelectorAll('button').forEach((b) => b.addEventListener('click', () => send(b.textContent)));
      } else {
        appendBubble('bot', data.error || 'Sorry, I could not respond.', 'error');
      }
    } catch (err) {
      appendBubble('bot', 'Network error. Please try again. If in danger, call 112 (India).', 'error');
    } finally {
      sendBtn.disabled = false;
      input.focus();
    }
  }

  if (voiceBtn) {
    const SpeechRec = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!SpeechRec) {
      voiceBtn.title = 'Voice recognition is not supported in this browser';
      voiceBtn.disabled = true;
    } else {
      voiceBtn.addEventListener('click', () => {
        const rec = new SpeechRec();
        rec.lang = LANG_LOCALE[langSelect.value] || 'en-IN';
        rec.interimResults = false;
        voiceBtn.classList.add('btn-danger');
        rec.onresult = (ev) => {
          const transcript = ev.results[0][0].transcript;
          input.value = transcript;
          send(transcript);
        };
        rec.onerror = () => voiceBtn.classList.remove('btn-danger');
        rec.onend = () => voiceBtn.classList.remove('btn-danger');
        rec.start();
      });
    }
  }

  form.addEventListener('submit', (e) => { e.preventDefault(); send(input.value); });
  document.querySelectorAll('.suggestion-chip').forEach((b) => b.addEventListener('click', () => send(b.dataset.question || b.textContent)));
})();
