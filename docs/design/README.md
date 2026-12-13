# Design reference

Screens for the demo app ("Sous"), exported from the design canvas. These are the spec:
build to match them, and where the backend can't support something yet, leave it out
rather than fake it. Names, prices and dishes in the pictures are placeholders.

The pictures were rendered without the web fonts, so letter shapes differ slightly from
the app (Figtree 800 for headings, DM Sans for body).

## Rules that apply to every screen

- Phone width (390 px). Tabs: **Chat, Eat, Family**. Settings opens from the header icon.
- Colours (in `ui/static/style.css`): lilac ground `#EFEAFB`, white cards, lime `#A8E05F`,
  sky `#62C6F2`, orchid `#E58BF2`, lilac `#C9B8FA`, text `#141414`.
- **Black text on every coloured block.** No thin light text on dark backgrounds. White on
  black is only for bold labels (tab bar, primary buttons).
- Touch targets at least 44 px. Real `<button>`, `<a>`, `<input>` + `<label>`.
- One clear action per card. Plain words; no pipeline or stage indicators in the UI.
- People and pets are flat produce characters: one shape, two dot eyes, a smile, on a colour block.
- Nothing is bought without a tap. Hard rules (allergies, the cap) are shown as rules, not preferences.

## Screens

| # | Screen | Picture | Issue | State |
|---|---|---|---|---|
| 1 | Onboarding: who we feed | [01](01-onboarding-who-we-feed.png) | #32 | not built |
| 2 | Onboarding: can't eat | [02](02-onboarding-cant-eat.png) | #32 | not built |
| 3 | Onboarding: likes, dislikes, goals | [03](03-onboarding-likes-goals.png) | #32 | not built |
| 4 | Onboarding: budget and limits | [04](04-onboarding-budget.png) | #32 | not built |
| 5 | First use: connect Instacart | [05](05-connect-instacart.png) | #32 | not built |
| 6 | First use: connected | [06](06-instacart-connected.png) | #32 | not built |
| 7 | Chat: where it starts | [07](07-chat-start.png) | #31 | partly built (#30): one starter, no message box |
| 8 | Chat: add a meal | [08](08-chat-add-a-meal.png) | #31, level 2 | not built; backend can't add one meal |
| 9 | Chat: cart approval | [09](09-chat-cart-approval.png) | #17 | built (#34); see differences below |
| 10 | Chat: delivery and feedback | [10](10-chat-delivery-feedback.png) | #19, #27 | feedback and "next run" built (#37); delivery tracking is level 2 |
| 11 | Family | [11](11-family.png) | #21 | built (read-only) |
| 12 | Family: one person | [12](12-family-person.png) | #21 | built (read-only) |
| 13 | Settings: money and trust | [13](13-settings.png) | #20, #26 | limits only; runs and evals in #20; spending, receipts, time saved are level 2 |
| 14 | Eat: today's food | [14](14-eat-today.png) | #22 | not built |
| 15 | Eat: cook along | [15](15-eat-cook-along.png) | #22 | not built |
| 16 | Eat: meal feedback | [16](16-eat-meal-feedback.png) | #22, #10 | not built |

## The current look (supersedes the colours in the pictures)

The app now uses the palette and art Lindsey supplied on 13 Dec: cream ground `#FDF0D8`,
yellow `#FFD31A` for the header and calls to action, mint `#ADEBD1`, sky `#7FD3FF`, pink
`#FDB6CF`, black `#141414`. Calls to action have a 2px black outline and a hard 4px black
shadow. Characters are her sixteen picture tiles (`ui/static/art/char-*.png`), the tab bar is
three cut-out icons with a yellow bar under the active one, and the sign-in screen opens
with her pot illustration. The screen layouts in the pictures below still apply.

## Where the built app differs from the pictures, on purpose

- **Menu approval comes before the cart.** The pictures predate it; the built flow is
  question → menu (#23) → cart (#17) → order (#19).
- **"Edit list" on the cart is "Not now".** The agent can't edit a cart.
- **"Saved to Dev: off fish for now"** style chips, swapping one item by chat, and the
  virtual-card line need backend support that doesn't exist yet. Level 2.
- **Steps and the contingency card** (#18) are in the app but not in the pictures.
- **Family** shows Sam and Jo from the demo fixture. Pet rows appear only for people marked `is_pet`. Empty sections are omitted. Chat opens without editing the household.
- **Onboarding is also the editor** (`#/welcome/1` to `6`, from Family and Settings). Each step
  saves, and the next plan uses the household and cap. Likes and dislikes are comma lists
  matched to recipe tags, not free text. Weekly budget, the slider and the delivery window are
  left out because nothing reads them.
- **Add a meal matches words, not meaning.** It knows the demo recipes only, has no day or
  per-person variations, and "Add to the week" means first choice in the next plan.
- **Eat shows the meals of the last order, not a day.** The plan has meal slots but no days,
  and the demo week is two dinners, so there is no day strip, and no breakfast, snack or
  pet rows yet. Each meal has one button, **Cook**; rating happens at the end of cooking.
- **Cook-along steps** are written per recipe in `ui/cooking.json`, with the plan's scaled
  quantities filled in. A recipe without written steps says so.
- **Rating a meal does not change the pantry.** The record keeps what the meal used; taking
  it off the pantry ledger is #10.
