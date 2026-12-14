import { api, esc, html, money } from '../api.js';
import { signedIn } from '../auth.js';

export const title = 'Instacart';
export const back = 'chat';

const states = { queued: 'Starting…', running: 'Shopping at Safeway', paused: 'Shopping paused',
  reconnect: 'Sign in to continue', cancelled: 'Shopping stopped', complete: 'Review your cart' };

function summary(run) {
  const quantity = (n) => Number(n.toFixed(2));
  const lines = run.items.map(item => {
    const name = esc(item.ingredient.replaceAll('_', ' '));
    const unit = esc(item.unit);
    const progress = item.initial == null ? '' :
      `Had ${quantity(item.initial)} · Now ${quantity(item.observed)} ${unit}`;
    const review = item.state === 'review' ? `<p class="notice">Needs review · ${esc(item.reason)}</p>` : '';
    return `<li class="stack"><b>${name} · need ${quantity(item.target)} ${unit}</b>
      <span class="small">${progress || (review ? '' : 'Checking…')}</span>${review}</li>`;
  });
  return html`<section class="card">
    <span class="label">Safeway · ${run.items.filter(i => ['done','review'].includes(i.state)).length} of ${run.items.length} checked</span>
    <h2 class="display">${esc(states[run.state])}</h2>
    <p>${esc(run.message || 'You can close Sous and return here later.')}</p>
    <div class="row spread"><b>Grocery subtotal</b><b>${money(run.subtotal)} / ${money(run.budget)}</b></div>
    <p class="small">Includes existing groceries. Tax, fees and tips are extra.</p>
    <ul class="lines cart-progress">${lines.join('')}</ul>
  </section>`;
}

export function render(view, shell) {
  const plan = location.hash.split('/')[2];
  let left = false;
  let timer;
  let busy = false;
  const feedback = document.createElement('div');
  feedback.className = 'stack';
  const button = (text, action, primary = false, parent = view) => {
    const node = document.createElement('button');
    node.className = primary ? 'button primary' : 'button';
    node.textContent = text;
    node.onclick = () => execute(action);
    parent.append(node);
  };

  async function execute(action) {
    if (busy || left) return;
    busy = true;
    clearTimeout(timer);
    feedback.remove();
    shell.setStatus('Working…');
    try {
      await action();
    } catch (e) {
      if (!left) {
        shell.setStatus('Please retry');
        feedback.replaceChildren(html`<p class="notice" role="alert">${esc(e.message)}</p>`);
        button('Refresh connection', load, false, feedback);
        view.append(feedback);
      }
    } finally {
      busy = false;
    }
  }

  async function viewer(review) {
    const result = await (review ? api.reviewStore() : api.connectStore('instacart-safeway'));
    if (left) return;
    shell.setStatus(review ? 'Review groceries' : 'Private sign-in');
    view.replaceChildren(html`<p class="small">${review ? 'Check the cart on Instacart. Sous will not submit an order.'
        : 'Tap the hand icon to enable control, then sign in directly on Instacart in this Notte browser. Complete verification, then tap Done.'}</p>
      <iframe class="store-viewer" title="Private Instacart browser" referrerpolicy="no-referrer"
        sandbox="allow-scripts allow-same-origin allow-forms allow-popups" allow="fullscreen"
        src="${esc(result.viewer)}"></iframe>`);
    button(review ? 'Close cart' : 'Done · Verify connection', async () => {
      if (review) await api.cancelStore();
      else await api.verifyStore();
      await load();
    }, true);
    if (!review) button('Cancel sign-in', async () => { await api.cancelStore(); await load(); });
  }

  async function load() {
    const link = await api.store();
    if (left) return;
    const run = link.run;
    const active = ['queued','running'].includes(run?.state);
    const open = active || ['reconnect','paused'].includes(run?.state);
    const reconnect = link.state === 'reconnect';
    shell.setStatus(link.signed_in ? 'Connected' : 'Safeway');
    view.replaceChildren(html`<section class="card store-banner">
      <span class="label">Instacart · Safeway</span>
      <h2 class="display">${link.signed_in ? 'Your account is connected' : 'Shop with your own account'}</h2>
      <p>${signedIn() ? 'Your connection stays with your Sous account until you disconnect or Instacart asks you to sign in again.'
        : 'Your connection ends with this eight-hour guest session.'}</p>
    </section>`);
    if (link.state === 'review') {
      button('Return to cart', () => viewer(true), true);
      button('Close cart', async () => { await api.cancelStore(); await load(); });
    } else if (!link.signed_in) {
      button(reconnect ? 'Reconnect Instacart' : 'Connect Instacart', () => viewer(false), true);
      if (link.state === 'login') button('Cancel sign-in', async () => { await api.cancelStore(); await load(); });
    } else if (!open && plan && run?.request_id !== plan) {
      view.append(html`<p>Use this approved menu to add missing groceries to your real cart. Shopping continues in the background and stops before checkout.</p>`);
      button('Build my Safeway cart', async () => { await api.buildCart(plan); await load(); }, true);
    } else if (!run) {
      view.append(html`<a class="button primary" href="#/chat">Plan meals in Chat</a>`);
    }
    if (run) {
      view.append(summary(run));
      if (run.state === 'paused' && link.signed_in)
        button('Recheck cart and resume', async () => { await api.cartAction(run.id, 'resume'); await load(); }, true);
      if (open) button('Stop shopping', async () => { await api.cartAction(run.id, 'cancel'); await load(); });
      if (active) timer = setTimeout(() => execute(load), 4000);
    }
    if (link.signed_in && !open) button('Review on Instacart', () => viewer(true), true);
    if (link.signed_in || reconnect) button('Disconnect Instacart', async () => {
      if (confirm('Stop shopping and remove this connection? Your groceries will stay in the cart.')) {
        await api.disconnectStore();
        await load();
      } else await load();
    });
  }
  execute(load);
  return () => { left = true; clearTimeout(timer); };
}
