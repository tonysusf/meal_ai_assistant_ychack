// Chat tab: start a run and work through it with the agent.
// Screens inside the thread: plan and menu approval (#23), cart (#17),
// live steps (#18), order result (#19). See thread.js.
import { api, esc, html, money } from '../api.js';
import { demo } from '../demo.js';
import { clear, reply, resume, run, start, subscribe } from '../run.js';
import { statusLine, thread } from '../thread.js';

export const title = 'Sous';
export const status = 'Ready when you are';

let config = null;  // /api/config, loaded once
const extras = {};  // per finished run: the previous run of the same situation, saved feedback
let extrasFor = null;

function starter(view, shell) {
  view.append(html`
    <div class="empty">
      <h2 class="display big">What are we eating?</h2>
      <p>I plan the week around who's eating and what's in the pantry, then shop for the rest. You approve the menu, then the cart.</p>
      <button class="button primary" id="plan-week">Plan this week</button>
      <div class="notice" id="bridge" hidden></div>
    </div>`);
  const notice = view.querySelector('#bridge');
  api.config().then((loaded) => {
    config = loaded;
    notice.hidden = false;
    const situation = config.scenarios.find((s) => s.id === demo.scenario)?.title || demo.scenario;
    const where = demo.store === 'fixture' ? 'demo store' : `LIVE at ${demo.store.replace(/-/g, ' ')}`;
    notice.textContent = `${situation}${demo.contingency ? '' : ', repair logic off'} · ${where} · hard cap ${money(config.cap_cents)}`;
  }).catch((error) => {
    notice.hidden = false;
    notice.innerHTML = `Can't reach the agent: ${esc(error.message)}`;
    shell.setStatus('Offline');
  });
  view.querySelector('#plan-week').addEventListener('click', () => start({
    scenario: demo.scenario, contingency: demo.contingency,
    ...(demo.store === 'fixture' ? { store: 'fixture' } : { store: 'live', live_store: demo.store }),
  }));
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
    if (extrasFor !== run.id) { extrasFor = run.id; delete extras.previous; delete extras.feedback; }
    if (run.state === 'finished' && !('previous' in extras)) loadPrevious();
    const note = view.querySelector('#feedback-note');
    const typed = note ? note.value : '';
    view.replaceChildren(...thread(run, config, extras));
    const restored = view.querySelector('#feedback-note');
    if (restored && typed) restored.value = typed;
    if (run.state === 'starting' || (run.state === 'running' && run.waiting == null)) {
      view.append(html`<div class="working" role="status">${esc(run.state === 'starting' ? run.note : 'Working…')}</div>`);
    } else if (run.state !== 'running') {
      view.append(html`<button class="button" data-new-run>Start again</button>`);
    }
    if (nearBottom) view.scrollTop = view.scrollHeight;
  }

  // The last finished run of the same demo situation, to show what changed since.
  function loadPrevious() {
    extras.previous = null;
    const id = run.id;
    api.runs().then(({ runs }) => {
      if (run.id !== id) return;
      const scenario = runs.find((r) => r.id === id)?.args.scenario;
      extras.previous = runs.find((r) => r.id < id && r.args.scenario === scenario && r.questions != null) || null;
      if (extras.previous) draw();
    }).catch(() => {});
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
    else if ('amount' in data) {
      const note = view.querySelector('#feedback-note')?.value || '';
      api.feedback(run.id, { amount: data.amount, note }).then((saved) => { extras.feedback = saved.feedback; draw(); })
        .catch((error) => { run.error = error.message; draw(); });
    }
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
