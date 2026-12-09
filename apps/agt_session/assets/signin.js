"use strict";

const element = id => document.getElementById(id);
let timer;
let revision = 0;
let state = "loading";
let testController;

let currentKeys = [];
let editingKey = "";
let modelRequest = 0;
let changingKeys = false;
let keyPage = 0;
let nameEdited = false;
let pastedKey = "";
const KEYS_PER_PAGE = 5;
const PASTED_KEY = "pasted";

async function request(path, method = "GET", body) {
  const headers = { "X-AGT-Session": "1" };
  if (body !== undefined) headers["Content-Type"] = "application/json";
  const response = await fetch(path, { method, headers, body: JSON.stringify(body) });
  const result = await response.json();
  if (!response.ok) throw new Error(result.error?.message || "The session service is unavailable.");
  return result;
}

function announce(id, message = "", tone = "") {
  const target = element(id);
  target.textContent = message;
  target.dataset.tone = tone;
}

function renderAccount(account = {}) {
  const { email, account_id: accountId, plan } = account;
  element("account-label").textContent = !email && accountId ? "ChatGPT account ID" : "ChatGPT account";
  element("account-identity").textContent = email || accountId || "Account details unavailable";
  element("account-plan").textContent = plan || "";
  element("account-plan-row").hidden = !plan;
}

function render(result) {
  clearTimeout(timer);
  const previous = state;
  state = result.status || "signed_out";
  const pending = state === "pending";
  const signedIn = state === "signed_in";
  element("signin").hidden = signedIn;
  element("start").hidden = pending || signedIn;
  element("device").hidden = !pending;
  element("connected").hidden = !signedIn;
  element("session-label").hidden = !signedIn;
  renderAccount(signedIn ? result.account : undefined);
  if (pending) {
    element("code").textContent = result.code;
    element("verify").href = result.verification_url;
    announce("status", "Waiting for authorization in ChatGPT.");
    timer = setTimeout(poll, result.interval * 1000);
  } else if (signedIn) {
    const endpoint = new URL("/v1/chat/completions", location.origin).href;
    element("endpoint").textContent = endpoint;
    element("messages-endpoint").textContent = new URL("/v1/messages", location.origin).href;
    renderKeys(result.keys || []);
    updateExample();
    if (previous === "pending") element("api-title").focus();
  } else {
    announce("dashboard-status");
    announce("connection-status");
    announce("request-copy-status");
    announce("prompt-copy-status");
    endRename();
    keyPage = 0;
    pastedKey = "";
    announce("test-key-status");
    renderKeys([]);
    announce("test-result");
    element("test-output").hidden = true;
    element("test-reply").textContent = "";
    announce("status", result.message || "", result.message ? "error" : "");
  }
}

async function poll() {
  const current = revision;
  try {
    const result = await request("/auth/poll", "POST");
    if (revision === current) render(result);
  } catch {
    if (revision === current) {
      announce("status", "Could not check authorization. Retrying…", "error");
      timer = setTimeout(poll, 5000);
    }
  }
}

function action(buttonId, path) {
  const button = element(buttonId);
  button.addEventListener("click", async () => {
    revision++;
    if (path === "/auth/logout") testController?.abort();
    clearTimeout(timer);
    button.disabled = true;
    const target = state === "signed_in" ? "dashboard-status" : "status";
    announce(target, path === "/auth/start" ? "Requesting your device code…" : "Ending your session…");
    try {
      render(await request(path, "POST"));
      if (path === "/auth/logout") element("start").focus();
      if (path === "/auth/start" && state === "pending") element("device-title").focus();
    } catch (error) {
      announce(target, error.message, "error");
      if (state === "pending") timer = setTimeout(poll, 5000);
    } finally {
      button.disabled = false;
    }
  });
}

function copy(button, value, message, target) {
  element(button).addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(value());
      announce(target, message);
    } catch {
      announce(target, "Clipboard access failed. Check your browser permissions and try again.", "error");
    }
  });
}

