// Small helpers for building the page. Drafts and issues are untrusted: el() adds strings as text,
// never as HTML, and a test checks that no script here writes HTML.

// Children can be nested in lists, and null means nothing.
const present = (children) => children.flat(Infinity).filter((child) => child !== null);

export function el(tag, properties = {}, ...children) {
  const { data = {}, ...rest } = properties;
  const element = Object.assign(document.createElement(tag), rest);
  Object.assign(element.dataset, data);
  element.append(...present(children));
  return element;
}

// Replace what is inside `parent`, and keep the keyboard focus if the same thing is still there.
export function fill(parent, ...children) {
  const focused = parent.contains(document.activeElement) ? document.activeElement.id : "";
  parent.replaceChildren(...present(children));
  if (focused) document.getElementById(focused)?.focus({ preventScroll: true });
}

export function button(text, onclick, { primary = false, ...rest } = {}) {
  return el("button", { type: "button", className: primary ? "primary" : "", onclick, ...rest }, text);
}

// A line under a form that says what is happening, or what went wrong.
export function statusLine() {
  return el("p", { className: "status", role: "status" });
}

export async function whileBusy(form, work) {
  const controls = [...form.querySelectorAll("button, input, select")];
  controls.forEach((control) => (control.disabled = true));
  try {
    return await work();
  } finally {
    controls.forEach((control) => (control.disabled = false));
  }
}

// Run `work` again and again, waiting `ms` after each time. Pauses while the tab is hidden.
export function repeat(work, ms) {
  let timer = null;
  let stopped = false;
  const next = async () => {
    if (document.visibilityState === "visible") await work();
    if (!stopped) timer = setTimeout(next, ms);
  };
  timer = setTimeout(next, ms);
  return () => {
    stopped = true;
    clearTimeout(timer);
  };
}

export function announce(text) {
  document.getElementById("announce").textContent = text;
}
