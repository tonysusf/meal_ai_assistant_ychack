# Demo storefront decision · December 13, 2026

Use [Eden Foods](https://store.edenfoods.com/) for **verified cart only**.
Choose delivery by shipping, with a fresh guest session and no payment
method. **Authorized spend is $0.** Stop at the guest email prompt. No
order was placed. This decision sets the demo scope and does not implement
a checkout guard.

## Live checks

We drove both stores manually through the project's Notte cloud browser
from a local Python process. Each accepted one item and offered guest
checkout without a sign-in or challenge in this session. Neither exposed
a test mode in the observed steps.

| Store | One package in cart | Guest checkout |
| --- | --- | --- |
| [Eden Foods](https://store.edenfoods.com/search.php?search_query=black+beans) | Black Beans organic, 15 oz · $3.07 | Guest email and Continue. Shipping unresolved. |
| [King Arthur Baking](https://shop.kingarthurbaking.com/items/unbleached-all-purpose-flour) | All-Purpose Flour #301050 · $6.95 | Continue as Guest requires email. Shipping unresolved. |

Eden's search also surfaced rice and bean products, which fit the meal
substitution demo. Keep King Arthur as a backup for a baking demo.

## Reproduce the Eden check

1. Start with an empty cart. Search for **black beans**. Match the 15 oz
   can by product name and size. The results also include 29 oz and 108 oz
   cans. The displayed price range includes other pack options.
2. Set quantity to one and select **Add to cart** on the matching result.
   Open [Your Cart](https://store.edenfoods.com/cart.php) in the same session.
   Verify the item, quantity, unit price and subtotal. The cart offers
   **Estimate Shipping** even when **Grand total** equals the subtotal.
3. Select **Checkout** and verify the [guest summary](https://store.edenfoods.com/checkout)
   still shows one 15 oz can, pack **Each**. Stop here and close the session.
   The page lists Customer, Shipping, Billing and Payment in that order.

![Eden guest checkout showing one can, blank shipping and provisional tax](eden-guest-checkout.jpg)

## Handoff to shopping and checkout

Show **Cart verified · $3.07 subtotal · shipping and tax pending** for this
example. Read current prices on every run. Both checkouts displayed shipping
as `--` and tax as $0.00 before an address. No separate fee or tip field was
visible at that stage. Later charges remain unknown.

Keep incomplete totals out of `may_submit`. The current `Quote` defaults
fees and tax to zero, so a cap check alone cannot detect missing costs.
Do not create an authorization or invoke payment for this demo.

A live run still needs a verified hard-limited payment method, a complete
all-in quote and explicit approval for the exact cart and maximum charge.
No order ID or receipt page was observed. Verify both after an authorized
purchase before claiming the agent can extract a confirmation.