action("start", "/auth/start");
action("cancel", "/auth/logout");
action("signout", "/auth/logout");
copy("copy-code", () => element("code").textContent, "Device code copied.", "status");
copy("copy-endpoint", () => element("endpoint").textContent, "Endpoint copied.", "connection-status");
copy("copy-messages-endpoint", () => element("messages-endpoint").textContent, "Anthropic endpoint copied.", "connection-status");
copy("copy-example", () => element("example").textContent, "cURL request copied.", "request-copy-status");
copy("copy-prompt", () => element("test-prompt").value, "Prompt copied.", "prompt-copy-status");
element("paste-prompt").addEventListener("click", async () => {
  const prompt = element("test-prompt");
  const current = revision;
  try {
    const clipboard = await navigator.clipboard.readText();
    if (revision !== current) return;
    if (!clipboard) {
      announce("prompt-copy-status", "The clipboard has no text.");
      return;
    }
    prompt.setRangeText(clipboard, prompt.selectionStart, prompt.selectionEnd, "end");
    prompt.focus();
    prompt.dispatchEvent(new Event("input", { bubbles: true }));
    announce("prompt-copy-status", "Prompt pasted.");
  } catch {
    if (revision !== current) return;
    prompt.focus();
    announce("prompt-copy-status", "Clipboard access failed. Paste directly into the prompt field.", "error");
  }
});
request("/auth/session").then(render).catch(error => render({ message: error.message }));

function keyRequest(action, data) {
  return request(`/auth/keys/${action}`, "POST", data);
}

async function revealKey(id) {
  return (await keyRequest("reveal", { id })).key;
}

function suggestedKeyName() {
  const names = new Set(currentKeys.map(key => key.name));
  let number = 1;
  while (names.has(`Key ${number}`)) number++;
  return `Key ${number}`;
}

function endRename() {
  editingKey = "";
  nameEdited = false;
  element("key-name").value = suggestedKeyName();
  element("create-key").textContent = "Create key";
  element("cancel-rename").hidden = true;
}

function renderKeyPage() {
  const list = element("key-list");
  const count = currentKeys.length;
  const last = Math.max(0, Math.ceil(count / KEYS_PER_PAGE) - 1);
  keyPage = Math.max(0, Math.min(keyPage, last));
  const start = keyPage * KEYS_PER_PAGE;
  const end = Math.min(start + KEYS_PER_PAGE, count);
  list.replaceChildren();
  element("key-pagination").hidden = last === 0;
  element("key-prev").disabled = keyPage === 0;
  element("key-next").disabled = keyPage === last;
  element("key-page-position").textContent = count ? `${start + 1}–${end} of ${count} keys` : "";
  for (const key of currentKeys.slice(start, end)) {
    const row = element("key-template").content.cloneNode(true);
    const preview = row.querySelector(".key-preview");
    const reveal = row.querySelector(".reveal-key");
    const copyButton = row.querySelector(".copy-key");
    const rename = row.querySelector(".rename-key");
    const revoke = row.querySelector(".revoke-key");
    const masked = `••••••••${key.suffix}`;
    const revealLabel = visible => `${visible ? "Hide" : "Show"} API key for ${key.name}`;
    row.querySelector(".key-label").textContent = key.name;
    preview.textContent = masked;
    reveal.setAttribute("aria-label", revealLabel(false));
    reveal.title = revealLabel(false);
    copyButton.setAttribute("aria-label", `Copy API key for ${key.name}`);
    copyButton.title = copyButton.getAttribute("aria-label");
    rename.setAttribute("aria-label", `Rename ${key.name}`);
    revoke.setAttribute("aria-label", `Revoke ${key.name}`);
    rename.title = rename.getAttribute("aria-label");
    revoke.title = revoke.getAttribute("aria-label");
    reveal.addEventListener("click", async () => {
      reveal.disabled = true;
      try {
        const show = !reveal.hasAttribute("data-visible");
        preview.textContent = show ? await revealKey(key.id) : masked;
        reveal.toggleAttribute("data-visible", show);
        reveal.setAttribute("aria-label", revealLabel(show));
        reveal.title = revealLabel(show);
      } catch (error) {
        announce("dashboard-status", error.message, "error");
      } finally {
        reveal.disabled = false;
      }
    });
    copyButton.addEventListener("click", async () => {
      try {
        await navigator.clipboard.writeText(await revealKey(key.id));
        announce("dashboard-status", "API key copied.");
      } catch (error) {
        announce("dashboard-status", error.message, "error");
      }
    });
    rename.addEventListener("click", () => {
      editingKey = key.id;
      nameEdited = false;
      element("key-name").value = key.name;
      element("create-key").textContent = "Save name";
      element("cancel-rename").hidden = false;
      element("key-name").focus();
    });
    revoke.addEventListener("click", () => revokeKey(key));
    list.append(row);
  }
}

function updateTestControls() {
  element("test-api").disabled = !!testController || !element("test-key").value;
}

