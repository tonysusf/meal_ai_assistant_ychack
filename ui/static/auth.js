// Credentials go straight to the server. Only a guest preference is stored here.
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
  setAccount(identity.user?.account || identity.guest_account || 'guest');
  if (!identity.nonce || identity.user) return false;
  try { return !sessionStorage.getItem(guestKey); } catch { return true; }
}

export function accountCard() {
  if (!identity.user && !identity.nonce) return document.createDocumentFragment();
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
  card.querySelector('button').onclick = (event) => {
    if (identity.user) return signOut(event.currentTarget, error);
    changeSession();
  };
  return card;
}

// A new user is sent to onboarding once per browser session: someone who came through the
// sign-in screen (signed up, signed in or chose guest) and has no saved household yet.
export async function needsOnboarding() {
  if (!identity.client_id) return false;  // no sign-in screen on this server: nothing to follow
  const key = `sous-onboarded-${identity.user?.account || 'guest'}`;
  try {
    if (sessionStorage.getItem(key)) return false;
    sessionStorage.setItem(key, '1');
  } catch { return false; }  // without storage we could not tell "already shown" from "new"
  try { return !(await api.household('memory_demo')).saved; } catch { return false; }
}

export function signedIn() {
  return Boolean(identity.user);
}

export async function signOut(button, error) {
  button.disabled = true;
  try {
    await api.logout();
    changeSession();
  } catch (e) {
    error.hidden = false;
    error.textContent = e.message;
    button.disabled = false;
  }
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
      <form class="email-form" method="post" hidden>
        <label class="stack">Email
          <input name="email" type="email" autocomplete="username" required>
        </label>
        <label class="stack">Password
          <input name="password" type="password" autocomplete="current-password" required>
        </label>
        <p class="small" hidden>Use 15–128 characters. Email and Google accounts stay separate, even for the same address.</p>
        <button class="button primary" type="submit">Sign in with email</button>
        <button type="button">Create an account</button>
      </form>
      <p role="alert" hidden></p>
      <button class="button" id="guest">Try as guest</button>
      <p class="small">Sous saves your Google account ID, name, verified email and sign-in times. Guest plans stay separate.</p>
    </div>
  </section>`);
  const button = view.querySelector('#google-button');
  const error = view.querySelector('[role=alert]');
  const guest = view.querySelector('#guest');
  guest.onclick = () => { useGuest(true); leave(); };
  const form = view.querySelector('.email-form');
  const submit = form.querySelector('[type=submit]');
  const toggle = form.querySelector('[type=button]');
  const password = form.elements.password;
  let register = false;
  form.hidden = !identity.email_enabled;
  toggle.onclick = () => {
    register = !register;
    form.querySelector('p').hidden = !register;
    password.value = '';
    password.autocomplete = register ? 'new-password' : 'current-password';
    submit.textContent = register ? 'Create account' : 'Sign in with email';
    toggle.textContent = register ? 'Already registered? Sign in' : 'Create an account';
    error.hidden = true;
    form.elements.email.focus();
  };
  async function signInWith(request) {
    if (guest.disabled) return;
    guest.disabled = submit.disabled = toggle.disabled = true;
    error.hidden = true;
    try {
      await request();
      changeSession();
    } catch (e) {
      error.textContent = e.message;
      error.hidden = false;
      guest.disabled = submit.disabled = toggle.disabled = false;
    }
  }
  form.onsubmit = (event) => {
    event.preventDefault();
    signInWith(() => api.email(form.elements.email.value, password.value, register));
  };
  if (!identity.client_id) {
    button.remove();
    view.querySelector('.words > .small').remove();
    return;
  }
  loadGoogle().then((gis) => {
    if (!button.isConnected) return;
    gis.initialize({
      client_id: identity.client_id,
      nonce: identity.nonce,
      auto_select: false,
      callback: async ({ credential }) => {
        if (!button.isConnected || guest.disabled) return;
        await signInWith(() => api.google(credential));
      },
    });
    button.replaceChildren();
    gis.renderButton(button, { theme: 'outline', size: 'large', text: 'continue_with', width: 260 });
  }).catch((e) => { button.textContent = e.message; });
}
