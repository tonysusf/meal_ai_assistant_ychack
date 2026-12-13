// Demo controls shared by the Chat start screen and Settings: which situation
// the next run plays, and whether the agent's repair logic is on.
const KEY = 'sous-demo';
export const demo = { scenario: 'memory_demo', contingency: true, store: 'fixture' };  // store: 'fixture' or a live store name

try {
  Object.assign(demo, JSON.parse(localStorage.getItem(KEY) || '{}'));
} catch { /* storage unavailable: defaults are fine */ }

export function setDemo(changes) {
  Object.assign(demo, changes);
  try { localStorage.setItem(KEY, JSON.stringify(demo)); } catch { /* not kept between visits */ }
}
