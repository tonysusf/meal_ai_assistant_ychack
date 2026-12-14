// The current run: start it, follow its events, answer what it waits for.
// One run at a time (the bridge enforces it). State lives here, not in a
// screen, so leaving the Chat tab and coming back loses nothing.
import { api } from './api.js';

export const run = {
  id: null,
  state: null,      // starting | running | finished | failed | cancelled
  note: '',         // what the bridge is doing while the run starts
  error: null,
  waiting: null,    // seq of the event waiting for a reply, if any
  events: [],
  busy: false,      // a reply is on its way
};

const listeners = new Set();
let generation = 0;

export function subscribe(listener) {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

function changed() {
  for (const listener of listeners) listener(run);
}

const live = () => run.state === 'starting' || run.state === 'running';
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

function take(view) {
  run.id = view.id;
  run.state = view.state;
  run.note = view.note;
  run.error = view.error;
  run.waiting = view.waiting;
  const last = run.events.length ? run.events[run.events.length - 1].seq : 0;
  run.events.push(...view.events.filter((event) => event.seq > last));
}

async function follow() {
  const mine = ++generation;
  let failures = 0;
  while (mine === generation && live()) {
    await sleep(400);
    if (mine !== generation) return;
    try {
      const last = run.events.length ? run.events[run.events.length - 1].seq : 0;
      const latest = await api.run(run.id, last);
      if (mine !== generation) return;  // a replacement menu started during this request
      failures = 0;
      // Keep the same menu buttons mounted while the user is clicking or tabbing to one.
      if (!latest.events.length && latest.state === run.state && latest.note === run.note
          && latest.error === run.error && latest.waiting === run.waiting) continue;
      take(latest);
    } catch (error) {
      if (mine !== generation) return;
      failures += 1;
      if (failures >= 5) {
        run.state = 'failed';
        run.error = `Lost contact with the agent: ${error.message}`;
      }
    }
    changed();
  }
}

export async function start(options) {
  generation += 1;
  Object.assign(run, { id: null, state: 'starting', note: 'Starting', error: null, waiting: null, events: [], busy: false });
  changed();
  try {
    take(await api.startRun(options));
  } catch (error) {
    Object.assign(run, { state: 'failed', error: error.message });
    changed();
    return;
  }
  changed();
  follow();
}

// After a page reload, pick up a run that is still going.
export async function resume() {
  if (run.id || live()) return;
  const mine = generation;
  try {
    const { runs } = await api.runs();
    const active = runs.find((r) => r.state === 'starting' || r.state === 'running');
    if (!active || run.id || mine !== generation) return;
    const latest = await api.run(active.id, 0);
    if (mine !== generation) return;
    run.events = [];
    take(latest);
    changed();
    follow();
  } catch { /* the chat screen reports an unreachable agent itself */ }
}

export async function reply(payload) {
  if (run.busy || run.waiting == null) return;
  run.busy = true;
  changed();
  try {
    await api.reply(run.id, { reply_to: run.waiting, ...payload });
    run.waiting = null;
  } catch (error) {
    run.error = error.message;
  }
  run.busy = false;
  changed();
}

export async function cancel() {
  if (!run.id || !live()) return;
  try { await api.cancel(run.id); } catch { /* it may have just ended */ }
}

export function clear() {
  generation += 1;
  Object.assign(run, { id: null, state: null, note: '', error: null, waiting: null, events: [], busy: false });
  changed();
}
