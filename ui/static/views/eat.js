// Eat tab: the meals from the last order, cook along, and how it was. Issue #22.
//   #/eat                    the meals
//   #/eat/cook/<meal>/<n>    one step at a time
//   #/eat/rate/<meal>        each person's rating, leftovers, make again
import { library } from './library.js';
import { api, html, esc } from '../api.js';

export const title = "This week's food";
export const status = '';

const RATINGS = [['loved', 'Loved'], ['liked', 'Liked'], ['okay', 'Okay'], ['skip', 'Skip']];
const RATED = { loved: 'loved it', liked: 'liked it', okay: 'thought it was okay', skip: 'said skip', didnt_try: "didn't try it" };
const LEFTOVERS = [['none', 'None'], ['some', 'Some'], ['lots', 'Lots']];

// Kept while the app is open: when cooking began, and each step's timer.
const began = {};
const timers = {};
let saved = null;  // what the last save recorded, shown once on the list

const label = (id) => id.replace(/[-_]/g, ' ').replace(/^./, (c) => c.toUpperCase());
const clock = (seconds) => `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, '0')}`;
const sentence = (text) => text.replace(/^./, (c) => c.toUpperCase());

function summary(record, people) {
  const parts = Object.entries(record.ratings).map(([id, rating]) => `${people[id] || id} ${RATED[rating]}`);
  if (record.leftovers !== 'none') parts.push(`${record.leftovers} leftovers`);
  if (record.again === true) parts.push('make it again');
  if (record.again === false) parts.push('not again soon');
  if (record.actual_minutes) parts.push(`took ${record.actual_minutes} min (planned ${record.planned_minutes})`);
  return parts.length ? sentence(parts.join(', ')) : 'Cooked';
}

async function latest() {
  const { runs } = await api.runs();
  const ordered = runs.find((r) => r.result === 'ordered');
  return ordered ? api.meals(ordered.id) : null;
}

// ---- the meals ----------------------------------------------------------------

function list(view, shell, eat) {
  if (!eat || !eat.meals.length) {
    shell.setStatus('Nothing ordered yet');
    view.append(html`
      <div class="empty">
        <div class="card">
          <h2 class="display">Nothing to cook yet</h2>
          <p>Once a week is planned and ordered, every meal shows here, with the steps to cook it.</p>
          <a class="button primary" href="#/chat">Plan this week</a>
          <a class="button" href="#/eat/library">Browse free recipes</a>
        </div>
      </div>`);
    return;
  }
  const left = eat.meals.filter((m) => !m.cooked);
  shell.setStatus(left.length ? `${left.length} of ${eat.meals.length} still to cook` : 'All cooked and rated');
  const next = left[0];
  const rows = eat.meals.map((meal) => {
    const who = meal.eaters.map((id) => eat.people[id] || id).join(', ');
    const state = meal.cooked ? ' · cooked' : meal === next ? ' · up next' : '';
    return `
      <li class="card eat-row ${meal === next ? 'orchid' : ''}">
        <div class="stack tight">
          <span class="label">${esc(label(meal.meal_id))}${state}</span>
          <b class="dish">${esc(meal.name)}</b>
          <span class="small">${meal.cooked ? esc(summary(meal.cooked, eat.people)) : `${esc(meal.prep_minutes)} min · for ${esc(who)}`}</span>
        </div>
        ${meal.cooked ? '' : `<a class="button ${meal === next ? 'primary' : ''}" href="#/eat/cook/${esc(meal.meal_id)}/1">Cook</a>`}
      </li>`;
  });
  view.append(html`
    <div class="eat">
      ${saved ? `<div class="notice"><b>Saved.</b> ${esc(saved)}</div>` : ''}
      <ul class="eat-list">${rows.join('')}</ul>
      <a class="button" href="#/chat">Want something else? Ask Sous</a>
      <a class="button" href="#/eat/library">Browse free recipes</a>
    </div>`);
  saved = null;
}

// ---- cook along: one step per screen ---------------------------------------------

