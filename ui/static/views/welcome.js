// Set up and edit the household: who we feed, hard rules, tastes, limits, the store. Issue #32.
//   #/welcome/1..4   who, can't eat, likes and dislikes, budget and limits
//   #/welcome/5..6   connect Instacart, and where that stands
// Every Next saves what was changed (POST /api/household). The next plan uses it.
import { api, html, esc, money } from '../api.js';
import { demo, setDemo } from '../demo.js';
import { CHARACTERS, character, characterOf, tint } from '../characters.js';

export const title = 'Household';
export const status = '';
export const tab = 'family';

const STEPS = 4;
const KINDS = ['Adult', 'Kid', 'Pet'];
const CANT = [['peanut', 'Peanuts'], ['dairy', 'Dairy'], ['gluten', 'Gluten'], ['egg', 'Eggs'], ['shellfish', 'Shellfish']];
const list = (values) => (values || []).map((w) => w.replace(/_/g, ' ')).join(', ');

// What is being edited. Loaded once from the server, kept while the app is open.
let draft = null;
let dirty = false;
let picking = null;  // which row's character library is open

function load(data) {
  draft = {
    cap: data.cap_cents,
    meals: data.meals_per_week,
    minutes: data.max_cook_minutes,
    saved: !!data.saved,
    // A new household starts empty: one blank row, nothing filled in for them.
    people: (data.saved ? data.household.people : [{ name: '', kind: 'Adult' }]).map((p) => ({
      ...p, kind: p.is_pet ? 'Pet' : p.kind || 'Adult',
      cant: [...(p.strict_restrictions || [])],
      likesText: list(p.likes), dislikesText: list(p.dislikes), goalText: (p.nutrition_goals || []).join(', '),
    })),
    extra: { dinner_time: data.household.dinner_time, store_brand_ok: data.household.store_brand_ok },
  };
  dirty = false;
}

function payload() {
  const body = {
    cap_cents: draft.cap,
    meals_per_week: draft.meals,
    max_cook_minutes: draft.minutes,
    people: draft.people.map((p) => ({
      id: p.id, name: p.name, kind: p.kind, is_pet: p.kind === 'Pet', portions: p.kind === 'Kid' && !p.id ? 0.5 : p.portions ?? 1,
      strict_restrictions: p.kind === 'Pet' ? [] : p.cant, likes: p.likesText, dislikes: p.dislikesText,
      nutrition_goals: p.goalText ? [p.goalText] : [], about: p.about, produce: p.produce, weekly_staples: p.weekly_staples || [],
    })),
  };
  for (const [key, value] of Object.entries(draft.extra)) if (value != null) body[key] = value;
  return body;
}

// Each person's character on its colour block. A pet gets an animal.
function face(index, pet) {
  const person = draft.people[index] || {};
  const id = characterOf({ ...person, is_pet: pet }, index);
  return `<span class="face" style="background:${tint(id)}">${character(id, 40)}</span>`;
}

function frame(view, shell, step, heading, line, body) {
  shell.setStatus(step <= STEPS ? `${step} of ${STEPS}` : 'Connect your store');
  shell.setBack(step === 1 ? 'family' : step === 5 ? 'chat' : `welcome/${step - 1}`);
  shell.setBare(true);
  view.append(html`
    <div class="welcome">
      ${step <= STEPS ? `<div class="progress" role="img" aria-label="Step ${step} of ${STEPS}">${
        Array.from({ length: STEPS }, (_, i) => `<span class="${i < step ? 'done' : ''}"></span>`).join('')}</div>` : ''}
      <div class="stack">
        <h2 class="display big">${esc(heading)}</h2>
        <p>${esc(line)}</p>
      </div>
      ${body}
      <div class="notice" id="problem" role="alert" hidden></div>
    </div>`);
  return view.querySelector('.welcome');  // listeners go here, so a redraw drops them
}

