// The desk: hand in an issue, and see every issue with its drafts.

import { ensureRepository, fetchIssue, getRuns, getSetup, isUnfinished, startTriage } from "./api.js";
import { button, el, fill, repeat, statusLine, whileBusy } from "./dom.js";
import { canSend, draftName, stateOf, verdict } from "./words.js";

const PAGE_SIZE = 50;

export function deskView(root) {
  const runs = new Map();
  let setup = null;
  let hasOlder = false;
  let drawn = "";
  let stopped = false;

  const piles = el("div", { className: "piles" });
  const missing = el("div");
  root.append(intake(() => setup), el("div", { className: "page" }, missing, piles));

  async function load() {
    const [latestSetup, page] = await Promise.all([getSetup(), getRuns({ limit: PAGE_SIZE })]);
    if (stopped) return;
    if (runs.size === 0) hasOlder = page.length === PAGE_SIZE;
    setup = latestSetup;
    page.forEach((run) => runs.set(run.id, run));
    draw();
  }

  async function loadOlder() {
    const page = await getRuns({ limit: PAGE_SIZE, before: Math.min(...runs.keys()) });
    hasOlder = page.length === PAGE_SIZE;
    page.forEach((run) => runs.set(run.id, run));
    draw();
  }

  function draw() {
    const all = [...runs.values()].sort((a, b) => b.id - a.id);
    const now = JSON.stringify([all, setup, hasOlder]);
    if (now === drawn) return; // Nothing moved, so leave the page alone.
    drawn = now;
    fill(missing, missingSetup(setup));
    fill(
      piles,
      all.length ? sortIntoPiles(all, setup) : emptyDesk(),
      hasOlder ? button("Show older issues", () => loadOlder().catch(showProblem), { id: "older" }) : null,
    );
  }

  function showProblem(error) {
    drawn = "";
    fill(piles, el("h2", {}, "The desk couldn't be loaded"), el("p", {}, error.message), button("Try again", refresh));
  }

  const refresh = () => load().catch((error) => stopped || showProblem(error));

  refresh();
  const stopRepeating = repeat(async () => {
    if ([...runs.values()].some(isUnfinished)) await refresh();
  }, 3000);
  return {
    stop() {
      stopped = true;
      stopRepeating();
    },
  };
}

// ---- Handing in an issue