function cook(view, shell, eat, meal, number) {
  const index = Math.min(Math.max(number, 1), meal.steps.length) - 1;
  const step = meal.steps[index];
  const last = index === meal.steps.length - 1;
  began[meal.meal_id] ??= Date.now();
  shell.setTitle(meal.name);
  shell.setStatus(`Step ${index + 1} of ${meal.steps.length}`);
  shell.setBack('eat');
  shell.setBare(true);

  const key = `${eat.run}:${meal.meal_id}:${index}`;
  const total = (step.minutes || 0) * 60;
  const timer = timers[key] ??= { left: total, endsAt: null };
  view.append(html`
    <div class="cook">
      <div class="progress" role="img" aria-label="Step ${index + 1} of ${meal.steps.length}">
        ${meal.steps.map((_, i) => `<span class="${i <= index ? 'done' : ''}"></span>`).join('')}
      </div>
      <div class="stack cook-step">
        <h2 class="display big">${esc(step.title)}</h2>
        <p class="instruction">${esc(step.text)}</p>
      </div>
      ${total ? `
        <div class="card timer">
          <span class="time" id="time" aria-live="off">${clock(timer.left)}</span>
          <span class="small" id="time-note">${esc(step.minutes)} ${step.minutes === 1 ? 'minute' : 'minutes'}</span>
          <button class="button accent" id="timer">Start</button>
        </div>` : ''}
    </div>`);
  shell.dock.replaceChildren(html`
    <div class="row cook-nav">
      ${index ? `<a class="button" href="#/eat/cook/${esc(meal.meal_id)}/${index}">Back</a>` : ''}
      <a class="button primary grow" href="#/eat/${last ? `rate/${esc(meal.meal_id)}` : `cook/${esc(meal.meal_id)}/${index + 2}`}">${last ? 'Done. How was it?' : 'Next step'}</a>
    </div>`);

  if (!total) return null;
  const time = view.querySelector('#time');
  const note = view.querySelector('#time-note');
  const button = view.querySelector('#timer');
  const paint = () => {
    if (timer.endsAt) timer.left = Math.max(0, Math.round((timer.endsAt - Date.now()) / 1000));
    if (timer.left === 0) timer.endsAt = null;
    time.textContent = clock(timer.left);
    note.textContent = timer.left === 0 ? "Time's up" : `${step.minutes} ${step.minutes === 1 ? 'minute' : 'minutes'}`;
    button.textContent = timer.endsAt ? 'Pause' : timer.left === 0 ? 'Again' : timer.left < total ? 'Resume' : 'Start';
  };
  button.addEventListener('click', () => {
    if (timer.endsAt) { paint(); timer.endsAt = null; }
    else { if (timer.left === 0) timer.left = total; timer.endsAt = Date.now() + timer.left * 1000; }
    paint();
  });
  paint();
  const tick = setInterval(paint, 500);
  return () => clearInterval(tick);
}

// ---- how was it? ---------------------------------------------------------------------

