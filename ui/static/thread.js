// Turns a run's events into the chat thread. Pure: events in, DOM out.
// Plan card and menu approval: #23. Pantry question and cart: #17.
// Live steps, the contingency card and trace link: #18. Order result and what was learned: #19.
import { esc, html, money } from './api.js';

const words = (id) => String(id).replace(/[_-]+/g, ' ');
const title = (id) => words(id).replace(/^./, (c) => c.toUpperCase());
const amount = (quantity, unit) => `${parseFloat(Number(quantity).toFixed(2))} ${words(unit)}`;

function bubble(who, text) {
  return html`<div class="bubble ${who}">${esc(text)}</div>`;
}

// ---- #18: what the agent is doing, the contingency moment, where to look ------

// One finished step of the run. Small on purpose: the cards carry the decisions.
function step(text, problem = false) {
  return html`<div class="step${problem ? ' problem' : ''}">${esc(text)}</div>`;
}

// What went wrong, what was rejected and why, the one meal that changed, the new total.
function contingencyCard(context, repair, before, after) {
  const { issue, meal_id: mealId, rejected, chosen } = repair;
  const { household, scope, recipes } = context.started;
  const recipeName = (id) => recipes[id]?.name || title(id);
  const line = before?.quote.lines.find((l) => l.ingredient === issue.ingredient);
  const slot = scope.meals.find((m) => m.id === mealId);
  const people = household.people.filter((p) => slot?.eaters.includes(p.id));
  const who = (p) => p.name || title(p.id);

  let problem;
  if (issue.issue_code === 'unsafe_substitute' && line) {
    const clash = people.filter((p) => p.strict_restrictions?.some((r) => line.contains.includes(r)));
    const what = line.contains.length ? `contains ${line.contains.map(words).join(', ')}` : 'has no ingredient label I can verify';
    problem = `${line.substitute ? `The store offered ${line.product} in place of ${words(issue.ingredient)}` : line.product}. It ${what}`
      + (clash.length ? `, and ${clash.map(who).join(' and ')} can't have that.` : ', so it is not safe to assume.');
  } else if (issue.issue_code === 'out_of_stock') {
    problem = `${title(issue.ingredient)} is out of stock, and there was no safe replacement.`;
  } else if (issue.issue_code === 'over_cap' && before) {
    problem = `The cart came to ${money(before.total_cents)}, which is ${money(before.total_cents - before.cap_cents)} over your ${money(before.cap_cents)} hard cap.`;
  } else {
    problem = `${title(issue.issue_code)}${issue.ingredient ? `: ${words(issue.ingredient)}` : ''}.`;
  }
  const others = scope.meals.filter((m) => m.id !== mealId).map((m) => title(m.id));

  return html`
    <section class="card orchid contingency" aria-label="A change to the plan">
      <span class="label">${esc({ unsafe_substitute: 'Rejected a substitute', out_of_stock: 'Out of stock', over_cap: 'Over the cap' }[issue.issue_code] || 'Problem')}</span>
      <p>${esc(problem)}</p>
      <div class="swap-row">
        <span class="label">${esc(title(mealId))}</span>
        <b><s>${esc(recipeName(rejected))}</s> → ${esc(recipeName(chosen))}</b>
      </div>
      <p class="small">${others.length ? `${esc(others.join(' and '))} ${others.length > 1 ? 'are' : 'is'} unchanged. ` : ''}${
        after ? `New total ${money(after.total_cents)}, ${after.over_cap ? 'still over' : 'under'} the ${money(after.cap_cents)} cap.` : 'Pricing the new cart…'}</p>
    </section>`;
}

