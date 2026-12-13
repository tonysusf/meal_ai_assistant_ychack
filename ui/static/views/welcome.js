// Onboarding: set up the household in four steps, then connect the store. Issue #32, level 1.
//   #/welcome/1..4   who, can't eat, likes, budget and limits
//   #/welcome/5..6   connect Instacart, and where that stands
// Level 1 is a walk-through of the demo household: nothing typed here is saved yet, and the
// last setup screen says so.
import { api, html, esc, money } from '../api.js';

export const title = 'Set up';
export const status = '';
export const tab = 'chat';

const STEPS = 4;
const COLOURS = ['var(--lime)', 'var(--orchid)', 'var(--sky)', 'var(--lilac)'];
const CANT = [['peanut', 'Peanuts'], ['dairy', 'Dairy'], ['other', 'Other']];
const words = (list) => list.map((w) => w.replace(/_/g, ' ')).join(', ');

// What has been typed or tapped during this walk-through. Not saved anywhere.
let draft = null;

function start(config) {
  draft ??= {
    people: config.household.people.map((p) => ({
      id: p.id, name: p.name || p.id.toUpperCase(), kind: 'Adult',
      cant: (p.strict_restrictions || []).map((r) => (CANT.some(([id]) => id === r) ? r : 'other')),
      likes: [p.likes?.length ? `Likes ${words(p.likes)}` : '', p.dislikes?.length ? `not keen on ${words(p.dislikes)}` : '',
              p.nutrition_goals?.length ? `goal: ${words(p.nutrition_goals)}` : ''].filter(Boolean).join(', '),
    })),
  };
  return draft;
}

// A flat character: one shape, two dot eyes, a smile, on a colour block.
function face(index, pet) {
  return `<span class="face" style="background:${COLOURS[index % COLOURS.length]}" aria-hidden="true">
    <svg viewBox="0 0 40 40">${pet
      ? '<path d="M9 12l5 6h12l5-6v14a9 9 0 0 1-9 9h-4a9 9 0 0 1-9-9z"/>'
      : '<path d="M20 7c8 0 13 6 13 14s-5 13-13 13S7 29 7 21 12 7 20 7z"/>'}
      <circle class="eye" cx="15.5" cy="20" r="1.8"/><circle class="eye" cx="24.5" cy="20" r="1.8"/><path class="mouth" d="M15 26c3 3 7 3 10 0"/></svg></span>`;
}

