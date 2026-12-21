// One issue: follow the agent, decide on its drafts, send them, and read what happened.

import { approve, confirm, fetchIssue, getHistory, getRun, getSetup, getSummary, isUnfinished, reject, send, startTriage } from "./api.js";
import { announce, button, el, fill, repeat, statusLine, whileBusy } from "./dom.js";
import { canSend, certainty, describeEvent, describeStep, draftName, issueUrl, stateOf, verdict, when } from "./words.js";

export function runView(root, [runId, firstActionId]) {
  let about = null; // Which issue and repository: never changes.
  let run = null; // The run itself, with its steps and drafts.
  let setup = null;
  let selectedId = firstActionId ? Number(firstActionId) : null;
  let log = null; // The live list of steps, while the agent works.
  let stopped = false;

  const header = el("header", { className: "case-header" });
  const work = el("div", { className: "work" });
  const evidence = el("aside", { className: "evidence" });
  evidence.setAttribute("aria-label", "What the agent based this on");
  const history = historySection(runId);
  const page = el("div", { className: "page" }, header, el("div", { className: "case-body" }, work, evidence), history.element);
  root.append(page);

  const selected = () =>
    run.actions.find((a) => a.id === selectedId) ?? run.actions.find((a) => a.status === "pending") ?? run.actions[0];

  async function load() {
    [about, run, setup] = await Promise.all([getSummary(runId), getRun(runId), getSetup()]);
    if (stopped) return;
    document.title = `#${about.issue_number} ${run.issue_title} | Issue Desk`;
    drawAll();
  }

  function drawAll() {
    drawHeader();
    drawWork();
    drawEvidence();
  }

  // ---- Top

  function drawHeader() {
    const status = statusLine();
    const again = el("div", { className: "again" });
    if (!isUnfinished(run)) {
      again.append(button("Triage again", () => triageAgain(again, status), { id: "again" }), status);
    }
    fill(
      header,
      el("h1", {}, `#${about.issue_number} ${run.issue_title}`),
      el("p", {}, `${about.repository}, `, el("a", { href: issueUrl(about), rel: "noreferrer" }, "see the issue on GitHub")),
      again,
    );
  }

  async function triageAgain(area, status) {
    try {
      await whileBusy(area, async () => {
        status.textContent = "Getting the latest version from GitHub.";
        const issue = await fetchIssue(about.repository_id, about.issue_number);
        location.hash = `#/runs/${await startTriage(about.repository_id, issue.id)}`;
      });
    } catch (error) {
      status.textContent = error.message;
    }
  }

  // ---- Left: the agent at work, or its drafts

  function drawWork() {
    if (isUnfinished(run)) return drawProgress();
    log = null;
    if (run.actions.length === 0) {
      const problem = run.error ?? "It drafted nothing.";
      fill(work, el("h2", {}, "The agent couldn't finish"), el("p", { className: "text" }, problem), el("p", {}, "There are no drafts to decide on. You can triage the issue again."));
      return;
    }
    const action = selected();
    const tabs = el("ul", {}, run.actions.map((a) => el("li", {}, draftTab(a, a === action))));
    const nav = el("nav", { className: "tabs" }, tabs);
    nav.setAttribute("aria-label", "Drafts");
    fill(work, nav, el("div", { className: "stack", data: { status: action.status } }, sheet(action)), el("div", { className: "decision" }, nextStep(action)));
  }

  function drawProgress() {
    if (!log) {
      log = { list: el("ol", { className: "log" }), title: el("h2"), time: el("p"), count: 0 };
      fill(work, log.title, log.time, log.list);
    }
    const waiting = run.status === "queued";
    log.title.textContent = waiting ? "In line" : "The agent is working on it";
    tick();
    // Only add what is new, so anything you opened stays open.
    // Questions to the model are only counted, above, unless one failed.
    const steps = run.steps.filter((step) => step.kind === "tool_call" || step.error);
    log.list.append(...steps.slice(log.count).map((step) => el("li", {}, stepDetails(step))));
    log.count = steps.length;
  }

  function tick() {
    if (!log) return;
    const seconds = Math.max(0, Math.round((Date.now() - new Date(run.started_at)) / 1000));
    const calls = run.steps.filter((step) => step.kind === "llm_call").length;
    const time = seconds < 60 ? `${seconds} s` : `${Math.floor(seconds / 60)} min ${seconds % 60} s`;
    log.time.textContent = run.started_at
      ? `${time} so far, ${calls} ${calls === 1 ? "question" : "questions"} to the model. This can take a few minutes.`
      : "It starts when the triage before it is done. First it checks that the repository is public.";
  }

  function draftTab(action, isCurrent) {
    const { sheet: colour, word } = stateOf(action);
    const tab = el(
      "a",
      { id: `tab-${action.id}`, href: `#/runs/${runId}/${action.id}`, data: { sheet: colour } },
      draftName(action),
      el("span", {}, word),
    );
    if (isCurrent) tab.setAttribute("aria-current", "true");
    return tab;
  }

  // ---- Deciding and sending

  function nextStep(action) {
    if (action.status === "pending") return decisionForm(action);
    const parts = [];
    if (action.status === "approved") parts.push(...sending(action));
    if (action.status === "failed") parts.push(el("p", { className: "text" }, action.error));
    if (action.result_url?.startsWith("https://github.com/")) {
      parts.push(el("p", {}, el("a", { href: action.result_url, rel: "noreferrer" }, "See it on GitHub")));
    }
    const next = run.actions.find((a) => a.status === "pending");
    const onward = next
      ? el("a", { className: "onward", href: `#/runs/${runId}/${next.id}` }, `Read the ${draftName(next).toLowerCase()}`)
      : el("a", { className: "onward", href: "#/" }, "Back to the desk");
    return [...parts, el("p", {}, onward)];
  }

  function decisionForm(action) {
    const thing = draftName(action).toLowerCase();
    const note = el("textarea", { id: "note", maxLength: 500 });
    const status = statusLine();
    const decide = (decision) => change(action, status, buttons, () => decision(action.id, note.value.trim() || null));
    const buttons = el(
      "div",
      { className: "buttons" },
      button(`Approve ${thing}`, () => decide(approve), { primary: true }),
      button(`Reject ${thing}`, () => decide(reject)),
    );
    const after = canSend(about, setup)
      ? "Approving doesn't send it yet. You do that next."
      : `An approved draft stays here: ${cannotSendBecause()}`;
    return [el("label", { htmlFor: "note" }, "Note for the record (optional)"), note, buttons, status, el("p", {}, after)];
  }

  function cannotSendBecause() {
    if (!setup.sandbox_repository) return "sending to GitHub is switched off in .env.";
    if (setup.sandbox_repository.toLowerCase() !== about.repository.toLowerCase()) {
      return `only ${setup.sandbox_repository} may be changed.`;
    }
    return `changes to ${about.repository} aren't allowed yet. sandbox/README.md explains how to allow them.`;
  }

  function sending(action) {
    if (!canSend(about, setup)) return [el("p", {}, `It can't be sent: ${cannotSendBecause()}`)];
    const status = statusLine();
    const buttons = el(
      "div",
      { className: "buttons" },
      button("Send to GitHub", async () => {
        const agreed = await confirm({ title: "Send this to GitHub?", text: effect(action), action: "Send to GitHub" });
        if (!agreed) return;
        status.textContent = "Sending it to GitHub.";
        await change(action, status, buttons, () => send(action.id));
      }, { primary: true }),
    );
    return [buttons, status];
  }

  function effect({ action_type: type, payload }) {
    const where = `${about.repository} issue ${about.issue_number}`;
    if (type === "add_labels") return `This adds to ${where}: ${payload.labels.join(", ")}.`;
    if (type === "post_reply") return `This posts the comment on ${where}, where everyone can read it.`;
    return `This opens a pull request in ${about.repository} that adds ${payload.path}. Nothing is merged.`;
  }

  async function change(action, status, buttons, work_) {
    try {
      const changed = await whileBusy(buttons, work_);
      if (stopped) return;
      if (changed === null) status.textContent = ""; // Cancelled.
      else showChanged(changed);
    } catch (error) {
      // It may have been decided elsewhere, or sent before the connection broke. Show what is true.
      const latest = await getRun(runId).catch(() => null);
      if (stopped) return;
      const now = latest?.actions.find((a) => a.id === action.id);
      if (now && now.status !== action.status) showChanged(now);
      const line = work.querySelector(".status") ?? work.querySelector(".decision").appendChild(statusLine());
      line.textContent = error.message;
    }
  }

  function showChanged(changed) {
    const isOpen = selected().id === changed.id;
    run.actions = run.actions.map((a) => (a.id === changed.id ? changed : a));
    history.reload();
    announce(`${draftName(changed)}: ${stateOf(changed).word}`);
    if (!isOpen) return drawTabsOnly();

    selectedId = changed.id; // Stay on this draft, rather than jumping to the next one waiting.
    const top = work.querySelector(".sheet");
    drawWork();
    const under = work.querySelector(".sheet");
    if (top.dataset.sheet !== under.dataset.sheet && !matchMedia("(prefers-reduced-motion: reduce)").matches) {
      top.classList.add("lifted");
      top.setAttribute("aria-hidden", "true");
      top.addEventListener("animationend", () => top.remove());
      under.parentElement.append(top);
    }
    document.getElementById(`tab-${changed.id}`).focus({ preventScroll: true });
  }

  // Leaves the open draft alone: you may be writing a note on it.
  function drawTabsOnly() {
    const open = selected();
    for (const action of run.actions) {
      document.getElementById(`tab-${action.id}`)?.replaceWith(draftTab(action, action === open));
    }
  }

  // ---- Right: the evidence

  function drawEvidence() {
    const checks = run.steps.filter((s) => s.kind === "tool_call" && s.name !== "submit_triage");
    fill(
      evidence,
      run.category
        ? el("section", {}, el("h2", {}, verdict(run)), el("p", {}, certainty(run)), el("p", { className: "text" }, run.reasoning ?? ""))
        : null,
      el("section", {}, el("h2", {}, "The issue as the agent read it"), el("p", { className: "text" }, run.issue_body || "The author wrote only a title.")),
      isUnfinished(run)
        ? null
        : el(
            "section",
            {},
            el("h2", {}, "What it checked"),
            checks.length
              ? el("ul", { className: "log" }, checks.map((step) => el("li", {}, stepDetails(step))))
              : el("p", {}, "Nothing. It used only the issue itself."),
          ),
    );
  }

  // ---- Keeping up

  async function keepUp() {
    if (!run || !(isUnfinished(run) || run.actions.some((a) => a.status === "executing"))) return;
    const latest = await getRun(runId).catch(() => null); // Try again next time.
    if (stopped || latest === null) return;
    if (isUnfinished(run)) {
      const isDone = !isUnfinished(latest);
      run = latest;
      if (!isDone) return drawProgress();
      drawAll();
      history.reload();
      announce(run.status === "completed" ? "The drafts are ready." : "The agent couldn't finish.");
      return;
    }
    for (const action of latest.actions) {
      const before = run.actions.find((a) => a.id === action.id);
      if (before.status === "executing" && action.status !== "executing") showChanged(action);
    }
  }

  function showProblem(error) {
    fill(page, el("h1", {}, "This issue couldn't be loaded"), el("p", {}, error.message), el("p", {}, el("a", { href: "#/" }, "Back to the desk")));
  }

  load().catch((error) => stopped || showProblem(error));
  const stopRepeating = repeat(keepUp, 1500);
  const clock = setInterval(() => run && tick(), 1000);

  return {
    update([id, actionId]) {
      if (id !== runId || !run) return false;
      selectedId = actionId ? Number(actionId) : null;
      if (!isUnfinished(run)) {
        drawWork();
        const tab = run.actions.length ? document.getElementById(`tab-${selected().id}`) : null;
        tab?.focus({ preventScroll: true });
        tab?.scrollIntoView({ block: "nearest" });
      }
      return true;
    },
    stop() {
      stopped = true;
      stopRepeating();
      clearInterval(clock);
    },
  };
}

