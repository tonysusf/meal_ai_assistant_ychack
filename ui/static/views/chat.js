// Chat tab: start a run and work through it with the agent.
// Screens inside the thread: plan and menu approval (#23), cart (#17),
// live steps (#18), order result (#19). See thread.js.
import { api, esc, html, money } from '../api.js';
import { demo } from '../demo.js';
import { authOn, createAccount, signedIn } from '../auth.js';
import { clear, reply, resume, run, start, subscribe } from '../run.js';
import { statusLine, thread } from '../thread.js';

export const title = 'Sous';
export const status = 'Ready when you are';

let config = null;  // /api/config, loaded once
const extras = {};  // per finished run: the previous run of the same situation, saved feedback
let extrasFor = null;

const EXAMPLES = ['plan this week', 'something with the chicken', 'lentil soup'];
const said = [];  // what was typed on the start screen, and Sous's answers

function begin() {
  said.length = 0;
  start({
    scenario: demo.scenario, contingency: demo.contingency,
    ...(config?.instacart && demo.store !== 'compare' ? { store: 'fixture' } : demo.store === 'fixture' || demo.store === 'compare' ? { store: demo.store } : { store: 'live', live_store: demo.store }),
  });
}

// Until single meals exist (#31, level 2), the only thing a message can start is the week.
// A message either starts the week, or names a meal: Sous looks it up among the recipes it
// knows (#31 level 2). With OPENAI_API_KEY set on the server, OpenAI reads the message and says
// which of those it is (ui/llm.py); without it the server matches words. Obvious "plan the week"
// messages start straight away without a round trip.
function say(text, redraw) {
  const message = text.trim();
  if (!message) return;
  if (/\b(plan|week|groceries|shop)\b/i.test(message)) { begin(); return; }
  said.push(['user', message]);
  redraw();
  api.idea(message, demo.scenario).then(({ match, known, intent, reply }) => {
    if (intent === 'plan_week') { said.pop(); begin(); return; }
    if (intent === 'use_pantry') { said.pop(); useWhatWeHave(redraw); return; }
    if (match) said.push(['agent', reply || 'Here is what that would take.'], ['card', match]);
    else said.push(['agent', reply || `I don't have a recipe for that yet. Right now I know: ${known.join(', ')}.`]);
  }).catch((error) => said.push(['agent', `I couldn't look that up: ${error.message}`])).finally(redraw);
}

function useWhatWeHave(redraw) {
  said.push(['user', 'Use what we have']);
  redraw();
  api.pantryIdeas(demo.scenario).then(({ ideas, pantry }) => {
    const ready = ideas.filter((idea) => !idea.to_buy.length);
    said.push(['agent', `${pantry.length ? `The pantry has ${pantry.join(', ')}. ` : 'The pantry is empty. '}${
      ready.length ? 'These need no shopping:' : 'Nothing can be made from that alone. These need the least bought:'}`]);
    for (const idea of (ready.length ? ready : ideas).slice(0, household.meals_per_week)) said.push(['card', idea]);
  }).catch((error) => said.push(['agent', `I couldn't check the pantry: ${error.message}`])).finally(redraw);
}

function want(recipe, redraw) {
  const card = said.find((entry) => entry[0] === 'card' && entry[1].recipe_id === recipe);
  api.want(demo.scenario, recipe, card && card[1].recipe).then(({ name }) => {
    for (const entry of said) if (entry[0] === 'card' && entry[1].recipe_id === recipe) entry[1].added = true;
    said.push(['agent', `Added. ${name} is first in line when I plan the week. Nothing is bought until you approve the cart.`]);
  }).catch((error) => said.push(['agent', `I couldn't add that: ${error.message}`])).finally(redraw);
}

