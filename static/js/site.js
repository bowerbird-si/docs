// oss.bowerbird.si: theme toggle, search (Pagefind, loaded on first use), copy buttons and navigation.
// Everything here is progressive: the site reads fine without JavaScript.

const root = document.documentElement;
const dialog = document.querySelector("[data-search]");

// Theme -----------------------------------------------------------------------------------------------------------
function currentTheme() {
  if (root.dataset.theme) return root.dataset.theme;
  return matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
}
document.querySelector("[data-theme-toggle]")?.addEventListener("click", () => {
  const next = currentTheme() === "dark" ? "light" : "dark";
  root.dataset.theme = next;
  try { localStorage.setItem("theme", next); } catch {}
});

// Navigation ----------------------------------------------------------------------------------------------------
const mobile = matchMedia("(max-width: 860px)");
const menu = document.querySelector(".site-menu");
if (menu) {
  const toggle = menu.querySelector("summary");
  document.addEventListener("click", (event) => {
    if (!menu.contains(event.target) || event.target.closest?.(".site-menu__panel a")) menu.open = false;
  });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && menu.open && !dialog?.open) {
      menu.open = false;
      toggle.focus();
    }
  });
  mobile.addEventListener("change", () => { menu.open = false; });
}

const pageList = document.querySelector("[data-docs-nav]");
if (pageList) {
  const summary = pageList.querySelector("summary");
  function syncPageList() {
    pageList.open = !mobile.matches;
    if (mobile.matches) summary.removeAttribute("tabindex");
    else summary.tabIndex = -1;
  }
  syncPageList();
  mobile.addEventListener("change", syncPageList);
  summary.addEventListener("click", (event) => {
    if (!mobile.matches) event.preventDefault();
  });
}

const tocEntries = [...document.querySelectorAll('.toc a[href^="#"]')].map((link) => ({
  link,
  heading: document.getElementById(decodeURIComponent(link.hash.slice(1))),
})).filter(({ heading }) => heading);
if (tocEntries.length && "IntersectionObserver" in window) {
  let headingObserver;
  function observeHeadings() {
    headingObserver?.disconnect();
    const headerHeight = document.querySelector(".site-header").offsetHeight;
    const readingEdge = Math.max(headerHeight + 16, Math.round(window.innerHeight * 0.4));
    headingObserver = new IntersectionObserver(() => {
      // Keep the last heading above the reading edge active through its section.
      // Before the first heading reaches the reading edge, the first section is the current one.
      const active = tocEntries.findLast(({ heading }) => heading.getBoundingClientRect().top <= readingEdge) ?? tocEntries[0];
      for (const { link } of tocEntries) {
        if (link === active?.link) link.setAttribute("aria-current", "true");
        else link.removeAttribute("aria-current");
      }
    }, { rootMargin: `-${headerHeight}px 0px ${readingEdge - window.innerHeight}px 0px` });
    for (const { heading } of tocEntries) headingObserver.observe(heading);
  }
  observeHeadings();
  let resizeTimer;
  window.addEventListener("resize", () => { clearTimeout(resizeTimer); resizeTimer = setTimeout(observeHeadings, 150); });
}

// Copy buttons --------------------------------------------------------------------------------------------------
for (const pre of document.querySelectorAll(".prose pre")) {
  const wrapper = document.createElement("div");
  wrapper.className = "code-wrap";
  pre.before(wrapper);
  wrapper.append(pre);
  const button = document.createElement("button");
  button.type = "button";
  button.className = "copy-button";
  button.textContent = "Copy";
  button.addEventListener("click", async () => {
    const code = pre.querySelector("code") ?? pre;
    try {
      await navigator.clipboard.writeText(code.innerText.replace(/\n$/, ""));
      button.textContent = "Copied";
    } catch {
      button.textContent = "Press Ctrl+C";
    }
    setTimeout(() => { button.textContent = "Copy"; }, 1600);
  });
  wrapper.append(button);
}

// Search ---------------------------------------------------------------------------------------------------------
const input = document.querySelector("[data-search-input]");
const results = document.querySelector("[data-search-results]");
const status = document.querySelector("[data-search-status]");
let pagefind = null;
let selected = -1;
const searchPackage = dialog?.dataset.searchPackage;
let allPackages;
let searchRequest = 0;

