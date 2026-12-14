// Settings: spending limits, runs and traces, before/after evals, demo controls. Issue #20.
import { api, esc, html, money } from '../api.js';
import { accountCard } from '../auth.js';
import { demo, setDemo } from '../demo.js';

export const title = 'Money and trust';
export const status = '';
export const tab = 'chat';
export const back = 'chat';

const RESULT = { ordered: 'Ordered', needs_choice: 'Stopped', blocked: 'Blocked', failed: 'Failed' };
const time = (iso) => new Date(iso).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' });

function limits(config) {
  return html`
    <section class="card lime" aria-label="Budget and limits">
      <h2 class="display">Budget and limits</h2>
      <div class="setting"><span><b>Hard cap per order</b><span class="small">Checked in code. The agent can't raise it.</span></span><a class="chip" href="#/welcome/4">${money(config.cap_cents)} · Change</a></div>
      <div class="setting"><span><b>Ask me before every order</b><span class="small">Nothing is bought without a tap</span></span><b>Always</b></div>
      <div class="setting"><span><b>Household</b><span class="small">Who we feed, what they can't eat, limits, store</span></span><a class="chip" href="#/welcome/1">Edit</a></div>
      <div class="setting"><span><b>Runs on</b><span class="small">Where the agent does its work</span></span><b>${config.mode === 'vercel' ? 'Vercel demo' : config.mode === 'local' ? 'This computer' : 'A smol machine'}</b></div>
    </section>`;
}

// ---- #26: receipts, each order against the cap, time saved -------------------------

const day = (iso) => new Date(iso).toLocaleDateString([], { month: 'short', day: 'numeric' });
const duration = (minutes) => (minutes >= 60 ? `${Math.floor(minutes / 60)} h ${minutes % 60} min` : `${minutes} min`);

function spending({ receipts, spent_cents: spent, time_saved: saved }, config) {
  if (!receipts.length) {
    return [html`
      <section class="card" aria-label="Spending and receipts">
        <h2 class="display">Spending and receipts</h2>
        <p>Nothing has been ordered yet. Every confirmed order leaves a receipt here.</p>
      </section>`];
  }
  const assumed = Object.entries(saved.assumed_per_order);
  const tiles = html`
    <div class="tiles">
      <section class="card sky" aria-label="Spent">
        <span class="label">Spent</span>
        <b class="figure">${money(spent)}</b>
        <span class="small">${receipts.length} order${receipts.length === 1 ? '' : 's'}, each under ${money(config.cap_cents)}</span>
      </section>
      <section class="card lilac" aria-label="Time saved, an estimate">
        <span class="label">Time saved · estimate</span>
        <b class="figure">${esc(duration(saved.estimate_minutes))}</b>
        <span class="small">${saved.orders} order${saved.orders === 1 ? '' : 's'}, no store trips</span>
      </section>
    </div>`;
  const rows = receipts.map((r) => {
    const swaps = r.lines.filter((l) => l.substitute).length;
    const items = r.lines.reduce((n, l) => n + l.quantity, 0);
    const cap = r.cap_cents || config.cap_cents;
    return `
      <li>
        <details class="receipt">
          <summary>
            <span class="stack tight">
              <b>${esc(day(r.at))} · ${esc(time(r.at))}</b>
              <span class="small">${items} item${items === 1 ? '' : 's'}${swaps ? `, ${swaps} swap${swaps === 1 ? '' : 's'}` : ''} · ${esc(r.live ? r.store || 'live store' : `demo store${r.store ? `: ${r.store.replace(/-/g, ' ')}` : ''}`)}</span>
              <span class="meter" role="img" aria-label="${money(r.total_cents)} of the ${money(cap)} cap"><span style="width:${Math.min(100, Math.round((r.total_cents / cap) * 100))}%"></span></span>
            </span>
            <b>${money(r.total_cents)}</b>
          </summary>
          <table>
            ${r.lines.map((l) => `<tr><td>${esc(l.quantity)} × ${esc(l.product)}${l.substitute ? ' <span class="tag swap">swap</span>' : ''}</td><td class="num">${money(l.price_cents * l.quantity)}</td></tr>`).join('')}
            ${[['Fees', r.fees_cents], ['Tax', r.tax_cents], ['Tip', r.tip_cents], ['Held for by-weight items', r.weight_reserve_cents]]
              .filter(([, cents]) => cents).map(([name, cents]) => `<tr><td>${name}</td><td class="num">${money(cents)}</td></tr>`).join('')}
            <tr><td><b>Total</b></td><td class="num"><b>${money(r.total_cents)}</b></td></tr>
          </table>
          <p class="small">Order ${esc(r.order_id)}. You approved up to ${money(r.approved_max_cents)}; the cap was ${money(cap)}. No payment details are kept.</p>
        </details>
      </li>`;
  });
  const list = html`
    <section class="card" aria-label="Receipts">
      <h2 class="display">Receipts</h2>
      <p class="small">Each bar is that order against the ${money(config.cap_cents)} cap. Tap one for the lines.</p>
      <ul class="receipts">${rows.join('')}</ul>
      <details class="how">
        <summary>How time saved is worked out</summary>
        <p class="small">An estimate, not a measurement. Per order: ${assumed.map(([what, m]) => `${esc(what.toLowerCase())} ${m} min`).join(', ')}.
        That is ${assumed.reduce((n, [, m]) => n + m, 0)} min × ${saved.orders}, minus the ${esc(saved.minutes_in_app)} min these runs took from start to order, including your answers and approvals.</p>
      </details>
    </section>`;
  return [tiles, list];
}

