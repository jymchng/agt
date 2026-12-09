"use strict";

const element = id => document.getElementById(id);
const status = element("status");
let timer;
let revision = 0;

async function request(path, method = "GET") {
  const response = await fetch(path, { method, headers: { "X-AGT-Session": "1" } });
  const result = await response.json();
  if (!response.ok) throw new Error(result.error?.message || "The session service is unavailable.");
  return result;
}

function render(result) {
  clearTimeout(timer);
  const pending = result.status === "pending";
  const signedIn = result.status === "signed_in";
  element("start").hidden = pending || signedIn;
  element("device").hidden = !pending;
  element("connected").hidden = !signedIn;
  element("api-key").value = signedIn ? result.api_key : "";
  if (!signedIn) element("test-result").hidden = true;
  if (pending) {
    element("code").textContent = result.code;
    element("verify").href = result.verification_url;
    status.textContent = "Waiting for authorization in ChatGPT.";
    timer = setTimeout(poll, result.interval * 1000);
  } else if (signedIn) {
    element("endpoint").value = new URL("/v1/chat/completions", location.origin).href;
    status.textContent = "Signed in with ChatGPT.";
  } else {
    status.textContent = result.message || "Sign in with ChatGPT to get an API key.";
  }
}

async function poll() {
  const current = revision;
  try {
    const result = await request("/auth/poll", "POST");
    if (revision === current) render(result);
  } catch {
    if (revision === current) {
      status.textContent = "Could not check authorization. Retrying…";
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
    try {
      render(await request(path, "POST"));
      if (path === "/auth/logout") element("start").focus();
      if (path === "/auth/start" && !element("device").hidden) element("verify").focus();
    } catch (error) {
      status.textContent = error.message;
      if (!element("device").hidden) timer = setTimeout(poll, 5000);
    } finally {
      button.disabled = false;
    }
  });
}

function copy(button, value, message) {
  element(button).addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(value());
      status.textContent = message;
    } catch {
      status.textContent = "Clipboard access failed. Check your browser permissions and try again.";
    }
  });
}

action("start", "/auth/start");
action("cancel", "/auth/logout");
action("signout", "/auth/logout");
copy("copy-code", () => element("code").textContent, "Device code copied.");
copy("copy-endpoint", () => element("endpoint").value, "Endpoint copied.");
copy("copy-key", () => element("api-key").value, "API key copied.");
request("/auth/session").then(render).catch(error => render({ message: error.message }));

element("test-api").addEventListener("click", async () => {
  const button = element("test-api");
  const result = element("test-result");
  const current = revision;
  button.disabled = true;
  result.hidden = false;
  result.textContent = "Calling Chat Completions…";
  try {
    const response = await fetch("/v1/chat/completions", {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Authorization: "Bearer " + element("api-key").value,
      },
      body: JSON.stringify({
        model: "agt-session",
        messages: [{ role: "user", content: "Reply with the single word OK." }],
      }),
    });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error?.message || "The API request failed.");
    const reply = data.choices?.[0]?.message?.content;
    if (!reply) throw new Error("The API returned no text.");
    if (revision === current) result.textContent = `API replied (${data.model}): ${reply}`;
  } catch (error) {
    if (revision === current) result.textContent = error.message;
  } finally {
    button.disabled = false;
  }
});