// The bottom bar. "Next" saves first if anything changed, and stays put if the save is refused.
function nav(shell, view, next, label, extra = '') {
  shell.dock.replaceChildren(html`<div class="row cook-nav">${extra}<button class="button primary grow" id="next">${esc(label)}</button></div>`);
  shell.dock.querySelector('#next').addEventListener('click', async (event) => {
    const problem = view.querySelector('#problem');
    event.target.disabled = true;
    try {
      if (dirty || !draft.saved) { load(await api.saveHousehold(payload())); }  // a first pass saves even if nothing was changed
      shell.go(next);
    } catch (error) {
      event.target.disabled = false;
      problem.hidden = false;
      problem.textContent = `Not saved: ${error.message}`;
      problem.scrollIntoView({ block: 'nearest' });
    }
  });
}

// ---- 1: who ------------------------------------------------------------------------

function who(view, shell, redraw) {
  const root = frame(view, shell, 1, 'Who are we feeding?', 'Tap a character to choose one. Tap the label to switch between adult, kid and pet.', `
    <ul class="eat-list">
      ${draft.people.map((p, i) => `
        <li class="card person-row">
          <button class="pick" data-pick="${i}" aria-expanded="${picking === i}" aria-label="Choose a character for ${esc(p.name || 'this one')}">${face(i, p.kind === 'Pet')}</button>
          <label class="visually-hidden" for="name-${i}">Name</label>
          <input class="field" id="name-${i}" data-name="${i}" type="text" maxlength="40" value="${esc(p.name || '')}" placeholder="${p.kind === 'Pet' ? "Pet's name" : 'First name'}" autocomplete="off">
          <button class="chip" data-kind="${i}" aria-label="Kind: ${esc(p.kind)}. Tap to change">${esc(p.kind)}</button>
          <button class="chip remove" data-remove="${i}" aria-label="Remove ${esc(p.name || 'this one')}" ${draft.people.length === 1 ? 'disabled' : ''}>✕</button>
          ${picking === i ? `<div class="library" role="group" aria-label="Characters">${
            CHARACTERS.filter((c) => c.pet === (p.kind === 'Pet')).map((c) => `<button class="option" data-character="${c.id}" data-for="${i}" aria-pressed="${characterOf({ ...p, is_pet: p.kind === 'Pet' }, i) === c.id}" aria-label="${c.name}" style="background:${tint(c.id)}">${character(c.id, 40)}</button>`).join('')}</div>` : ''}
        </li>`).join('')}
    </ul>
    <div class="row">
      <button class="button dashed grow" data-add="Adult">Add a person</button>
      <button class="button dashed grow" data-add="Pet">Add a pet</button>
    </div>`);
  nav(shell, view, 'welcome/2', 'Save and continue');
  root.addEventListener('input', (event) => {
    if (event.target.dataset.name) { draft.people[Number(event.target.dataset.name)].name = event.target.value; dirty = true; }
  });
  root.addEventListener('click', (event) => {
    const button = event.target.closest('button');
    if (!button) return;
    const data = button.dataset;
    if (data.pick) { picking = picking === Number(data.pick) ? null : Number(data.pick); redraw(); return; }
    if (data.character) { draft.people[Number(data.for)].produce = data.character; picking = null; dirty = true; redraw(); return; }
    if (data.add) draft.people.push({ name: '', kind: data.add, cant: [], likesText: '', dislikesText: '', goalText: '' });
    else if (data.kind) { const p = draft.people[Number(data.kind)]; p.kind = KINDS[(KINDS.indexOf(p.kind) + 1) % KINDS.length]; p.produce = null; }
    else if (data.remove) draft.people.splice(Number(data.remove), 1);
    else return;
    dirty = true;
    redraw();
  });
}

// ---- 2: can't eat ------------------------------------------------------------------