function mealCard(meal) {
  const blocked = Object.entries(meal.not_for).map(([who, rules]) => `${who} (${rules.join(', ').replace(/_/g, ' ')})`);
  return `
    <section class="card outlined idea" aria-label="${esc(meal.name)}">
      <span class="tag">${esc(meal.kind)}${meal.generated ? ' · new recipe' : ''}</span>
      <h2 class="display">${esc(meal.name)}</h2>
      <p><b>Time:</b> ${esc(meal.prep_minutes)} min${meal.too_long ? ', longer than this week allows' : ''}</p>
      <p><b>For:</b> ${esc(meal.for.join(', ') || 'nobody')}${blocked.length ? `. <b>Not safe for:</b> ${esc(blocked.join(', '))}` : ''}</p>
      <p><b>You have:</b> ${esc(meal.have.join(', ') || 'none of it yet')}</p>
      <p><b>To buy:</b> ${meal.to_buy.length ? `${esc(meal.to_buy.join(', '))}. About ${money(meal.estimate_cents)} at the demo store, before fees` : 'nothing'}${
        meal.unavailable.length ? `. Out of stock: ${esc(meal.unavailable.join(', ').replace(/_/g, ' '))}` : ''}</p>
      ${meal.generated ? `
        <details class="recipe"><summary><b>The recipe</b> (serves ${esc(meal.servings)})</summary>
          <ul>${meal.ingredients.map((i) => `<li>${esc(i)}</li>`).join('')}</ul>
          <ol>${meal.steps.map((s) => `<li><b>${esc(s.title)}.</b> ${esc(s.text)}${s.minutes ? ` (${esc(s.minutes)} min)` : ''}</li>`).join('')}</ol>
        </details>
        <p class="small">Written for you by ChatGPT. Sous checked the ingredients against everyone's rules${meal.contains.length ? ` (contains ${esc(meal.contains.join(', ').replace(/_/g, ' '))})` : ''}; still read labels when you shop.</p>` : ''}
      ${meal.added ? '<p class="highlight"><b>In line for this week.</b></p>'
        : meal.can_plan ? `<div class="row"><button class="button primary grow" data-want="${esc(meal.recipe_id)}">Add to the week</button><button class="button" data-drop="${esc(meal.recipe_id)}">Not this</button></div>`
        : `<p class="notice">I can't add this to the shop: ${blocked.length ? "it isn't safe for everyone at the table" : meal.generated && meal.unavailable.length ? 'the practice store does not carry everything for it. You can still cook from the recipe' : 'it does not fit this week'}.</p>`}
    </section>`;
}

// Before anyone is set up there is nothing to plan for: ask who we are feeding first.
// The demo household is one tap away, and is only used if that is chosen.
let household = null;

function setup(view, shell, redraw) {
  shell.dock.replaceChildren();
  view.append(html`
    <div class="empty start">
      <div class="stack">
        <h2 class="display big">Who are we feeding?</h2>
        <p>Tell me who is at the table and what they can't eat. Then I can plan meals, check the pantry and shop.</p>
      </div>
      <a class="button primary" id="set-up" href="#/welcome/1">Add your household</a>
      <button class="button" id="use-demo">Try it with a demo household</button>
      <div class="notice" id="bridge" hidden></div>
    </div>`);
  view.querySelector('#use-demo').addEventListener('click', (event) => {
    event.target.disabled = true;
    api.saveHousehold({ people: household.household.people, cap_cents: household.cap_cents })
      .then((saved) => { household = saved; redraw(); })
      .catch((error) => {
        event.target.disabled = false;
        const notice = view.querySelector('#bridge');
        notice.hidden = false;
        notice.textContent = `Couldn't set that up: ${error.message}`;
      });
  });
}

