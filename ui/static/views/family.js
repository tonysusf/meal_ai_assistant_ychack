// #21. Read-only profiles at #/family and #/family/<synthetic id>.
import { api, esc, html, money } from '../api.js';

import { demo } from '../demo.js';

export const title = 'Who we feed';

function portrait(person) {
  const pear = person.produce === 'pear';
  return html`
    <svg aria-hidden="true" width="96" height="104" viewBox="0 0 96 104"
         stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" stroke-width="2.5">
      <ellipse cx="48" cy="91" rx="27" ry="4" opacity=".13" stroke="none"/>
      <path d="M37 76l-3 14h-7m32-14 3 14h7" fill="none"/>
      <g ${pear ? '' : 'hidden'}>
        <path d="M46 27q1-10 9-16" fill="none"/>
        <path d="M48 21Q33 23 32 9Q46 8 48 21" fill="#64B269"/>
        <path d="M33 34C37 18 59 18 63 34S80 53 78 68C75 91 21 91 18 68C16 53 29 50 33 34Z" fill="var(--lime)"/>
      </g>
      <g ${pear ? 'hidden' : ''}>
        <path d="M48 31C4 18 1 88 48 83C95 88 92 18 48 31Z" fill="#FF795F"/>
        <path d="M47 30Q41 19 29 20L40 30L29 37L47 34L59 41L55 32L69 24L52 27L54 16Z" fill="var(--lime)"/>
      </g>
      <path d="M37 51v4m22-4v4" stroke-width="4"/>
      <path d="M43 59q5 7 10 0M25 54l-4 5m50-5 4 5" fill="none"/>
    </svg>`;
}

const name = p => [p.name || p.id, p.age].filter(v => v != null).join(', ');
const restrictions = p => (p.strict_restrictions || []).map(r => r === 'peanut' ? 'peanuts' : r);
const color = p => p.is_pet ? 'pet' : p.produce === 'pear' ? 'lilac' : 'sky';

function chips(values, outlined = false) {
  const row = document.createElement('div');
  row.className = 'row wrap family-chips' + (outlined ? ' outlined' : '');
  for (const value of values) row.append(html`<span class="tag">${esc(value)}</span>`);
  return row;
}

function overview(view, shell, { household, cap_cents }) {
  const { people } = household;
  const pets = people.filter(p => p.is_pet).length;
  const count = people.length - pets;
  const rules = [...new Set(people.flatMap(restrictions))];
  shell.setStatus([
    count === 1 ? '1 person' : count + ' people',
    pets && (pets === 1 ? '1 pet' : pets + ' pets'),
    rules.length === 1 ? '1 strict rule' : rules.length + ' strict rules',
  ].filter(Boolean).join(' · '));

  const grid = document.createElement('div');
  grid.className = 'family-grid';
  for (const p of people) {
    const link = document.createElement('a');
    link.href = '#/family/' + encodeURIComponent(p.id);
    link.className = 'card family-member ' + color(p);
    const never = restrictions(p);
    const headline = never.length ? 'No ' + never.join(' or ') + ', ever' :
      p.nutrition_goals?.[0] || (p.likes?.length ? 'Loves ' + p.likes[0] : '');
    link.append(portrait(p), html`<div class="stack">
      <h2 class="display">${esc(name(p))}</h2>
      <p class="small">${esc(p.about)}</p>
    </div>`);
    if (headline) link.append(html`<span class="tag">${esc(headline)}</span>`);
    grid.append(link);
  }
  const house = [money(cap_cents) + ' order cap', ...rules.map(r => 'No ' + r)];
  if (household.dinner_time) house.push('Dinner at ' + household.dinner_time);
  if (typeof household.store_brand_ok === 'boolean') {
    house.push(household.store_brand_ok ? 'Store brands OK' : 'No store brands');
  }
  const card = document.createElement('section');
  card.className = 'card outlined';
  card.append(html`<h2 class="display">House rules</h2>`, chips(house));
  view.append(grid, card, html`<a class="button primary family-add" href="#/welcome/1">Edit household: people, rules, budget</a>`);
}

function detail(view, shell, p) {
  shell.setTitle('Family');
  shell.setStatus('Profile');
  const header = document.createElement('div');
  header.className = 'family-hero ' + color(p);
  header.append(html`<a href="#/family">‹ Family</a>`, portrait(p),
    html`<div class="stack"><h2 class="display big">${esc(name(p))}</h2><p>${esc(p.about)}</p></div>`);
  const never = restrictions(p);
  view.append(header, html`
    <section class="card lilac">
      <h3 class="row display">
        <svg aria-hidden="true" width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4">
          <rect x="5" y="10" width="14" height="11" rx="2"/><path d="M8 10V7a4 4 0 0 1 8 0v3"/>
        </svg>
        ${esc(never.length ? 'Never: ' + never.join(', ') : 'No strict restrictions listed')}
      </h3>
      <p>Feedback can never change strict rules.</p>
    </section>`);
  const preferences = document.createElement('section');
  preferences.className = 'card';
  for (const [label, values] of [
    ['Loves', p.likes], ["Won’t touch", p.dislikes],
    ['Health goals', p.nutrition_goals], ['Every week', p.weekly_staples],
  ]) {
    if (!values?.length) continue;
    preferences.append(html`<h3 class="label">${esc(label)}</h3>`, chips(values, values === p.dislikes));
  }
  if (preferences.childElementCount) view.append(preferences);
  if (p.learned?.length) {
    const learned = document.createElement('section');
    learned.className = 'card orchid';
    learned.append(html`<h3 class="display">What I’ve learned</h3>`);
    for (const entry of p.learned) {
      learned.append(html`<p class="row spread">${esc(entry.text)} <time>${esc(entry.date)}</time></p>`);
    }
    view.append(learned);
  }
  view.append(html`<a class="button primary" href="#/welcome/2">Edit rules and tastes</a>`,
    html`<a class="button" href="#/chat">Tell Sous about ${esc(p.name || p.id)}</a>`);
}

export function render(view, shell) {
  let left = false;
  const id = location.hash.split('/')[2];
  view.append(html`<p role="status">Loading family…</p>`);
  api.household(demo.scenario).then(data => {
    if (left) return;
    view.replaceChildren();
    if (!id) return overview(view, shell, data);
    const person = data.household.people.find(p => encodeURIComponent(p.id) === id);
    if (person) detail(view, shell, person);
    else shell.go('family');
  }).catch(() => {
    if (!left) view.replaceChildren(html`<p role="alert">Couldn’t load the household.</p>
      <a class="button" href="#/family">Back to Family</a>`);
  });
  return () => { left = true; };
}