function frame(view, shell, step, heading, line, body) {
  shell.setStatus(step <= STEPS ? `${step} of ${STEPS}` : 'Connect your store');
  shell.setBack(step === 1 ? 'settings' : `welcome/${step - 1}`);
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
    </div>`);
  return view.querySelector('.welcome');  // listeners go here, so a redraw drops them
}

function nav(shell, buttons) {
  shell.dock.replaceChildren(html`<div class="row cook-nav">${buttons}</div>`);
}

// ---- 1: who ------------------------------------------------------------------------

function who(view, shell, state, redraw) {
  const root = frame(view, shell, 1, 'Who are we feeding?', 'First names are enough. Pets count.', `
    <ul class="eat-list">
      ${state.people.map((p, i) => `
        <li class="card person-row">
          ${face(i, p.kind === 'Dog')}
          <label class="visually-hidden" for="name-${i}">Name</label>
          <input class="field" id="name-${i}" data-name="${i}" type="text" value="${esc(p.name)}" placeholder="${p.kind === 'Dog' ? "Pet's name" : 'First name'}" autocomplete="off">
          <span class="tag">${esc(p.kind)}</span>
        </li>`).join('')}
    </ul>
    <div class="row">
      <button class="button dashed grow" data-add="Adult">Add a person</button>
      <button class="button dashed grow" data-add="Dog">Add a pet</button>
    </div>`);
  nav(shell, '<a class="button primary grow" href="#/welcome/2">Next</a>');
  root.addEventListener('input', (event) => {
    if (event.target.dataset.name) state.people[Number(event.target.dataset.name)].name = event.target.value;
  });
  root.addEventListener('click', (event) => {
    const add = event.target.closest('[data-add]');
    if (!add) return;
    state.people.push({ id: `new-${state.people.length + 1}`, name: '', kind: add.dataset.add, cant: [], likes: '' });
    redraw();
  });
}

// ---- 2: can't eat ------------------------------------------------------------------

function cant(view, shell, state) {
  const eaters = state.people.map((p, i) => [p, i]).filter(([p]) => p.kind !== 'Dog');
  const root = frame(view, shell, 2, "Anything they can't eat?", 'These are hard rules. Sous never buys or cooks around them.', eaters.map(([p, i]) => `
    <div class="card" data-person="${i}">
      <div class="row">${face(i)}<b>${esc(p.name || 'New person')}</b></div>
      <div class="row wrap">
        <button class="chip" data-cant="none" aria-pressed="${!p.cant.length}">None</button>
        ${CANT.map(([id, text]) => `<button class="chip" data-cant="${id}" aria-pressed="${p.cant.includes(id)}">${text}</button>`).join('')}
      </div>
    </div>`).join(''));
  nav(shell, '<a class="button primary grow" href="#/welcome/3">Next</a>');
  root.addEventListener('click', (event) => {
    const chip = event.target.closest('[data-cant]');
    if (!chip) return;
    const card = chip.closest('[data-person]');
    const person = state.people[Number(card.dataset.person)];
    const value = chip.dataset.cant;
    if (value === 'none') person.cant = [];
    else person.cant = person.cant.includes(value) ? person.cant.filter((c) => c !== value) : [...person.cant, value];
    for (const c of card.querySelectorAll('[data-cant]')) {
      c.setAttribute('aria-pressed', String(c.dataset.cant === 'none' ? !person.cant.length : person.cant.includes(c.dataset.cant)));
    }
  });
}

// ---- 3: likes ----------------------------------------------------------------------

function likes(view, shell, state) {
  const root = frame(view, shell, 3, 'Likes, dislikes, goals', 'In their own words. Skip it if you like: Sous learns from what gets eaten.', state.people.map((p, i) => `
    <div class="card">
      <label class="row" for="likes-${i}">${face(i, p.kind === 'Dog')}<b>${esc(p.name || (p.kind === 'Dog' ? 'New pet' : 'New person'))}</b></label>
      <input class="field" id="likes-${i}" data-likes="${i}" type="text" value="${esc(p.likes)}" placeholder="${p.kind === 'Dog' ? 'Brand, size of bag…' : 'Loves pasta, off fish for now, more protein…'}" autocomplete="off">
    </div>`).join(''));
  nav(shell, '<a class="button" href="#/welcome/4">Skip</a><a class="button primary grow" href="#/welcome/4">Next</a>');
  root.addEventListener('input', (event) => {
    if (event.target.dataset.likes) state.people[Number(event.target.dataset.likes)].likes = event.target.value;
  });
}

// ---- 4: budget and limits -----------------------------------------------------------

function limits(view, shell, config) {
  const store = config.live.stores[0]?.replace(/-/g, ' ').replace(/\binstacart (\w+)/, (_, s) => `${s[0].toUpperCase()}${s.slice(1)} on Instacart`) || 'Demo store';
  frame(view, shell, 4, 'Budget and limits', 'Sous stops at the cap. It never raises it for you.', `
    <div class="card lime">
      <div class="setting"><span><b>Hard cap per order</b><span class="small">Items, fees, tax and tip, all in</span></span><b>${money(config.cap_cents)}</b></div>
      <div class="setting"><span><b>Ask me before every order</b><span class="small">This can't be turned off</span></span><b>Always</b></div>
    </div>
    <div class="card">
      <span class="label">Where</span>
      <div class="setting"><span><b>${esc(store)}</b><span class="small">Delivery</span></span></div>
    </div>
    <div class="card">
      <span class="label">What's in the pantry?</span>
      <div class="row wrap">
        <button class="chip" aria-pressed="true">Skip, ask me when it matters</button>
      </div>
      <p class="small">Sous asks only when a plan depends on something it isn't sure you have.</p>
    </div>
    <div class="notice">This walk-through shows the demo household. What you change here isn't saved yet.</div>`);
  nav(shell, '<a class="button primary grow" href="#/welcome/5">Next: connect Instacart</a>');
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
  nav(shell, '<a class="button" href="#/chat">Not now</a><a class="button primary grow" href="#/welcome/6">Sign in to Instacart</a>');
}

function connected(view, shell, config) {
  if (config.live.signed_in) {
    frame(view, shell, 6, "You're connected", 'A store account is signed in on this computer.', `
      <div class="card lime">
        <span class="label">You stay in control</span>
        <p>Sous shows you the final cart and total every time. Nothing is ordered until you approve it, and never past ${money(config.cap_cents)}.</p>
      </div>
      <div class="notice">Before the first real order, check the account has a delivery address and a payment card. Sous stops at the last page if either is missing.</div>`);
  } else {
    frame(view, shell, 6, 'Not connected yet', "Signing in happens on the computer that runs Sous, in a browser window it opens for you.", `
      <div class="card">
        <span class="label">To connect</span>
        <p>Run this, then sign in to Instacart in the window that opens:</p>
        <code class="command">uv run main.py login</code>
        <p class="small">Signing in from this screen comes later. Until then Sous plans meals and shops the demo store.</p>
      </div>`);
  }
  nav(shell, '<a class="button primary grow" href="#/chat">Plan my first week</a>');
}

export function render(view, shell) {
  const step = Math.min(Math.max(Number(location.hash.split('/')[2]) || 1, 1), 6);
  let left = false;
  api.config().then((config) => {
    if (left) return;
    const state = start(config);
    const draw = () => {
      view.replaceChildren();
      if (step === 1) who(view, shell, state, draw);
      else if (step === 2) cant(view, shell, state);
      else if (step === 3) likes(view, shell, state);
      else if (step === 4) limits(view, shell, config);
      else if (step === 5) connect(view, shell);
      else connected(view, shell, config);
    };
    draw();
  }).catch((error) => {
    if (left) return;
    shell.setStatus('Offline');
    view.append(html`<div class="empty"><div class="notice">Can't reach the agent: ${esc(error.message)}</div></div>`);
  });
  return () => { left = true; };
}
