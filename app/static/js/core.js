// Shared basics: making elements, calling the API, and the state every screen reads.
// Text from the server, a menu or the AI is only ever added as text, never as HTML.

export const $ = (selector, root = document) => root.querySelector(selector);
export const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];

const real = (children) => children.flat().filter((child) => child !== null && child !== undefined && child !== false && child !== "");

// el("p", "quiet", "Hello") or el("div", "", child, child). Empty children are skipped.
export function el(tag, className, ...children) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  node.append(...real(children));
  return node;
}

// Replace everything inside a node, skipping empty children in the same way.
export const fill = (node, ...children) => node.replaceChildren(...real(children));

export function button(className, label, onclick, name) {
  const node = el("button", className, label);
  node.type = "button";
  node.onclick = onclick;
  if (name) node.setAttribute("aria-label", name);
  return node;
}

export function link(className, href, ...children) {
  const node = el("a", className, ...children);
  node.href = href;
  return node;
}

// Icons live once in index.html as <symbol>s.
export function icon(name) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("class", "icon");
  svg.setAttribute("aria-hidden", "true");
  const use = document.createElementNS("http://www.w3.org/2000/svg", "use");
  use.setAttribute("href", `#i-${name}`);
  svg.append(use);
  return svg;
}

export const rupees = (n) => "₹" + n.toLocaleString("en-IN");
export const words = (list) => list.join(", ").replaceAll("_", " ");
export const plural = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;

export const EMPTY_CART = { lines: [], total: 0, restaurant_name: null };
export const state = {
  token: localStorage.getItem("twiggy_token"),
  profile: null,
  cart: EMPTY_CART,
  dishes: {}, // dish name -> { cuisine, veg_type, photo }
};

const cartWatchers = [];
export const onCart = (fn) => cartWatchers.push(fn);
export function setCart(cart) {
  state.cart = cart;
  for (const fn of cartWatchers) fn(cart);
}

// Server messages are written for an AI: reword them for the person reading.
export const forPeople = (text) => text.split(" This cannot be")[0].split(" NO order")[0]
  .replaceAll("the user's", "your").replaceAll("this user", "you").replace(/Rs (\d+)/g, (_, n) => rupees(Number(n)));

export async function api(method, path, body) {
  const response = await fetch(path, {
    method,
    headers: { "Content-Type": "application/json", ...(state.token && { Authorization: `Bearer ${state.token}` }) },
    body: body && JSON.stringify(body),
  });
  if (response.ok) return response;
  if (response.status === 401 && state.token) dispatchEvent(new Event("signed-out"));
  const problem = await response.json().catch(() => ({}));
  const detail = Array.isArray(problem.detail) ? "Something in the form is not right. Check it and try again." : problem.detail;
  const error = new Error(forPeople(problem.message || detail || "Twiggy did not answer. Try again in a moment."));
  error.code = problem.error;
  throw error;
}
export const getJson = async (path) => (await api("GET", path)).json();
export const postJson = async (path, body) => (await api("POST", path, body)).json();
export const loadCart = async () => setCart(await getJson("/api/cart"));