// ---- The sheet

function sheet(action) {
  return el(
    "article",
    { className: "sheet", data: { sheet: stateOf(action).sheet } },
    el("p", { className: "state" }, stateText(action)),
    sheetContent(action),
  );
}

function stateText(action) {
  if (action.status === "pending") return "Waiting for your decision";
  const by = `by ${action.decided_by}, ${when(action.decided_at)}`;
  return {
    approved: `Approved ${by}. Not sent.`,
    rejected: `Rejected ${by}`,
    executing: `Approved ${by}. Being sent to GitHub.`,
    succeeded: `Approved ${by}. Sent to GitHub.`,
    failed: `Approved ${by}. Sending it to GitHub failed.`,
  }[action.status];
}

// Approval covers the whole payload, so every part of it must be on the sheet.
function sheetContent({ action_type: type, payload }) {
  const names = {
    add_labels: { labels: "Labels to add" },
    post_reply: { body: "Comment to post" },
    open_fix_plan_pr: {
      title: "Pull request title",
      description: "Pull request description",
      path: "File to add",
      body: "File contents",
    },
  }[type] ?? {};
  const known = Object.keys(names).filter((key) => key in payload);
  const unknown = Object.keys(payload).filter((key) => !(key in names));
  return el(
    "dl",
    {},
    [...known, ...unknown].map((key) => {
      const value = payload[key];
      const term = el("dt", {}, names[key] ?? key);
      if (key === "labels" && Array.isArray(value)) {
        return [term, ...value.map((label) => el("dd", { className: "exact label" }, label))];
      }
      return [term, el("dd", { className: "exact" }, typeof value === "string" ? value : JSON.stringify(value, null, 2))];
    }),
  );
}

function stepDetails(step) {
  const result = step.error ? `Failed: ${step.error}` : step.output?.text;
  const summary = describeStep(step) + (step.error ? " (failed)" : "");
  if (!result) return el("p", {}, summary);
  return el("details", {}, el("summary", {}, summary), el("pre", { tabIndex: 0 }, result));
}

// ---- What happened, from the audit trail

function historySection(runId) {
  const content = el("div");
  const element = el("details", { className: "history" }, el("summary", {}, "History"), content);

  async function reload() {
    if (!element.open) return;
    try {
      fill(content, el("ol", {}, (await getHistory(runId)).map(historyRow)));
    } catch (error) {
      fill(content, el("p", {}, `The history couldn't be loaded. ${error.message}`));
    }
  }
  element.addEventListener("toggle", reload);
  return { element, reload };
}

function historyRow(entry) {
  const extra = entry.error ?? (entry.details.note ? `Note: ${entry.details.note}` : null);
  return el(
    "li",
    {},
    el("time", { dateTime: entry.at }, new Date(entry.at).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "medium" })),
    el("span", {}, entry.actor),
    el("span", {}, describeEvent(entry), extra ? el("span", { className: "extra" }, extra) : null),
  );
}