function starter(view, shell, redraw) {
  if (!household.saved) return setup(view, shell, redraw);
  const arrow = '<svg aria-hidden="true" viewBox="0 0 24 24"><path d="M10 5l7 7-7 7"/></svg>';
  view.append(html`
    <div class="empty start">
      <div class="stack">
        <h2 class="display big">What are we eating?</h2>
        <p>Name a meal, a craving or a day. I work out who it suits, what's in the pantry and what to buy.</p>
      </div>
      <button class="starter lime" id="plan-week">
        <span class="stack tight"><span class="display">Plan the whole week</span><span class="small">${esc(household.meals_per_week)} ${household.meals_per_week === 1 ? 'meal' : 'meals'} · up to ${esc(household.max_cook_minutes)} min each</span></span>${arrow}
      </button>
      <button class="starter orchid" id="add-meal">
        <span class="stack tight"><span class="display">Add a meal</span><span class="small">Name a dish or an ingredient</span></span>${arrow}
      </button>
      <a class="button" href="#/eat/library">Choose from the recipe library</a>
      <button class="starter sky" id="use-pantry">
        <span class="stack tight"><span class="display">Use what we have</span><span class="small">What the pantry already covers</span></span>${arrow}
      </button>
      <h3 class="label">Or just say it</h3>
      <div class="row wrap">${EXAMPLES.map((e) => `<button class="chip" data-say="${esc(e)}">${esc(e)}</button>`).join('')}</div>
      ${said.map(([who, text]) => (who === 'card' ? mealCard(text) : `<div class="bubble ${who}">${esc(text)}</div>`)).join('')}
      <div class="notice" id="bridge" hidden></div>
    </div>`);
  shell.dock.replaceChildren(html`
    <form class="composer" id="composer">
      <label class="visually-hidden" for="message">Message Sous</label>
      <input id="message" class="field" type="text" autocomplete="off" placeholder="A dish or an ingredient…">
      <button class="send" aria-label="Send"><svg aria-hidden="true" viewBox="0 0 24 24"><path d="M12 19V5M6 11l6-6 6 6"/></svg></button>
    </form>`);
  const notice = view.querySelector('#bridge');
  api.config().then((loaded) => {
    config = loaded;
    if (config.instacart && notice.isConnected) {
      notice.before(html`<a class="button" href="#/instacart">Instacart · Connection and cart</a>`);
    }
    const situation = config.scenarios.find((s) => s.id === demo.scenario)?.title || demo.scenario;
    const where = (config.instacart && demo.store !== 'compare') || demo.store === 'fixture' ? 'demo store' : demo.store === 'compare' ? 'comparing two demo stores'
      : `LIVE at ${demo.store.replace(/-/g, ' ')}`;
    notice.hidden = false;
    notice.textContent = `${situation}${demo.contingency ? '' : ', repair logic off'} · ${where} · hard cap ${money(config.cap_cents)}`;
  }).catch((error) => {
    notice.hidden = false;
    notice.innerHTML = `Can't reach the agent: ${esc(error.message)}`;
    shell.setStatus('Offline');
  });
  view.querySelector('#plan-week').addEventListener('click', begin);
  view.querySelector('#use-pantry').addEventListener('click', () => useWhatWeHave(redraw));
  view.querySelector('#add-meal').addEventListener('click', () => {
    said.push(['agent', 'What do you feel like? Name a dish or an ingredient.']);
    redraw();
    shell.dock.querySelector('#message')?.focus();
  });
  shell.dock.querySelector('#composer').addEventListener('submit', (event) => {
    event.preventDefault();
    say(shell.dock.querySelector('#message').value, redraw);
  });
}

// One planned meal opened up over the chat: why Sous chose it, then the recipe itself. The note
// shows straight away from the facts; OpenAI's warmer wording replaces it when it arrives.
const pictures = {};

// The approved menu's list on Instacart's own page (official API, ui/instacart_link.py). The tab is
// opened straight away, inside the tap, so the browser does not block it as a pop-up.
export function openList(id, button) {
  const tab = window.open('', '_blank');
  const label = button.textContent;
  button.disabled = true;
  button.textContent = 'Asking Instacart…';
  api.instacartLink(id).then(({ url }) => { if (tab) tab.location = url; else location.href = url; })
    .catch((error) => { tab?.close(); button.insertAdjacentHTML('afterend', `<p class="notice" role="alert">${esc(error.message)}</p>`); })
    .finally(() => { button.disabled = false; button.textContent = label; });
}