// What the store's own final checkout page says, read back before the user approves.
function reviewCard(data) {
  const rows = [
    ['Deliver to', data.address], ['When', data.delivery], ['Pay with', data.payment],
    ['Items', data.items_cents == null ? null : `${data.item_count ?? ''} ${money(data.items_cents)}`.trim()],
    ['Fees', data.fees_cents == null ? null : money(data.fees_cents)],
    ['Tip', data.tip_cents == null ? null : money(data.tip_cents)],
    ['Tax', data.tax_cents == null ? null : money(data.tax_cents)],
    ['Store total', data.total_cents == null ? null : money(data.total_cents)],
  ].filter(([, value]) => value);
  return html`
    <section class="card outlined review" aria-label="The store's final checkout page">
      <span class="label">Read from the store's final page</span>
      <div class="stack tight small">
        ${rows.map(([label, value]) => `<div class="row spread"><span>${esc(label)}</span><b>${esc(value)}</b></div>`).join('')}
      </div>
      ${data.blockers.length || !data.ready_to_place ? `<div class="notice"><b>Not ready to order.</b> ${esc(data.blockers.join('; ') || 'No place-order button or no payment method on the page.')}</div>`
        : '<p class="small">I stopped here. The order is not placed until you approve.</p>'}
    </section>`;
}

const BLOCKERS = [
  [/^menu not approved/, "You didn't approve the menu, so I never went to the store."],
  [/^cart not approved/, "You didn't approve the cart, so nothing was submitted."],
  [/^over the hard cap/, "The cart was over your hard cap and I couldn't bring it under. I never raise the cap."],
  [/^order not confirmed/, "The store didn't give me an order ID, so I'm not counting this as placed."],
  [/^cart changed after approval/, 'The cart changed after you approved it, so I stopped.'],
  [/^no reply/, "I didn't hear back in time, so I stopped."],
  [/repairs tried/, "I tried twice to fix this and couldn't. That's my limit before asking you."],
  [/^no eligible recipe/, "No recipe left that fits everyone's restrictions and the time limit."],
  [/^final page not ready/, "I built the real cart and walked checkout to the last page, but the store wasn't ready to take the order."],
  [/^no signed-in store profile/, 'The cart is built and checked, but no store account is signed in, so I stopped before checkout.'],
];

function traceRow(data, config) {
  if (data.trace_id) {
    return `<div class="row spread trace">
      <span class="small">Trace <code>${esc(data.trace_id)}</code></span>
      <span class="row">
        <button class="chip" data-copy="${esc(data.trace_id)}">Copy ID</button>
        ${config?.traceroot_url ? `<a class="chip" href="${esc(config.traceroot_url)}" target="_blank" rel="noopener">Open TraceRoot</a>` : ''}
      </span>
    </div>`;
  }
  return '<p class="small">Tracing was off for this run (no TraceRoot key), so there is no trace to open.</p>';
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
        <div class="stack tight meal-actions">
          <button class="chip" data-recipe="${esc(slot.id)}">Recipe</button>
          ${active ? `<button class="chip" data-change="${esc(slot.id)}" ${busy ? 'disabled' : ''}>Swap</button>` : ''}
        </div>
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
        <p class="small">${scope.meals.length} ${scope.meals.length === 1 ? 'meal' : 'meals'} for ${esc(household.people.map((p) => who(p.id)).join(' and '))} ·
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
        <p class="small">Swap shows demo estimates. Review the cart before ordering.</p>` : ''}
    </section>`;
  card.querySelector('.meals').append(...meals);
  return card;
}

// ---- #17: pantry question and the cart, each waiting for the user -------------

function questionCard(context, event, active, busy) {
  const { estimated, needed, unit, ingredient, meal_ids: mealIds } = event.data;
  const options = [...new Set([needed, estimated, estimated * 0.75, estimated * 0.5])].filter((n) => n > 0);
  const recipeNames = [...new Set((mealIds || []).map((id) => context.started?.recipes[context.plan?.meals[id]]?.name).filter(Boolean))];
  return html`
    <section class="card" aria-label="Pantry question">
      <span class="label">Pantry check</span>
      <p><b>How much ${esc(words(ingredient))} do you have?</b></p>
      <p class="small">The plan needs ${esc(amount(needed, unit))}${recipeNames.length ? ` for ${esc(recipeNames.join(' and '))}` : ''}.
        I think there's about ${esc(amount(estimated, unit))}, but that's a guess.</p>
      ${active ? `<div class="row wrap">
        ${options.map((n) => `<button class="chip" data-quantity="${n}" ${busy ? 'disabled' : ''}>${esc(amount(n, unit))}</button>`).join('')}
        <button class="chip" data-quantity="0" ${busy ? 'disabled' : ''}>None</button>
        <button class="chip" data-quantity="" ${busy ? 'disabled' : ''}>Not sure</button>
      </div>` : ''}
    </section>`;
}

