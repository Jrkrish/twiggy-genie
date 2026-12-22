// The Genie page. No framework: it shows events from the server and sends messages back.
// Text from the AI or a menu is only ever set as text, never as HTML.

const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];
let token = localStorage.getItem("twiggy_token");
let busy = false;

// Make an element: el("p", "quiet", "Hello") or el("div", "", child, child)
function el(tag, className, ...children) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  node.append(...children.filter((child) => child !== null && child !== undefined));
  return node;
}

function button(className, label, onclick) {
  const node = el("button", className, label);
  node.type = "button";
  node.onclick = onclick;
  return node;
}

const rupees = (n) => "₹" + n.toLocaleString("en-IN");
const words = (list) => list.join(", ").replaceAll("_", " ");

async function api(method, path, body) {
  const response = await fetch(path, {
    method,
    headers: { "Content-Type": "application/json", ...(token && { Authorization: `Bearer ${token}` }) },
    body: body && JSON.stringify(body),
  });
  if (response.ok) return response;
  if (response.status === 401 && token) signOut();
  const problem = await response.json().catch(() => ({}));
  const detail = Array.isArray(problem.detail) ? "Something in the form is not right. Check it and try again." : problem.detail;
  const error = new Error(problem.message || detail || "Twiggy did not answer. Try again in a moment.");
  error.code = problem.error;
  throw error;
}
const getJson = async (path) => (await api("GET", path)).json();

// --- sign in and profile -----------------------------------------------------------

const account = $("#account");
let mode = "guest";

function setMode(next) {
  mode = next;
  for (const box of $$("[data-for]", account)) box.hidden = !box.dataset.for.split(" ").includes(mode);
  for (const field of $$("input, select", account)) field.disabled = Boolean(field.closest("[hidden]")); // hidden fields must not block the form
  for (const link of $$("#welcome [data-mode]")) link.hidden = link.dataset.mode === mode;
  $("#account-title").textContent = {
    guest: "Order food by telling Genie what you want. First, about you.",
    signup: "Your account keeps your orders, address and allergies.",
    login: "Sign in to pick up where you left off.",
  }[mode];
  $("#account-note").textContent = { guest: "No account needed.", signup: "Changed your mind?", login: "New here?" }[mode];
  $(".act", account).textContent = { guest: "Take my order", signup: "Create account", login: "Sign in" }[mode];
  $(".problem", account).textContent = "";
}
for (const link of $$("#welcome [data-mode]")) link.onclick = () => setMode(link.dataset.mode);

function readProfile(form) {
  const data = Object.fromEntries(new FormData(form));
  if (!data.name) delete data.name;
  return {
    ...data,
    allergens: (data.allergens || "").split(",").map((a) => a.trim()).filter(Boolean),
    budget: data.budget ? Number(data.budget) : null,
    address: data.address || null,
  };
}

account.onsubmit = async (event) => {
  event.preventDefault();
  const path = { guest: "/api/eval/token", signup: "/api/auth/signup", login: "/api/auth/login" }[mode];
  const submit = $(".act", account);
  submit.disabled = true;
  $(".problem", account).textContent = "";
  try {
    token = (await (await api("POST", path, readProfile(account))).json()).token;
    localStorage.setItem("twiggy_token", token);
    await start();
  } catch (error) {
    $(".problem", account).textContent = error.message;
  }
  submit.disabled = false;
};

function signOut() {
  localStorage.removeItem("twiggy_token");
  token = null;
  clearInterval(tracking);
  $("#profile-dialog").close();
  $("#app").hidden = true;
  $("#welcome").hidden = false;
  setMode(mode);
}
$("#sign-out").onclick = signOut;

let profile;
async function loadProfile() {
  profile = await getJson("/api/me");
  const eats = { veg: "vegetarian", eggetarian: "veg and egg", jain: "Jain", nonveg: "eats everything" }[profile.diet];
  $("#profile-button").textContent = [
    profile.city, eats, profile.allergens.length && `no ${words(profile.allergens)}`, profile.budget && `up to ${rupees(profile.budget)}`,
  ].filter(Boolean).join(", ");
  $("#profile-button").setAttribute("aria-label", `Change your details: ${$("#profile-button").textContent}`);
}

const profileForm = $("#profile-form");
$("#profile-button").onclick = () => {
  for (const name of ["city", "diet", "budget", "address"]) profileForm.elements[name].value = profile[name] ?? "";
  profileForm.elements.allergens.value = words(profile.allergens);
  $(".problem", profileForm).textContent = "";
  $("#profile-dialog").showModal();
};
$("#profile-cancel").onclick = () => $("#profile-dialog").close();
profileForm.onsubmit = async (event) => {
  event.preventDefault();
  try {
    await api("PUT", "/api/me", readProfile(profileForm));
    $("#profile-dialog").close();
    retireYes(); // the old preview was for the old address and rules
    await Promise.all([loadProfile(), loadCart()]);
  } catch (error) {
    $(".problem", profileForm).textContent = error.message;
  }
};

