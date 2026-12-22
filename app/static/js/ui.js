// Pieces used on more than one screen: photos, dish rows, the ADD button, pop-up sheets.

import { $, $$, api, button, el, forPeople, icon, onCart, plural, postJson, rupees, setCart, state } from "./core.js";

// "Masala Dosa (Large)" is a size of "Masala Dosa". "Veg Thali (Coastal)" is a dish of its own.
const SIZE = / \((Regular|Large|Combo|Special)\)$/;
export const baseName = (name) => name.replace(SIZE, "");
export const sizeOf = (name) => name.match(SIZE)?.[1] ?? "Standard";

export function photo(dishName, className = "photo") {
  const file = state.dishes[baseName(dishName)]?.photo;
  if (!file) return null; // no photo is better than a photo of something else
  const img = el("img", className);
  Object.assign(img, { src: `/static/photos/${file}`, alt: "", width: 480, height: 360, loading: "lazy", decoding: "async" });
  return img;
}

// The marks printed on food packets in India.
export function foodMark(vegType) {
  const mark = el("span", `mark ${vegType}`);
  mark.setAttribute("role", "img");
  mark.setAttribute("aria-label", { veg: "Vegetarian", egg: "Contains egg", nonveg: "Not vegetarian" }[vegType]);
  return mark;
}

export function rating(value) {
  const badge = el("span", value >= 4 ? "rating" : "rating low", icon("star"), value.toFixed(1));
  badge.setAttribute("aria-label", `Rated ${value} of 5`);
  return badge;
}

export const spice = (level) => (level ? `Spice ${level}/5` : "Not spicy");

// --- messages and sheets -----------------------------------------------------------

let toastTimer;
export function toast(message) {
  const box = $("#toast");
  box.textContent = message;
  box.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => (box.hidden = true), 5000);
}

export function openSheet(title, ...content) {
  const sheet = $("#sheet");
  const close = button("round", icon("close"), () => sheet.close(), "Close");
  sheet.replaceChildren(el("div", "sheet-head", el("h2", "", title), close), ...content);
  if (!sheet.open) sheet.showModal();
  return sheet;
}
export const closeSheet = () => $("#sheet").close();

// --- the ADD button ----------------------------------------------------------------

export async function setQuantity(dishId, quantity, start_new_cart = false) {
  try {
    setCart(await postJson("/api/cart/items", { dish_id: dishId, quantity, mode: "set", start_new_cart }));
    return true;
  } catch (error) {
    if (error.code !== "DIFFERENT_RESTAURANT") return toast(error.message);
    openSheet(
      "Start a new cart?",
      el("p", "", `Your cart has food from ${state.cart.restaurant_name}. An order comes from one restaurant, so adding this empties the cart first.`),
      el("div", "actions",
        button("primary", "Empty cart and add", async () => { closeSheet(); await setQuantity(dishId, quantity, true); }),
        button("plain", "Keep my cart", closeSheet)),
    );
  }
}

const inCart = (ids) => state.cart.lines.filter((line) => ids.includes(line.dish_id)).reduce((sum, line) => sum + line.quantity, 0);

// One size: ADD, then − 1 +. Several sizes: ADD opens the list of sizes.
export function addControl(dishes) {
  const box = el("div", "add");
  const ids = dishes.map((dish) => dish.id);
  box.draw = () => {
    const count = inCart(ids);
    const name = baseName(dishes[0].name);
    if (dishes.length > 1) {
      box.replaceChildren(button(count ? "add-button on" : "add-button", count ? `${count} added` : "ADD", () => openSizes(dishes), `Choose a size of ${name}`));
    } else if (!count) {
      box.replaceChildren(button("add-button", "ADD", () => setQuantity(ids[0], 1), `Add ${dishes[0].name}`));
    } else {
      box.replaceChildren(el("div", "stepper",
        button("", "−", () => setQuantity(ids[0], count - 1), `One less ${dishes[0].name}`),
        el("output", "", String(count)),
        button("", "+", () => setQuantity(ids[0], count + 1), `One more ${dishes[0].name}`)));
    }
  };
  box.draw();
  return box;
}
onCart(() => $$(".add").forEach((box) => box.draw?.()));