function cant(view, shell) {
  const eaters = draft.people.map((p, i) => [p, i]).filter(([p]) => p.kind !== 'Pet');
  const root = frame(view, shell, 2, "Anything they can't eat?", 'These are hard rules. Sous never plans or buys around them, and feedback can never change them.', eaters.map(([p, i]) => {
    const other = p.cant.filter((c) => !CANT.some(([id]) => id === c));
    return `
    <div class="card" data-person="${i}">
      <div class="row">${face(i)}<b>${esc(p.name || 'New person')}</b></div>
      <div class="row wrap">
        <button class="chip" data-cant="none" aria-pressed="${!p.cant.length}">None</button>
        ${CANT.map(([id, text]) => `<button class="chip" data-cant="${id}" aria-pressed="${p.cant.includes(id)}">${text}</button>`).join('')}
        <button class="chip" data-other-toggle="${i}" aria-pressed="${other.length > 0 || p.otherOpen === true}" aria-controls="other-wrap-${i}">Other</button>
      </div>
      <label class="stack tight small" id="other-wrap-${i}" for="other-${i}" ${other.length || p.otherOpen ? '' : 'hidden'}>Write it in. Separate more than one with commas
        <input class="field" id="other-${i}" data-other="${i}" type="text" value="${esc(list(other))}" placeholder="Sesame, tree nuts…" autocomplete="off">
      </label>
    </div>`; }).join(''));
  nav(shell, view, 'welcome/3', 'Save and continue');
  const known = (c) => CANT.some(([id]) => id === c);
  root.addEventListener('input', (event) => {
    if (event.target.dataset.other == null) return;
    const person = draft.people[Number(event.target.dataset.other)];
    const typed = event.target.value.split(',').map((w) => w.trim().toLowerCase().replace(/\s+/g, '_')).filter(Boolean);
    person.cant = [...person.cant.filter(known), ...typed];
    dirty = true;
    root.querySelector(`[data-person="${event.target.dataset.other}"] [data-cant="none"]`).setAttribute('aria-pressed', String(!person.cant.length));
  });
  root.addEventListener('click', (event) => {
    const toggle = event.target.closest('[data-other-toggle]');
    if (toggle) {
      const person = draft.people[Number(toggle.dataset.otherToggle)];
      const wrap = root.querySelector(`#other-wrap-${toggle.dataset.otherToggle}`);
      person.otherOpen = wrap.hidden;
      if (!person.otherOpen) { person.cant = person.cant.filter(known); wrap.querySelector('input').value = ''; dirty = true; }
      wrap.hidden = !person.otherOpen;
      toggle.setAttribute('aria-pressed', String(person.otherOpen));
      root.querySelector(`[data-person="${toggle.dataset.otherToggle}"] [data-cant="none"]`).setAttribute('aria-pressed', String(!person.cant.length));
      if (person.otherOpen) wrap.querySelector('input').focus();
      return;
    }
    const chip = event.target.closest('[data-cant]');
    if (!chip) return;
    const card = chip.closest('[data-person]');
    const person = draft.people[Number(card.dataset.person)];
    const value = chip.dataset.cant;
    if (value === 'none') {
      person.cant = []; person.otherOpen = false;
      card.querySelector('[data-other]').value = '';
      card.querySelector('[id^=other-wrap]').hidden = true;
      card.querySelector('[data-other-toggle]').setAttribute('aria-pressed', 'false');
    }
    else person.cant = person.cant.includes(value) ? person.cant.filter((c) => c !== value) : [...person.cant, value];
    dirty = true;
    for (const c of card.querySelectorAll('[data-cant]')) {
      c.setAttribute('aria-pressed', String(c.dataset.cant === 'none' ? !person.cant.length : person.cant.includes(c.dataset.cant)));
    }
  });
}

// ---- 3: likes ----------------------------------------------------------------------

