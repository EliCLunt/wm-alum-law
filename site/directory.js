const byId = (id) => document.getElementById(id);
const filters = byId("filters");
const sort = byId("sort");
const controls = [...filters.elements];
const pageSize = 25;
const rankingSize = 25;
const collator = new Intl.Collator("en", { sensitivity: "base", numeric: true });
const number = new Intl.NumberFormat("en");
const dates = new Intl.DateTimeFormat("en", { dateStyle: "medium", timeZone: "UTC" });
let directory;
let rows = [];
let page = 1;
const QUERY_KEYS = { q: "q", firm: "f", practice: "p", office: "o", seniority: "s" };
const SORTS = ["firm", "newest", "oldest"];
document.body.classList.add("is-loading");

function fold(value) {
  return value.toLowerCase().normalize("NFKD").replace(/\p{Diacritic}/gu, "")
    .replace(/&/g, " and ").replace(/[^\p{Letter}\p{Number}]+/gu, " ").trim();
}

function compactFold(value) {
  return value.toLowerCase().normalize("NFKD").replace(/\p{Diacritic}/gu, "")
    .replace(/[^\p{Letter}\p{Number}]+/gu, "");
}

function searchTokens(value) {
  return value.split(/\s+/u).map((raw) => {
    const compact = compactFold(raw);
    return compact ? { compact, punctuated: /[^\p{Letter}\p{Number}]/u.test(raw) } : null;
  }).filter(Boolean);
}

function profileMatchesSearch(person, tokens) {
  if (!tokens.length) return false;
  return tokens.every(({ compact, punctuated }) => {
    if (compact.length === 1) return person.search.words.has(compact);
    if (person.search.acronyms.some((acronym) => acronym.startsWith(compact))) return true;
    if (person.search.words.has(compact)) return true;
    if (compact.length >= 4 && person.search.compact.includes(compact)) return true;
    if (punctuated) return false;
    for (const word of person.search.words) {
      if (word.startsWith(compact) || (compact.length >= 3 && word.includes(compact))) return true;
    }
    return false;
  });
}

const storage = {
  get(key) { try { return sessionStorage.getItem(key) || ""; } catch { return ""; } },
  remove(key) { try { sessionStorage.removeItem(key); } catch { /* storage unavailable */ } },
};

const safeHistory = {
  replace(state, url) { try { history.replaceState(state, "", url); } catch { /* history unavailable */ } },
  push(state, url) { try { history.pushState(state, "", url); } catch { /* history unavailable */ } },
};

function element(tag, content, className) {
  const node = document.createElement(tag);
  node.textContent = content;
  if (className) node.className = className;
  return node;
}

function safeLink(link) {
  try {
    const url = new URL(link);
    return url.protocol === "https:" && !url.username && !url.password ? url.href : "";
  } catch {
    return "";
  }
}

function formatDate(value) {
  if (!value) return "";
  const date = new Date(value);
  return Number.isNaN(date.valueOf()) ? "" : dates.format(date);
}

function setOptions(id, options) {
  const sorted = [...new Set(options)].sort(collator.compare);
  for (const option of sorted) byId(id).add(new Option(option, option));
}

// Filters are stored in the shortest possible query string (and in history.state
// for Back/Reload), so a filtered view can be copied and shared. A cleared view is "/".
function filterState() {
  const state = {};
  for (const { name, value } of controls) if (value.trim()) state[name] = value.trim();
  if (sort.value !== "name") state.sort = sort.value;
  if (page > 1) state.page = page;
  return state;
}

function queryState(params) {
  const state = {};
  for (const { name } of controls) {
    const shortKey = QUERY_KEYS[name] || name;
    const value = params.get(shortKey) ?? params.get(name);
    if (value != null) state[name] = value;
  }
  for (const key of ["sort", "page"]) {
    const value = params.get(key);
    if (value != null) state[key] = value;
  }
  return state;
}

function hasQueryState(params) {
  return controls.some(({ name }) => params.has(QUERY_KEYS[name] || name) || params.has(name))
    || params.has("sort") || params.has("page");
}