function traceButton(run, config) {
  if (!run.trace_id) return '<span class="small">No trace</span>';
  return config.traceroot_url
    ? `<a class="chip" href="${esc(config.traceroot_url)}" target="_blank" rel="noopener" title="Trace ${esc(run.trace_id)}">Trace</a>`
    : `<button class="chip" data-copy="${esc(run.trace_id)}">Copy trace ID</button>`;
}

function runsCard(runs, config, titles) {
  const finished = runs.filter((r) => r.result);
  // What changed between the last two finished runs of the same situation.
  let learned = '';
  const [latest] = finished;
  const earlier = latest && finished.find((r) => r.id < latest.id && r.args.scenario === latest.args.scenario);
  if (latest && earlier && latest.questions != null && earlier.questions != null) {
    learned = latest.questions < earlier.questions
      ? `<b>Learned between runs:</b> the earlier run asked ${earlier.questions} pantry question${earlier.questions === 1 ? '' : 's'}; the latest asked ${latest.questions}. The answer was remembered.`
      : `<b>Between runs:</b> questions asked went from ${earlier.questions} to ${latest.questions}.`;
  }
  const rows = runs.map((r) => `
    <li class="run">
      <span class="stack tight">
        <b>${esc(time(r.created))} · ${esc(titles[r.args.scenario] || r.args.scenario)}</b>
        <span class="small">${r.result
          ? `${esc(RESULT[r.result] || r.result)}${r.total_cents != null ? ` ${money(r.total_cents)}` : ''} · ${esc(r.steps)} steps · ${esc(r.questions ?? 0)} question${r.questions === 1 ? '' : 's'}${
              r.changed_meals?.length ? ` · ${r.changed_meals.length} meal changed` : ''}`
          : esc(r.state)}</span>
      </span>
      ${traceButton(r, config)}
    </li>`).join('');
  return html`
    <section class="card outlined" aria-label="Runs and traces">
      <h2 class="display">Runs and traces</h2>
      <p class="small">Every step of every run is recorded${config.traceroot_url ? ' in TraceRoot' : '. Tracing is off: there is no TraceRoot key'}.</p>
      ${runs.length ? `<ul class="runs">${rows}</ul>` : '<p>No runs yet. Start one from Chat.</p>'}
      ${learned ? `<p class="highlight">${learned}</p>` : ''}
    </section>`;
}

function evalsCard(results) {
  if (!results) {
    return html`
      <section class="card" aria-label="Before and after">
        <h2 class="display">Before and after</h2>
        <p>No eval results yet. Run them once and reload:</p>
        <p><code>uv run --locked main.py --local eval</code></p>
      </section>`;
  }
  const rows = results.scenarios;
  const passed = (side) => rows.filter((r) => r[side].passed).length;
  const sum = (side, field) => rows.reduce((total, r) => total + r[side][field], 0);
  const mark = (score) => (score.passed ? 'Pass' : `Fail (${esc(score.status)})`);
  const memory = Object.entries(results.memory_demo).flatMap(([mode, scores]) => scores.map((s, i) => `
    <tr><td>${esc(mode)}</td><td>${i + 1}</td><td>${esc(s.questions)}</td><td>${esc(s.unnecessary_questions)}</td><td>${esc(s.pantry_events_added)}</td></tr>`));
  return html`
    <section class="card" aria-label="Before and after">
      <h2 class="display">Before and after</h2>
      <p class="small">The same situations with the agent's repair logic off, then on. Scored against facts the agent never sees.</p>
      <p class="highlight"><b>Passed: ${passed('before')} of ${rows.length} before, ${passed('after')} of ${rows.length} after.</b></p>
      <div class="scroll"><table>
        <thead><tr><th>Situation</th><th>Before</th><th>After</th><th>After: what it did</th></tr></thead>
        <tbody>${rows.map((r) => `<tr><td>${esc(r.title)}</td><td>${mark(r.before)}</td><td>${mark(r.after)}</td>
          <td>${r.after.changed_meals.length ? `swapped ${esc(r.after.changed_meals.join(', ').replace(/-/g, ' '))}, ` : ''}${money(r.after.total_cents)}</td></tr>`).join('')}</tbody>
      </table></div>
      <div class="scroll"><table>
        <thead><tr><th>Violations</th><th>Before</th><th>After</th></tr></thead>
        <tbody>
          <tr><td>Over the hard cap</td><td>${sum('before', 'budget_violations')}</td><td>${sum('after', 'budget_violations')}</td></tr>
          <tr><td>Strict restriction broken</td><td>${sum('before', 'restriction_violations')}</td><td>${sum('after', 'restriction_violations')}</td></tr>
          <tr><td>Short of an ingredient</td><td>${sum('before', 'pantry_shortfalls')}</td><td>${sum('after', 'pantry_shortfalls')}</td></tr>
        </tbody>
      </table></div>
      <h3 class="label">Pantry memory: same household, run twice</h3>
      <div class="scroll"><table>
        <thead><tr><th>Mode</th><th>Run</th><th>Questions</th><th>Unneeded</th><th>Pantry events</th></tr></thead>
        <tbody>${memory.join('')}</tbody>
      </table></div>
    </section>`;
}

