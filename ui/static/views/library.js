import { demo } from '../demo.js';
import { html, api, esc, money } from '../api.js';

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
      <p class="small">Choose a checked dinner or open the original recipe. Totals cover selected meals at the demo store, including fees. Review the full cart before ordering.</p>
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

  let checked = new Map();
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
      const dinner = checked.get(recipe.url);
      if (dinner) {
        item.className = 'card stack';
        link.className = 'eat-row';
        item.append(html`<p><b>${dinner.prep_minutes} min</b> · Adapted dinner</p>
          <p class="small">Pantry · ${esc(dinner.have.join(', ') || 'None')}</p>
          <p class="small">Buy · ${esc(dinner.to_buy.join(', ') || 'Nothing')}</p>
          ${dinner.reason ? `<p class="notice">${esc(dinner.reason)}</p>` : `<p>Selected meals · ${money(dinner.selected_cents)}</p>`}`);
        if (dinner.can_plan || dinner.added) {
          const button = document.createElement('button');
          button.className = 'button primary';
          button.textContent = dinner.added ? 'Remove from week' : 'Add to week';
          button.onclick = async () => {
            button.disabled = true;
            try {
              if (dinner.added) await api.removeDinner(demo.scenario, dinner.recipe_id);
              else await api.want(demo.scenario, dinner.recipe_id);
              await refresh();
            } catch (error) { status.textContent = error.message; button.disabled = false; }
          };
          item.append(button);
        }
      } else item.append(html`<p class="small">Browse only · ${recipe.host === 'myplate.food' ? 'Total time unverified' : 'Ingredient review pending'}</p>`);
      list.append(item);
    }
    more.hidden = list.childElementCount >= matches.length;
    status.textContent = matches.length
      ? `Showing ${list.childElementCount} of ${matches.length.toLocaleString()} ${matches.length === 1 ? 'recipe' : 'recipes'}`
      : 'No matches. Try a shorter name or choose all sources.';
  }

  let search;
  async function refresh() {
    const data = await api.dinners(demo.scenario);
    checked = new Map(data.recipes.map(c => [c.source, c]));
    shell.setStatus(`${data.wants.length} of ${data.slots} requested · Up to ${data.limit} min · ${money(data.cap_cents)} cap`);
    search();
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
    search = () => {
      const words = normalize(input.value.trim()).split(/\s+/);
      matches = recipes.filter(r => (!filter.value || r.host === filter.value)
        && words.every(word => r.title.includes(word)));
      const rank = r => checked.get(r.url)?.added ? 0 : checked.get(r.url)?.can_plan ? 1 : checked.has(r.url) ? 2 : 3;
      matches.sort((a, b) => rank(a) - rank(b));
      list.replaceChildren();
      appendPage();
    }
    input.addEventListener('input', search);
    filter.addEventListener('change', search);
    more.addEventListener('click', appendPage);
    return refresh();
  }).catch(error => {
    if (error.name !== 'AbortError') status.textContent = 'Couldn’t load recipes. Reopen the library to try again.';
  });
  return () => controller.abort();
}
