// Shows the screen that the address asks for. A screen is a function that fills `root` and returns
// { stop, update? }: stop ends its background work, and update handles a small change of address.

import { deskView } from "./desk.js";
import { el } from "./dom.js";
import { repositoriesView } from "./repositories.js";
import { runView } from "./run.js";

const ROUTES = [
  { pattern: /^(?:#\/?)?$/, view: deskView, nav: "desk", title: "Desk" },
  { pattern: /^#\/runs\/(\d+)(?:\/(\d+))?$/, view: runView, nav: "", title: "Issue" },
  { pattern: /^#\/repositories(?:\/(\d+))?$/, view: repositoriesView, nav: "repositories", title: "Repositories" },
];

const root = document.getElementById("view");
let current = null;

function notFound() {
  root.append(
    el("div", { className: "page" }, el("h1", { tabIndex: -1 }, "There is no page here"), el("p", {}, el("a", { href: "#/" }, "Go to the desk"))),
  );
  return { stop() {} };
}

function show({ moveFocus }) {
  const route = ROUTES.find(({ pattern }) => pattern.test(location.hash));
  const params = route ? location.hash.match(route.pattern).slice(1) : [];
  if (current?.route === route && current?.screen.update?.(params)) return;

  current?.screen.stop();
  root.replaceChildren();
  document.title = `${route?.title ?? "Not found"} | Issue Desk`;
  for (const link of document.querySelectorAll("[data-nav]")) {
    if (link.dataset.nav === route?.nav) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }
  current = { route, screen: (route?.view ?? notFound)(root, params) };
  if (moveFocus) {
    window.scrollTo(0, 0);
    root.focus({ preventScroll: true });
  }
}

window.addEventListener("hashchange", () => show({ moveFocus: true }));
show({ moveFocus: false });
