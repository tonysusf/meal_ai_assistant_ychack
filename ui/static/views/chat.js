// Chat tab. The run screens land here: plan (#23), cart and approval (#17),
// live steps (#18), order result (#19). Until then it shows that the bridge is up.
import { api, esc, html, money } from '../api.js';

export const title = 'Sous';
export const status = 'Ready when you are';

export function render(view, shell) {
  view.append(html`
    <div class="empty">
      <h2 class="display big">What are we eating?</h2>
      <p>Name a meal, a craving or a day. I work out who it suits, what's in the pantry and what to buy.</p>
      <div class="notice" id="bridge">Checking the agent…</div>
    </div>`);
  const notice = view.querySelector('#bridge');
  let left = false;
  api.config().then((config) => {
    if (left) return;
    notice.textContent = `Agent ready: runs on ${config.mode === 'local' ? 'this computer' : 'a smol machine'}, `
      + `hard cap ${money(config.cap_cents)}, ${config.scenarios.length} demo scenarios.`;
  }).catch((error) => {
    if (left) return;
    notice.innerHTML = `Can't reach the agent: ${esc(error.message)}`;
    shell.setStatus('Offline');
  });
  return () => { left = true; };
}