function renderKeys(keys, selected) {
  const select = element("test-key");
  const choice = selected || select.value;
  currentKeys = keys;
  if (selected) {
    const index = keys.findIndex(key => key.id === selected);
    if (index >= 0) keyPage = Math.floor(index / KEYS_PER_PAGE);
  }
  renderKeyPage();
  if (!editingKey && !nameEdited) element("key-name").value = suggestedKeyName();

  select.replaceChildren(...keys.map(key => new Option(`${key.name} · ${key.suffix}`, key.id)));
  if (pastedKey) select.append(new Option(`Pasted key · ${pastedKey.slice(-4)}`, PASTED_KEY));
  if ([...select.options].some(option => option.value === choice)) select.value = choice;
  select.disabled = !select.options.length;
  if (select.disabled) select.append(new Option("Create or paste a key", ""));
  updateTestControls();
  void loadModels();
}

for (const [id, step] of [["key-prev", -1], ["key-next", 1]]) {
  const button = element(id);
  button.addEventListener("click", () => {
    keyPage += step;
    renderKeyPage();
    if (button.disabled) element(step === 1 ? "key-prev" : "key-next").focus();
  });
}

element("key-name").addEventListener("input", () => { nameEdited = true; });
element("clear-key-name").addEventListener("click", () => {
  const input = element("key-name");
  input.value = "";
  nameEdited = true;
  input.focus();
});

async function revokeKey(key) {
  if (changingKeys || !window.confirm(`Revoke “${key.name}”? Requests using it will stop working.`)) return;
  const current = revision;
  changingKeys = true;
  try {
    const result = await keyRequest("revoke", { id: key.id });
    if (current !== revision) return;
    if (editingKey === key.id) endRename();
    renderKeys(result.keys);
    element("key-name").focus();
    announce("dashboard-status", "API key revoked.");
  } catch (error) {
    if (current === revision) announce("dashboard-status", error.message, "error");
  } finally {
    changingKeys = false;
  }
}

element("key-form").addEventListener("submit", async event => {
  event.preventDefault();
  if (changingKeys) return;
  const current = revision;
  const name = element("key-name").value.trim();
  const id = editingKey;
  changingKeys = true;
  element("create-key").disabled = true;
  try {
    const result = await keyRequest(id ? "rename" : "create", id || nameEdited ? { id, name } : {});
    if (current !== revision) return;
    endRename();
    renderKeys(result.keys, result.created);
    announce("dashboard-status", id ? "Key name updated." : "API key created.");
  } catch (error) {
    if (current === revision) announce("dashboard-status", error.message, "error");
  } finally {
    changingKeys = false;
    element("create-key").disabled = false;
  }
});
element("cancel-rename").addEventListener("click", () => {
  endRename();
  element("key-name").focus();
});

function testRequest(prompt, key) {
  const path = element("test-endpoint").value;
  const anthropic = path === "/v1/messages";
  const headers = anthropic
    ? { "x-api-key": key, "anthropic-version": "2023-06-01" }
    : { Authorization: `Bearer ${key}` };
  headers["Content-Type"] = "application/json";
  const body = {
    model: element("test-model-select").value,
    stream: true,
    messages: [{ role: "user", content: prompt }],
  };
  if (anthropic) body.max_tokens = 256;
  return { path, anthropic, headers, body };
}

function updateExample() {
  const { path, headers, body } = testRequest(element("test-prompt").value, "$AGT_SESSION_KEY");
  const endpoint = new URL(path, location.origin).href;
  // Escape single quotes for shell single-quoted arguments.
  const quotedBody = JSON.stringify(body).replaceAll("'", "'\"'\"'");
  const command = [
    `curl --no-buffer "${endpoint}"`,
    ...Object.entries(headers).map(([name, value]) => `  -H "${name}: ${value}"`),
    `  -d '${quotedBody}'`,
  ].join(" \\\n");
  const example = element("example");
  if (example.textContent !== command) announce("request-copy-status");
  example.textContent = command;
}

function readTestKey(id) {
  return id === PASTED_KEY ? Promise.resolve(pastedKey) : revealKey(id);
}

element("paste-test-key").addEventListener("click", async () => {
  const current = revision;
  try {
    const key = (await navigator.clipboard.readText()).trim();
    if (revision !== current || state !== "signed_in") return;
    if (!/^(?:sk_)?agt_[a-zA-Z0-9_-]{43}$/.test(key)) {
      announce("test-key-status", "The clipboard does not contain an agt API key.", "error");
      return;
    }
    pastedKey = key;
    renderKeys(currentKeys, PASTED_KEY);
    element("test-key").focus();
    announce("test-key-status", "API key pasted for this test panel.");
  } catch {
    if (revision === current) announce("test-key-status", "Clipboard access failed.", "error");
  }
});