function likes(view, shell) {
  const root = frame(view, shell, 3, 'Likes, dislikes, goals', 'A few words each, separated by commas. Sous ranks meals by these and keeps learning from ratings.', draft.people.map((p, i) => {
    const pet = p.kind === 'Pet';
    const field = (key, label, placeholder) => `
      <label class="stack tight small" for="${key}-${i}">${label}
        <input class="field" id="${key}-${i}" data-field="${key}" data-index="${i}" type="text" value="${esc(p[key] || '')}" placeholder="${placeholder}" autocomplete="off">
      </label>`;
    return `
    <div class="card">
      <div class="row">${face(i, pet)}<b>${esc(p.name || (pet ? 'New pet' : 'New person'))}</b></div>
      ${pet ? field('goalText', 'Food and notes', 'Brand, size of bag…')
        : field('likesText', 'Likes', 'Rice, chicken, vegetarian…') + field('dislikesText', "Won't eat", 'Fish, mushrooms…') + field('goalText', 'Goal', 'More protein, more veg…')}
    </div>`; }).join(''));
  nav(shell, view, 'welcome/4', 'Save and continue');
  root.addEventListener('input', (event) => {
    const { field, index } = event.target.dataset;
    if (field) { draft.people[Number(index)][field] = event.target.value; dirty = true; }
  });
}

// ---- 4: budget and limits -----------------------------------------------------------

function limits(view, shell, config) {
  const live = config.live.stores;
  const root = frame(view, shell, 4, 'Budget and limits', 'Sous stops at the cap. It can never raise it.', `
    <div class="card lime">
      <label class="setting" for="cap"><span><b>Hard cap per order</b><span class="small">${config.instacart ? 'Instacart uses the grocery subtotal before tax, fees and tip.' : 'Items, fees, tax and tip, all in'}</span></span>
        <span class="row">$<input class="field cap" id="cap" type="number" inputmode="decimal" min="5" max="1000" step="1" value="${esc((draft.cap / 100).toFixed(draft.cap % 100 ? 2 : 0))}"></span>
      </label>
      <div class="setting"><span><b>Ask me before every order</b><span class="small">This can't be turned off</span></span><b>Always</b></div>
    </div>
    <div class="card">
      <label class="stack tight" for="minutes"><b>Cooking time</b>
        <select id="minutes" class="select">
          ${[30, 45, 60].map(n => `<option value="${n}" ${draft.minutes === n ? 'selected' : ''}>Up to ${n === 60 ? '1 hour' : n + ' minutes'}</option>`).join('')}
        </select>
        <span class="small">Per meal, including prep. Quicker recipes count too.</span>
      </label>
      <label class="stack tight" for="meals"><b>Meals per week</b>
        <select id="meals" class="select">
          ${[1, 2, 3, 4, 5, 6, 7].map(n => `<option value="${n}" ${draft.meals === n ? 'selected' : ''}>${n} ${n === 1 ? 'meal' : 'meals'}</option>`).join('')}
        </select>
        <span class="small">Cook on any days you like. Recipes may repeat.</span>
      </label>
    </div>
    ${config.instacart ? `<div class="card stack tight">
      <span class="label">Where Sous shops</span>
      <b>Safeway, through your own Instacart</b>
      <p class="small">After you approve a menu, Sous asks you to connect Instacart, adds what's missing to your real cart and stops before checkout. Paying is always yours to do.</p>
      <a class="button" href="#/instacart">Connect Instacart now</a>
    </div>` : `<div class="card">
      <label class="stack tight" for="where"><span class="label">Where Sous shops</span>
        <select id="where" class="select">
          <option value="fixture" ${demo.store === 'fixture' ? 'selected' : ''}>Demo store (no real order)</option>
          ${config.mode === 'vercel' ? '' : `<option value="compare" ${demo.store === 'compare' ? 'selected' : ''}>Two demo stores, cheapest all-in</option>`}
          ${live.map((s) => `<option value="${esc(s)}" ${s === demo.store ? 'selected' : ''} ${config.live.ready ? '' : 'disabled'}>${esc(s.replace(/-/g, ' '))}, a real order${config.live.ready ? '' : ' (needs a Notte key)'}</option>`).join('')}
        </select>
      </label>
    </div>`}
    <div class="card">
      <span class="label">What's in the pantry?</span>
      <p class="small">Nothing to fill in. Sous asks only when a plan depends on something it isn't sure you have, and remembers the answer.</p>
    </div>`);
  // Connecting a store is asked for later, in the chat, once a menu is approved.
  nav(shell, view, 'chat', 'Save and start planning');
  for (const field of ['minutes', 'meals']) {
    root.querySelector('#' + field).addEventListener('change', event => {
      draft[field] = Number(event.target.value);
      dirty = true;
    });
  }
  root.querySelector('#cap').addEventListener('input', (event) => {
    draft.cap = Math.round(Number(event.target.value) * 100) || 0;
    dirty = true;
  });
  root.querySelector('#where')?.addEventListener('change', (event) => setDemo({ store: event.target.value }));
}