const SHOWN = 3;  // cart lines visible before "See all"

function cartLine(line) {
  return `<li class="row spread">
    <span class="stack tight">
      <span>${esc(line.product)}${line.quantity > 1 ? ` × ${esc(line.quantity)}` : ''}</span>
      ${line.substitute ? '<span class="tag swap">Substitute</span>' : ''}
    </span>
    <span>${money(line.price_cents * line.quantity)}</span>
  </li>`;
}

// ---- after the menu is approved: the moment to ask about real delivery ---------------
// Nothing is asked for before this. A guest is offered an account, a signed-in person the
// store connection. Either way this run carries on with the demo store.
function deliverCard(config, extras, id) {
  if (config?.instacart) return html`<section class="card lime">
    <h2 class="display">Shop this menu at Safeway</h2>
    <p>I'll connect to your Instacart if we haven't yet, then shop the list and tell you what I'm finding as I go. You see the total against your cap before anything is paid for.</p>
    <a class="button primary" href="#/instacart/${encodeURIComponent(id)}">Shop with Instacart</a>
    <p class="small">I keep what is already in your cart and add only what's missing.</p>
    ${config.instacart_link ? `<button class="button" data-list-link="${esc(id)}">Or open my list on Instacart</button>
    <p class="small">That hands the list to Instacart's own page. You pick the store and add the items yourself.</p>` : ''}
  </section>`;
  if (config?.instacart_link) return html`<section class="card lime">
    <h2 class="display">Take this list to Instacart</h2>
    <p>I'll hand the list to Instacart's own page. You pick the store, add the items to your cart and check out there.</p>
    <button class="button primary" data-list-link="${esc(id)}">Open my list on Instacart</button>
  </section>`;
  if (!config) return document.createDocumentFragment();
  const connected = config.live?.signed_in;
  const guest = extras.authOn && !extras.signedIn;
  const action = connected ? '<a class="button primary grow" href="#/welcome/4">Choose where Sous shops</a>'
    : guest ? '<button class="button primary grow" data-create-account>Create an account</button>'
    : '<a class="button primary grow" href="#/welcome/5">Connect Instacart</a>';
  return html`
    <section class="card sky deliver" aria-label="Get this delivered">
      <h2 class="display">Want this delivered?</h2>
      <p>${connected ? 'Your Instacart is connected. Switch Sous to shop there and the next plan becomes a real order, after your approval.'
        : guest ? 'To send a real order to your door, create an account, then connect your Instacart. Your guest household and this plan stay with the guest session.'
        : 'Connect your Instacart and the next plan becomes a real order, after your approval and never past your cap.'}</p>
      <p class="small">This plan is using the demo store. Nothing real is being bought.</p>
      <div class="row">${action}</div>
    </section>`;
}

// ---- #25: which store, and what the choice saved ----------------------------------

function comparisonLine(data) {
  const [best, ...rest] = data.options;
  const others = rest.map((o) => `${title(o.store)} ${o.missing.length ? `is missing ${words(o.missing.join(', '))}` : money(o.total_cents)}`).join(', ');
  return `Compared ${data.options.length} stores, all in: ${title(best.store)} ${money(best.total_cents)}${others ? `; ${others}` : ''}`;
}

function compareBlock(data) {
  const rows = data.options.map((o, i) => `
    <tr>
      <td>${i === 0 ? '<b>' : ''}${esc(title(o.store))}${i === 0 ? '</b>' : ''}<span class="small"> · items ${money(o.items_cents)} + fees ${money(o.fees_cents)}</span>
        ${o.missing.length ? `<br><span class="small">Missing: ${esc(words(o.missing.join(', ')))}</span>` : ''}
        ${o.substitutes.length ? `<br><span class="small">Substitute for: ${esc(words(o.substitutes.join(', ')))}</span>` : ''}</td>
      <td class="num">${i === 0 ? '<b>' : ''}${money(o.total_cents)}${i === 0 ? '</b>' : ''}</td>
    </tr>`).join('');
  const why = data.saving_cents != null
    ? (data.saving_cents > 0 ? `${money(data.saving_cents)} less than the next store, fees included` : 'same price as the next store')
    : data.reason;
  return `
    <div class="compare">
      <p><span class="tag">Best price</span> <b>${esc(title(data.chosen))}</b>: ${esc(why)}.</p>
      <table>${rows}</table>
    </div>`;
}

function cartCard(context, event, active, busy) {
  const { total_cents: total, auth } = event.data;
  const quote = context.quote || { lines: [] };
  const cap = auth.max_charge_cents;
  const items = quote.lines.reduce((sum, line) => sum + line.price_cents * line.quantity, 0);
  const extras = [['Fees', quote.fees_cents], ['Tax', quote.tax_cents], ['Tip', quote.tip_cents],
                  ['Reserve for items sold by weight', quote.weight_reserve_cents]].filter(([, cents]) => cents);
  const first = quote.lines.slice(0, SHOWN);
  const rest = quote.lines.slice(SHOWN);
  const share = Math.min(100, Math.round((total / cap) * 100));
  return html`
    <section class="card lime cart" aria-label="Cart">
      <div class="row spread">
        <h2 class="display">This week's cart</h2>
        <span class="small">${esc(quote.lines.length)} items</span>
      </div>
      <p class="small">${esc(title(auth.store))} · ${esc(auth.fulfillment)}</p>
      ${context.comparison ? compareBlock(context.comparison) : ''}
      <ul class="lines">${first.map(cartLine).join('')}</ul>
      ${rest.length ? `<details><summary>See all ${esc(quote.lines.length)} items</summary><ul class="lines">${rest.map(cartLine).join('')}</ul></details>` : ''}
      <div class="stack tight small">
        <div class="row spread"><span>Items</span><span>${money(items)}</span></div>
        ${extras.map(([label, cents]) => `<div class="row spread"><span>${esc(label)}</span><span>${money(cents)}</span></div>`).join('')}
      </div>
      <div class="stack">
        <div class="row spread"><span class="display total">${money(total)}</span><span class="small">of ${money(cap)} hard cap</span></div>
        <div class="meter" role="img" aria-label="${share} percent of the hard cap"><span style="width: ${share}%"></span></div>
      </div>
      <p class="lock small">
        <svg aria-hidden="true" viewBox="0 0 24 24"><rect x="5" y="11" width="14" height="9" rx="2"/><path d="M8 11V8a4 4 0 0 1 8 0v3"/></svg>
        <span>Approval covers exactly this cart, up to ${money(cap)}.
          ${auth.allowed_substitutions.length ? `Substitutes allowed: ${esc(auth.allowed_substitutions.join(', '))}.` : 'No substitutes without asking you.'}</span>
      </p>
      ${active ? `<div class="row">
        <button class="button primary grow" data-approve-cart="${esc(auth.cart_hash)}" ${busy ? 'disabled' : ''}>Approve ${money(total)}</button>
        <button class="button" data-decline-cart ${busy ? 'disabled' : ''}>Not now</button>
      </div>` : ''}
    </section>`;
}

// ---- #19: the order, what the agent learned, how it went -----------------------

function orderCard(context, order) {
  if (!order.order_id || order.status !== 'confirmed') {
    // No order ID means it is not placed, whatever the store page looked like.
    return html`<div class="notice"><b>Order ${esc(order.status)}.</b> There is no order ID, so this does not count as placed.</div>`;
  }
  const auth = context.auth;
  return html`
    <section class="card sky order" aria-label="Order placed">
      <span class="label">Order placed</span>
      <div class="row spread"><span class="display total">${money(order.total_cents)}</span><span class="small">total, all in</span></div>
      <div class="stack tight small">
        <div class="row spread"><span>Order ID</span><b>${esc(order.order_id)}</b></div>
        ${auth ? `<div class="row spread"><span>Store</span><b>${esc(title(auth.store))} · ${esc(auth.fulfillment)}</b></div>
        <div class="row spread"><span>You approved up to</span><b>${money(auth.max_charge_cents)}</b></div>` : ''}
      </div>
    </section>`;
}

// What changes next time. Only things the agent really keeps: pantry confirmations.
function learnedCard(context, data, previous) {
  const lessons = context.answers
    .filter((a) => a.quantity != null)
    .map((a) => `${title(a.ingredient)}: you have ${amount(a.quantity, a.unit)}. I won't ask again.`);
  const unsure = context.answers.filter((a) => a.quantity == null)
    .map((a) => `${title(a.ingredient)}: you weren't sure, so I priced it in and will ask next time.`);
  const asked = data.asked?.length || 0;
  let compare = '';
  if (previous && previous.questions != null) {
    compare = asked < previous.questions
      ? `Last run I asked ${previous.questions} question${previous.questions === 1 ? '' : 's'}. This run: ${asked}. I remembered what you told me.`
      : `Questions last run: ${previous.questions}. This run: ${asked}.`;
  }
  if (!lessons.length && !unsure.length && !compare) return null;
  return html`
    <section class="card orchid learned" aria-label="What changes next run">
      <h2 class="display">${lessons.length ? 'Next run, I will remember' : 'What I knew this time'}</h2>
      ${lessons.length || unsure.length ? `<ul>${[...lessons, ...unsure].map((l) => `<li>${esc(l)}</li>`).join('')}</ul>` : ''}
      ${compare ? `<p class="compare">${esc(compare)}</p>` : ''}
    </section>`;
}

