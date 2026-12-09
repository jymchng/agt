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
    endRename();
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

function copy(button, value, message) {
  element(button).addEventListener("click", async () => {
    const target = state === "signed_in" ? "dashboard-status" : "status";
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
copy("copy-code", () => element("code").textContent, "Device code copied.");
copy("copy-endpoint", () => element("endpoint").textContent, "Endpoint copied.");
copy("copy-messages-endpoint", () => element("messages-endpoint").textContent, "Anthropic endpoint copied.");
copy("copy-example", () => element("example").textContent, "cURL request copied.");
request("/auth/session").then(render).catch(error => render({ message: error.message }));

function keyRequest(action, data) {
  return request(`/auth/keys/${action}`, "POST", data);
}

async function revealKey(id) {
  return (await keyRequest("reveal", { id })).key;
}

function endRename() {
  editingKey = "";
  element("key-name").value = "";
  element("create-key").textContent = "Create key";
  element("cancel-rename").hidden = true;
}

function renderKeys(keys, selected) {
  const list = element("key-list");
  const select = element("test-key");
  const choice = selected || select.value;
  currentKeys = keys;
  list.replaceChildren();
  select.replaceChildren();

  for (const key of keys) {
    select.append(new Option(`${key.name} · ${key.suffix}`, key.id));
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
      element("key-name").value = key.name;
      element("create-key").textContent = "Save name";
      element("cancel-rename").hidden = false;
      element("key-name").focus();
    });
    revoke.addEventListener("click", () => revokeKey(key));
    list.append(row);
  }
  if (keys.some(key => key.id === choice)) select.value = choice;
  element("test-api").disabled = !!testController || !keys.length;
  select.disabled = !keys.length;
  if (!keys.length) {
    select.append(new Option("Create a key to test", ""));
  }
  void loadModels();
}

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
    const result = await keyRequest(id ? "rename" : "create", { id, name });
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

function updateExample() {
  const endpoint = element("endpoint").textContent;
  const model = element("test-model-select").value;
  const prompt = element("test-prompt").value;
  const body = JSON.stringify({ model, stream: true, messages: [{ role: "user", content: prompt }] });
  // Escape single quotes for shell single-quoted arguments.
  const quotedBody = body.replaceAll("'", "'\"'\"'");
  element("example").textContent = [
    `curl --no-buffer "${endpoint}"`,
    '  -H "Authorization: Bearer $AGT_SESSION_KEY"',
    '  -H "Content-Type: application/json"',
    `  -d '${quotedBody}'`,
  ].join(" \\\n");
}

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
    const key = await revealKey(keyId);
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

element("test-key").addEventListener("change", loadModels);
element("test-model-select").addEventListener("change", updateExample);
element("test-prompt").addEventListener("input", updateExample);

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

async function showStreamingReply(response, current) {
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
    if (event === "[DONE]") {
      announce("test-result", text.length ? "Response complete." : "The model returned no text.");
      return;
    }
    const chunk = JSON.parse(event);
    if (chunk.error) throw new Error(chunk.error.message || "The stream returned an error.");
    if (!model && chunk.model) {
      model = chunk.model;
      element("test-model").textContent = model;
      element("test-output").hidden = false;
      announce("test-result", "Streaming response…");
    }
    const delta = chunk.choices?.[0]?.delta?.content;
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
  const model = element("test-model-select").value;
  const controller = new AbortController();
  testController = controller;
  button.disabled = true;
  element("test-output").hidden = true;
  element("test-reply").textContent = "";
  announce("test-result", "Waiting for the model…");
  try {
    const key = await revealKey(keyId);
    if (revision !== current) return;
    const response = await fetch("/v1/chat/completions", {
      method: "POST",
      signal: controller.signal,
      headers: {
        "Content-Type": "application/json",
        Authorization: `Bearer ${key}`,
      },
      body: JSON.stringify({
        model,
        stream: true,
        messages: [{ role: "user", content: prompt }],
      }),
    });
    await showStreamingReply(response, current);
  } catch (error) {
    if (revision === current) announce("test-result", error.message, "error");
  } finally {
    if (testController === controller) {
      testController = undefined;
      button.disabled = !currentKeys.length;
    }
  }
});
