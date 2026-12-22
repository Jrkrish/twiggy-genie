// Starts the app: signing in, the profile, and which screen each address shows.

import { $, $$, EMPTY_CART, api, button, el, getJson, link, loadCart, onCart, plural, postJson, rupees, setCart, state, words } from "./core.js";
import { closeSheet, itemCount, openSheet, toast } from "./ui.js";
import { cart, order, orders } from "./checkout.js";
import { home, restaurant, search } from "./shop.js";
import { startGenie } from "./genie.js";

// --- the profile form, shared by the first screen and "edit profile" -------------------

const DIETS = [["veg", "Vegetarian"], ["eggetarian", "Veg and egg"], ["jain", "Jain"], ["nonveg", "Everything"]];
const CITIES = ["Bengaluru", "Mumbai", "Delhi", "Hyderabad", "Chennai", "Pune"];
const ALLERGENS = [["peanut", "Peanut"], ["tree_nut", "Tree nuts"], ["dairy", "Dairy"], ["gluten", "Gluten"], ["egg", "Egg"], ["soy", "Soy"], ["shellfish", "Shellfish"]];

const field = (label, input) => el("label", "field", label, input);
function input(name, value = "", extra = {}) {
  const node = el("input", "");
  Object.assign(node, { name, value: value ?? "" }, extra);
  return node;
}
function choices(name, type, options, chosen) {
  return el("div", "choices", ...options.map(([value, label]) => el("label", "choice", input(name, value, { type, checked: chosen.includes(value) }), el("span", "", label))));
}

function profileFields(profile, withAddress) {
  const city = el("select", "", ...CITIES.map((name) => new Option(name, name, false, name === profile.city)));
  city.name = "city";
  const known = ALLERGENS.map(([value]) => value);
  return [
    field("Deliver in", city),
    withAddress && field("Address", input("address", profile.address, { maxLength: 300, autocomplete: "street-address" })),
    el("fieldset", "", el("legend", "", "I eat"), choices("diet", "radio", DIETS, [profile.diet])),
    el("fieldset", "", el("legend", "", "I’m allergic to"), choices("allergens", "checkbox", ALLERGENS, profile.allergens),
      field("Anything else", input("other", profile.allergens.filter((a) => !known.includes(a)).join(", "), { placeholder: "For example mustard", autocomplete: "off" }))),
    withAddress && field("Budget per order in ₹", input("budget", profile.budget, { type: "number", min: 1, inputMode: "numeric" })),
  ];
}

function readProfile(form) {
  const data = new FormData(form);
  const text = (name) => (data.get(name) || "").trim();
  const body = {
    city: text("city"), diet: text("diet"), address: text("address") || null, budget: text("budget") ? Number(text("budget")) : null,
    allergens: [...data.getAll("allergens"), ...text("other").split(",").map((a) => a.trim()).filter(Boolean)],
  };
  for (const name of ["email", "password", "name"]) if (text(name)) body[name] = text(name);
  return body;
}

// --- signing in ----------------------------------------------------------------------

const account = $("#account");
const NEW_PERSON = { city: "Bengaluru", diet: "veg", allergens: [], address: "", budget: null };
const MODES = {
  guest: { title: "Where and what do you eat?", submit: "Show restaurants", path: "/api/eval/token" },
  signup: { title: "Create your account", submit: "Create account", path: "/api/auth/signup" },
  login: { title: "Sign in", submit: "Sign in", path: "/api/auth/login" },
};

function showAccount(mode) {
  const { title, submit, path } = MODES[mode];
  const login = [
    field("Email", input("email", "", { type: "email", required: true, autocomplete: "email" })),
    field("Password", input("password", "", { type: "password", required: true, minLength: 8, autocomplete: mode === "login" ? "current-password" : "new-password" })),
  ];
  const problem = el("p", "problem");
  problem.setAttribute("role", "alert");
  const go = el("button", "primary wide", submit);
  const others = { guest: ["signup", "login"], signup: ["guest", "login"], login: ["guest", "signup"] }[mode];
  const label = { guest: "Continue as a guest", signup: "Create an account", login: "I have an account" };
  account.replaceChildren(
    ...[el("h2", "", title), mode === "signup" && field("Name", input("name", "", { autocomplete: "given-name", maxLength: 100 })), mode !== "guest" && login, mode !== "login" && profileFields(NEW_PERSON, mode === "signup"),
      problem, go, el("div", "actions", ...others.map((other) => button("inline", label[other], () => showAccount(other))))].flat().filter(Boolean),
  );
  account.onsubmit = async (event) => {
    event.preventDefault();
    go.disabled = true;
    problem.textContent = "";
    try {
      state.token = (await postJson(path, readProfile(account))).token;
      localStorage.setItem("twiggy_token", state.token);
      location.hash = "#/";
      await start();
    } catch (error) {
      problem.textContent = error.message;
    }
    go.disabled = false;
  };
}

