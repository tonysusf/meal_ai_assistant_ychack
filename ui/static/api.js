// Thin client for the run bridge (ui/server.py). Every call returns parsed JSON
// or throws an Error carrying the server's message.
let account;
export function setAccount(id) { account = id; }

async function call(method, path, body) {
  const response = await fetch(path, {
    method,
    headers: {
      ...(body === undefined ? {} : { 'Content-Type': 'application/json' }),
      ...(account ? { 'X-Sous-Account': account } : {}),
    },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  let data = {};
  try { data = await response.json(); } catch { /* empty or non-JSON body */ }
  if (!response.ok) throw new Error(data.error || `${response.status} ${response.statusText}`);
  return data;
}

export const api = {
  me: () => call('GET', '/api/auth/me'),
  email: (email, password, register) =>
    call('POST', register ? '/api/auth/register' : '/api/auth/login', { email, password }),
  google: (credential) => call('POST', '/api/auth/google', { credential }),
  logout: () => call('POST', '/api/auth/logout', {}),
  store: () => call('GET', '/api/store'),
  connectStore: (store) => call('POST', '/api/store/connect', { store }),
  verifyStore: () => call('POST', '/api/store/verify', {}),
  reviewStore: () => call('POST', '/api/store/review', {}),
  buildCart: (plan_id) => call('POST', '/api/cart-runs', { plan_id }),
  cartAction: (id, action) => call('POST', '/api/cart-runs/' + encodeURIComponent(id) + '/' + action, {}),
  cancelStore: () => call('POST', '/api/store/cancel', {}),
  disconnectStore: () => call('POST', '/api/store/disconnect', {}),
  saveHousehold: (body) => call('POST', '/api/household', body),
  household: (scenario) => call('GET', `/api/household?scenario=${encodeURIComponent(scenario)}`),
  config: () => call('GET', '/api/config'),
  evals: () => call('GET', '/api/evals'),
  chatter: (items) => call('GET', `/api/chatter?items=${encodeURIComponent(items.join(','))}`),
  recipeImage: (name) => call('GET', `/api/recipe-image?name=${encodeURIComponent(name)}`),
  report: (fresh) => call('GET', `/api/report${fresh ? '?fresh=1' : ''}`),
  receipts: () => call('GET', '/api/receipts'),
  idea: (q, scenario) => call('GET', `/api/ideas?q=${encodeURIComponent(q)}&scenario=${encodeURIComponent(scenario)}`),
  dinners: scenario => call('GET', `/api/ideas/library?scenario=${encodeURIComponent(scenario)}`),
  removeDinner: (scenario, recipe_id) => call('POST', '/api/ideas/remove', { scenario, recipe_id }),
  pantryIdeas: (scenario) => call('GET', `/api/ideas/pantry?scenario=${encodeURIComponent(scenario)}`),
  want: (scenario, recipe, written) => call('POST', '/api/ideas/want', { scenario, recipe_id: recipe, ...(written ? { recipe: written } : {}) }),
  runs: () => call('GET', '/api/runs'),
  startRun: (options) => call('POST', '/api/runs', options),
  run: (id, after = 0) => call('GET', `/api/runs/${encodeURIComponent(id)}?after=${after}`),
  reply: (id, reply) => call('POST', `/api/runs/${encodeURIComponent(id)}/reply`, reply),
  cancel: (id) => call('POST', `/api/runs/${encodeURIComponent(id)}/cancel`, {}),
  feedback: (id, feedback) => call('POST', `/api/runs/${encodeURIComponent(id)}/feedback`, feedback),
  meals: (id) => call('GET', `/api/runs/${encodeURIComponent(id)}/meals`),
  instacartLink: (id) => call('GET', `/api/runs/${encodeURIComponent(id)}/instacart-link`),
  swaps: (id, meal) => call('GET', `/api/runs/${encodeURIComponent(id)}/swaps?meal=${encodeURIComponent(meal)}`),
  recipe: (id, meal, warm) => call('GET', `/api/runs/${encodeURIComponent(id)}/recipe?meal=${encodeURIComponent(meal)}${warm ? '&warm=1' : ''}`),
  cooked: (id, meal, body) => call('POST', `/api/runs/${encodeURIComponent(id)}/meals/${encodeURIComponent(meal)}/cooked`, body),
  resetMemory: () => call('POST', '/api/memory/reset', {}),
};

// Money is integer cents everywhere in the backend.
export const money = (cents) => (cents == null ? '—' : `$${(cents / 100).toFixed(2)}`);

// Build DOM from a template string. Values interpolated with ${} must go through esc().
export function html(strings, ...values) {
  const template = document.createElement('template');
  template.innerHTML = String.raw({ raw: strings }, ...values).trim();
  return template.content;
}

export function esc(value) {
  return String(value ?? '').replace(/[&<>"']/g, (c) => (
    { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}
