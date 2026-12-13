// The Google credential goes straight to the server. Only a guest preference is stored here.
import { api, esc, html, setAccount } from './api.js';

const guestKey = 'sous-guest';
let identity;
let googleReady;

function useGuest(on) {
  try {
    if (on) sessionStorage.setItem(guestKey, '1');
    else sessionStorage.removeItem(guestKey);
  } catch { /* Private browsing may block storage. */ }
}

function loadGoogle() {
  if (!googleReady) {
    googleReady = new Promise((resolve, reject) => {
      const script = document.createElement('script');
      script.src = 'https://accounts.google.com/gsi/client';
      script.async = true;
      script.onload = () => resolve(window.google.accounts.id);
      script.onerror = () => reject(new Error('Google sign-in is unavailable. You can still try Sous as a guest.'));
      document.head.append(script);
    });
  }
  return googleReady;
}

function changeSession() {
  useGuest(false);
  try { localStorage.removeItem('sous-demo'); } catch { /* Storage unavailable. */ }
  history.replaceState(null, '', location.pathname + location.search);
  location.reload();
}

export async function initAuth() {
  identity = await api.me();
  setAccount(identity.user?.account || 'guest');
  if (!identity.client_id || identity.user) return false;
  try { return !sessionStorage.getItem(guestKey); } catch { return true; }
}

export function accountCard() {
  if (!identity.client_id) return document.createDocumentFragment();
  const card = html`<section class="card account" aria-label="Account">
    <h2 class="display">Account</h2>
    <div class="row spread">
      <span class="stack tight"><b>${esc(identity.user?.name || (identity.user ? 'Google account' : 'Guest'))}</b>
        <span class="small">${esc(identity.user?.email || 'Your meal plans stay separate from other accounts.')}</span>
      </span>
      <button class="chip">${identity.user ? 'Sign out' : 'Sign in'}</button>
    </div>
    <p class="small" role="alert" hidden></p>
  </section>`;
  const error = card.querySelector('[role=alert]');
  card.querySelector('button').onclick = async (event) => {
    const button = event.currentTarget;
    button.disabled = true;
    try {
      if (identity.user) await api.logout();
      changeSession();
    } catch (e) {
      error.hidden = false;
      error.textContent = e.message;
      button.disabled = false;
    }
  };
  return card;
}

export function signIn(view, proceed) {
  document.body.classList.add('intro');
  const leave = () => { document.body.classList.remove('intro'); proceed(); };
  view.replaceChildren(html`<section class="sign-in">
    <img class="hero" src="/art/intro-hero.jpg" alt="" width="390" height="460">
    <div class="stack words">
      <span class="label">Welcome to Sous</span>
      <h2 class="display big">What’s for dinner?</h2>
      <p>Plan meals around your household, your pantry and your budget.</p>
      <div id="google-button">Loading Google sign-in…</div>
      <button class="button" id="guest">Try as guest</button>
      <p class="small">Sous saves your Google account ID, name, verified email and sign-in times. Guest plans stay separate.</p>
      <p role="alert" hidden></p>
    </div>
  </section>`);
  const button = view.querySelector('#google-button');
  const error = view.querySelector('[role=alert]');
  const guest = view.querySelector('#guest');
  guest.onclick = () => { useGuest(true); leave(); };
  loadGoogle().then((gis) => {
    if (!button.isConnected) return;
    gis.initialize({
      client_id: identity.client_id,
      nonce: identity.nonce,
      auto_select: false,
      callback: async ({ credential }) => {
        if (!button.isConnected || guest.disabled) return;
        guest.disabled = true;
        try {
          await api.google(credential);
          changeSession();
        } catch (e) {
          error.textContent = e.message;
          error.hidden = false;
          guest.disabled = false;
        }
      },
    });
    button.replaceChildren();
    gis.renderButton(button, { theme: 'outline', size: 'large', text: 'continue_with', width: 260 });
  }).catch((e) => { button.textContent = e.message; });
}
