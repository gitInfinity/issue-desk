// How the server's names read on the page.

const DRAFTS = { add_labels: "Labels", post_reply: "Reply", open_fix_plan_pr: "Fix plan" };

// The colour of the sheet says where a draft stands, as on a carbon-copy form.
const STATES = {
  pending: { sheet: "canary", word: "Waiting for you" },
  approved: { sheet: "white", word: "Approved" },
  rejected: { sheet: "pink", word: "Rejected" },
  executing: { sheet: "white", word: "Being sent" },
  succeeded: { sheet: "green", word: "Sent" },
  failed: { sheet: "goldenrod", word: "Sending failed" },
};

export const draftName = (action) => DRAFTS[action.action_type] ?? action.action_type;
export const stateOf = (action) => STATES[action.status];

export const when = (time) =>
  new Date(time).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });

export function verdict(run) {
  if (run.category === "duplicate") return `Duplicate of #${run.duplicate_of_number}`;
  return { bug: "Bug", feature: "Feature request", question: "Question" }[run.category] ?? "";
}

export const certainty = (run) =>
  run.confidence === null ? "" : `The agent says it is ${Math.round(run.confidence * 100)}% sure.`;

export const issueUrl = (run) =>
  `https://github.com/${run.repository}/issues/${run.issue_number}`;

export function canSend(run, setup) {
  return run.actions_allowed && setup.sandbox_repository?.toLowerCase() === run.repository.toLowerCase();
}

// One step of the agent's work. The arguments were written by the LLM, so they may be anything.
export function describeStep(step) {
  if (step.kind === "llm_call") return "Asked the model what to do next";
  let given = {};
  try {
    given = JSON.parse(step.input.arguments) ?? {};
  } catch {
    // Described without its details.
  }
  const words = {
    search_code: `Searched the code for “${given.query}”`,
    read_file: `Read ${given.path}`,
    list_recent_commits: "Looked at recent commits",
    get_commit: `Opened commit ${String(given.sha).slice(0, 7)}`,
    submit_triage: "Handed in its answer",
  };
  return words[step.name] ?? `Used ${step.name}`;
}

const TOOLS = {
  search_code: "Searched the code",
  read_file: "Read a file",
  list_recent_commits: "Looked at recent commits",
  get_commit: "Opened a commit",
  submit_triage: "Handed in its answer",
};
const RUN_CHANGES = { running: "Started work", completed: "Finished", failed: "Triage failed" };

// One line of a run's history. Anything we don't recognise is shown as the server wrote it.
export function describeEvent({ what }) {
  if (what === "run created") return "Triage requested";
  const [, kind, tool] = what.match(/^step \d+: (llm_call|tool_call) (.+)$/) ?? [];
  if (kind === "llm_call") return "Asked the model what to do next";
  if (kind === "tool_call") return TOOLS[tool] ?? `Used ${tool}`;

  const [, type, change] = what.match(/^(\w+) (?:\w+ -> )?(\w+)$/) ?? [];
  if (type === "run" && RUN_CHANGES[change]) return RUN_CHANGES[change];
  const thing = DRAFTS[type]?.toLowerCase();
  const changes = {
    drafted: `Drafted the ${thing}`,
    approved: `Approved the ${thing}`,
    rejected: `Rejected the ${thing}`,
    executing: `Started sending the ${thing} to GitHub`,
    succeeded: `Sent the ${thing} to GitHub`,
    failed: `Sending the ${thing} failed`,
  };
  return (thing && changes[change]) || what;
}