function queryString(state) {
  const params = new URLSearchParams();
  for (const { name } of controls) if (state[name]) params.set(QUERY_KEYS[name] || name, state[name]);
  if (state.sort) params.set("sort", state.sort);
  if (state.page) params.set("page", String(state.page));
  return params.toString();
}

function restoreFilters(state = {}) {
  for (const control of controls) control.value = state[control.name] || "";
  sort.value = SORTS.includes(state.sort) ? state.sort : "name";
  const requestedPage = Number(state.page);
  page = Number.isSafeInteger(requestedPage) && requestedPage > 0 ? requestedPage : 1;
}

function saveFilters() {
  const state = filterState();
  const query = queryString(state);
  safeHistory.replace(state, location.pathname + (query ? "?" + query : ""));
}

// Current short query links and older "?firm=…" links are both accepted.
function initialState() {
  const params = new URLSearchParams(location.search);
  const target = location.hash.slice(1) || storage.get("scrollTo") || "";
  storage.remove("scrollTo");
  const state = hasQueryState(params) ? queryState(params)
    : (history.state && typeof history.state === "object" ? history.state : {});
  return { state, target };
}

function track(name, params = {}) {
  window.gtag?.("event", name, params);
}

function profileRow(person) {
  const tr = document.createElement("tr");
  tr.setAttribute("role", "row");
  const name = tr.insertCell();
  const bio = safeLink(person.bio);
  if (bio) {
    // The name is the link; a click anywhere else in the row follows it too.
    const link = element("a", person.name, "person-name person-link");
    link.href = bio;
    link.target = "_blank";
    link.rel = "noopener";
    link.title = "Open firm bio";
    link.setAttribute("aria-label", person.name + ", firm bio (opens in a new tab)");
    link.addEventListener("click", () => track("view_bio", { firm_name: person.firmName }));
    name.append(link);
    tr.classList.add("linked");
    tr.addEventListener("click", (event) => {
      if (event.target.closest("a") || getSelection().toString()) return;
      link.click();
    });
  } else {
    name.append(element("span", person.name, "person-name"));
  }
  const degrees = person.degrees.map(({ degree, year }) => year ? degree + " · " + year : degree);
  name.append(element("span", degrees.join(" / "), "person-detail"));
  const firm = tr.insertCell();
  firm.append(element("span", person.firmName, "person-name"));
  firm.append(element("span", person.title, "person-detail"));
  tr.insertCell().textContent = person.offices.join(" · ") || "—";
  const practice = tr.insertCell();
  const tags = element("div", "", "practice-tags");
  for (const tag of person.practices) tags.append(element("span", tag, "practice-tag"));
  if (person.practices.length) practice.append(tags);
  else practice.textContent = "—";
  for (const cell of tr.cells) cell.setAttribute("role", "cell");
  return tr;
}

function render() {
  const rawQuery = byId("search").value.trim();
  const query = searchTokens(rawQuery);
  const { firm, practice, office, seniority } = filters.elements;
  const results = rows.filter((person) =>
    (!rawQuery || profileMatchesSearch(person, query)) &&
    (!firm.value || person.firmName === firm.value) &&
    (!practice.value || person.practices.includes(practice.value)) &&
    (!office.value || person.areas.includes(office.value)) &&
    (!seniority.value || person.seniority === seniority.value)
  );
  results.sort((a, b) => {
    if (sort.value === "firm") {
      const byFirm = collator.compare(a.firmName, b.firmName);
      if (byFirm) return byFirm;
    }
    if (sort.value === "newest" || sort.value === "oldest") {
      // People whose bios give no year go last either way.
      if (a.year !== b.year) {
        if (!a.year) return 1;
        if (!b.year) return -1;
        return sort.value === "newest" ? b.year - a.year : a.year - b.year;
      }
    }
    return collator.compare(a.name, b.name);
  });

  const pages = Math.max(1, Math.ceil(results.length / pageSize));
  page = Math.min(page, pages);
  const start = (page - 1) * pageSize;
  const end = Math.min(start + pageSize, results.length);
  const count = number.format(results.length);
  byId("result-count").textContent = pages > 1
    ? number.format(start + 1) + "–" + number.format(end) + " of " + count + " alumni"
    : count + (results.length === 1 ? " profile" : " profiles");
  byId("reset").hidden = !controls.some(({ value }) => value.trim());
  byId("profile-rows").replaceChildren(...results.slice(start, end).map(profileRow));
  byId("profiles").hidden = !results.length;
  const message = byId("directory-message");
  message.hidden = !!results.length;
  message.textContent = rows.length ? "No profiles match these filters." : "Verified profiles will appear here as sources are reviewed.";
  byId("pagination").hidden = pages === 1;
  byId("page-count").textContent = "Page " + page + " of " + pages;
  byId("previous").disabled = page <= 1;
  byId("next").disabled = page >= pages;
  saveFilters();
}

