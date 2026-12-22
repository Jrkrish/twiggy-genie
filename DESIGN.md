# Design

Twiggy is a food delivery app, so it works the way people in India already expect one to: address on top, a search bar,
round food categories, restaurant cards with a photo, rating and time, dishes with an ADD button, a cart bar, then the
bill and live progress. We follow the category's habits, not any one company's look.

Dials: energy 2, rhythm 2, motion 1. People come hungry and return often, so it must be quick to scan.

## What makes it Twiggy

- **Genie sits beside the food**, sharing one cart with the buttons. On a wide screen both are visible at once. On a phone
  Genie is a tab and the back button leaves it.
- **The app knows what you cannot eat.** Those dishes and their photos are left out of the home page. On a menu they appear
  under "Not for you" with the reason, and there is no ADD button to press.

| Decision | Reason |
| --- | --- |
| Teal, with mango only in the logo and on hover | Not the orange, red, purple or yellow-and-green that other Indian delivery apps own |
| Photos only where the picture is clearly that dish | A wrong photo misleads people about what they will eat. A dish without one still works |
| Photos obey diet and allergies too | Nobody allergic to peanuts should be greeted by peanut chikki |
| Sizes of a dish share one row | The data lists "Masala Dosa" up to ten times. One row with a size list is readable |
| No offers, crossed-out prices or review counts | We have no such data, and inventing it would be a lie |
| The ordering button always shows the amount | You see what you agree to. Above Rs 2,000 or over budget we ask twice |
| Checkout works without Genie | Ordering must not stop because an AI is slow or down. Both paths use the same server rules |
| Mukta for text, Khand for the logo | Drawn in India, with Hindi and English as one voice. Khand's "i" loses its dot when small, so it stays large |
| Every address is a link (`#/restaurant/R001`) | The phone's back button works and a menu can be shared |

Text contrast is at least 5.3:1 for every pair used. Touch targets are at least 44px. Motion stops under "reduce motion".

## Files

`js/core.js` basics and state, `js/ui.js` shared pieces, `js/shop.js` home, search and menus, `js/checkout.js` cart and
orders, `js/genie.js` the assistant, `js/main.js` signing in and screens. `dishes.json` holds photo names and credits.
