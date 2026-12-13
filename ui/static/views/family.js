// Family tab: who we feed, their needs and preferences. Issue #21.
import { html } from '../api.js';

export const title = 'Who we feed';
export const status = '';

export function render(view) {
  view.append(html`
    <div class="empty">
      <div class="card">
        <h2 class="display">The household</h2>
        <p>Each person's allergies, preferences and health goals will show here. Strict restrictions are hard rules the agent never relaxes.</p>
      </div>
    </div>`);
}
