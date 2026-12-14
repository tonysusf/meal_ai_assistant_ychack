// Browse external recipe citations. These do not pass through the cart or planner.
import { html } from '../api.js';

const sources = new Map([
  ['myplate.food', 'MyPlate.food'],
  ['publicdomainrecipes.com', 'Public Domain Recipes'],
]);
const normalize = text => text.normalize('NFD').replace(/\p{M}/gu, '').toLowerCase();
const pageSize = 20;

export function library(view, shell) {
  shell.setTitle('Recipe library');
  shell.setBack('eat');
  shell.setStatus('Free recipes from two collections');
  view.append(html`
    <section class="card stack">
      <label class="stack"><b>Find a recipe</b>
        <input type="search" class="field" placeholder="Try chicken, pasta or lentils">
      </label>
      <label class="stack"><span class="label">Source</span>
        <select class="select"><option value="">All sources</option></select>
      </label>
      <p class="small">Open a recipe on its source site. These ideas aren’t checked against your family rules or added to your cart.</p>
    </section>
    <p role="status" class="small">Loading recipes…</p>
    <ul class="eat-list"></ul>
    <button class="button" hidden>Show more recipes</button>`);
  const input = view.querySelector('input');
  const filter = view.querySelector('select');
  const status = view.querySelector('[role="status"]');
  const list = view.querySelector('ul');
  const more = view.querySelector('button');
  for (const [host, label] of sources) filter.add(new Option(label, host));
  const controller = new AbortController();
  let matches = [];

  function appendPage() {
    const start = list.childElementCount;
    for (const recipe of matches.slice(start, start + pageSize)) {
      const item = document.createElement('li');
      item.append(html`<a class="card eat-row" target="_blank" rel="noopener noreferrer">
        <span class="stack tight"><b class="dish"></b><span class="small"></span></span>
        <span aria-hidden="true">↗</span></a>`);
      const link = item.querySelector('a');
      link.href = recipe.url;
      link.querySelector('b').textContent = recipe.name;
      link.querySelector('.small').textContent = sources.get(recipe.host) + ' · Opens in a new tab';
      list.append(item);
    }
    more.hidden = list.childElementCount >= matches.length;
    status.textContent = matches.length
      ? `Showing ${list.childElementCount} of ${matches.length.toLocaleString()} ${matches.length === 1 ? 'recipe' : 'recipes'}`
      : 'No matches. Try a shorter name or choose all sources.';
  }

  fetch('/views/recipes.json', { signal: controller.signal }).then(response => {
    if (!response.ok) throw new Error('Recipe index unavailable');
    return response.json();
  }).then(rows => {
    const recipes = rows.map(({ name, url }) => {
      const { protocol, host } = new URL(url);
      if (protocol !== 'https:' || !sources.has(host)) throw new Error('Unknown recipe source');
      return { name, url, host, title: normalize(name) };
    });
    function search() {
      const words = normalize(input.value.trim()).split(/\s+/);
      matches = recipes.filter(r => (!filter.value || r.host === filter.value)
        && words.every(word => r.title.includes(word)));
      list.replaceChildren();
      appendPage();
    }
    input.addEventListener('input', search);
    filter.addEventListener('change', search);
    more.addEventListener('click', appendPage);
    search();
  }).catch(error => {
    if (error.name !== 'AbortError') status.textContent = 'Couldn’t load recipes. Reopen the library to try again.';
  });
  return () => controller.abort();
}
