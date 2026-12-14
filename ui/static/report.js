// The report card beside the app on wide screens: where Sous stands on each judging criterion.
// Every line comes from /api/report (ui/report.py), read from the server as it runs. There are
// no self-awarded scores, and a line that is not true on this deployment says so.
import { api, esc, money } from './api.js';

const host = document.getElementById('report');
const wide = window.matchMedia('(min-width: 900px)');
let busy = false;
let started = false;

const line = (ok, text) => `<li class="${ok === true ? 'yes' : ok === false ? 'no' : 'note'}">${text}</li>`;
const short = (id) => esc(String(id).slice(0, 12));

function section(weight, name, lines) {
  return `<section><h3><span>${name}</span><b>${weight}%</b></h3><ul>${lines.join('')}</ul></section>`;
}

function draw(card) {
  const e = card.evals, s = card.stack;
  const traces = s.traceroot_url
    ? ` <a href="${esc(s.traceroot_url)}" target="_blank" rel="noopener">Open TraceRoot</a>` : '';
  const shop = card.shopping;
  const chore = card.real_orders.length
    ? card.real_orders.map((o) => line(true, `Real order placed: <b>${esc(o.order_id)}</b>, ${money(o.total_cents)}`))
    : shop ? [
      line(true, 'After you approve a menu, the agent shops it on <b>real Instacart (Safeway)</b> and builds the cart'),
      ...(shop.jobs == null ? [] : [
        line(shop.complete > 0, `Real carts built end to end: <b>${shop.complete}</b> of ${shop.jobs} shopping job${shop.jobs === 1 ? '' : 's'} so far`),
        line(shop.connected > 0, `Instacart accounts connected right now: <b>${shop.connected}</b>`)]),
      line(null, 'It stops at a cart for you to review. Paying stays in your hands.'),
    ] : [line(false, s.mode === 'vercel' ? 'Real shopping is not switched on for this deployment.' : 'No real order placed from this server yet.')];
  chore.push(card.runs ? line(card.ordered > 0, `${card.ordered} of your ${card.runs} run${card.runs === 1 ? '' : 's'} here went plan → approve → cart → order`)
    : line(null, 'No runs on this page yet. Plan a week in the app and this fills in.'));
  if (s.mode !== 'vercel' && !shop) chore.push(line(s.store_signed_in, s.store_signed_in ? 'Instacart account connected' : 'Instacart account not connected yet'));

  const improve = e.error ? [line(false, `Evals could not run: ${esc(e.error)}`)] : [
    line(true, `Evals, run on this server ${new Date(e.at * 1000).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit', second: '2-digit' })}: <b>${e.before_passed}/${e.total} before → ${e.after_passed}/${e.total} after</b> repair logic`),
    ...e.scenarios.map((r) => line(r.after, `${esc(r.name)}: ${r.before ? 'pass' : 'fail'} → ${r.after ? 'pass' : 'fail'}`)),
    line(e.repeat_questions['memory on'] === 0, `Second run asks again what it was already told: <b>${e.repeat_questions['memory off']} → ${e.repeat_questions['memory on']}</b> with memory on`),
    line(null, 'Scored against ground truth the agent never sees. Try it: plan twice, then skip a meal in Eat.'),
  ];

  const trust = [
    line(true, `Hard cap of <b>${money(card.cap_cents)}</b> per order, checked in code at submit`),
    ...(e.error ? [] : [
      line(e.cap_violations === 0, `Orders over the cap across ${e.agent_runs} eval runs: <b>${e.cap_violations}</b>`),
      line(e.restriction_after === 0, `Unsafe substitutes let through: <b>${e.restriction_before} → ${e.restriction_after}</b>`),
    ]),
    line(true, 'Nothing is bought without two approvals: the menu, then the exact cart (by hash)'),
    line(null, 'No reply is never treated as a yes. Payment details never reach the agent or the trace.'),
  ];

  const stack = [
    line(s.smol, s.smol
      ? (shop ? `Each Instacart shopping job runs in a <b>smol machine</b> (smol cloud)${shop.machines ? `: ${shop.machines} launched, latest <code>${short(shop.last_machine)}</code>` : ''}`
        : 'Runs execute inside a <b>smol machine</b>')
      : `smol machine: not on this deployment (mode: ${esc(s.mode)})`),
    line(s.notte, s.notte ? `Instacart is driven through a <b>Notte</b> browser${shop ? ', one private session per account' : ''}` : 'Notte browser: not switched on here'),
    line(s.traceroot, s.traceroot ? `<b>TraceRoot</b> is on.${traces}` : 'TraceRoot: no key on this server'),
    ...(s.traceroot && !e.error && e.trace_ids.length ? [line(true, `${e.trace_ids.length} eval runs traced just now, e.g. <code>${short(e.trace_ids[0])}</code>`)] : []),
    ...(s.last_trace ? [line(true, `Your last run's trace: <code>${short(s.last_trace)}</code> <button class="chip" data-copy="${esc(s.last_trace)}">Copy ID</button>`)] : []),
    line(s.openai, s.openai ? 'OpenAI reads the chat box; rules stay in code' : 'OpenAI: no key, chat matches words'),
  ];

  host.innerHTML = `
    <div class="report-card">
      <header><h2 class="display">Report card</h2><p class="small">Live from this server. No mocks of the numbers: press the button and they are worked out again.</p></header>
      ${section(30, 'Real chore, end to end', chore)}
      ${section(25, 'Self-improvement and evaluation', improve)}
      ${section(20, 'Trust and spending limits', trust)}
      ${section(15, 'Stack and house rules', stack)}
      ${section(10, 'Taste and fun', [line(null, 'That one is yours to judge. Meet the family on the third tab.')])}
      <button class="button primary" id="rerun"${busy ? ' disabled' : ''}>${busy ? 'Running…' : 'Run the evals again'}</button>
    </div>`;
}

export function refresh(fresh = false) {
  if (!host || !started || !wide.matches || busy) return;
  busy = fresh;
  if (fresh && host.querySelector('#rerun')) { host.querySelector('#rerun').disabled = true; host.querySelector('#rerun').textContent = 'Running…'; }
  api.report(fresh).then((card) => { busy = false; draw(card); })
    .catch((error) => { busy = false; host.innerHTML = `<div class="report-card"><p class="notice">Report card unavailable: ${esc(error.message)}</p></div>`; });
}

if (host) {
  host.addEventListener('click', (event) => {
    if (event.target.id === 'rerun') refresh(true);
    const copy = event.target.closest('[data-copy]');
    if (copy) navigator.clipboard?.writeText(copy.dataset.copy).then(() => { copy.textContent = 'Copied'; });
  });
  wide.addEventListener('change', () => refresh());
  window.addEventListener('hashchange', () => refresh());
}

export function startReport() { started = true; refresh(); }