function openSizes(dishes) {
  const rows = dishes.map((dish) =>
    el("li", "size", el("div", "", el("p", "strong", `${sizeOf(dish.name)}, ${rupees(dish.price)}`), el("p", "quiet", `${spice(dish.spice_level)}, ${dish.eta_minutes} min, rated ${dish.rating}`)), addControl([dish])));
  openSheet(baseName(dishes[0].name), el("ul", "sizes", ...rows), button("primary wide", "Done", closeSheet));
}

// --- a dish, or several sizes of it ------------------------------------------------

const reason = (text) => text[0].toUpperCase() + forPeople(text).slice(1).replace("tree_nut", "tree nuts").replace(/ \((nonveg|egg)\)/, "");

export function dishRow(dishes, restaurantName) {
  const open = dishes.filter((dish) => dish.can_order).sort((a, b) => a.price - b.price);
  const dish = open[0] ?? dishes[0];
  const prices = (open.length ? open : dishes).map((d) => d.price);
  const low = Math.min(...prices), high = Math.max(...prices);
  const picture = photo(dish.name);
  const facts = [spice(dish.spice_level), `${dish.eta_minutes} min`, restaurantName];
  return el(
    "li", `dish${open.length ? "" : " blocked"}${picture ? "" : " bare"}`,
    el("div", "dish-text",
      foodMark(dish.veg_type),
      el("h3", "", open.length > 1 ? baseName(dish.name) : dish.name),
      el("p", "price", low === high ? rupees(low) : `${rupees(low)} to ${rupees(high)}`),
      open.length ? el("p", "quiet", facts.filter(Boolean).join(", ")) : el("p", "why", dish.blocked_reasons.map(reason).join(". "))),
    el("div", "dish-side", picture, open.length ? addControl(open) : null),
  );
}

// --- bills -------------------------------------------------------------------------

export function billLines(order) {
  return el("ul", "bill-lines", ...order.lines.map((line) =>
    el("li", "", el("span", "", `${line.quantity} × ${line.name}`), el("span", "number", rupees(line.line_total)))));
}
export const totalLine = (total, label = "To pay") => el("p", "total", el("span", "", label), el("span", "number", rupees(total)));

export const itemCount = (cart) => plural(cart.lines.reduce((sum, line) => sum + line.quantity, 0), "item");

// --- order progress, used by the order page and by Genie -----------------------------

export const STAGES = { PLACED: "Order placed", ACCEPTED: "Restaurant accepted", PREPARING: "Cooking", OUT_FOR_DELIVERY: "On the way", DELIVERED: "Delivered" };
export const isActive = (order) => !["DELIVERED", "CANCELLED"].includes(order.status);

export function progress(order, className = "stages") {
  const list = el("ol", className);
  const draw = (latest) => {
    const at = Object.keys(STAGES).indexOf(latest.status);
    if (at < 0) return list.replaceChildren(el("li", "now", "Cancelled"));
    list.replaceChildren(...Object.values(STAGES).map((name, i) => el("li", i < at ? "past" : i === at ? "now" : "", name)));
    list.children[at].setAttribute("aria-current", "step");
  };
  draw(order);
  // Ask again until it is delivered, or until this list is no longer on the page.
  let seen = false;
  const timer = setInterval(async () => {
    if (list.isConnected) seen = true;
    else if (seen) return clearInterval(timer);
    const latest = await api("GET", `/api/orders/${order.order_id}`).then((r) => r.json()).catch(() => null);
    if (!latest) return;
    draw(latest);
    list.dispatchEvent(new CustomEvent("progress", { detail: latest }));
    if (!isActive(latest)) clearInterval(timer);
  }, 6000);
  return list;
}
