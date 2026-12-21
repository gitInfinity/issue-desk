// Repositories: add one, get its issues from GitHub, and start a triage.

import { ensureRepository, fetchIssue, getIssues, getRepositories, getRuns, getSetup, isUnfinished, startTriage } from "./api.js";
import { button, el, fill, repeat, statusLine, whileBusy } from "./dom.js";
import { verdict, when } from "./words.js";

export function repositoriesView(root, [id]) {
  let repositories = [];
  let runs = [];
  let issues = [];
  let setup = null;
  let state = "open";
  let drawn = "";
  let stopped = false;
  const isCurrent = (repository) => repository.id === Number(id);

  const list = el("nav", { className: "repository-list" });
  list.setAttribute("aria-label", "Repositories");
  const issueArea = el("div");
  const main = el("section", { className: "repository" });
  root.append(
    el(
      "div",
      { className: "page" },
      el("h1", {}, "Repositories"),
      el("div", { className: "repositories" }, el("div", {}, list, addForm()), main),
    ),
  );

  async function load() {
    [repositories, setup] = await Promise.all([getRepositories(), getSetup()]);
    if (stopped) return;
    if (!id && repositories.length) {
      id = repositories[0].id; // Open the first one, without starting the screen again.
      history.replaceState(null, "", `#/repositories/${id}`);
    }
    drawList();
    const repository = repositories.find(isCurrent);
    if (repository) {
      drawRepository(repository);
      await loadIssues();
    } else if (repositories.length) {
      fill(main, el("h2", {}, "There is no repository with this number"));
    } else {
      fill(main, el("h2", {}, "No repositories yet"), el("p", {}, "Add a public GitHub repository to get its issues. Issue Desk only reads it."));
    }
  }

  function drawList() {
    const items = repositories.map((repository) => {
      const link = el("a", { href: `#/repositories/${repository.id}` }, `${repository.owner}/${repository.name}`);
      if (isCurrent(repository)) link.setAttribute("aria-current", "page");
      return el("li", {}, link);
    });
    fill(list, el("ul", {}, items));
  }

  function addForm() {
    const input = el("input", { id: "repository-name", type: "text", autocomplete: "off", spellcheck: false, placeholder: "owner/name" });
    const status = statusLine();
    const form = el(
      "form",
      {
        onsubmit: async (event) => {
          event.preventDefault();
          const name = input.value.trim().match(/^(?:https?:\/\/github\.com\/)?([A-Za-z0-9_][\w.-]*)\/([A-Za-z0-9_][\w.-]*)\/?$/);
          if (!name) {
            status.textContent = "Write it as owner/name, like encode/httpx.";
            return;
          }
          try {
            const added = await whileBusy(form, () => ensureRepository(name[1], name[2]));
            input.value = "";
            status.textContent = "";
            if (isCurrent(added)) status.textContent = "It's already open.";
            else location.hash = `#/repositories/${added.id}`;
          } catch (error) {
            status.textContent = error.message;
          }
        },
      },
      el("label", { htmlFor: "repository-name" }, "Add a repository"),
      input,
      el("div", { className: "buttons" }, el("button", { type: "submit" }, "Add repository")),
      status,
    );
    return form;
  }

  function drawRepository(repository) {
    const full = `${repository.owner}/${repository.name}`;
    const isSandbox = repository.actions_allowed && setup.sandbox_repository?.toLowerCase() === full.toLowerCase();
    const filter = el(
      "select",
      { id: "state", onchange: () => ((state = filter.value), refresh()) },
      el("option", { value: "open" }, "Open"),
      el("option", { value: "closed" }, "Closed"),
      el("option", { value: "" }, "All"),
    );
    fill(
      main,
      el("h2", {}, full),
      el("p", {}, isSandbox ? "Approved drafts can be sent to this repository." : "Issue Desk only reads this repository."),
      el("div", { className: "tools" }, getForm(), el("div", {}, el("label", { htmlFor: "state" }, "Show"), filter)),
      issueArea,
    );
  }

  function getForm() {
    const input = el("input", { id: "issue-number", type: "text", inputMode: "numeric", autocomplete: "off" });
    const status = statusLine();
    const form = el(
      "form",
      {
        onsubmit: async (event) => {
          event.preventDefault();
          const number = Number(input.value.trim().replace(/^#/, ""));
          if (!Number.isInteger(number) || number < 1 || number > 2147483647) {
            status.textContent = "Write the issue's number, like 12.";
            return;
          }
          try {
            const issue = await whileBusy(form, () => fetchIssue(id, number));
            input.value = "";
            status.textContent = `Got #${issue.number}.`;
            if (state && state !== issue.state) status.textContent += ` It is ${issue.state}, so it isn't in the list below.`;
            await loadIssues();
          } catch (error) {
            status.textContent = error.message;
          }
        },
      },
      el("label", { htmlFor: "issue-number" }, "Issue number"),
      el("div", { className: "inline" }, input, el("button", { type: "submit" }, "Get from GitHub")),
      status,
    );
    return form;
  }

  async function loadIssues() {
    const asked = state;
    const results = await Promise.all([getIssues(id, state), getRuns({ repository_id: id, limit: 100 })]);
    if (stopped || asked !== state) return;
    [issues, runs] = results;
    const now = JSON.stringify(results.concat(state));
    if (now === drawn) return; // Nothing moved, so leave open issues open.
    drawn = now;
    const empty = state ? `No ${state} issues here yet. Get one by its number.` : "No issues here yet. Get one by its number.";
    fill(issueArea, issues.length ? el("ul", { className: "issues" }, issues.map(issueRow)) : el("p", {}, empty));
  }

  function issueRow(issue) {
    const latest = runs.find((run) => run.issue_id === issue.id); // Newest first.
    const status = statusLine();
    const actions = el("div", { className: "issue-actions" });
    if (latest) actions.append(el("a", { id: `latest-${issue.id}`, href: `#/runs/${latest.id}` }, outcome(latest)));
    if (!latest || !isUnfinished(latest)) {
      const start = async () => {
        try {
          const runId = await whileBusy(actions, () => startTriage(id, issue.id));
          location.hash = `#/runs/${runId}`;
        } catch (error) {
          status.textContent = error.message;
        }
      };
      actions.append(button(latest ? "Triage again" : "Triage issue", start, { id: `triage-${issue.id}` }));
    }
    return el(
      "li",
      {},
      el(
        "details",
        {},
        el("summary", {}, `#${issue.number} ${issue.title}`),
        el("p", { className: "text" }, issue.body || "The author wrote only a title."),
        el("p", {}, `Copied from GitHub ${when(issue.fetched_at)}`),
      ),
      actions,
      status,
    );
  }

  function outcome(run) {
    if (isUnfinished(run)) return run.status === "queued" ? "In line" : "Being triaged";
    if (run.status === "failed") return "Triage failed";
    const waiting = run.actions.filter((a) => a.status === "pending").length;
    return waiting ? `${verdict(run)}, ${waiting} waiting` : verdict(run);
  }

  function showProblem(error) {
    drawn = "";
    fill(main, el("h2", {}, "This couldn't be loaded"), el("p", {}, error.message), button("Try again", () => start()));
  }

  const refresh = () => loadIssues().catch((error) => stopped || showProblem(error));
  const start = () => load().catch((error) => stopped || showProblem(error));
  start();
  const stopRepeating = repeat(async () => {
    if (runs.some(isUnfinished)) await refresh();
  }, 3000);
  return {
    stop() {
      stopped = true;
      stopRepeating();
    },
  };
}