function renderRankings() {
  // Firms with no verified alumni are left off the rankings.
  const firms = directory.firms.filter(({ profiles }) => profiles > 0).sort((a, b) =>
    b.profiles - a.profiles || collator.compare(a.name, b.name)
  );
  const leading = Math.min(rankingSize, firms.length);
  const message = byId("ranking-message");
  message.hidden = firms.length > 0;
  message.textContent = "Firm rankings will appear as alumni are verified.";

  let rank = 0;
  const items = firms.map((firm, index) => {
    if (index === 0 || firms[index - 1].profiles !== firm.profiles) rank = index + 1;
    const row = element("li", "", "ranking-row");
    const position = element("span", number.format(rank), "ranking-position");
    position.setAttribute("aria-label", "Rank " + rank);
    const name = element("a", firm.name, "ranking-name");
    name.href = "?" + new URLSearchParams({ f: firm.name }) + "#directory";
    name.addEventListener("click", (event) => showFirm(event, firm.name));
    const count = element("span", number.format(firm.profiles), "ranking-count");
    count.setAttribute("aria-label", number.format(firm.profiles) + (firm.profiles === 1 ? " verified alumnus" : " verified alumni"));
    row.append(position, name, count);
    return row;
  });
  byId("top-firms").replaceChildren(...items.slice(0, leading));
  const other = byId("other-firms");
  other.replaceChildren(...items.slice(leading));
  // The toggle sits after both lists, so it is always at the bottom of what is shown.
  const toggle = byId("firm-toggle");
  const showAll = "Show all " + number.format(firms.length) + " firms";
  toggle.hidden = firms.length <= leading;
  toggle.textContent = showAll;
  toggle.addEventListener("click", () => {
    other.hidden = !other.hidden;
    toggle.setAttribute("aria-expanded", String(!other.hidden));
    toggle.textContent = other.hidden ? showAll : "Show fewer firms";
    if (other.hidden) toggle.scrollIntoView({ block: "nearest" });
  });
}

