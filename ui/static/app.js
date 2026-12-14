// App shell: header, tab bar and hash routing. Issue #16.
// Each screen is a module in views/ exporting { title, status?, tab?, back?, render(view, shell) }.
// render() fills the <main> element; it may return a cleanup function, called on leaving.
import { initAuth, signIn, signedIn, signOut, needsSetup } from './auth.js';
import { startReport } from './report.js';
import * as chat from './views/chat.js';
import * as eat from './views/eat.js';
import * as family from './views/family.js';
import * as settings from './views/settings.js';
import * as instacart from './views/instacart.js';
import * as welcome from './views/welcome.js';

const routes = { chat, eat, family, settings, welcome, instacart };
const view = document.getElementById('view');
const dock = document.getElementById('dock');  // pinned above the tab bar; a screen may fill it
const title = document.getElementById('title');
const status = document.getElementById('status');
const back = document.getElementById('back');
const avatar = document.getElementById('avatar');
const settingsLink = document.getElementById('settings-link');
const logout = document.getElementById('sign-out');
logout.onclick = () => signOut(logout, status);
const tabs = document.querySelector('.tabs');
let cleanup = null;

// What a screen may change outside its own <main>.
export const shell = {
  setStatus(text) { status.textContent = text || ''; },
  setTitle(text) { title.textContent = text; document.title = text === 'Sous' ? 'Sous' : `${text} · Sous`; },
  go(route) { location.hash = `#/${route}`; },
  setBack(route) { back.hidden = !route; if (route) back.href = `#/${route}`; },
  setBare(on) { tabs.hidden = on; },  // no tab bar, for one-thing-at-a-time screens
  dock,
};

let setup = false;  // true until a household is saved, on servers with sign-in

function show() {
  const name = location.hash.replace(/^#\/?/, '').split('/')[0] || 'chat';
  // Set-up comes first: no chat, meals or family screens until the household is saved.
  if (setup && name !== 'welcome') {
    needsSetup().then((still) => {
      setup = still;
      if (still) history.replaceState(null, '', '#/welcome/1');
      show();
    });
    return;
  }
  const screen = routes[name];
  if (!screen) return shell.go('chat');
  if (typeof cleanup === 'function') cleanup();
  cleanup = null;

  shell.setTitle(screen.title);
  shell.setStatus(screen.status || '');
  back.hidden = !screen.back;
  if (screen.back) back.href = `#/${screen.back}`;
  logout.hidden = !signedIn() || name === 'settings';
  avatar.hidden = name !== 'chat';
  settingsLink.hidden = name === 'settings' || name === 'welcome';
  for (const tab of document.querySelectorAll('.tabs a')) {
    if (tab.dataset.tab === (screen.tab || name)) tab.setAttribute('aria-current', 'page');
    else tab.removeAttribute('aria-current');
  }

  view.replaceChildren();
  dock.replaceChildren();
  tabs.hidden = false;
  view.scrollTop = 0;
  cleanup = screen.render(view, shell) || null;
  view.focus({ preventScroll: true });
}

async function openApp() {
  setup = await needsSetup();
  window.addEventListener('hashchange', show);
  show();
}

tabs.hidden = settingsLink.hidden = true;
initAuth().then((prompt) => {
  startReport();  // after the session is known, so it cannot race the first sign-in request
  if (prompt) signIn(view, openApp);
  else openApp();
}).catch(() => {
  view.textContent = 'Could not load your account. Refresh to try again.';
});