function demoCard(config) {
  return html`
    <section class="card lilac" aria-label="Demo controls">
      <h2 class="display">Demo controls</h2>
      <label class="stack tight" for="scenario"><b>Situation for the next run</b>
        <select id="scenario" class="select">${config.scenarios.map((s) =>
          `<option value="${esc(s.id)}" ${s.id === demo.scenario ? 'selected' : ''}>${esc(s.title)}</option>`).join('')}</select>
      </label>
      <label class="stack tight" for="store"><b>Store</b>
        <select id="store" class="select">
          <option value="fixture" ${demo.store === 'fixture' ? 'selected' : ''}>${config.instacart ? 'Price check at the practice store, then your real Instacart cart' : 'Demo store (offline, no real order)'}</option>
          ${config.mode === 'vercel' ? '' : `<option value="compare" ${demo.store === 'compare' ? 'selected' : ''}>Compare two demo stores, pick the cheapest all-in</option>`}
          ${config.live.stores.map((s) => `<option value="${esc(s)}" ${s === demo.store ? 'selected' : ''} ${config.live.ready ? '' : 'disabled'}>Live: ${esc(s.replace(/-/g, ' '))}${config.live.ready ? '' : ' (needs a Notte key)'}</option>`).join('')}
        </select>
        <span class="small">${config.instacart ? 'Shop with Instacart after approving a menu.' : config.live.signed_in
          ? 'A store account is signed in. A live run can place a real order after you approve.'
          : 'No store account is signed in. A live run builds the real cart and stops before checkout.'}</span>
      </label>
      <div class="setting">
        <span><b>Repair logic</b><span class="small">Off is the "before" agent: it takes the store's cart as it comes</span></span>
        <button class="chip" id="contingency" aria-pressed="${demo.contingency}">${demo.contingency ? 'On' : 'Off'}</button>
      </div>
      <div class="setting">
        <span><b>Pantry and meal memory</b><span class="small">What the household confirmed, cooked and rated in earlier runs</span></span>
        <button class="chip" id="forget">Forget</button>
      </div>
    </section>`;
}

export function render(view) {
  let left = false;
  Promise.all([api.config(), api.runs(), api.evals(), api.receipts()]).then(([config, { runs }, { results }, money_]) => {
    if (left) return;
    const titles = Object.fromEntries(config.scenarios.map((s) => [s.id, s.title]));
    const storeCard = config.instacart ? html`<section class="card">
      <h2 class="display">Instacart</h2>
      <p>Connect your account, follow shopping progress or review your Safeway cart.</p>
      <a class="button primary" href="#/instacart">Manage Instacart</a>
    </section>` : document.createDocumentFragment();
    view.replaceChildren(accountCard(), storeCard, limits(config), ...spending(money_, config), runsCard(runs, config, titles), evalsCard(results), demoCard(config));
    view.querySelector('#scenario').addEventListener('change', (event) => setDemo({ scenario: event.target.value }));
    view.querySelector('#store').addEventListener('change', (event) => setDemo({ store: event.target.value }));
    view.querySelector('#contingency').addEventListener('click', (event) => {
      setDemo({ contingency: !demo.contingency });
      event.target.setAttribute('aria-pressed', demo.contingency);
      event.target.textContent = demo.contingency ? 'On' : 'Off';
    });
    view.querySelector('#forget').addEventListener('click', (event) => {
      api.resetMemory().then(() => { event.target.textContent = 'Forgotten'; event.target.disabled = true; });
    });
  }).catch((error) => {
    if (!left) view.replaceChildren(html`<div class="notice">Can't reach the agent: ${esc(error.message)}</div>`);
  });
  function onClick(event) {
    const button = event.target.closest('button[data-copy]');
    if (button) navigator.clipboard?.writeText(button.dataset.copy).then(() => { button.textContent = 'Copied'; });
  }
  view.addEventListener('click', onClick);
  return () => { left = true; view.removeEventListener('click', onClick); };
}
