import { api, esc, html, money } from '../api.js';
import { signedIn } from '../auth.js';
import { openList } from './chat.js';

export const title = 'Instacart';
export const back = 'chat';

const states = { queued: 'Starting…', running: 'Shopping at Safeway', paused: 'Shopping paused',
  reconnect: 'Sign in to continue', cancelled: 'Shopping stopped', complete: 'Review your cart' };

// While she shops, Sous says what she is looking for, with one small thing about it (ui/extras.py).
const talk = { key: '', notes: {}, open: null };
const started = new Set();  // approved menus whose shop this page has already kicked off

function chatter(run, redraw) {
  const key = run.items.map((i) => i.ingredient).join(',');
  if (key && key !== talk.key) {
    talk.key = key; talk.notes = {}; talk.open = null;
    api.chatter(run.items.map((i) => i.ingredient)).then(({ items }) => { if (talk.key === key) { talk.notes = items; redraw(); } }).catch(() => {});
  }
  const said = run.items.filter((i) => ['done', 'review', 'adding'].includes(i.state));
  const next = run.items.find((i) => ['pending', 'adding'].includes(i.state));
  const lines = [...new Set([...said, ...(next && ['queued', 'running'].includes(run.state) ? [next] : [])])].slice(-3);
  const bubbles = lines.map((item) => {
    const note = talk.notes[item.ingredient] || { line: `Finding ${item.ingredient.replaceAll('_', ' ')} for you.` };
    const open = talk.open === item.ingredient;
    return `<div class="bubble agent shop-talk">${esc(note.line)}${note.topic ? `
      <button class="chip" data-read="${esc(item.ingredient)}">${open ? 'Thanks!' : `Want to read about ${esc(note.topic)} while you wait?`}</button>
      ${open ? `<p class="small">${esc(note.more)}</p>` : ''}` : ''}</div>`;
  });
  return bubbles.length ? `<div class="stack shop-chat" aria-live="polite">${bubbles.join('')}</div>` : '';
}

function summary(run, redraw) {
  const quantity = (n) => Number(n.toFixed(2));
  const current = run.state === 'running' && run.items.find(i => ['pending', 'adding'].includes(i.state));
  const waiting = { paused: 'Paused', reconnect: 'Waiting for sign-in', cancelled: 'Stopped' };
  const lines = run.items.map(item => {
    const name = esc(item.ingredient.replaceAll('_', ' '));
    const unit = esc(item.unit);
    const progress = item.initial == null ? '' :
      `Had ${quantity(item.initial)} · Now ${quantity(item.observed)} ${unit}`;
    const review = item.state === 'review' ? `<p class="notice">Needs review · ${esc(item.reason)}</p>` : '';
    const status = item.state === 'adding' ? (item === current ? 'Confirming quantity…' : 'Quantity unconfirmed')
      : item.state === 'pending' ? (item === current ? 'Checking…' : waiting[run.state] || 'Queued') : '';
    return `<li class="stack"><b>${name} · need ${quantity(item.target)} ${unit}</b>
      <span class="small">${[status, progress].filter(Boolean).join(' · ')}</span>${review}</li>`;
  });
  return html`<section class="card">
    <span class="label">Safeway · ${run.items.filter(i => ['done','review'].includes(i.state)).length} of ${run.items.length} checked</span>
    <h2 class="display">${esc(states[run.state])}</h2>
    <p>${esc(run.message || 'You can close Sous and return here later.')}</p>
    <div class="row spread"><b>${run.state === 'paused' ? 'Last known subtotal' : 'Grocery subtotal'}</b><b>${money(run.subtotal)} / ${money(run.budget)}</b></div>
    <p class="small">Includes existing groceries. Tax, fees and tips are extra.</p>
    ${chatter(run, redraw)}
    <ul class="lines cart-progress">${lines.join('')}</ul>
  </section>`;
}

export function render(view, shell) {
  const plan = location.hash.split('/')[2];
  let left = false;
  let timer;
  let busy = false;
  let last = null;
  let listLink = null;
  const onRead = (event) => {
    const read = event.target.closest('[data-read]');
    if (!read || !last) return;
    talk.open = talk.open === read.dataset.read ? null : read.dataset.read;
    read.closest('section').replaceWith(summary(last, () => {}));
  };
  view.addEventListener('click', onRead);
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
      else {
        await api.verifyStore();
        // Signed in again with a shop waiting: carry straight on, no second button to find.
        const now = await api.store();
        if (now.signed_in && now.run?.state === 'paused') await api.cartAction(now.run.id, 'resume').catch(() => {});
      }
      await load();
    }, true);
    if (!review) button('Cancel sign-in', async () => { await api.cancelStore(); await load(); });
  }

  async function load() {
    const link = await api.store();
    if (listLink == null) listLink = await api.config().then((c) => Boolean(c.instacart_link)).catch(() => false);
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
      if (!started.has(plan)) {
        // Arriving from "Shop with Instacart" on an approved menu is the go-ahead: start the shop.
        started.add(plan);
        view.append(html`<p class="working" role="status">Heading into Safeway with your list…</p>`);
        await api.buildCart(plan);
        return load();
      }
      view.append(html`<p>Use this approved menu to add missing groceries to your real cart. Shopping continues in the background and stops before checkout.</p>`);
      button('Build my Safeway cart', async () => { await api.buildCart(plan); await load(); }, true);
    } else if (!run) {
      view.append(html`<a class="button primary" href="#/chat">Plan meals in Chat</a>`);
    }
    if (run) {
      last = run;
      view.append(summary(run, () => { if (!left && last) view.querySelector('.shop-chat, .cart-progress')?.closest('section')?.replaceWith(summary(last, () => {})); }));
      if (run.state === 'paused' && link.signed_in)
        button('Recheck cart and resume', async () => { await api.cartAction(run.id, 'resume'); await load(); }, true);
      if (open) button('Stop shopping', async () => { await api.cartAction(run.id, 'cancel'); await load(); });
      if (active) timer = setTimeout(() => execute(load), 4000);
    }
    if (link.signed_in && !open) {
      if (run?.state === 'complete' && run.subtotal != null) {
        const over = run.subtotal > run.budget;
        view.append(html`<section class="card ${over ? '' : 'lime'}" aria-label="Your cart against your cap">
          <span class="label">Your cart is ready</span>
          <div class="row spread"><h2 class="display">${money(run.subtotal)}</h2><span>of your ${money(run.budget)} cap</span></div>
          <p>${over ? 'That is over your cap, so have a look before you go further.' : 'That is inside your cap. Nothing has been paid for.'}
            Approving opens your Instacart cart, where you check out and track the order. I never pay for anything myself.</p>
        </section>`);
      }
      button(run?.state === 'complete' && run.subtotal != null ? `Approve ${money(run.subtotal)} and check out on Instacart` : 'Review on Instacart', () => viewer(true), true);
    }
    if (plan && listLink) {
      // The dependable way out when the shop stalls: Instacart's own page for the same list.
      const out = document.createElement('button');
      out.className = 'button';
      out.textContent = 'Open this list on Instacart instead';
      out.onclick = () => openList(plan, out);
      view.append(out);
    }
    if (link.signed_in || reconnect) button('Disconnect Instacart', async () => {
      if (confirm('Stop shopping and remove this connection? Your groceries will stay in the cart.')) {
        await api.disconnectStore();
        await load();
      } else await load();
    });
  }
  execute(load);
  return () => { left = true; clearTimeout(timer); view.removeEventListener('click', onRead); };
}