// --- cart --------------------------------------------------------------------------

function showCart(cart) {
  const lines = $("#cart-lines");
  lines.replaceChildren(el("h2", "", cart.restaurant_name || "Your cart"));
  if (!cart.lines.length) lines.append(el("p", "quiet", "Empty. Add a dish from the board, or ask Genie to."));
  for (const line of cart.lines) {
    const step = (label, sign, change) => {
      const node = button("", sign, () => setQuantity(line.dish_id, line.quantity + change));
      node.setAttribute("aria-label", `${label} ${line.name}`);
      return node;
    };
    lines.append(
      el("div", "held", el("span", "dish", line.name), el("span", "price", rupees(line.line_total)),
        el("div", "count", step("One less", "−", -1), el("output", "", String(line.quantity)), step("One more", "+", 1))),
    );
  }
  const summary = el("p", "", el("span", "price", rupees(cart.total)));
  if (cart.lines.length) summary.append(cart.over_budget ? `over your ${rupees(cart.budget)} limit` : `about ${cart.eta_minutes} min`);
  $("#cart-foot").replaceChildren(summary);
  if (cart.lines.length) $("#cart-foot").append(button("act", "Review order", () => send("Show me the order preview")));
  $("#cart-badge").textContent = rupees(cart.total);
  setBusy(busy);
}

const loadCart = async () => showCart(await getJson("/api/cart"));

async function setQuantity(dish_id, quantity) {
  try {
    showCart(await (await api("POST", "/api/cart/items", { dish_id, quantity, mode: "set" })).json());
    retireYes();
  } catch (error) {
    say("problem", error.message);
  }
}

function openCart(open) {
  $("#app").classList.toggle("show-cart", open);
  $("#cart-button").setAttribute("aria-expanded", open);
  $("#cart-button").firstChild.textContent = open ? "Back to chat " : "Cart ";
  $("#cart-badge").hidden = open;
}
$("#cart-button").onclick = () => openCart(!$("#app").classList.contains("show-cart"));
document.addEventListener("keydown", (event) => event.key === "Escape" && !$("#profile-dialog").open && openCart(false));

// --- the menu board ----------------------------------------------------------------

function dishRow(dish, restaurant) {
  const mark = el("span", `mark ${dish.veg_type}`);
  mark.role = "img";
  mark.ariaLabel = { veg: "Vegetarian", egg: "Contains egg", nonveg: "Not vegetarian" }[dish.veg_type];
  const add = button("", "Add", async () => {
    try {
      // An order comes from one restaurant, so the second press confirms leaving the first one.
      const start_new_cart = add.dataset.replace === "yes";
      showCart(await (await api("POST", "/api/cart/items", { dish_id: dish.id, start_new_cart })).json());
      add.textContent = "Added";
      delete add.dataset.replace;
      retireYes();
    } catch (error) {
      if (error.code !== "DIFFERENT_RESTAURANT") return say("problem", error.message);
      add.dataset.replace = "yes";
      add.textContent = "Empty cart and add";
    }
  });
  add.setAttribute("aria-label", `Add ${dish.name} from ${restaurant}`);
  const about = [restaurant, `${dish.eta_minutes} min`, dish.spice_level ? `spice ${dish.spice_level} of 5` : "not spicy", `rated ${dish.rating}`];
  return el("li", "row", mark, el("div", "", el("p", "dish", dish.name), el("p", "about", about.join(", "))), el("span", "price", rupees(dish.price)), add);
}

function showBoard(search) {
  const found = search.restaurants.map((r) => dishRow(r.dishes[0], r.name));
  const instead = found.length ? [] : search.alternatives.map((d) => dishRow(d, d.restaurant_name));
  const rows = [...found, ...instead];
  if (!rows.length) return;
  show(el("section", "board", el("h2", "", found.length ? "On the menu near you" : "Not available, but these are safe for you"), el("ul", "", ...rows)));
}

// --- chat --------------------------------------------------------------------------

const log = $("#log");
function show(node) {
  $("#empty").hidden = true;
  log.append(node);
  return node;
}
const say = (kind, text) => show(el("p", kind, text));
const toEnd = () => (log.scrollTop = log.scrollHeight);

// An old yes button must not outlive the preview it belonged to.
const retireYes = () => $$(".bill .pay", log).forEach((yes) => yes.remove());

const yesButton = (label) => button("act pay", label, () => send("Yes, place the order"));

function bill(title, order, address, ...rest) {
  const items = order.lines.map((l) => el("li", "", el("span", "", String(l.quantity)), el("span", "", l.name), el("span", "", rupees(l.line_total))));
  return el(
    "section", "bill", el("h2", "", title), el("ul", "items", ...items),
    el("p", "sum", el("span", "", "Total"), el("span", "price", rupees(order.total))),
    el("p", "quiet", `To ${address}, about ${order.eta_minutes} min`), ...rest,
  );
}

