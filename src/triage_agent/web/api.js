// Every call to the server, and the approval key some of them need.

class ApiError extends Error {
  constructor(status, message) {
    super(message);
    this.status = status;
  }
}

async function call(path, options = {}) {
  let response;
  try {
    response = await fetch(path, options);
  } catch {
    throw new ApiError(0, "Issue Desk isn't answering. Check that the app is still running.");
  }
  const body = await response.json().catch(() => null);
  if (!response.ok) {
    const detail = typeof body?.detail === "string" ? body.detail : `Error ${response.status}.`;
    throw new ApiError(response.status, detail);
  }
  return body;
}

const post = (path, body, headers = {}) =>
  call(path, {
    method: "POST",
    headers: { "Content-Type": "application/json", ...headers },
    body: JSON.stringify(body ?? null),
  });

export const getSetup = () => call("/setup");
export const getRepositories = () => call("/repositories");
export const getRun = (id) => call(`/triage-runs/${id}`);
export const getHistory = (id) => call(`/triage-runs/${id}/history`);
export const fetchIssue = (repositoryId, number) =>
  post(`/repositories/${repositoryId}/issues/${number}/fetch`);

export function getRuns(options = {}) {
  return call(`/triage-runs?${new URLSearchParams(options)}`);
}

// A run as it appears in lists, which also says which issue and repository it belongs to.
export async function getSummary(id) {
  const [run] = await getRuns({ before: Number(id) + 1, limit: 1 });
  if (run?.id !== Number(id)) throw new ApiError(404, "There is no triage with this number.");
  return run;
}

export function getIssues(repositoryId, state) {
  const options = state ? { limit: 100, state } : { limit: 100 };
  return call(`/repositories/${repositoryId}/issues?${new URLSearchParams(options)}`);
}

const isSame = (repository, owner, name) =>
  `${repository.owner}/${repository.name}`.toLowerCase() === `${owner}/${name}`.toLowerCase();

// The repository, added first if we don't have it yet.
export async function ensureRepository(owner, name) {
  const known = (await getRepositories()).find((r) => isSame(r, owner, name));
  return known ?? post("/repositories", { owner, name });
}

export const isUnfinished = (run) => run.status === "queued" || run.status === "running";

// Start a triage, or find the one already going on. Returns the run's ID.
export async function startTriage(repositoryId, issueId) {
  try {
    return (await post(`/issues/${issueId}/triage-runs`)).id;
  } catch (error) {
    if (error.status !== 409) throw error;
    const runs = await getRuns({ repository_id: repositoryId, limit: 100 });
    const current = runs.find((run) => run.issue_id === issueId && isUnfinished(run));
    if (!current) throw error;
    return current.id;
  }
}

// ---- Calls that need the approval key

let approvalKey = null; // Only ever in memory, so it is gone after a reload.

// Each returns the changed draft, or null if you cancelled when asked for the key.
export const approve = (id, note) => withKey("Approve", `/proposed-actions/${id}/approve`, { note });
export const reject = (id, note) => withKey("Reject", `/proposed-actions/${id}/reject`, { note });
export const send = (id) => withKey("Send to GitHub", `/proposed-actions/${id}/execute`);

async function withKey(label, path, body) {
  let problem = "";
  for (;;) {
    approvalKey ??= await askForKey(label, problem);
    if (approvalKey === null) return null;
    try {
      return await post(path, body, { "X-Approval-Key": approvalKey });
    } catch (error) {
      if (error.status !== 401) throw error;
      approvalKey = null;
      problem = "That key wasn't accepted. Check it and try again.";
    }
  }
}

function askForKey(label, problem) {
  const dialog = document.getElementById("key-dialog");
  const input = document.getElementById("key");
  const error = document.getElementById("key-error");
  document.getElementById("key-submit").textContent = label;
  error.textContent = problem;
  return new Promise((resolve) => {
    let key = null;
    document.getElementById("key-form").onsubmit = (event) => {
      event.preventDefault();
      // A header can only carry plain characters, so fetch would fail on anything else.
      if (!/^[\x21-\x7e]+$/.test(input.value)) {
        error.textContent = "That key has a space or an unusual character in it. Check it and try again.";
        return;
      }
      key = input.value;
      dialog.close();
    };
    document.getElementById("key-cancel").onclick = () => dialog.close();
    dialog.onclose = () => {
      input.value = "";
      resolve(key);
    };
    dialog.showModal();
  });
}

// Ask before something that can't be undone. Resolves to true or false.
export function confirm({ title, text, action }) {
  const dialog = document.getElementById("confirm-dialog");
  document.getElementById("confirm-title").textContent = title;
  document.getElementById("confirm-text").textContent = text;
  const yes = document.getElementById("confirm-yes");
  yes.textContent = action;
  return new Promise((resolve) => {
    let answer = false;
    yes.onclick = () => {
      answer = true;
      dialog.close();
    };
    document.getElementById("confirm-no").onclick = () => dialog.close();
    dialog.onclose = () => resolve(answer);
    dialog.showModal();
  });
}
