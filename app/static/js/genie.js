// Genie, the assistant in the side panel. It sends messages and shows the events that come back.

import { $, $$, api, button, el, forPeople, getJson, onCart, rupees, setCart, state } from "./core.js";
import { billLines, dishRow, isActive, itemCount, progress, totalLine } from "./ui.js";

const log = $("#log");
const box = $("#message");
let busy = false;

function show(node) {
  $("#hello").hidden = true;
  log.append(node);
  return node;
}
const say = (kind, text) => show(el("p", kind, text));
const toEnd = () => (log.scrollTop = log.scrollHeight);

// An old yes button must not outlive the preview it belonged to.
const retireYes = () => $$(".yes", log).forEach((yes) => yes.remove());
const yesButton = (label) => button("primary yes", label, () => ask("Yes, place the order"));

const handlers = {
  text(text, turn) {
    turn.words ??= say("genie", "");
    turn.words.textContent = (turn.words.textContent + text).trimStart();
  },
  tool_start(call, turn) {
    turn.words = null; // text after a step starts a new paragraph
    const step = el("details", "step", el("summary", "", call.name.replaceAll("_", " ")));
    turn.steps[call.id] = { step: show(step), call };
  },
  tool_end(end, turn) {
    const { step, call } = turn.steps[end.id];
    step.classList.add(end.ok ? "done" : "refused");
    $("summary", step).textContent = forPeople(end.summary);
    step.append(el("pre", "", `${call.name}(${JSON.stringify(call.arguments)})\n\n${JSON.stringify(end.result, null, 2)}`));
    if (call.name !== "search_restaurants" || !end.ok) return;
    const { restaurants, alternatives } = end.result;
    const found = restaurants.map((r) => dishRow([r.dishes[0]], r.name));
    const rows = found.length ? found : alternatives.map((d) => dishRow([d], d.restaurant_name));
    if (rows.length) show(el("ul", "dishes small", ...rows));
  },
  cart: setCart,
  profile: () => dispatchEvent(new Event("profile-changed")),
  preview(preview) {
    retireYes();
    show(el("section", "card", el("h3", "", `Your order from ${preview.cart.restaurant_name}`), billLines(preview.cart), totalLine(preview.cart.total),
      el("p", "quiet", `To ${preview.delivery_address}, about ${preview.cart.eta_minutes} min`),
      ...preview.warnings.map((text) => el("p", "notice", forPeople(text))), yesButton(`Yes, order for ${rupees(preview.cart.total)}`)));
  },
  confirm_again: (data) => show(el("section", "card", el("h3", "", "Are you sure?"), el("p", "", forPeople(data.message)), yesButton("Yes, I’m sure"))),
  order: showOrder,
  error: (data) => say("problem", data.message),
};

function showOrder(order) {
  show(el("section", "card", el("h3", "", `Ordered from ${order.restaurant_name}`), billLines(order), totalLine(order.total, "Total"), progress(order, "stages small")));
}

// The server answers with "event: name / data: json" blocks separated by blank lines.
async function* readEvents(response) {
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  let waiting = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) return;
    waiting += value;
    const blocks = waiting.split("\n\n");
    waiting = blocks.pop();
    for (const block of blocks) {
      const [, name, data] = block.match(/^event: (.*)\ndata: (.*)$/s);
      yield [name, JSON.parse(data)];
    }
  }
}

// While Genie works, nothing else may change the cart or order.
function setBusy(value) {
  busy = value;
  document.body.classList.toggle("busy", value);
  for (const node of $$("#composer button, #new-chat, .yes, .idea")) node.disabled = value;
}

export function openGenie() {
  // On a phone Genie is a screen of its own, so the back button leaves it.
  if (getComputedStyle($("#genie")).position === "fixed") location.hash = "#/genie";
  box.focus({ preventScroll: true });
}

export async function ask(message) {
  if (busy || !message.trim()) return;
  openGenie();
  retireYes();
  say("you", message.trim());
  const began = Date.now();
  const waiting = show(el("p", "quiet", "Genie is on it"));
  const clock = setInterval(() => (waiting.textContent = `Genie is on it, ${Math.round((Date.now() - began) / 1000)} s`), 1000);
  setBusy(true);
  toEnd();
  const turn = { words: null, steps: {} };
  try {
    const response = await api("POST", "/api/chat", { message });
    for await (const [name, data] of readEvents(response)) {
      const reading = log.scrollHeight - log.scrollTop - log.clientHeight > 160; // scrolled up on purpose
      handlers[name]?.(data, turn);
      log.append(waiting);
      setBusy(true); // covers buttons that just appeared
      if (!reading) toEnd();
    }
  } catch (error) {
    say("problem", error instanceof TypeError ? "The connection dropped. Check Your orders to see where things stand." : error.message);
  }
  clearInterval(clock);
  waiting.remove();
  setBusy(false);
  toEnd();
}

$("#composer").onsubmit = (event) => {
  event.preventDefault();
  if (busy) return;
  ask(box.value);
  box.value = "";
  box.style.height = "";
};
box.onkeydown = (event) => {
  if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
    event.preventDefault();
    $("#composer").requestSubmit();
  }
};
box.oninput = () => {
  box.style.height = "auto";
  box.style.height = `${box.scrollHeight}px`;
};

const hello = $("#hello");
function clear() {
  log.replaceChildren(hello);
  hello.hidden = false;
}
$("#new-chat").onclick = async () => {
  await api("DELETE", "/api/chat").then(clear, (error) => say("problem", error.message));
};

// The live cart under the chat
onCart((cart) => {
  retireYes(); // whatever was previewed is no longer what is in the cart
  const panel = $("#live-cart");
  if (!cart.lines.length) return panel.replaceChildren(el("p", "quiet", "Your cart is empty"));
  const more = el("a", "primary", "Go to cart");
  more.href = "#/cart";
  panel.replaceChildren(
    el("div", "live-lines", el("h3", "", cart.restaurant_name), billLines(cart)),
    el("div", "live-foot", el("p", "", el("strong", "number", rupees(cart.total)), ` ${itemCount(cart)}${cart.over_budget ? ", over budget" : ""}`), more));
});

export async function startGenie() {
  clear();
  const [turns, orders] = await Promise.all([getJson("/api/chat"), getJson("/api/orders")]);
  for (const turn of turns) {
    say("you", turn.user);
    say("genie", turn.genie);
  }
  if (orders.length && isActive(orders[0])) showOrder(orders[0]);
  toEnd();
}