function signOut() {
  localStorage.removeItem("twiggy_token");
  state.token = null;
  setCart(EMPTY_CART);
  closeSheet();
  $("#app").hidden = true;
  $("#welcome").hidden = false;
  showAccount("guest");
}
addEventListener("signed-out", signOut);

// --- profile ---------------------------------------------------------------------------

async function loadProfile() {
  state.profile = await getJson("/api/me");
  const { city, address, diet, allergens } = state.profile;
  $("#place-city").textContent = city;
  $("#place-address").textContent = address;
  $("#who").textContent = [DIETS.find(([value]) => value === diet)[1], allergens.length && `no ${words(allergens)}`].filter(Boolean).join(", ");
}

function editProfile() {
  const problem = el("p", "problem");
  problem.setAttribute("role", "alert");
  const form = el("form", "stack", ...profileFields(state.profile, true).filter(Boolean), problem, el("button", "primary wide", "Save"), button("plain", "Sign out", signOut));
  form.onsubmit = async (event) => {
    event.preventDefault();
    try {
      await api("PUT", "/api/me", readProfile(form));
      closeSheet();
      await Promise.all([loadProfile(), loadCart()]);
      route();
    } catch (error) {
      problem.textContent = error.message;
    }
  };
  openSheet("Your details", form);
}
for (const node of $$("[data-edit-profile]")) node.onclick = editProfile;
addEventListener("edit-profile", editProfile);
addEventListener("profile-changed", async () => { await loadProfile(); if (!location.hash.startsWith("#/genie")) route(); });

// --- screens -----------------------------------------------------------------------------

async function credits(page) {
  const photos = Object.entries(state.dishes).filter(([, d]) => d.photo).sort();
  page.replaceChildren(el("h1", "", "Photo credits"), el("p", "", "Photos are from Wikimedia Commons, resized and cropped. Each keeps its own license."),
    el("ul", "credits", ...photos.map(([name, d]) => el("li", "", `${name}: `, link("inline", d.source, d.by || "Unknown author"), ", ", d.license_url ? link("inline", d.license_url, d.license) : d.license))));
}

const page = $("#page");
let shown = 0;
async function route() {
  const [name, value] = location.hash.replace(/^#\//, "").split("/").map(decodeURIComponent);
  document.body.classList.toggle("genie-open", name === "genie");
  document.body.classList.toggle("cart-open", name === "cart");
  for (const tab of $$("[data-tab]")) tab.toggleAttribute("aria-current", tab.dataset.tab === (name || "home"));
  if (name === "genie") return;
  const screens = { "": home, search, restaurant, cart, orders, order, credits };
  const mine = ++shown;
  const view = el("div", "view"); // built off the page, so a slow screen cannot replace a newer one
  if (name !== "search") $("#search").value = "";
  page.setAttribute("aria-busy", "true");
  try {
    await (screens[name] ?? home)(view, value);
  } catch (error) {
    view.replaceChildren(el("div", "empty", el("h1", "", "This did not load"), el("p", "", error.message), button("primary", "Try again", route)));
  }
  if (mine !== shown) return;
  page.replaceChildren(view);
  page.removeAttribute("aria-busy");
  scrollTo(0, 0);
}
addEventListener("hashchange", () => state.token && (closeSheet(), route()));

$("#search-form").onsubmit = (event) => {
  event.preventDefault();
  const text = $("#search").value.trim();
  location.hash = text ? `#/search/${encodeURIComponent(text)}` : "#/";
};

onCart((latest) => {
  const count = latest.lines.reduce((sum, line) => sum + line.quantity, 0);
  $("#cart-count").textContent = count || "";
  $("#cart-bar").hidden = !count;
  $("#cart-bar-text").textContent = `${itemCount(latest)}, ${rupees(latest.total)}`;
  if (location.hash === "#/cart" && page.firstChild) cart(page.firstChild);
});

async function start() {
  state.dishes = await getJson("/static/dishes.json");
  await Promise.all([loadProfile(), loadCart()]);
  $("#welcome").hidden = true;
  $("#app").hidden = false;
  await Promise.all([route(), startGenie()]);
}

if (state.token) start().catch(signOut);
else signOut();