// ---- 5 and 6: connect the store ------------------------------------------------------

function connect(view, shell) {
  const tick = '<svg class="mark" aria-hidden="true" viewBox="0 0 24 24"><path d="M5 12l5 5 9-10"/></svg>';
  const cross = '<svg class="mark" aria-hidden="true" viewBox="0 0 24 24"><path d="M6 6l12 12M18 6L6 18"/></svg>';
  frame(view, shell, 5, 'Connect your Instacart', 'So the first shop can go all the way to your door.', `
    <ol class="card numbered">
      <li><b>Sign in to Instacart</b><span class="small">In a secure browser window. You type the password there, never in this app.</span></li>
      <li><b>Check the delivery address</b><span class="small">Sous delivers to the address on the account.</span></li>
      <li><b>Add a card with a limit</b><span class="small">A virtual card capped near your order cap is the safest.</span></li>
    </ol>
    <div class="card">
      <span class="label">What Sous can and can't do</span>
      <ul class="can">
        <li>${tick}<span>Fill the cart, read prices, check the order</span></li>
        <li class="no">${cross}<span>See or store your password</span></li>
        <li class="no">${cross}<span>Order without your tap</span></li>
        <li class="no">${cross}<span>Spend past the cap</span></li>
      </ul>
    </div>`);
  shell.dock.replaceChildren(html`<div class="row cook-nav"><a class="button" href="#/chat">Not now</a><a class="button primary grow" href="#/welcome/6">Sign in to Instacart</a></div>`);
}

