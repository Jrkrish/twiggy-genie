// Cart, placing an order with buttons, and following orders.
// Uses the same preview, confirmation id and second check as Genie, so it works even if the AI is down.

import { api, button, el, fill, forPeople, getJson, icon, link, loadCart, postJson, rupees, state } from "./core.js";
import { addControl, billLines, closeSheet, isActive, itemCount, openSheet, photo, progress, toast, totalLine } from "./ui.js";

async function place(confirmationId, submit) {
  submit.disabled = true;
  try {
    const result = await postJson("/api/orders", { confirmation_id: confirmationId });
    if (result.status === "needs_second_confirmation") {
      const sure = button("primary wide", `Yes, spend ${rupees(state.cart.total)}`, () => place(result.second_confirmation_id, sure));
      openSheet("Are you sure?", el("p", "", forPeople(result.message)), el("p", "", "Nothing is ordered yet."), sure, button("plain wide", "Go back", closeSheet));
      return;
    }
    closeSheet();
    await loadCart();
    location.hash = `#/order/${result.order_id}`;
  } catch (error) {
    closeSheet();
    toast(error.message);
  }
}

async function confirmOrder() {
  try {
    const preview = await postJson("/api/orders/preview");
    const yes = button("primary wide", `Yes, order for ${rupees(preview.cart.total)}`, () => place(preview.confirmation_id, yes));
    openSheet("Confirm your order",
      el("p", "strong", preview.cart.restaurant_name), billLines(preview.cart), totalLine(preview.cart.total),
      el("p", "quiet", `To ${preview.delivery_address}, in about ${preview.cart.eta_minutes} min`),
      ...preview.warnings.map((text) => el("p", "notice", forPeople(text))), yes);
  } catch (error) {
    toast(error.message);
  }
}

export function cart(page) {
  const { cart, profile } = state;
  if (!cart.lines.length) {
    fill(page, el("div", "empty", el("h1", "", "Your cart is empty"), el("p", "", "Add a dish from a restaurant, or tell Genie what you want."), link("primary", "#/", "Find food")));
    return;
  }
  const rows = cart.lines.map((line) =>
    el("li", "cart-line", el("div", "", el("p", "strong", line.name), el("p", "quiet", `${rupees(line.unit_price)} each`)), addControl([{ id: line.dish_id, name: line.name }]), el("span", "number", rupees(line.line_total))));
  fill(page, 
    el("h1", "", "Your cart"),
    el("div", "checkout",
      el("section", "block", el("h2", "", cart.restaurant_name), el("ul", "", ...rows), link("inline", `#/restaurant/${cart.restaurant_id}`, "Add more dishes")),
      el("section", "block",
        el("h2", "", "Delivery"), el("p", "", profile.address, `, about ${cart.eta_minutes} min`),
        button("inline", "Change address", () => dispatchEvent(new Event("edit-profile"))),
        el("h2", "", "Bill"),
        el("p", "bill-row", el("span", "", itemCount(cart)), el("span", "number", rupees(cart.total))),
        el("p", "bill-row", el("span", "", "Delivery and other fees"), el("span", "number", "₹0")),
        totalLine(cart.total),
        cart.over_budget && el("p", "notice", `This is over your budget of ${rupees(cart.budget)}. We will ask you twice.`),
        button("primary wide", "Place order", confirmOrder))),
  );
}

export async function orders(page) {
  const list = await getJson("/api/orders");
  fill(page, el("h1", "", "Your orders"),
    list.length
      ? el("ul", "orders", ...list.map((o) => el("li", "", link("order-link", `#/order/${o.order_id}`, photo(o.lines[0].name), el("div", "", el("h2", "", o.restaurant_name), el("p", "quiet", o.lines.map((l) => `${l.quantity} × ${l.name}`).join(", ")), el("p", "", `${rupees(o.total)}, ${o.status.replaceAll("_", " ").toLowerCase()}`))))))
      : el("div", "empty", el("p", "", "Nothing ordered yet."), link("primary", "#/", "Find food")));
}

export async function order(page, id) {
  const o = await getJson(`/api/orders/${id}`);
  const headline = (latest) => ({ CANCELLED: "Order cancelled", DELIVERED: "Delivered. Enjoy your food" })[latest.status] ?? `Arriving in about ${o.eta_minutes} min`;
  const title = el("h1", "", headline(o));
  const steps = progress(o);
  const cancel = button("plain danger", "Cancel order", async () => {
    try {
      await api("POST", `/api/orders/${id}/cancel`);
      order(page, id);
    } catch (error) {
      toast(error.message);
    }
  });
  cancel.hidden = !o.can_cancel;
  steps.addEventListener("progress", ({ detail }) => {
    title.textContent = headline(detail);
    cancel.hidden = !detail.can_cancel;
  });
  fill(page, 
    link("back", "#/orders", icon("back"), "All orders"), title,
    el("div", "checkout",
      el("section", "block", el("h2", "", "Progress"), steps, isActive(o) && el("p", "quiet", "This is a demo kitchen, so it moves faster than the time shown."), cancel),
      el("section", "block", el("h2", "", o.restaurant_name), billLines(o), totalLine(o.total, "Total"), el("p", "quiet", `To ${o.delivery_address}`))),
  );
}