// Show one firm's alumni without reloading the page, so the scroll to the
// directory is smooth every time. Modified clicks still open a new tab.
function showFirm(event, firmName) {
  if (!directory || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
  event.preventDefault();
  safeHistory.push(null, location.pathname);
  for (const control of controls) control.value = "";
  filters.elements.firm.value = firmName;
  page = 1;
  render();
  byId("directory").focus({ preventScroll: true });
  scrollToDirectory("smooth");
  track("select_firm", { firm_name: firmName, source: "rankings" });
}

function scrollToDirectory(behavior) {
  const reduce = matchMedia("(prefers-reduced-motion: reduce)").matches;
  // Land with the search filters at the top, just below a little padding.
  byId("filters").scrollIntoView({ behavior: reduce ? "auto" : behavior, block: "start" });
}

async function load() {
  try {
    const response = await fetch("data/directory.json");
    if (!response.ok) throw new Error("Directory request failed");
    directory = await response.json();
    const names = new Map(directory.firms.map((firm) => [firm.id, firm.name]));
    const metros = directory.metros || {};
    rows = directory.people.map((person) => {
      const firmName = names.get(person.firm) || person.firm;
      const terms = [
        person.name, firmName, person.title, person.seniority, ...person.offices, ...person.practices,
        ...person.degrees.flatMap(({ degree, year }) => [degree, degree.replaceAll(".", ""), year || ""]),
      ];
      const words = new Set();
      let compact = "";
      for (const term of terms) {
        const folded = fold(String(term ?? ""));
        if (!folded) continue;
        for (const word of folded.split(" ")) words.add(word);
        compact += folded.replaceAll(" ", "");
      }
      const firmWords = fold(firmName).split(" ").filter((word) => word && word !== "and");
      const acronyms = firmWords.length > 1 ? [firmWords.map((word) => word[0]).join("")] : [];
      // Suburban offices are grouped with their metro area in the location filter.
      const areas = [...new Set(person.offices.map((office) => metros[office] || office))];
      // Sort by the most recent W&M graduation year the bio gives.
      const years = person.degrees.map(({ year }) => year).filter(Boolean);
      const year = years.length ? Math.max(...years) : 0;
      return { ...person, areas, year, firmName, search: { words, compact, acronyms } };
    });
    const offices = rows.flatMap((person) => person.areas);
    const date = formatDate(directory.updated);
    byId("freshness").textContent = date ? "Last Updated " + date : "Initial coverage in progress";

    renderRankings();
    setOptions("firm", directory.firms.filter(({ profiles }) => profiles > 0).map((firm) => firm.name));
    setOptions("practice", rows.flatMap((person) => person.practices));
    setOptions("office", offices);
    for (const level of directory.seniorities) byId("seniority").add(new Option(level, level));

    const { state, target } = initialState();
    restoreFilters(state);
    render();
    document.body.classList.remove("is-loading");
    // Jump to a requested section once the list has its final height.
    if (target === "directory") scrollToDirectory("auto");
    else if (byId(target)) byId(target).scrollIntoView({ block: "start" });
  } catch (error) {
    console.error(error);
    document.body.classList.remove("is-loading");
    byId("freshness").textContent = "Directory unavailable";
    byId("ranking-message").textContent = "Firm rankings could not load.";
    byId("result-count").textContent = "Profiles could not load";
    byId("profiles").hidden = true;
    const message = byId("directory-message");
    message.hidden = false;
    message.textContent = "Refresh the page to try again.";
  }
}

function updateFilters() {
  if (!directory) return;
  page = 1;
  render();
}

filters.addEventListener("submit", (event) => event.preventDefault());
filters.addEventListener("input", updateFilters);
sort.addEventListener("change", updateFilters);
filters.addEventListener("change", (event) => {
  if (event.target.tagName === "SELECT") {
    track("filter_directory", { filter_name: event.target.name, filter_value: event.target.value || "all" });
  }
});
sort.addEventListener("change", () => track("sort_directory", { sort_order: sort.value }));
let searchTimer;
byId("search").addEventListener("input", () => {
  clearTimeout(searchTimer);
  searchTimer = setTimeout(() => { if (byId("search").value.trim()) track("search_directory"); }, 1500);
});
byId("reset").addEventListener("click", () => {
  filters.reset();
  updateFilters();
  byId("search").focus();
});
function turnPage(delta) {
  page += delta;
  render();
  byId("result-count").scrollIntoView({ block: "nearest" });
  if (delta > 0 && byId("next").disabled) byId("previous").focus();
  if (delta < 0 && byId("previous").disabled) byId("next").focus();
}
byId("previous").addEventListener("click", () => turnPage(-1));
byId("next").addEventListener("click", () => turnPage(1));
window.addEventListener("popstate", (event) => {
  if (!directory) return;
  const params = new URLSearchParams(location.search);
  const fallback = event.state && typeof event.state === "object" ? event.state : {};
  restoreFilters(hasQueryState(params) ? queryState(params) : fallback);
  render();
});
const brand = document.querySelector(".brand");
brand?.addEventListener("click", (event) => {
  if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
  event.preventDefault();
  const home = new URL(brand.getAttribute("href"), location.href);
  safeHistory.replace(null, home.pathname + home.search);
  location.assign(home.href);
});
load();
