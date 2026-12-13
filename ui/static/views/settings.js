// Settings: spending limits, runs and before/after evals. Issue #20.
import { api, esc, html, money } from '../api.js';

export const title = 'Money and trust';
export const status = '';
export const tab = 'chat';
export const back = 'chat';

export function render(view) {
  view.append(html`
    <div class="card lime">
      <h2 class="display">Limits</h2>
      <div class="row spread"><span>Hard cap per order</span><b id="cap">…</b></div>
      <div class="row spread"><span>Ask before every order</span><b>Always</b></div>
      <div class="row spread"><span>Runs on</span><b id="mode">…</b></div>
    </div>`);
  let left = false;
  api.config().then((config) => {
    if (left) return;
    view.querySelector('#cap').textContent = money(config.cap_cents);
    view.querySelector('#mode').textContent = config.mode === 'local' ? 'This computer' : 'smol machine';
  }).catch((error) => {
    if (left) return;
    view.append(html`<div class="notice">Can't reach the agent: ${esc(error.message)}</div>`);
  });
  return () => { left = true; };
}
