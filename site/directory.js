const byId = (id) => document.getElementById(id);
const filters = byId("filters");
const sort = byId("sort");
const controls = [...filters.elements];
const pageSize = 25;
const collator = new Intl.Collator("en", { sensitivity: "base", numeric: true });
const number = new Intl.NumberFormat("en");
const dates = new Intl.DateTimeFormat("en", { dateStyle: "medium", timeZone: "UTC" });
let directory;
let rows = [];
let page = 1;
let coverageLimit = 30;

function fold(value) {
  return value.toLowerCase().normalize("NFKD").replace(/\p{Diacritic}/gu, "")
    .replace(/&/g, " and ").replace(/[^\p{Letter}\p{Number}]+/gu, " ").trim();
}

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

function restoreFilters() {
  const params = new URLSearchParams(location.search);
  for (const control of controls) control.value = params.get(control.name) || "";
  sort.value = ["firm", "changed", "updated"].includes(params.get("sort")) ? params.get("sort") : "name";
  const requestedPage = Number(params.get("page"));
  page = Number.isSafeInteger(requestedPage) && requestedPage > 0 ? requestedPage : 1;
}

function saveFilters() {
  const params = new URLSearchParams();
  for (const { name, value } of controls) if (value.trim()) params.set(name, value.trim());
  if (sort.value !== "name") params.set("sort", sort.value);
  if (page > 1) params.set("page", page);
  const query = params.size ? "?" + params : "";
  history.replaceState(null, "", location.pathname + query + location.hash);
}

function profileRow(person) {
  const tr = document.createElement("tr");
  tr.setAttribute("role", "row");
  const name = tr.insertCell();
  name.append(element("span", person.name, "person-name"));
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
  const source = tr.insertCell();
  const sourceUrl = safeLink(person.bio);
  if (sourceUrl) {
    const link = element("a", "Firm bio", "source");
    link.href = sourceUrl;
    link.target = "_blank";
    link.rel = "noopener";
    link.setAttribute("aria-label", "Firm bio for " + person.name + " (opens in a new tab)");
    source.append(link);
  }
  for (const cell of tr.cells) cell.setAttribute("role", "cell");
  return tr;
}

function render() {
  const query = fold(byId("search").value).split(" ").filter(Boolean);
  const { firm, practice, office, seniority } = filters.elements;
  const results = rows.filter((person) =>
    query.every((word) => person.search.includes(word)) &&
    (!firm.value || person.firmName === firm.value) &&
    (!practice.value || person.practices.includes(practice.value)) &&
    (!office.value || person.offices.includes(office.value)) &&
    (!seniority.value || person.seniority === seniority.value)
  );
  results.sort((a, b) => {
    if (sort.value === "firm") {
      const byFirm = collator.compare(a.firmName, b.firmName);
      if (byFirm) return byFirm;
    }
    if (sort.value === "updated" || sort.value === "changed") {
      const field = sort.value === "updated" ? "verified" : "changed";
      const byDate = b[field].localeCompare(a[field]);
      if (byDate) return byDate;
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

function renderCoverage() {
  if (!directory) return;
  const query = fold(byId("coverage-search").value);
  const list = document.createElement("ol");
  const matching = directory.firms.filter((firm) => fold(firm.name).includes(query));
  for (const firm of matching.slice(0, coverageLimit)) {
    const row = element("li", "");
    const url = safeLink(firm.url);
    const label = element(url ? "a" : "span", firm.name);
    if (url) {
      label.href = url;
      label.target = "_blank";
      label.rel = "noopener";
    }
    const count = firm.profiles ? number.format(firm.profiles) + (firm.profiles === 1 ? " profile" : " profiles") : "No verified profiles";
    const basis = firm.rank ? " · Am Law #" + firm.rank : " · Selected boutique";
    row.append(label, element("small", firm.coverage + " · " + count + basis));
    list.append(row);
  }
  const status = matching.length > coverageLimit
    ? "Showing " + coverageLimit + " of " + number.format(matching.length) + " firms."
    : matching.length ? "" : "No firms match this search.";
  byId("coverage-list").replaceChildren(list, element("p", status));
  byId("coverage-more").hidden = matching.length <= coverageLimit;
}

function reportRepository() {
  if (location.hostname.endsWith(".github.io")) {
    const owner = location.hostname.slice(0, -".github.io".length);
    const repo = location.pathname.split("/").filter((part) => part && !part.endsWith(".html"))[0] || location.hostname;
    return owner + "/" + repo;
  }
  return directory?.repository || "";
}

function openReport() {
  const repo = reportRepository();
  const valid = /^[\w.-]+\/[\w.-]+$/.test(repo);
  const link = byId("report-link");
  link.hidden = !valid;
  byId("report-status").hidden = valid;
  if (valid) link.href = "https://github.com/" + repo + "/issues/new?template=directory-correction.yml";
  byId("report-dialog").showModal();
}

for (const button of document.querySelectorAll("[data-report]")) button.addEventListener("click", openReport);

async function load() {
  try {
    const response = await fetch("data/directory.json");
    if (!response.ok) throw new Error("Directory request failed");
    directory = await response.json();
    const names = new Map(directory.firms.map((firm) => [firm.id, firm.name]));
    rows = directory.people.map((person) => {
      const firmName = names.get(person.firm) || person.firm;
      const terms = [
        person.name, firmName, person.title, person.seniority, ...person.offices, ...person.practices,
        ...person.degrees.flatMap(({ degree, year }) => [degree, degree.replaceAll(".", ""), year || ""]),
      ];
      return { ...person, changed: person.changed || person.verified, firmName, search: fold(terms.join(" ")) };
    });
    const offices = rows.flatMap((person) => person.offices);
    byId("stat-people").textContent = number.format(rows.length);
    byId("stat-firms").textContent = number.format(new Set(rows.map((person) => person.firm)).size);
    byId("stat-offices").textContent = number.format(new Set(offices).size);
    byId("stat-target").textContent = number.format(directory.firms.length);
    const date = formatDate(directory.updated);
    byId("freshness").textContent = date ? "Directory refreshed " + date : "Initial coverage in progress";
    byId("coverage-summary").textContent = number.format(directory.firms.length) + " firms in scope";

    setOptions("firm", rows.map((person) => person.firmName));
    setOptions("practice", rows.flatMap((person) => person.practices));
    setOptions("office", offices);
    for (const level of directory.seniorities) byId("seniority").add(new Option(level, level));

    restoreFilters();
    render();
    byId("coverage-search").addEventListener("input", () => {
      coverageLimit = 30;
      renderCoverage();
    });
    byId("coverage-more").addEventListener("click", () => {
      coverageLimit += 30;
      renderCoverage();
      if (byId("coverage-more").hidden) byId("coverage-search").focus();
    });
    byId("coverage").querySelector("details").addEventListener("toggle", renderCoverage);
  } catch (error) {
    console.error(error);
    byId("freshness").textContent = "Directory unavailable";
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
window.addEventListener("popstate", () => {
  if (!directory) return;
  restoreFilters();
  render();
});
load();