const AMOUNTS = [['just_right', 'Just right'], ['too_much', 'Too much'], ['ran_out', 'Ran out']];

function feedbackCard(saved) {
  if (saved) {
    const label = AMOUNTS.find(([id]) => id === saved.amount)?.[1] || saved.amount;
    return html`<div class="notice"><b>Saved: ${esc(label)}.</b> ${saved.note ? `"${esc(saved.note)}" ` : ''}Kept with this run for next week's planning.</div>`;
  }
  return html`
    <section class="card feedback" aria-label="How was the amount of food">
      <p><b>When it's eaten: was it the right amount of food?</b></p>
      <div class="row wrap">${AMOUNTS.map(([id, label]) => `<button class="chip" data-amount="${id}">${label}</button>`).join('')}</div>
      <label class="stack tight small" for="feedback-note">Anything else (optional)
        <input id="feedback-note" class="field" type="text" maxlength="500" placeholder="Too many carrots, ran out of eggs…">
      </label>
    </section>`;
}

function finishedNote(data, config) {
  const stopped = data.status !== 'ordered';
  const plain = BLOCKERS.find(([pattern]) => pattern.test(data.blocker || ''));
  const heading = { needs_choice: 'Stopped. Nothing was ordered.', blocked: 'Blocked. Nothing was ordered.',
                    failed: 'The run failed. Nothing was ordered.' }[data.status] || 'Done.';
  return html`
    <section class="card ${stopped ? 'lilac' : ''} run-end" aria-label="How the run ended">
      ${stopped ? `<p><b>${esc(heading)}</b> ${esc(plain ? plain[1] : data.blocker || '')}</p>` : ''}
      ${'trace_id' in data ? traceRow(data, config) : ''}
    </section>`;
}

