// Turns a run's events into the chat thread. Pure: events in, DOM out.
// The plan card and menu approval are #23; the cart is #17, live steps and the
// contingency card #18, the order result #19.
import { esc, html, money } from './api.js';

const words = (id) => String(id).replace(/[_-]+/g, ' ');
const title = (id) => words(id).replace(/^./, (c) => c.toUpperCase());
const amount = (quantity, unit) => `${parseFloat(Number(quantity).toFixed(2))} ${words(unit)}`;

function bubble(who, text) {
  return html`<div class="bubble ${who}">${esc(text)}</div>`;
}

// ---- #23: this week, the plan, what's needed, approve or change -------------

function planCard(context, event, active, busy) {
  const { started, plan, changed, failed } = context;
  const { household, scope, recipes } = started;
  const people = Object.fromEntries(household.people.map((p) => [p.id, p]));
  const who = (id) => people[id]?.name || title(id);
  const cap = money(scope.cap_cents);

  const meals = scope.meals.map((slot) => {
    const recipe = recipes[plan.meals[slot.id]] || { name: plan.meals[slot.id], prep_minutes: null };
    const rules = [...new Set(slot.eaters.flatMap((id) => people[id]?.strict_restrictions || []))];
    return html`
      <li class="meal">
        <div class="stack tight">
          <span class="label">${esc(title(slot.id))}${changed.includes(slot.id) ? ' · changed' : ''}</span>
          <b>${esc(recipe.name)}</b>
          <span class="small">${recipe.prep_minutes == null ? '' : `${esc(recipe.prep_minutes)} min · `}for ${esc(slot.eaters.map(who).join(', '))}</span>
          ${rules.length ? `<span class="row wrap">${rules.map((r) => `<span class="tag rule">No ${esc(words(r))}</span>`).join('')}</span>` : ''}
        </div>
        ${active ? `<button class="chip" data-change="${esc(slot.id)}" ${busy ? 'disabled' : ''}>Swap</button>` : ''}
      </li>`;
  });

  const buying = Object.fromEntries(plan.to_buy.map((line) => [line.ingredient, line]));
  const have = plan.ingredients
    .map((line) => ({ ...line, covered: line.quantity - (buying[line.ingredient]?.quantity || 0) }))
    .filter((line) => line.covered > 1e-6)
    .map((line) => `${words(line.ingredient)} (${amount(line.covered, line.unit)})`);
  const buy = plan.to_buy.map((line) => `${words(line.ingredient)} (${amount(line.quantity, line.unit)})`);

  const card = html`
    <section class="card outlined plan" aria-label="This week's menu">
      <div class="stack tight">
        <h2 class="display">This week's menu</h2>
        <p class="small">${scope.meals.length} meals for ${esc(household.people.map((p) => who(p.id)).join(' and '))} ·
          up to ${esc(scope.max_cook_minutes)} min cooking · hard cap ${cap}</p>
      </div>
      <ul class="meals"></ul>
      <div class="stack tight small">
        <div><b>From the pantry:</b> ${have.length ? esc(have.join(', ')) : 'nothing this week'}</div>
        <div><b>To buy:</b> ${buy.length ? esc(buy.join(', ')) : 'nothing'}</div>
      </div>
      ${failed ? `<div class="notice">No other recipe fits ${esc(title(failed))}. It stays as it is.</div>` : ''}
      ${active ? `
        <div class="row">
          <button class="button primary grow" data-approve-menu ${busy ? 'disabled' : ''}>Approve menu</button>
        </div>
        <p class="small">Nothing is priced or bought until you approve.</p>` : ''}
    </section>`;
  card.querySelector('.meals').append(...meals);
  return card;
}

// ---- everything else, in plain form until its own issue lands ----------------

function questionCard(event, active, busy) {
  const { estimated, needed, unit, ingredient, text } = event.data;
  const options = [...new Set([needed, estimated, estimated * 0.75, estimated * 0.5])].filter((n) => n > 0);
  return html`
    <section class="card" aria-label="Pantry question">
      <p>${esc(text)}</p>
      ${active ? `<div class="row wrap">
        ${options.map((n) => `<button class="chip" data-quantity="${n}" ${busy ? 'disabled' : ''}>${esc(amount(n, unit))}</button>`).join('')}
        <button class="chip" data-quantity="0" ${busy ? 'disabled' : ''}>None</button>
        <button class="chip" data-quantity="" ${busy ? 'disabled' : ''}>Not sure</button>
      </div>` : ''}
      <span hidden>${esc(ingredient)}</span>
    </section>`;
}

