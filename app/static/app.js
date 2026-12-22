// The Genie page. No framework: it shows events from the server and sends messages back.
// Text from the AI or a menu is only ever set with textContent, never as HTML.

const $ = (selector, root = document) => root.querySelector(selector);
let token = localStorage.getItem("twiggy_token");
let busy = false;

// Make an element: el("p", "meta", "Hello") or el("div", "", child, child)
function el(tag, className = "", ...children) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  node.append(...children);
  return node;
}

const rupees = (n) => "₹" + n.toLocaleString("en-IN");

async function api(method, path, body) {
  const response = await fetch(path, {
    method,
    headers: { "Content-Type": "application/json", ...(token && { Authorization: `Bearer ${token}` }) },
    body: body && JSON.stringify(body),
  });
  if (response.ok) return response;
  if (response.status === 401 && token) signOut();
  const problem = await response.json().catch(() => ({}));
  const detail = Array.isArray(problem.detail) ? "Please check the form and try again." : problem.detail;
  throw new Error(problem.message || detail || "Something went wrong. Please try again.");
}

// --- sign in and profile -----------------------------------------------------------

for (const box of document.querySelectorAll(".profile-fields")) box.append($("#profile-template").content.cloneNode(true));

let mode = "guest";
function setMode(next) {
  mode = next;
  for (const button of document.querySelectorAll("[data-mode]")) button.setAttribute("aria-pressed", button.dataset.mode === mode);
  for (const box of document.querySelectorAll("[data-for]")) {
    box.hidden = !box.dataset.for.split(" ").includes(mode);
    for (const input of box.querySelectorAll("input, select")) input.disabled = box.hidden; // hidden fields must not block the form
  }
  const address = $("#account .address");
  address.hidden = mode !== "signup";
  $("#account .primary").textContent = { guest: "Start ordering", signup: "Create account", login: "Sign in" }[mode];
  $("#account .form-error").textContent = "";
}
for (const button of document.querySelectorAll("[data-mode]")) button.onclick = () => setMode(button.dataset.mode);

function readProfile(form) {
  const data = Object.fromEntries(new FormData(form));
  return {
    ...data,
    allergens: (data.allergens || "").split(",").map((a) => a.trim()).filter(Boolean),
    budget: data.budget ? Number(data.budget) : null,
    address: data.address || null,
  };
}

$("#account").onsubmit = async (event) => {
  event.preventDefault();
  const form = event.target;
  const path = { guest: "/api/eval/token", signup: "/api/auth/signup", login: "/api/auth/login" }[mode];
  const body = readProfile(form);
  if (!body.name) delete body.name;
  form.querySelector(".primary").disabled = true;
  try {
    token = (await (await api("POST", path, body)).json()).token;
    localStorage.setItem("twiggy_token", token);
    await start();
  } catch (error) {
    $(".form-error", form).textContent = error.message;
  }
  form.querySelector(".primary").disabled = false;
};

function signOut() {
  localStorage.removeItem("twiggy_token");
  token = null;
  $("#app").hidden = true;
  $("#welcome").hidden = false;
  setMode(mode);
}
$("#sign-out").onclick = signOut;

let profile;
async function loadProfile() {
  profile = await (await api("GET", "/api/me")).json();
  const diet = { veg: "Vegetarian", eggetarian: "Eggetarian", jain: "Jain", nonveg: "Eats everything" }[profile.diet];
  const allergies = profile.allergens.length ? "no " + profile.allergens.join(", ").replaceAll("_", " ") : "no allergies";
  $("#profile-button").textContent = [profile.city, diet, allergies, profile.budget && `${rupees(profile.budget)} budget`].filter(Boolean).join(" · ");
}

$("#profile-button").onclick = () => {
  const form = $("#profile-form");
  for (const name of ["city", "diet", "budget", "address"]) form.elements[name].value = profile[name] ?? "";
  form.elements.allergens.value = profile.allergens.join(", ").replaceAll("_", " ");
  $(".form-error", form).textContent = "";
  $("#profile-dialog").showModal();
};
$("#profile-cancel").onclick = () => $("#profile-dialog").close();
$("#profile-form").onsubmit = async (event) => {
  event.preventDefault();
  try {
    await api("PUT", "/api/me", readProfile(event.target));
    $("#profile-dialog").close();
    await Promise.all([loadProfile(), loadCart()]);
  } catch (error) {
    $(".form-error", event.target).textContent = error.message;
  }
};

// --- cart --------------------------------------------------------------------------

const lineItem = (line) => el("li", "", el("span", "", `${line.quantity} ×`), el("span", "", line.name), el("span", "", rupees(line.line_total)));

function showCart(cart) {
  const ticket = el("div", "ticket", el("h2", "", cart.restaurant_name || "Your cart"));
  if (!cart.lines.length) ticket.append(el("p", "meta", "Nothing here yet. Tell Genie what you want."));
  else {
    const list = el("ul", "lines");
    for (const line of cart.lines) {
      const less = el("button", "", "−");
      const more = el("button", "", "+");
      less.setAttribute("aria-label", `One less ${line.name}`);
      more.setAttribute("aria-label", `One more ${line.name}`);
      less.onclick = () => setQuantity(line.dish_id, line.quantity - 1);
      more.onclick = () => setQuantity(line.dish_id, line.quantity + 1);
      const item = lineItem(line);
      item.append(el("span", "stepper", less, more));
      list.append(item);
    }
    ticket.append(list, el("div", "total", el("span", "", "Total"), el("span", "", rupees(cart.total))));
    if (cart.eta_minutes) ticket.append(el("p", "meta", `About ${cart.eta_minutes} min`));
    if (cart.over_budget) ticket.append(el("p", "over", `Over your ${rupees(cart.budget)} budget`));
  }
  $("#cart").replaceChildren(ticket);
  $("#cart-badge").textContent = rupees(cart.total);
}