const STAGES = { PLACED: "Placed", ACCEPTED: "Accepted", PREPARING: "Cooking", OUT_FOR_DELIVERY: "On the way", DELIVERED: "Delivered" };
let tracking;

function showOrder(order) {
  const stages = el("ol", "stages");
  const card = show(bill(`Ordered from ${order.restaurant_name}`, order, order.delivery_address, stages));
  const draw = ({ status }) => {
    if (status === "CANCELLED") return stages.replaceWith(el("p", "caution", "Cancelled"));
    const at = Object.keys(STAGES).indexOf(status);
    stages.replaceChildren(...Object.values(STAGES).map((name, i) => el("li", i < at ? "past" : i === at ? "now" : "", name)));
    stages.children[at].setAttribute("aria-current", "step");
  };
  draw(order);
  clearInterval(tracking);
  tracking = setInterval(async () => {
    const latest = await getJson(`/api/orders/${order.order_id}`).catch(() => null);
    if (latest) draw(latest);
    if (!card.isConnected || ["DELIVERED", "CANCELLED"].includes(latest?.status)) clearInterval(tracking);
  }, 8000);
}

const handlers = {
  text(text, turn) {
    turn.words ??= say("genie", "");
    turn.words.textContent = (turn.words.textContent + text).trimStart();
  },
  text_reset(_, turn) {
    if (turn.words) turn.words.textContent = ""; // Genie was cut off and is saying it again
  },
  tool_start(call, turn) {
    turn.words = null; // text after a step starts a new paragraph
    const step = el("details", "step", el("summary", "", el("span", "", call.name.replaceAll("_", " "))));
    turn.steps[call.id] = { step: show(step), call };
  },
  tool_end(end, turn) {
    const { step, call } = turn.steps[end.id];
    step.classList.toggle("refused", !end.ok);
    $("summary span", step).textContent = end.summary;
    step.append(el("pre", "", `${call.name}(${JSON.stringify(call.arguments)})\n\n${JSON.stringify(end.result, null, 2)}`));
    if (call.name === "search_restaurants" && end.ok) showBoard(end.result);
  },
  cart: showCart,
  profile: loadProfile,
  preview(preview) {
    retireYes();
    const cautions = preview.warnings.map((warning) => el("p", "caution", warning));
    show(bill(`Your order from ${preview.cart.restaurant_name}`, preview.cart, preview.delivery_address, ...cautions, yesButton(`Yes, order for ${rupees(preview.cart.total)}`)));
  },
  confirm_again: (data) => show(el("section", "bill", el("h2", "", "Checking once more"), el("p", "caution", data.message), yesButton("Yes, I’m sure"))),
  order: showOrder,
  error: (data) => say("problem", data.message),
};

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
  for (const node of $$("#composer button, .board button, .bill button, #cart button, #new-chat")) node.disabled = value;
}

async function send(message) {
  if (busy || !message.trim()) return;
  openCart(false);
  retireYes();
  say("you", message.trim());
  const began = Date.now();
  const waiting = show(el("p", "quiet", "Genie is on it"));
  waiting.setAttribute("aria-live", "off"); // the seconds are for the eye, not worth reading out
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
    say("problem", error instanceof TypeError ? "The connection dropped. Reload the page to see where your order stands." : error.message);
  }
  clearInterval(clock);
  waiting.remove();
  setBusy(false);
  toEnd();
  $("#message").focus({ preventScroll: true });
}

const box = $("#message");
$("#composer").onsubmit = (event) => {
  event.preventDefault();
  if (busy) return;
  send(box.value);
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
  box.style.height = box.scrollHeight + "px";
};

for (const idea of ["Something spicy under ₹300, in 30 minutes", "Kuch halka khilao, zyada mirchi nahi", "Dinner for four under ₹1,200"]) {
  $("#ideas").append(button("", idea, () => send(idea)));
}

const empty = $("#empty");
function clearLog() {
  clearInterval(tracking);
  log.replaceChildren(empty);
  empty.hidden = false;
}
$("#new-chat").onclick = async () => {
  try {
    await api("DELETE", "/api/chat");
    clearLog();
    openCart(false);
  } catch (error) {
    say("problem", error.message);
  }
};

async function start() {
  clearLog();
  const [turns, orders] = await Promise.all([getJson("/api/chat"), getJson("/api/orders"), loadProfile(), loadCart()]);
  $("#welcome").hidden = true;
  $("#app").hidden = false;
  for (const turn of turns) {
    say("you", turn.user);
    say("genie", turn.genie);
  }
  if (orders.length && !["DELIVERED", "CANCELLED"].includes(orders[0].status)) showOrder(orders[0]);
  toEnd();
  box.focus();
}

if (token) start().catch(signOut);
else signOut();