async function loadModels() {
  const requestId = ++modelRequest;
  const keyId = element("test-key").value;
  const model = element("test-model-select");
  const current = model.value;
  model.replaceChildren(new Option("agt-session", "agt-session"));
  if (!keyId || state !== "signed_in") {
    updateExample();
    return;
  }
  try {
    const key = await readTestKey(keyId);
    const response = await fetch("/v1/models", { headers: { Authorization: `Bearer ${key}` } });
    if (!response.ok) throw new Error("Could not load models for this key.");
    const result = await response.json();
    if (requestId !== modelRequest) return;
    for (const item of result.data) {
      if (item.id !== "agt-session") model.append(new Option(item.id, item.id));
    }
    if ([...model.options].some(option => option.value === current)) model.value = current;
  } catch {
    // The default alias is still usable even if catalogue discovery fails.
  }
  if (requestId === modelRequest) updateExample();
}

element("test-key").addEventListener("change", () => {
  announce("test-key-status");
  updateTestControls();
  void loadModels();
});
element("test-endpoint").addEventListener("change", updateExample);
element("test-model-select").addEventListener("change", updateExample);
element("test-prompt").addEventListener("input", () => {
  announce("prompt-copy-status");
  updateExample();
});

async function* streamEvents(body) {
  const reader = body.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = "";
  try {
    while (true) {
      const { value, done } = await reader.read();
      if (done) return;
      buffer += value;
      let boundary;
      while ((boundary = /\r?\n\r?\n/.exec(buffer))) {
        const event = buffer.slice(0, boundary.index);
        buffer = buffer.slice(boundary.index + boundary[0].length);
        const data = event.split(/\r?\n/)
          .filter(line => line.startsWith("data:"))
          .map(line => line.slice(5).replace(/^ /, ""))
          .join("\n");
        if (data) yield data;
      }
    }
  } finally {
    await reader.cancel().catch(() => {});
    reader.releaseLock();
  }
}

async function showStreamingReply(response, current, anthropic) {
  if (!response.ok) {
    const data = await response.json().catch(() => null);
    throw new Error(data?.error?.message || `The API request failed (HTTP ${response.status}).`);
  }
  if (!response.body || !response.headers.get("Content-Type")?.includes("text/event-stream")) {
    throw new Error("The API returned no event stream.");
  }

  let model = "";
  const reply = element("test-reply");
  const text = document.createTextNode("");
  reply.replaceChildren(text);
  for await (const event of streamEvents(response.body)) {
    if (revision !== current) return;
    const chunk = event === "[DONE]" ? null : JSON.parse(event);
    if ((!anthropic && event === "[DONE]") || (anthropic && chunk?.type === "message_stop")) {
      announce("test-result", text.length ? "Response complete." : "The model returned no text.");
      return;
    }
    if (!chunk) throw new Error("The API returned an unexpected stream terminator.");
    if (chunk.error) throw new Error(chunk.error.message || "The stream returned an error.");
    const reportedModel = anthropic ? chunk.message?.model : chunk.model;
    if (!model && reportedModel) {
      model = reportedModel;
      element("test-model").textContent = model;
      element("test-output").hidden = false;
      announce("test-result", "Streaming response…");
    }
    let delta;
    if (anthropic && chunk.type === "content_block_delta" && chunk.delta?.type === "text_delta") {
      delta = chunk.delta.text;
    } else if (!anthropic) {
      delta = chunk.choices?.[0]?.delta?.content;
    }
    if (typeof delta === "string") text.appendData(delta);
  }
  throw new Error("The model stream ended before it finished.");
}

element("test-api").addEventListener("click", async () => {
  const button = element("test-api");
  const input = element("test-prompt");
  const prompt = input.value.trim();
  if (!prompt) {
    announce("test-result", "Enter a test prompt.", "error");
    input.focus();
    return;
  }
  const current = revision;
  const keyId = element("test-key").value;
  const endpointPicker = element("test-endpoint");
  const request = testRequest(prompt, "");
  const controller = new AbortController();
  testController = controller;
  button.disabled = true;
  endpointPicker.disabled = true;
  element("test-output").hidden = true;
  element("test-reply").textContent = "";
  announce("test-result", "Waiting for the model…");
  try {
    const key = await readTestKey(keyId);
    if (revision !== current) return;
    if (request.anthropic) {
      request.headers["x-api-key"] = key;
    } else {
      request.headers.Authorization = `Bearer ${key}`;
    }
    const response = await fetch(request.path, {
      method: "POST",
      signal: controller.signal,
      headers: request.headers,
      body: JSON.stringify(request.body),
    });
    await showStreamingReply(response, current, request.anthropic);
  } catch (error) {
    if (revision === current) announce("test-result", error.message, "error");
  } finally {
    if (testController === controller) {
      testController = undefined;
      endpointPicker.disabled = false;
      updateTestControls();
    }
  }
});
