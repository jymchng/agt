"use strict";

const element = id => document.getElementById(id);
let timer;
let revision = 0;
let state = "loading";

async function request(path, method = "GET") {
  const response = await fetch(path, { method, headers: { "X-AGT-Session": "1" } });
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
  element("api-key").value = signedIn ? result.api_key : "";
  if (pending) {
    element("code").textContent = result.code;
    element("verify").href = result.verification_url;
    announce("status", "Waiting for authorization in ChatGPT.");
    timer = setTimeout(poll, result.interval * 1000);
  } else if (signedIn) {
    const endpoint = new URL("/v1/chat/completions", location.origin).href;
    element("endpoint").textContent = endpoint;
    element("model").textContent = result.model;
    element("example").textContent = [
      `curl "${endpoint}"`,
      '  -H "Authorization: Bearer $AGT_SESSION_KEY"',
      '  -H "Content-Type: application/json"',
      `  -d '${JSON.stringify({ model: result.model, messages: [{ role: "user", content: "Hello" }] })}'`,
    ].join(" \\\n");
    if (previous === "pending") element("api-title").focus();
  } else {
    announce("dashboard-status");
    announce("test-result");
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
copy("copy-key", () => element("api-key").value, "API key copied.");
copy("copy-example", () => element("example").textContent, "cURL request copied.");
request("/auth/session").then(render).catch(error => render({ message: error.message }));

element("test-api").addEventListener("click", async () => {
  const button = element("test-api");
  const current = revision;
  button.disabled = true;
  announce("test-result", "Calling Chat Completions…");
  try {
    const response = await fetch("/v1/chat/completions", {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Authorization: "Bearer " + element("api-key").value,
      },
      body: JSON.stringify({
        model: element("model").textContent,
        messages: [{ role: "user", content: "Reply with the single word OK." }],
      }),
    });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error?.message || "The API request failed.");
    const reply = data.choices?.[0]?.message?.content;
    if (!reply) throw new Error("The API returned no text.");
    if (revision === current) announce("test-result", `API replied (${data.model}): ${reply}`);
  } catch (error) {
    if (revision === current) announce("test-result", error.message, "error");
  } finally {
    button.disabled = false;
  }
});
