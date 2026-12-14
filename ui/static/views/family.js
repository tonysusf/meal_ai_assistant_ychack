// #21. Read-only profiles at #/family and #/family/<synthetic id>.
import { api, esc, html, money } from '../api.js';

import { demo } from '../demo.js';
import { character, characterOf, tint } from '../characters.js';

export const title = 'Who we feed';

function portrait(person, index = 0) {
  return html`${character(characterOf(person, index), 96)}`;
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

function overview(view, shell, { household, cap_cents, saved, meals_per_week: meals, max_cook_minutes: minutes }) {
  if (!saved) {  // a new household: nobody is filled in for them
    shell.setStatus('Nobody yet');
    view.append(html`<div class="empty"><div class="card">
      <h2 class="display">Who are we feeding?</h2>
      <p>Add the people and pets in your household, what each can’t eat, and what they like. Sous plans around them.</p>
      <a class="button primary" href="#/welcome/1">Add your household</a>
    </div></div>`);
    return;
  }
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
  for (const [i, p] of people.entries()) {
    const link = document.createElement('a');
    link.href = '#/family/' + encodeURIComponent(p.id);
    link.className = 'card family-member' + (p.is_pet ? ' pet' : '');
    const never = restrictions(p);
    const headline = never.length ? 'No ' + never.join(' or ') + ', ever' :
      p.nutrition_goals?.[0] || (p.likes?.length ? 'Loves ' + p.likes[0] : '');
    link.append(portrait(p, i), html`<div class="stack">
      <h2 class="display">${esc(name(p))}</h2>
      <p class="small">${esc(p.about)}</p>
    </div>`);
    if (headline) link.append(html`<span class="tag">${esc(headline)}</span>`);
    grid.append(link);
  }
  const house = [
    `${meals} ${meals === 1 ? 'meal' : 'meals'} per week`,
    `Up to ${minutes === 60 ? '1 hour' : minutes + ' min'} per meal`,
    money(cap_cents) + ' order cap', ...rules.map(r => 'No ' + r),
  ];
  if (household.dinner_time) house.push('Dinner at ' + household.dinner_time);
  if (typeof household.store_brand_ok === 'boolean') {
    house.push(household.store_brand_ok ? 'Store brands OK' : 'No store brands');
  }
  const card = document.createElement('section');
  card.className = 'card outlined';
  card.append(html`<h2 class="display">House rules</h2>`, chips(house),
    html`<a class="button" href="#/welcome/4">Edit meals, cooking time and budget</a>`);
  view.append(grid, card, html`<a class="button primary family-add" href="#/welcome/1">Edit household: people, rules, budget</a>`);
}

function detail(view, shell, p, index = 0) {
  shell.setTitle('Family');
  shell.setStatus('Profile');
  const header = document.createElement('div');
  header.className = 'family-hero';
  header.append(html`<a href="#/family">‹ Family</a>`, portrait(p, index),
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
    if (person) detail(view, shell, person, data.household.people.indexOf(person));
    else shell.go('family');
  }).catch(() => {
    if (!left) view.replaceChildren(html`<p role="alert">Couldn’t load the household.</p>
      <a class="button" href="#/family">Back to Family</a>`);
  });
  return () => { left = true; };
}
