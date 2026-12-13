// Chat tab: start a run and work through it with the agent.
// Screens inside the thread: plan and menu approval (#23), cart (#17),
// live steps (#18), order result (#19). See thread.js.
import { api, esc, html, money } from '../api.js';
import { clear, reply, resume, run, start, subscribe } from '../run.js';
import { statusLine, thread } from '../thread.js';

export const title = 'Sous';
export const status = 'Ready when you are';

let scenario = 'memory_demo';
let config = null;  // /api/config, loaded once

function starter(view, shell) {
  view.append(html`
    <div class="empty">
      <h2 class="display big">What are we eating?</h2>
      <p>I plan the week around who's eating and what's in the pantry, then shop for the rest. You approve the menu, then the cart.</p>
      <button class="button primary" id="plan-week">Plan this week</button>
      <label class="stack tight small" for="scenario">Demo situation
        <select id="scenario" class="select"></select>
      </label>
      <div class="notice" id="bridge" hidden></div>
    </div>`);
  const select = view.querySelector('#scenario');
  const notice = view.querySelector('#bridge');
  api.config().then((loaded) => {
    config = loaded;
    select.append(...config.scenarios.map((s) => {
      const option = new Option(s.title, s.id, false, s.id === scenario);
      return option;
    }));
    notice.hidden = false;
    notice.textContent = `Runs on ${config.mode === 'local' ? 'this computer' : 'a smol machine'} · hard cap ${money(config.cap_cents)}`;
  }).catch((error) => {
    notice.hidden = false;
    notice.innerHTML = `Can't reach the agent: ${esc(error.message)}`;
    shell.setStatus('Offline');
  });
  select.addEventListener('change', () => { scenario = select.value; });
  view.querySelector('#plan-week').addEventListener('click', () => start({ scenario }));
}

export function render(view, shell) {
  function draw() {
    shell.setStatus(statusLine(run));
    if (!run.state) {
      view.replaceChildren();
      starter(view, shell);
      return;
    }
    const nearBottom = view.scrollHeight - view.scrollTop - view.clientHeight < 80;
    view.replaceChildren(...thread(run, config));
    if (run.state === 'starting' || (run.state === 'running' && run.waiting == null)) {
      view.append(html`<div class="working" role="status">${esc(run.state === 'starting' ? run.note : 'Working…')}</div>`);
    } else if (run.state !== 'running') {
      view.append(html`<button class="button" data-new-run>Start again</button>`);
    }
    if (nearBottom) view.scrollTop = view.scrollHeight;
  }

  function onClick(event) {
    const button = event.target.closest('button');
    if (!button || button.disabled) return;
    const data = button.dataset;
    if ('approveMenu' in data) reply({ approved: true });
    else if ('change' in data) reply({ change: [data.change] });
    else if ('quantity' in data) reply({ quantity: data.quantity === '' ? null : Number(data.quantity) });
    else if ('approveCart' in data) reply({ approved: true, cart_hash: data.approveCart });
    else if ('declineCart' in data) reply({ approved: false });
    else if ('newRun' in data) clear();
    else if ('copy' in data) navigator.clipboard?.writeText(data.copy).then(() => { button.textContent = 'Copied'; });
  }

  view.addEventListener('click', onClick);
  const unsubscribe = subscribe(draw);
  draw();
  resume();
  if (!config) api.config().then((loaded) => { config = loaded; if (run.state) draw(); }).catch(() => {});
  return () => {
    unsubscribe();
    view.removeEventListener('click', onClick);
  };
}
