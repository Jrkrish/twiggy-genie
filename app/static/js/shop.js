// Finding food: the home page, search results and a restaurant's menu.

import { $, button, el, fill, getJson, icon, link, rupees, state, words } from "./core.js";
import { baseName, dishRow, photo, rating } from "./ui.js";
import { ask } from "./genie.js";

const filters = { sort_by: "rating" };

function query(extra) {
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries({ ...filters, ...extra })) if (value) params.set(key, value);
  return `/api/restaurants?${params}`;
}

// Photos follow the same rules as food: nobody is shown a dish they cannot eat. (The server enforces it for orders.)
const VEG_OK = { veg: ["veg"], jain: ["veg"], eggetarian: ["veg", "egg"], nonveg: ["veg", "egg", "nonveg"] };
function mayEat(name, dish) {
  const { diet, allergens } = state.profile;
  return VEG_OK[diet].includes(dish.veg_type) && (diet !== "jain" || dish.jain)
    && !allergens.some((a) => dish.allergens.includes(a) || name.toLowerCase().includes(a.replaceAll("_", " ")));
}
const photographed = (cuisine) => Object.entries(state.dishes).filter(([name, d]) => d.photo && d.cuisine === cuisine && mayEat(name, d)).map(([name]) => name);

// One dish from each cuisine, then a second from each, and so on.
function cravings(cuisines) {
  const lists = [...cuisines].map(photographed);
  const rounds = Math.max(0, ...lists.map((list) => list.length));
  return Array.from({ length: rounds }, (_, i) => lists.map((list) => list[i])).flat().filter(Boolean);
}

// A photo of something this restaurant sells. Each next one of the same cuisine gets a different dish.
function coverPhoto(r, turn) {
  const names = photographed(r.cuisine);
  const n = (turn[r.cuisine] = (turn[r.cuisine] ?? -1) + 1);
  return names.length > 0 && photo(names[n % names.length]);
}

function restaurantCard(r, turn) {
  const fastest = Math.min(...r.dishes.map((d) => d.eta_minutes));
  const from = Math.min(...r.dishes.map((d) => d.price));
  return el("li", "", link(
    `restaurant${r.is_open ? "" : " closed"}`, `#/restaurant/${r.id}`,
    el("div", "cover", coverPhoto(r, turn), r.is_open ? el("span", "eta", `${fastest} min`) : el("span", "eta", "Closed")),
    el("div", "restaurant-text",
      el("h3", "", r.name), rating(r.rating),
      el("p", "quiet", `${r.cuisine}, ${r.distance_km} km`),
      el("p", "quiet", `Dishes from ${rupees(from)}`)),
  ));
}

const categoryTile = (name) => el("li", "", link("category", `#/search/${encodeURIComponent(name.replace(" (Coastal)", ""))}`, photo(name), el("span", "", name.replace(" (Coastal)", ""))));

const IDEAS = ["Something spicy under ₹300, in 30 minutes", "Dinner for four under ₹1,200", "Kuch halka khilao, zyada mirchi nahi"];

export async function home(page) {
  const everything = await getJson("/api/restaurants?limit=20&include_closed=true");
  const cuisines = new Set(everything.restaurants.filter((r) => r.is_open).map((r) => r.cuisine));
  const list = el("ul", "restaurants");
  const heading = el("h2", "");

  async function refresh() {
    const found = await getJson(query({ limit: 20, include_closed: true }));
    const open = found.restaurants.filter((r) => r.is_open);
    const closed = found.restaurants.filter((r) => !r.is_open);
    const turn = {};
    heading.textContent = `${open.length} restaurants open in ${state.profile.city}`;
    list.replaceChildren(...[...open, ...closed].map((r) => restaurantCard(r, turn)));
    if (!found.restaurants.length) list.replaceChildren(el("li", "empty", el("p", "", "No restaurant fits all of these filters. Turn one off to see more.")));
  }

  const chip = (label, key, value) => {
    const node = button("chip", label, () => {
      filters[key] = filters[key] ? undefined : value;
      node.setAttribute("aria-pressed", Boolean(filters[key]));
      refresh();
    });
    node.setAttribute("aria-pressed", Boolean(filters[key]));
    return node;
  };
  const sort = el("select", "chip", ...[["rating", "Best rated"], ["eta", "Fastest"], ["price", "Cheapest"]].map(([value, label]) => new Option(label, value, false, filters.sort_by === value)));
  sort.setAttribute("aria-label", "Sort restaurants");
  sort.onchange = () => { filters.sort_by = sort.value; refresh(); };

  fill(page, 
    el("section", "ask",
      el("h2", "", "Not sure what to eat? Ask Genie"),
      el("div", "ideas", ...IDEAS.map((idea) => button("idea", idea, () => ask(idea))))),
    el("section", "", el("h2", "", "What are you craving?"), el("ul", "categories", ...cravings(cuisines).map(categoryTile))),
    el("section", "", heading,
      el("div", "chips", sort,
        chip("Under 30 min", "max_eta_minutes", 30), chip("Rated 4+", "min_rating", 4), chip("Under ₹200", "max_price", 200),
        !["veg", "jain"].includes(state.profile.diet) && chip("Veg only", "veg_only", true)),
      list),
  );
  await refresh();
}