function cartCard(context, event, active, busy) {
  const { total_cents: total, auth } = event.data;
  return html`
    <section class="card lime" aria-label="Cart">
      <h2 class="display">Cart ready</h2>
      <div class="row spread"><span>Total, all in</span><b>${money(total)}</b></div>
      <div class="row spread"><span>Hard cap</span><b>${money(auth.max_charge_cents)}</b></div>
      ${active ? `<div class="row">
        <button class="button primary grow" data-approve-cart="${esc(auth.cart_hash)}" ${busy ? 'disabled' : ''}>Approve ${money(total)}</button>
        <button class="button" data-decline-cart ${busy ? 'disabled' : ''}>Not now</button>
      </div>` : ''}
    </section>`;
}

function finishedNote(data) {
  if (data.status === 'ordered') return null;  // the order line already said it
  const reasons = {
    needs_choice: 'Stopped. Nothing was ordered.',
    blocked: 'Blocked. Nothing was ordered.',
    failed: 'The run failed. Nothing was ordered.',
  };
  return html`<div class="notice"><b>${esc(reasons[data.status] || data.status)}</b> ${esc(data.blocker || '')}</div>`;
}

// ---- the thread ---------------------------------------------------------------

export function thread(run) {
  const nodes = [];
  const context = { started: null, plan: null, changed: [], failed: null };
  const recipeName = (id) => context.started?.recipes[id]?.name || title(id);

  for (const event of run.events) {
    const { type, data, seq } = event;
    const active = run.state === 'running' && run.waiting === seq;
    if (type === 'started') {
      context.started = data;
      nodes.push(bubble('user', 'Plan this week'));
      nodes.push(bubble('agent', `On it. Planning ${data.scope.meals.length} meals, staying under ${money(data.scope.cap_cents)}.`));
    } else if (type === 'plan') {
      context.plan = data.plan;
      if (data.reason === 'user_change') context.changed = data.changed;
      if (data.reason === 'repair') context.changed = [];
      context.failed = null;
    } else if (type === 'menu_change_failed') {
      context.failed = data.no_recipe_for;
    } else if (type === 'question') {
      nodes.push(questionCard(event, active, run.busy));
    } else if (type === 'answer') {
      nodes.push(bubble('user', data.quantity == null ? 'Not sure' : amount(data.quantity, data.unit)));
    } else if (type === 'menu_approval') {
      if (active) nodes.push(planCard(context, event, true, run.busy));
    } else if (type === 'menu_decision') {
      if (data.change.length) {
        nodes.push(bubble('user', `Swap ${data.change.map(words).join(', ')}`));
      } else {
        nodes.push(planCard({ ...context, failed: null }, event, false, false));
        nodes.push(bubble('user', data.approved ? 'Menu approved' : 'Not this menu'));
      }
    } else if (type === 'quote') {
      nodes.push(bubble('agent', `Cart priced: ${money(data.total_cents)} against the ${money(data.cap_cents)} cap${
        data.issues.length || data.over_cap ? '. Something needs fixing.' : '.'}`));
    } else if (type === 'repair') {
      nodes.push(bubble('agent', `Changed ${words(data.meal_id)}: ${recipeName(data.rejected)} → ${recipeName(data.chosen)} (${words(data.issue.issue_code)}${
        data.issue.ingredient ? `: ${words(data.issue.ingredient)}` : ''}).`));
    } else if (type === 'cart_approval') {
      nodes.push(cartCard(context, event, active, run.busy));
    } else if (type === 'cart_decision') {
      nodes.push(bubble('user', data.approved ? 'Approved' : 'Not now'));
    } else if (type === 'order') {
      nodes.push(bubble('agent', data.order.order_id
        ? `Order ${data.order.order_id} ${data.order.status}: ${money(data.order.total_cents)}.`
        : `Order ${data.order.status}. No order ID, so it does not count as placed.`));
    } else if (type === 'timeout') {
      nodes.push(bubble('agent', 'No answer in time, so I stopped.'));
    } else if (type === 'finished') {
      const note = finishedNote(data);
      if (note) nodes.push(note);
    }
  }
  if (run.error) nodes.push(html`<div class="notice"><b>Problem:</b> ${esc(run.error)}</div>`);
  return nodes;
}

// What the header's status line should say.
export function statusLine(run) {
  if (!run.state) return 'Ready when you are';
  if (run.state === 'starting') return run.note || 'Starting';
  if (run.state === 'running') {
    const waiting = run.events.find((e) => e.seq === run.waiting);
    if (!waiting) return 'Working on it';
    return { question: 'One question for you', menu_approval: 'Menu is ready, waiting on you',
             cart_approval: 'Cart is ready, waiting on you' }[waiting.type] || 'Waiting on you';
  }
  if (run.state === 'cancelled') return 'Cancelled';
  if (run.state === 'failed') return 'Something went wrong';
  const done = run.events.find((e) => e.type === 'finished');
  return done?.data.status === 'ordered' ? 'Order placed' : 'Stopped, nothing ordered';
}