function readLink(text) {
  const link = text.trim().match(
    /^(?:(?:https?:\/\/)?(?:www\.)?github\.com\/)?([A-Za-z0-9_][\w.-]*)\/([A-Za-z0-9_][\w.-]*)(?:\/issues\/|#)(\d+)(?:[/?#].*)?$/,
  );
  return link && Number(link[3]) > 0 ? { owner: link[1], name: link[2], number: Number(link[3]) } : null;
}

function intake(getKnownSetup) {
  const input = el("input", {
    id: "issue-link",
    type: "text",
    autocomplete: "off",
    spellcheck: false,
    placeholder: "https://github.com/owner/repository/issues/1",
  });
  input.setAttribute("aria-describedby", "intake-status");
  const status = statusLine();
  status.id = "intake-status";

  const form = el(
    "form",
    {
      onsubmit: async (event) => {
        event.preventDefault();
        const link = readLink(input.value);
        if (!link) {
          status.textContent = /\/pull\//.test(input.value)
            ? "That is a pull request. Paste a link to an issue instead."
            : "Paste a link to one issue, like https://github.com/encode/httpx/issues/123.";
          input.focus();
          return;
        }
        if (getKnownSetup()?.triage === false) {
          status.textContent = "Triage is switched off. Add OPENROUTER_API_KEY to .env and restart the app.";
          return;
        }
        try {
          await whileBusy(form, () => handIn(link, (text) => (status.textContent = text)));
        } catch (error) {
          status.textContent = error.message;
        }
      },
    },
    el("h1", {}, el("label", { htmlFor: "issue-link" }, "Which issue needs triage?")),
    el("div", { className: "intake-row" }, input, el("button", { className: "primary", type: "submit" }, "Triage issue")),
    status,
  );
  return el("section", { className: "band intake" }, form);
}

async function handIn({ owner, name, number }, say) {
  say(`Looking up ${owner}/${name}.`);
  const repository = await ensureRepository(owner, name);
  say(`Getting issue ${number} from GitHub.`);
  const issue = await fetchIssue(repository.id, number);
  say("Starting the agent.");
  location.hash = `#/runs/${await startTriage(repository.id, issue.id)}`;
}

// ---- What is switched off

function missingSetup(setup) {
  const items = [
    setup.triage ? null : ["Triage issues", "OPENROUTER_API_KEY"],
    setup.approve ? null : ["Approve and reject drafts", "APPROVAL_KEY"],
    setup.sandbox_repository ? null : ["Send approved drafts to GitHub", "SANDBOX_REPOSITORY and SANDBOX_GITHUB_TOKEN"],
  ].filter(Boolean);
  if (items.length === 0) return null;
  return el(
    "section",
    { className: "missing" },
    el("h2", {}, "Switched off for now"),
    el("p", {}, "Add these to your .env file and restart the app. .env.example explains where each one comes from."),
    el("dl", {}, items.map(([what, setting]) => [el("dt", {}, what), el("dd", {}, setting)])),
  );
}

// ---- The piles of issues

function pileOf(run, setup) {
  const has = (status) => run.actions.some((action) => action.status === status);
  if (isUnfinished(run)) return "Being triaged";
  if (has("pending")) return "Waiting for you";
  if (run.status === "failed" || has("failed")) return "Needs a look";
  if (has("executing") || (has("approved") && canSend(run, setup))) return "Ready to send";
  return "Finished";
}

function sortIntoPiles(all, setup) {
  const newest = new Map(); // Issue ID -> its newest run.
  all.forEach((run) => newest.set(run.issue_id, Math.max(run.id, newest.get(run.issue_id) ?? 0)));
  return ["Waiting for you", "Ready to send", "Being triaged", "Needs a look", "Finished"].map((title) => {
    const pile = all.filter((run) => pileOf(run, setup) === title);
    if (pile.length === 0) return null;
    const rows = pile.map((run) => caseRow(run, run.id < newest.get(run.issue_id)));
    return el("section", {}, el("h2", {}, title), el("ul", {}, rows));
  });
}

function caseRow(run, isReplaced) {
  const progress = { queued: "In line", running: "The agent is working on it", failed: "The agent couldn't finish" };
  const facts = [progress[run.status] ?? verdict(run), isReplaced ? "triaged again since" : ""];
  return el(
    "li",
    { className: "case" },
    el(
      "div",
      { className: "case-title" },
      el("h3", {}, el("a", { id: `run-${run.id}`, href: `#/runs/${run.id}` }, `#${run.issue_number} ${run.issue_title}`)),
      el("p", {}, run.repository),
      el("p", {}, facts.filter(Boolean).join(", ")),
    ),
    run.actions.length ? el("ul", { className: "slips" }, run.actions.map((a) => el("li", {}, slip(run, a)))) : null,
  );
}

function slip(run, action) {
  const { labels, body } = action.payload;
  const start = (Array.isArray(labels) ? labels.join(", ") : String(body ?? "")).slice(0, 140);
  const { sheet, word } = stateOf(action);
  return el(
    "a",
    { id: `slip-${action.id}`, className: "slip", href: `#/runs/${run.id}/${action.id}`, data: { sheet } },
    el("strong", {}, draftName(action)),
    el("span", { className: "slip-text" }, start),
    el("span", { className: "slip-state" }, word),
  );
}

function emptyDesk() {
  return el(
    "section",
    {},
    el("h2", {}, "Your desk is empty"),
    el("p", {}, "Paste a link to a public GitHub issue above. The agent reads it, checks the code, and puts its drafts here for you to decide on."),
  );
}