export async function search(page, text) {
  $("#search").value = text;
  const found = await getJson(`/api/restaurants?${new URLSearchParams({ query: text, limit: 20 })}`);
  const groups = found.restaurants.map((r) =>
    el("section", "result",
      link("result-head", `#/restaurant/${r.id}`, el("h2", "", r.name), rating(r.rating), el("span", "quiet", `${r.cuisine}, ${r.distance_km} km`)),
      el("ul", "dishes", ...groupSizes(r.dishes).map((sizes) => dishRow(sizes)))));
  if (groups.length) {
    fill(page, el("h1", "", `“${text}” in ${state.profile.city}`), ...groups);
    return;
  }

  const unsafe = Object.keys(found.hidden_for_safety);
  const why = unsafe.length
    ? `We found “${text}”, but every one is ruled out by your profile: ${words(unsafe)}.`
    : `No open restaurant in ${state.profile.city} sells “${text}”.`;
  fill(page, 
    el("h1", "", unsafe.length ? "Nothing safe for you here" : "Nothing found"), el("p", "", why),
    found.did_you_mean.length > 0 && el("p", "", "Did you mean ", ...found.did_you_mean.flatMap((name, i) => [i ? ", " : "", link("inline", `#/search/${encodeURIComponent(name)}`, name)]), "?"),
    found.alternatives.length > 0 && el("section", "result", el("h2", "", "You can eat these"), el("ul", "dishes", ...found.alternatives.map((d) => dishRow([d], d.restaurant_name)))),
    button("primary", "Ask Genie instead", () => ask(text)),
  );
}

function groupSizes(dishes) {
  const groups = new Map();
  for (const dish of dishes) groups.set(baseName(dish.name), [...(groups.get(baseName(dish.name)) ?? []), dish]);
  return [...groups.values()];
}

export async function restaurant(page, id) {
  const { restaurant: r, dishes } = await getJson(`/api/restaurants/${id}/menu`);
  const groups = groupSizes(dishes);
  const canEat = groups.filter((sizes) => sizes.some((d) => d.can_order));
  const cannot = groups.filter((sizes) => !sizes.some((d) => d.can_order));
  const unverified = state.profile.allergens_we_cannot_verify;
  fill(page, 
    link("back", "#/", icon("back"), "All restaurants"),
    el("header", "restaurant-head", el("h1", "", r.name), rating(r.rating),
      el("p", "quiet", `${r.cuisine}, ${r.distance_km} km away, ${r.city}`)),
    !r.is_open && el("p", "notice", "This restaurant is closed and not taking orders."),
    unverified.length > 0 && el("p", "notice", `Menus here do not label ${words(unverified)}. We hide dishes with it in the name, but please check with the restaurant.`),
    canEat.length > 0 && el("section", "", el("h2", "", "Menu"), el("ul", "dishes", ...canEat.map((sizes) => dishRow(sizes)))),
    cannot.length > 0 && el("section", "", el("h2", "", r.is_open ? "Not for you" : "Menu"), r.is_open && el("p", "quiet", "These do not fit your diet or allergies, so they cannot be added."), el("ul", "dishes", ...cannot.map((sizes) => dishRow(sizes)))),
  );
}