async function loadPagefind() {
  if (pagefind) return pagefind;
  try {
    pagefind = await import("/pagefind/pagefind.js");
    await pagefind.options({ excerptLength: 22 });
    pagefind.init();
  } catch {
    pagefind = null;
    status.textContent = "Search isn't available on this copy of the site.";
  }
  return pagefind;
}

function openSearch() {
  if (!dialog || dialog.open) return;
  dialog.showModal();
  input.focus();
  input.select();
  loadPagefind();
}

function span(className, text) {
  const el = document.createElement("span");
  el.className = className;
  el.textContent = text;
  return el;
}

// Pagefind's excerpt is text with <mark> highlights. Parse it inertly and keep only text and <mark>.
function excerptNode(html) {
  const out = span("search__result-excerpt", "");
  const template = document.createElement("template");
  template.innerHTML = html;
  for (const node of template.content.childNodes) {
    if (node.nodeName === "MARK") {
      const mark = document.createElement("mark");
      mark.textContent = node.textContent;
      out.append(mark);
    } else {
      out.append(document.createTextNode(node.textContent ?? ""));
    }
  }
  return out;
}

function select(index) {
  const links = [...results.querySelectorAll("a")];
  if (!links.length) return;
  selected = (index + links.length) % links.length;
  links.forEach((link, i) => link.toggleAttribute("data-selected", i === selected));
  links[selected].scrollIntoView({ block: "nearest" });
}

async function runSearch(query) {
  const request = ++searchRequest;
  const options = searchPackage && !allPackages.checked ? { filters: { package: searchPackage } } : {};
  if (!query.trim()) {
    results.replaceChildren();
    status.textContent = "";
    return;
  }
  const pf = await loadPagefind();
  if (!pf || request !== searchRequest) return;
  const search = await pf.debouncedSearch(query, options, 120);
  if (search === null || request !== searchRequest) return;
  const top = await Promise.all(search.results.slice(0, 8).map((r) => r.data()));
  if (request !== searchRequest) return;
  selected = -1;
  status.textContent = top.length ? "" : `No results for “${query}”.`;
  results.replaceChildren(...top.map((item) => {
    const li = document.createElement("li");
    const a = document.createElement("a");
    a.href = item.url;
    a.removeAttribute("data-selected");
    const pkg = item.filters?.package?.[0];
    if (pkg) a.append(span("search__result-meta", pkg));
    a.append(span("search__result-title", item.meta?.title ?? item.url));
    a.append(excerptNode(item.excerpt));
    li.append(a);
    return li;
  }));
}

if (dialog) {
  if (searchPackage) {
    input.placeholder = `Search ${searchPackage}`;
    input.setAttribute("aria-label", input.placeholder);
    const scope = document.createElement("label");
    scope.className = "search__scope";
    allPackages = document.createElement("input");
    allPackages.type = "checkbox";
    scope.append(allPackages, "Search all packages");
    status.before(scope);
    allPackages.addEventListener("change", () => {
      input.placeholder = allPackages.checked ? "Search the docs" : `Search ${searchPackage}`;
      input.setAttribute("aria-label", input.placeholder);
      results.replaceChildren();
      status.textContent = "";
      runSearch(input.value);
    });
  }
  document.querySelectorAll("[data-search-open]").forEach((b) => b.addEventListener("click", openSearch));
  document.addEventListener("keydown", (event) => {
    const typing = event.target instanceof HTMLElement && event.target.closest("input, textarea, [contenteditable]");
    if (!typing && (event.key === "/" || ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k"))) {
      event.preventDefault();
      openSearch();
    }
  });
  input.addEventListener("input", () => runSearch(input.value));
  input.addEventListener("keydown", (event) => {
    if (event.key === "ArrowDown") { event.preventDefault(); select(selected + 1); }
    else if (event.key === "ArrowUp") { event.preventDefault(); select(selected - 1); }
    else if (event.key === "Enter") {
      const link = results.querySelectorAll("a")[selected < 0 ? 0 : selected];
      if (link) { event.preventDefault(); location.href = link.href; }
    }
  });
  dialog.addEventListener("click", (event) => { if (event.target === dialog) dialog.close(); });
}