// ---- the thread ---------------------------------------------------------------

export function thread(run, config, extras = {}) {
  const nodes = [];
  const context = { started: null, plan: null, quote: null, lastQuote: null, auth: null, answers: [], changed: [], failed: null };
  const recipeName = (id) => context.started?.recipes[id]?.name || title(id);

  // With real Instacart shopping on, the chat hands over once the menu is approved: the shop,
  // the total against the cap and the hand-off to checkout all happen on the Instacart screen.
  // The practice store's cart is not shown, so there is one cart and one approval, the real one.
  let handedOver = false;
  for (const event of run.events) {
    if (handedOver) break;
    const { type, data, seq } = event;
    const active = run.state === 'running' && run.waiting === seq;
    if (type === 'started') {
      context.started = { ...data, recipes: { ...data.recipes } };
      nodes.push(bubble('user', 'Plan this week'));
      nodes.push(bubble('agent', `On it. Planning ${data.scope.meals.length} ${data.scope.meals.length === 1 ? 'meal' : 'meals'}, staying under ${money(data.scope.cap_cents)}.`));
      for (const asked of data.wanted || []) nodes.push(step(`${asked.name} goes first: you asked for it`));
      for (const skipped of data.last_choice || []) nodes.push(step(`${skipped.name} is my last choice this week: ${skipped.reason}`));
    } else if (type === 'browser') {
      nodes.push(step(data.step === 'checkout' ? 'Opened a fresh browser at the store to check out' : 'Opened a browser at the store'));
      if (data.viewer_url) nodes.push(html`<a class="button" href="${esc(data.viewer_url)}" target="_blank" rel="noopener">Watch the browser</a>`);
    } else if (type === 'review') {
      nodes.push(reviewCard(data));
    } else if (type === 'plan') {
      if (data.reason === 'initial') nodes.push(step(`Planned ${Object.keys(data.plan.meals).length} meals around who's eating and the pantry`));
      context.plan = data.plan;
      if (data.reason === 'user_change') context.changed = data.changed;
      if (data.reason === 'repair') context.changed = [];
      context.failed = null;
    } else if (type === 'menu_change_failed') {
      context.failed = data.no_recipe_for;
    } else if (type === 'question') {
      nodes.push(questionCard(context, event, active, run.busy));
    } else if (type === 'answer') {
      context.answers.push(data);
      nodes.push(bubble('user', data.quantity == null ? 'Not sure' : amount(data.quantity, data.unit)));
      nodes.push(step(data.quantity == null
        ? `Not sure about ${words(data.ingredient)}: I'll price it in and remember nothing`
        : `Pantry updated: ${words(data.ingredient)}, ${amount(data.quantity, data.unit)} confirmed`));
    } else if (type === 'menu_approval') {
      if (active) nodes.push(planCard(context, event, true, run.busy));
    } else if (type === 'menu_decision') {
      if (data.change.length) {
        if (data.replacement) context.started.recipes[data.replacement.id] = data.replacement;
        const choice = data.replacement ? ` for ${data.replacement.name}` : '';
        nodes.push(bubble('user', `Swap ${data.change.map(words).join(', ')}${choice}`));
      } else {
        nodes.push(planCard({ ...context, failed: null }, event, false, false));
        nodes.push(bubble('user', data.approved ? 'Menu approved' : 'Not this menu'));
        const real = data.approved && config?.instacart && context.started?.store !== 'live';
        if (data.approved) nodes.push(step(real ? 'Menu approved. Next: the shop' : 'Menu approved: building the cart at the store'));
        if (data.approved && context.started?.store !== 'live') nodes.push(deliverCard(config, extras, run.id));
        handedOver = real;
      }
    } else if (type === 'comparison') {
      context.comparison = data;
      nodes.push(step(comparisonLine(data)));
    } else if (type === 'quote') {
      context.quote = data.quote;
      context.lastQuote = data;
      const problems = data.issues.length + (data.over_cap ? 1 : 0);
      nodes.push(step(`Priced the cart: ${money(data.total_cents)} against the ${money(data.cap_cents)} cap`, problems > 0));
      if (!problems) {
        nodes.push(step('Checked every label against strict restrictions: no conflicts'));
        nodes.push(step('Checked the hard cap in code: under'));
      }
    } else if (type === 'repair') {
      const after = run.events.find((e) => e.seq > seq && e.type === 'quote');
      nodes.push(contingencyCard(context, data, context.lastQuote, after?.data));
    } else if (type === 'cart_approval') {
      context.auth = data.auth;
      nodes.push(cartCard(context, event, active, run.busy));
    } else if (type === 'cart_decision') {
      nodes.push(bubble('user', data.approved ? 'Approved' : 'Not now'));
      if (data.approved) nodes.push(step(`Approval recorded for cart ${data.cart_hash.slice(0, 6)}: rechecked, submitting`));
    } else if (type === 'order') {
      nodes.push(orderCard(context, data.order));
    } else if (type === 'timeout') {
      nodes.push(bubble('agent', 'No answer in time, so I stopped.'));
    } else if (type === 'finished') {
      const learned = 'asked' in data ? learnedCard(context, data, extras.previous) : null;
      if (learned) nodes.push(learned);
      if (data.status === 'ordered') nodes.push(feedbackCard(extras.feedback));
      nodes.push(finishedNote(data, config));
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
