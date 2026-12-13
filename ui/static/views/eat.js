// Eat tab: today's food, cook along, and meal feedback. Issue #22.
import { html } from '../api.js';

export const title = "Today's food";
export const status = 'Meals and snacks for the day';

export function render(view) {
  view.append(html`
    <div class="empty">
      <div class="card">
        <h2 class="display">Nothing planned yet</h2>
        <p>Once a week is planned, each meal and snack for today shows here, with what to cook next.</p>
      </div>
    </div>`);
}
