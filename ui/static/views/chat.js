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

const EXAMPLES = ['plan this week', 'tacos friday', 'something with the chicken'];
const said = [];  // what was typed on the start screen, and Sous's answers

function begin() {
  said.length = 0;
  start({
    scenario: demo.scenario, contingency: demo.contingency,
    ...(demo.store === 'fixture' || demo.store === 'compare' ? { store: demo.store } : { store: 'live', live_store: demo.store }),
  });
}

// Until single meals exist (#31, level 2), the only thing a message can start is the week.
function say(text, redraw) {
  const message = text.trim();
  if (!message) return;
  if (/\b(plan|week|groceries|shop)\b/i.test(message)) { begin(); return; }
  said.push(['user', message], ['agent', "Today I can plan the whole week and shop for it. One-off meals and pantry-only ideas are coming. Tap \"Plan the whole week\" to start."]);
  redraw();
}

function starter(view, shell, redraw) {
  const arrow = '<svg aria-hidden="true" viewBox="0 0 24 24"><path d="M10 5l7 7-7 7"/></svg>';
  view.append(html`
    <div class="empty start">
      <div class="stack">
        <h2 class="display big">What are we eating?</h2>
        <p>Name a meal, a craving or a day. I work out who it suits, what's in the pantry and what to buy.</p>
      </div>
      <button class="starter lime" id="plan-week">
        <span class="stack tight"><span class="display">Plan the whole week</span><span class="small">Every meal for the household, then the shop</span></span>${arrow}
      </button>
      <div class="starter orchid soon" aria-disabled="true">
        <span class="stack tight"><span class="display">Add a meal</span><span class="small">One dinner, lunch or snack, any day</span></span><span class="tag">Coming soon</span>
      </div>
      <div class="starter sky soon" aria-disabled="true">
        <span class="stack tight"><span class="display">Use what we have</span><span class="small">Something from the pantry, no shopping</span></span><span class="tag">Coming soon</span>
      </div>
      <h3 class="label">Or just say it</h3>
      <div class="row wrap">${EXAMPLES.map((e) => `<button class="chip" data-say="${esc(e)}">${esc(e)}</button>`).join('')}</div>
      ${said.map(([who, text]) => `<div class="bubble ${who}">${esc(text)}</div>`).join('')}
      <div class="notice" id="bridge" hidden></div>
    </div>`);
  shell.dock.replaceChildren(html`
    <form class="composer" id="composer">
      <label class="visually-hidden" for="message">Message Sous</label>
      <input id="message" class="field" type="text" autocomplete="off" placeholder="Tacos on Friday…">
      <button class="send" aria-label="Send"><svg aria-hidden="true" viewBox="0 0 24 24"><path d="M12 19V5M6 11l6-6 6 6"/></svg></button>
    </form>`);
  const notice = view.querySelector('#bridge');
  api.config().then((loaded) => {
    config = loaded;
    const situation = config.scenarios.find((s) => s.id === demo.scenario)?.title || demo.scenario;
    const where = demo.store === 'fixture' ? 'demo store' : demo.store === 'compare' ? 'comparing two demo stores'
      : `LIVE at ${demo.store.replace(/-/g, ' ')}`;
    notice.hidden = false;
    notice.textContent = `${situation}${demo.contingency ? '' : ', repair logic off'} · ${where} · hard cap ${money(config.cap_cents)}`;
  }).catch((error) => {
    notice.hidden = false;
    notice.innerHTML = `Can't reach the agent: ${esc(error.message)}`;
    shell.setStatus('Offline');
  });
  view.querySelector('#plan-week').addEventListener('click', begin);
  shell.dock.querySelector('#composer').addEventListener('submit', (event) => {
    event.preventDefault();
    say(shell.dock.querySelector('#message').value, redraw);
  });
}

export function render(view, shell) {
  function draw() {
    shell.setStatus(statusLine(run));
    if (!run.state) {
      view.replaceChildren();
      starter(view, shell, draw);
      view.scrollTop = view.scrollHeight;
      return;
    }
    shell.dock.replaceChildren();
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
    else if ('say' in data) say(data.say, draw);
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