// Where the connection stands, and the button that starts the real sign-in (ui/connect.py).
function connected(view, shell, config, redraw) {
  const store = config.live.stores.find((s) => s.includes('instacart')) || config.live.stores[0];
  const done = '<div class="row cook-nav"><a class="button primary grow" href="#/chat">Plan my first week</a></div>';
  if (config.instacart) { location.hash = '#/instacart'; return null; }  // real shopping lives on its own screen
  if (config.mode === 'vercel') {
    frame(view, shell, 6, 'Demo store only', 'This hosted version never opens a real store.', `
      <div class="card"><p>To shop at your own Instacart, run Sous on your computer. Everything else here works the same.</p></div>`);
    shell.dock.replaceChildren(html`${done}`);
    return null;
  }
  let stopped = false;
  let timer = null;
  const show = (link) => {
    if (stopped) return;
    view.replaceChildren();
    const state = link.state;
    if (state === 'opening' || state === 'waiting' || state === 'finishing') {
      frame(view, shell, 6, state === 'finishing' ? 'Signed in. Finishing up' : 'Sign in to Instacart', 'Use your private Notte browser to connect your store.', `
        <ol class="card numbered">
          <li><b>Sign in</b><span class="small">In that window. Sous can't see what you type.</span></li>
          <li><b>Set your delivery address</b></li>
          <li><b>Add a payment card</b><span class="small">A virtual card with a limit near ${money(config.cap_cents)} is the safest.</span></li>
        </ol>
        ${link.viewer_url ? `<a class="button" href="${esc(link.viewer_url)}" target="_blank" rel="noopener noreferrer">Open my private browser</a>` : ''}
        <div class="notice">${state === 'opening' ? 'Opening the browser…' : state === 'finishing' ? `Saw your account${link.address ? ` (${esc(link.address)})` : ''}. Closing the window in a few seconds.` : 'Waiting for you to sign in. This checks every 15 seconds, for up to 12 minutes.'}</div>`);
      shell.dock.replaceChildren(html`<div class="row cook-nav"><button class="button grow" id="cancel">Cancel</button></div>`);
      shell.dock.querySelector('#cancel').addEventListener('click', () => api.cancelStore().then(show));
      timer = setTimeout(() => api.store().then(show).catch(() => {}), 3000);
    } else if (link.signed_in) {
      if (store && link.state === 'connected') setDemo({ store });
      frame(view, shell, 6, "You're connected", `${(link.store || store || 'The store').replace(/-/g, ' ')} is connected to your Sous session.`, `
        <ul class="card can">
          <li><svg class="mark" aria-hidden="true" viewBox="0 0 24 24"><path d="M5 12l5 5 9-10"/></svg><span>Signed in${link.connected_at ? ` on ${esc(new Date(link.connected_at).toLocaleDateString())}` : ''}</span></li>
          ${link.address ? `<li><svg class="mark" aria-hidden="true" viewBox="0 0 24 24"><path d="M5 12l5 5 9-10"/></svg><span>Delivering to ${esc(link.address)}</span></li>` : ''}
        </ul>
        <div class="card lime">
          <span class="label">You stay in control</span>
          <p>Sous shows you the final cart and total every time. Nothing is ordered until you approve it, and never past ${money(config.cap_cents)}.</p>
        </div>
        <div class="notice">${demo.store === store ? 'Sous will shop here for real from the next plan.' : 'Sous is still set to the demo store. Change "Where Sous shops" on the previous screen to shop here.'}
          If the account has no payment card, Sous stops at the last page and tells you.</div>
        ${link.connected_at ? '<button class="button" id="disconnect">Disconnect this account</button>' : ''}`);
      view.querySelector('#disconnect')?.addEventListener('click', () => api.disconnectStore().then(() => { setDemo({ store: 'fixture' }); return api.store(); }).then(show));
      shell.dock.replaceChildren(html`${done}`);
    } else {
      frame(view, shell, 6, 'Not connected yet', link.ready
        ? 'Sous opens Instacart in a secure browser window. You sign in there yourself.'
        : 'Connecting a real store needs a Notte key on the computer running Sous.', `
        ${link.state === 'failed' ? `<div class="notice"><b>That didn't work.</b> ${esc(link.error || '')}</div>` : ''}
        ${link.ready ? `<button class="button primary" id="open">Start private sign-in</button>` : `
        <div class="card">
          <span class="label">To turn this on</span>
          <p>Add <code>NOTTE_API_KEY</code> to the <code>.env</code> file next to Sous and start it again.</p>
        </div>`}
        <p class="small">Until then Sous plans meals and shops the demo store. Nothing real is ordered.</p>`);
      view.querySelector('#open')?.addEventListener('click', (event) => {
        event.target.disabled = true;
        api.connectStore(store).then(show).catch((error) => show({ ...link, state: 'failed', error: error.message }));
      });
      shell.dock.replaceChildren(html`${done}`);
    }
  };
  api.store().then(show).catch((error) => show({ state: 'failed', error: error.message, ready: config.live.ready, signed_in: config.live.signed_in }));
  return () => { stopped = true; clearTimeout(timer); };
}

export function render(view, shell) {
  const step = Math.min(Math.max(Number(location.hash.split('/')[2]) || 1, 1), 6);
  let left = false;
  let stop = null;
  Promise.all([api.config(), draft ? null : api.household(demo.scenario)]).then(([config, data]) => {
    if (left) return;
    if (data) load(data);
    const draw = () => {
      view.replaceChildren();
      if (step === 1) who(view, shell, draw);
      else if (step === 2) cant(view, shell);
      else if (step === 3) likes(view, shell);
      else if (step === 4) limits(view, shell, config);
      else if (config.instacart) shell.go('instacart');
      else if (step === 5) connect(view, shell);
      else stop = connected(view, shell, config, draw);
    };
    draw();
  }).catch((error) => {
    if (left) return;
    shell.setStatus('Offline');
    view.append(html`<div class="empty"><div class="notice">Can't reach the agent: ${esc(error.message)}</div></div>`);
  });
  return () => { left = true; if (stop) stop(); if (!dirty) draft = null; };  // unsaved edits survive moving between steps
}