// Keep the picker outside the polling thread so a redraw never loses the search or scroll position.
async function openSwaps(meal) {
  document.querySelector('.sheet')?.remove();
  const id = run.id;
  const waiting = run.waiting;
  const sheet = document.createElement('div');
  sheet.className = 'sheet';
  sheet.setAttribute('role', 'dialog');
  sheet.setAttribute('aria-label', 'Choose a replacement');
  sheet.innerHTML = `<div class="sheet-card">
    <div class="row spread"><span class="tag">${esc(meal.replace('-', ' '))}</span>
      <button class="chip" data-close>Close</button></div>
    <h2 class="display">Choose a replacement</h2>
    <p role="status">Checking recipes and groceries…</p>
    <input class="field" type="search" aria-label="Find a replacement" placeholder="Find a dinner" hidden>
    <div class="stack" data-options></div>
  </div>`;
  document.querySelector('.app').append(sheet);
  const status = sheet.querySelector('[role=status]');
  const input = sheet.querySelector('input');
  const list = sheet.querySelector('[data-options]');
  sheet.querySelector('[data-close]').focus();
  sheet.onkeydown = e => { if (e.key === 'Escape') sheet.remove(); };
  sheet.onclick = e => {
    if (e.target === sheet || e.target.closest('[data-close]')) sheet.remove();
    const button = e.target.closest('[data-swap]');
    if (!button) return;
    if (run.id !== id || run.waiting !== waiting || run.busy) {
      status.textContent = 'The menu changed. Close this list and try again.';
      list.replaceChildren();
      return;
    }
    sheet.remove();
    reply({ change: [meal], swap_id: button.dataset.swap });
  };
  try {
    const data = await api.swaps(id, meal);
    if (!sheet.isConnected) return;
    if (data.waiting !== waiting) throw new Error('The menu changed. Close this list and try again.');
    sheet.querySelector('h2').textContent = `Replace ${data.current}`;
    status.textContent = `${data.choices.length} alternatives · Demo total for the whole week, including fees. Your cap is ${money(data.cap_cents)}.`;
    input.hidden = !data.choices.length;
    function filter() {
      const term = input.value.trim().toLowerCase();
      const choices = data.choices.filter(r => r.name.toLowerCase().includes(term));
      list.replaceChildren();
      if (!choices.length) list.textContent = term ? 'No matches. Try a shorter name.' : 'No other dinners fit the current rules and store availability.';
      for (const r of choices) list.append(html`
        <div class="card stack tight">
          <b>${esc(r.name)}</b>
          <p class="small">${esc(r.minutes)} min · ${money(r.total_cents)} for the week${r.on_menu ? ' · Already on menu' : ''}</p>
          ${r.over_cap ? '<p class="small"><b>Over budget</b> · More changes needed before ordering.</p>' : ''}
          <div class="row spread">
            <button class="chip" data-swap="${esc(r.recipe_id)}" aria-label="Choose ${esc(r.name)}">Choose</button>
            ${r.source ? `<a class="small" target="_blank" rel="noopener noreferrer" href="${esc(r.source)}">Original recipe ↗</a>` : ''}
          </div>
        </div>`);
    }
    input.oninput = filter;
    filter();
  } catch (error) { status.textContent = error.message; }
}

function openRecipe(meal) {
  document.querySelector('.sheet')?.remove();
  const sheet = document.createElement('div');
  sheet.className = 'sheet';
  sheet.setAttribute('role', 'dialog');
  sheet.setAttribute('aria-label', 'Recipe');
  sheet.innerHTML = '<div class="sheet-card"><p class="working">Opening the recipe…</p></div>';
  const close = () => sheet.remove();
  sheet.addEventListener('click', (event) => { if (event.target === sheet || event.target.closest('[data-close]')) close(); });
  document.querySelector('.app').append(sheet);
  const id = run.id;
  const fill = (r) => {
    sheet.firstElementChild.innerHTML = `
      <div class="row spread"><span class="tag">${esc(meal.replace('-', ' '))}</span><button class="chip" data-close>Close</button></div>
      <img class="dish" id="dish" alt="" hidden>
      <h2 class="display">${esc(r.name)}</h2>
      <p class="small">${esc(r.prep_minutes)} min · serves ${esc(r.servings)} · for ${esc(r.for.join(', '))}</p>
      <section class="why"><h3 class="label">Why I picked this for you</h3><p id="why">${esc(r.why)}</p></section>
      <h3 class="label">You will need</h3>
      <ul>${r.ingredients.map((i) => `<li>${esc(i)}</li>`).join('')}</ul>
      <h3 class="label">How to make it</h3>
      <ol>${r.steps.map((s) => `<li><b>${esc(s.title)}.</b> ${esc(s.text)}${s.minutes ? ` (${esc(s.minutes)} min)` : ''}</li>`).join('')}</ol>
      ${r.contains.length ? `<p class="small">Contains ${esc(r.contains.join(', ').replace(/_/g, ' '))}.</p>` : ''}`;
  };
  api.recipe(id, meal).then((r) => {
    fill(r);
    // A picture of the dish, drawn by ChatGPT. It arrives when it arrives; the recipe does not wait.
    (pictures[r.name] ||= api.recipeImage(r.name).catch(() => ({}))).then(({ image }) => {
      const dish = sheet.querySelector('#dish');
      if (dish && image) { dish.src = image; dish.alt = r.name; dish.hidden = false; }
    });
    return api.recipe(id, meal, true);
  }).then((r) => { const why = sheet.querySelector('#why'); if (why && r.written_by) why.textContent = r.why; })
    .catch((error) => { if (!sheet.querySelector('#why')) sheet.firstElementChild.innerHTML = `<p class="notice">I couldn't open that recipe: ${esc(error.message)}</p><button class="chip" data-close>Close</button>`; });
}