function rate(view, shell, eat, meal) {
  shell.setTitle('How was it?');
  shell.setStatus(meal.name);
  shell.setBack('eat');
  const answers = { ratings: {}, leftovers: 'none', again: null };
  const minutes = began[meal.meal_id] ? Math.round((Date.now() - began[meal.meal_id]) / 60000) : 0;

  const people = meal.eaters.map((id) => `
    <div class="card rate" data-person="${esc(id)}">
      <b>${esc(eat.people[id] || id)}</b>
      <div class="row wrap">
        ${RATINGS.map(([value, text]) => `<button class="chip" data-rating="${value}" aria-pressed="false">${text}</button>`).join('')}
        <button class="chip quiet" data-rating="didnt_try" aria-pressed="false">Didn't try</button>
      </div>
    </div>`);
  view.append(html`
    <div class="eat">
      ${people.join('')}
      <div class="card">
        <b>Leftovers</b>
        <div class="row wrap" id="leftovers">${LEFTOVERS.map(([value, text]) => `<button class="chip" data-leftovers="${value}" aria-pressed="${value === 'none'}">${text}</button>`).join('')}</div>
        <b>Make it again?</b>
        <div class="row wrap" id="again">
          <button class="chip" data-again="yes" aria-pressed="false">Yes</button>
          <button class="chip" data-again="no" aria-pressed="false">Not soon</button>
        </div>
        <label class="stack tight small" for="note">Anything else (optional)
          <input id="note" class="field" type="text" maxlength="500" placeholder="More sauce next time…">
        </label>
      </div>
      <div class="card lime">
        <span class="label">Sous will remember</span>
        <ul class="remember" id="remember"></ul>
      </div>
      <div class="notice" id="problem" hidden></div>
    </div>`);
  shell.dock.replaceChildren(html`<div class="row cook-nav"><button class="button primary grow" id="save">Save</button></div>`);

  const remember = () => {
    const lines = [`${meal.name} was cooked`];
    for (const [id, rating] of Object.entries(answers.ratings)) lines.push(`${eat.people[id] || id} ${RATED[rating]}`);
    if (answers.leftovers !== 'none') lines.push(`${sentence(answers.leftovers)} leftovers`);
    if (answers.again === true) lines.push('Make it again');
    if (answers.again === false) lines.push('Not again soon');
    if (minutes) lines.push(`It took ${minutes} min, planned ${meal.prep_minutes}`);
    if (Object.values(answers.ratings).includes('skip')) lines.push(`${meal.name} becomes my last choice when I plan next week`);
    view.querySelector('#remember').innerHTML = lines.map((line) => `<li>${esc(line)}</li>`).join('');
  };
  const press = (group, chosen) => {
    for (const chip of group.querySelectorAll('.chip')) chip.setAttribute('aria-pressed', String(chip === chosen));
  };
  view.addEventListener('click', (event) => {
    const chip = event.target.closest('.chip');
    if (!chip) return;
    if (chip.dataset.rating) {
      const card = chip.closest('[data-person]');
      const again = answers.ratings[card.dataset.person] === chip.dataset.rating;  // tap again to clear
      if (again) delete answers.ratings[card.dataset.person];
      else answers.ratings[card.dataset.person] = chip.dataset.rating;
      press(card, again ? null : chip);
    } else if (chip.dataset.leftovers) {
      answers.leftovers = chip.dataset.leftovers;
      press(chip.parentElement, chip);
    } else if (chip.dataset.again) {
      const value = chip.dataset.again === 'yes';
      answers.again = answers.again === value ? null : value;
      press(chip.parentElement, answers.again === null ? null : chip);
    }
    remember();
  });
  shell.dock.querySelector('#save').addEventListener('click', async (event) => {
    event.target.disabled = true;
    try {
      const body = { ...answers, note: view.querySelector('#note').value };
      if (minutes) body.minutes = minutes;
      const { cooked } = await api.cooked(eat.run, meal.meal_id, body);
      delete began[meal.meal_id];
      saved = summary(cooked, eat.people) + (Object.values(cooked.ratings).includes('skip')
        ? `. ${meal.name} is now my last choice for next week.` : '.');
      shell.go('eat');
    } catch (error) {
      event.target.disabled = false;
      const problem = view.querySelector('#problem');
      problem.hidden = false;
      problem.textContent = `Couldn't save: ${error.message}`;
    }
  });
  remember();
}

export function render(view, shell) {
  const [, screen, mealId, number] = location.hash.replace(/^#\/?/, '').split('/');
  if (screen === 'library') return library(view, shell);
  let left = false;
  let cleanup = null;
  latest().then((eat) => {
    if (left) return;
    const meal = eat?.meals.find((m) => m.meal_id === mealId);
    if (!screen) list(view, shell, eat);
    else if (!meal || meal.cooked) shell.go('eat');
    else if (screen === 'cook') cleanup = cook(view, shell, eat, meal, Number(number) || 1);
    else if (screen === 'rate') rate(view, shell, eat, meal);
    else shell.go('eat');
  }).catch((error) => {
    if (left) return;
    shell.setStatus('Offline');
    view.append(html`<div class="empty"><div class="notice">Can't reach the agent: ${esc(error.message)}</div></div>`);
  });
  return () => { left = true; if (cleanup) cleanup(); };
}