async function loadCart() {
  showCart(await (await api("GET", "/api/cart")).json());
}

async function setQuantity(dish_id, quantity) {
  if (busy) return; // Genie may be changing the cart right now
  try {
    showCart(await (await api("POST", "/api/cart/items", { dish_id, quantity, mode: "set" })).json());
    retireButtons(); // an earlier preview no longer matches the cart
  } catch (error) {
    say("problem", error.message);
  }
}
$("#cart-button").onclick = () => $("#app").classList.toggle("show-cart");

// --- chat --------------------------------------------------------------------------

const log = $("#log");
function show(node) {
  const atBottom = log.scrollHeight - log.scrollTop - log.clientHeight < 120;
  $("#empty").hidden = true;
  log.append(node);
  if (atBottom) log.scrollTop = log.scrollHeight;
  return node;
}
const say = (kind, text) => show(el("p", `said ${kind}`, text));

// Yes buttons on old previews stop working once something newer happens.
function retireButtons() {
  for (const row of log.querySelectorAll(".card .row")) row.remove();
}

function yesButtons(label) {
  const yes = el("button", "primary", label);
  yes.onclick = () => send("Yes, place the order");
  return el("div", "row", yes);
}

function orderCard(title, cart, address, ...extra) {
  const list = el("ul", "lines", ...cart.lines.map(lineItem));
  return el(
    "div", "card", el("h3", "", title), list,
    el("div", "total", el("span", "", "Total"), el("span", "", rupees(cart.total))),
    el("p", "meta", `To ${address}, about ${cart.eta_minutes} min`), ...extra,
  );
}

const handlers = {
  text(text, turn) {
    turn.bubble ??= say("genie", "");
    turn.bubble.textContent += text;
    turn.bubble.hidden = !turn.bubble.textContent.trim();
  },
  tool_start(call, turn) {
    turn.bubble = null; // text after a tool call starts a new paragraph
    const box = el("details", "tool", el("summary", "", el("span", "", call.name.replaceAll("_", " "))));
    turn.tools[call.id] = { box: show(box), call };
  },
  tool_end(end, turn) {
    const { box, call } = turn.tools[end.id];
    box.classList.add(end.ok ? "ok" : "refused");
    $("summary span", box).textContent = end.summary;
    box.append(el("pre", "", `${call.name}(${JSON.stringify(call.arguments)})\n\n${JSON.stringify(end.result, null, 2)}`));
  },
  cart: showCart,
  profile: loadProfile,
  preview(preview) {
    retireButtons();
    const warnings = preview.warnings.map((w) => el("p", "warning", w));
    show(orderCard(`Preview from ${preview.cart.restaurant_name}`, preview.cart, preview.delivery_address, ...warnings, yesButtons(`Yes, order for ${rupees(preview.cart.total)}`)));
  },
  confirm_again(data) {
    show(el("div", "card", el("h3", "", "Are you sure?"), el("p", "warning", data.message), yesButtons("Yes, I'm sure")));
  },
  order(order) {
    show(orderCard(`Order placed with ${order.restaurant_name}`, order, order.delivery_address));
  },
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

function setBusy(value) {
  busy = value;
  $("#composer button").disabled = value;
  for (const button of log.querySelectorAll(".card button")) button.disabled = value;
}

async function send(message) {
  if (busy || !message.trim()) return;
  setBusy(true);
  retireButtons();
  say("user", message.trim());
  log.scrollTop = log.scrollHeight;
  const thinking = show(el("p", "thinking", "Genie is thinking"));
  const turn = { bubble: null, tools: {} };
  try {
    const response = await api("POST", "/api/chat", { message });
    for await (const [name, data] of readEvents(response)) {
      handlers[name]?.(data, turn);
      if (name !== "done") log.append(thinking); // keep it last
      if (log.scrollHeight - log.scrollTop - log.clientHeight < 400) log.scrollTop = log.scrollHeight;
    }
  } catch (error) {
    say("problem", error instanceof TypeError ? "The connection dropped. Reload to see where things stand." : error.message);
  }
  thinking.remove();
  setBusy(false);
  $("#message").focus();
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

for (const idea of ["Something spicy under ₹300, in 30 minutes", "A light lunch, nothing fried", "Kuch meetha khilao, under ₹200"]) {
  const button = el("button", "", idea);
  button.onclick = () => send(idea);
  $("#ideas").append(button);
}

function clearLog() {
  log.replaceChildren($("#empty"));
  $("#empty").hidden = false;
}
$("#new-chat").onclick = async () => {
  if (busy) return;
  await api("DELETE", "/api/chat");
  clearLog();
};

async function start() {
  clearLog();
  await Promise.all([loadProfile(), loadCart()]);
  const turns = await (await api("GET", "/api/chat")).json();
  $("#welcome").hidden = true;
  $("#app").hidden = false;
  for (const turn of turns) {
    say("user", turn.user);
    say("genie", turn.genie);
  }
  log.scrollTop = log.scrollHeight;
  $("#message").focus();
}

if (token) start().catch(signOut);
else signOut();