export function render(view, shell) {
  household = null;  // look again each time Chat opens: it may just have been set up
  let left = false;
  let refreshed = false;
  extras.authOn = authOn();
  extras.signedIn = signedIn();
  function draw() {
    if (left || !household) return;
    const scope = run.events.find(e => e.type === 'started')?.data.scope;
    const changed = scope && (scope.meals.length !== household.meals_per_week
      || scope.max_cook_minutes !== household.max_cook_minutes || scope.cap_cents !== household.cap_cents);
    const approved = run.events.some(e => e.type === 'menu_decision' && e.data.approved);
    if (changed && !run.busy) {
      // Finished orders stay in Eat. A pending draft must use the new limits before approval.
      if (['finished', 'failed', 'cancelled'].includes(run.state)) return clear();
      const waiting = run.events.find(e => e.seq === run.waiting)?.type;
      if (!refreshed && !approved && ['question', 'menu_approval'].includes(waiting)) {
        refreshed = true;
        return start({ replace_draft: run.id });
      }
    }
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
    if (changed && approved) {
      view.append(html`<p class="notice">This menu was already approved. Your next plan will use the saved House rules
        (${esc(household.meals_per_week)} meals, up to ${esc(household.max_cook_minutes)} min each).</p>`);
    }
    // Real Instacart shopping on and the menu approved: the chat has handed over to the shop.
    const handed = Boolean(config?.instacart && run.state === 'running'
      && run.events.find((e) => e.seq === run.waiting)?.type === 'cart_approval');
    const restored = view.querySelector('#feedback-note');
    if (restored && typed) restored.value = typed;
    if (run.state === 'starting' || (run.state === 'running' && run.waiting == null)) {
      view.append(html`<div class="working" role="status">${esc(run.state === 'starting' ? run.note : 'Working…')}</div>`);
    } else if (run.state !== 'running' || handed) {
      view.append(html`<button class="button" data-new-run>${handed ? 'Plan a different week' : 'Start again'}</button>`);
    }
    if (handed) shell.setStatus('Menu approved, ready to shop');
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
    else if ('change' in data) openSwaps(data.change);
    else if ('recipe' in data) openRecipe(data.recipe);
    else if ('listLink' in data) openList(data.listLink, button);
    else if ('quantity' in data) reply({ quantity: data.quantity === '' ? null : Number(data.quantity) });
    else if ('approveCart' in data) reply({ approved: true, cart_hash: data.approveCart });
    else if ('declineCart' in data) reply({ approved: false });
    else if ('newRun' in data) clear();
    else if ('say' in data) say(data.say, draw);
    else if ('want' in data) want(data.want, draw);
    else if ('createAccount' in data) createAccount();
    else if ('drop' in data) { const i = said.findIndex((e) => e[0] === 'card' && e[1].recipe_id === data.drop); if (i >= 0) said.splice(i, 1); draw(); }
    else if ('amount' in data) {
      const note = view.querySelector('#feedback-note')?.value || '';
      api.feedback(run.id, { amount: data.amount, note }).then((saved) => { extras.feedback = saved.feedback; draw(); })
        .catch((error) => { run.error = error.message; draw(); });
    }
    else if ('copy' in data) navigator.clipboard?.writeText(data.copy).then(() => { button.textContent = 'Copied'; });
  }

  view.addEventListener('click', onClick);
  const unsubscribe = subscribe(draw);
  // Resolve the saved rules and any resumed plan before showing an approval button.
  view.append(html`<p role="status">Checking House rules…</p>`);
  Promise.all([api.household(demo.scenario), resume()]).then(([data]) => {
    if (left) return;
    household = data;
    draw();
  }).catch(error => {
    if (!left) view.replaceChildren(html`<p role="alert">Couldn't check House rules. ${esc(error.message)}</p>`);
  });
  if (!config) api.config().then((loaded) => { config = loaded; if (run.state) draw(); }).catch(() => {});
  return () => {
    left = true;
    document.querySelector('.sheet')?.remove();
    unsubscribe();
    view.removeEventListener('click', onClick);
  };
}
