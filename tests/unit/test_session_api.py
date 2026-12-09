"""Exercise the hosted session flow through its HTTP entry point."""

import json
import logging
import threading
import time
from contextlib import contextmanager
from http.client import HTTPConnection

from agt.auth import device
from agt.auth.credentials import ChatGPTSession
from agt.providers import chatgpt
from agt.session_api import server


class TestStore:
    """A transaction double so this test never uses a live credential or database."""

    __test__ = False

    def initialize(self):
        self.rows = {}

    @contextmanager
    def transaction(self):
        yield self

    def create(self, key, expires, payload):
        self.rows[key] = payload

    def get(self, key, *, lock=False):
        return self.rows.get(key)

    update = create

    def delete(self, key):
        self.rows.pop(key, None)


def test_device_signin_completion_and_revocation(monkeypatch, caplog):
    caplog.set_level(logging.INFO, logger="agt-session")
    challenge = device.DeviceCodeChallenge("device-id", "CODE-123", interval=0, expires_at=time.time() + 30)
    credential = ChatGPTSession(
        "upstream-access", "upstream-id", expires_at=time.time() + 600, account_id="test"
    )
    monkeypatch.setattr(device, "begin", lambda **kwargs: challenge)
    monkeypatch.setattr(device, "poll", lambda *args, **kwargs: device.DevicePoll("signed_in", credential))
    monkeypatch.setattr(server, "available_models", lambda _: ["fixture-model"])

    async def upstream(url, payload, *, headers, timeout):
        assert headers["Authorization"] == "Bearer upstream-access"
        assert headers["chatgpt-account-id"] == "test"
        assert "store" in payload and not payload["store"]
        assert payload["model"] == "fixture-model"
        assert payload["input"][0]["content"][0]["text"] == "Say OK"
        yield 'data: {"type":"response.output_text.delta","delta":"OK"}'
        yield (
            'data: {"type":"response.completed","response":{"status":"completed",'
            '"usage":{"input_tokens":10,"output_tokens":2}}}'
        )

    monkeypatch.setattr(chatgpt, "post_json_stream", upstream)
    store = TestStore()
    with server.create_server(("127.0.0.1", 0), store) as app:
        listener = threading.Thread(target=app.serve_forever)
        listener.start()

        def call(method, route, *, cookie="", bearer="", body=None):
            headers = {"Content-Type": "application/json", "X-AGT-Session": "1"}
            if cookie:
                headers["Cookie"] = cookie
            if bearer:
                headers["Authorization"] = f"Bearer {bearer}"
            connection = HTTPConnection(*app.server_address, timeout=5)
            try:
                connection.request(method, route, json.dumps(body) if body else None, headers)
                response = connection.getresponse()
                return response.status, response.headers, response.read()
            finally:
                connection.close()

        try:
            status, headers, raw = call("POST", "/auth/start")
            assert status == 200
            assert json.loads(raw)["verification_url"] == "https://auth.openai.com/codex/device"
            cookie = headers["Set-Cookie"].split(";", 1)[0]
            assert call("GET", "/v1/models", bearer=cookie.split("=", 1)[1])[0] == 401
            status, _, raw = call("POST", "/auth/poll", cookie=cookie)
            signed_in = json.loads(raw)
            assert status == 200 and signed_in["status"] == "signed_in"
            key = signed_in["api_key"]
            assert key.startswith("sk_agt_")

            legacy_key = "agt_" + "L" * 43
            store.create(legacy_key, time.time() + 600, {"session": credential.to_dict()})
            assert call("GET", "/v1/models", bearer=legacy_key)[0] == 200
            assert b"upstream" not in raw
            assert json.loads(call("GET", "/auth/session")[2])["status"] == "signed_out"
            assert call("GET", "/v1/models", bearer=key)[0] == 200

            payload = {"model": "agt-session", "messages": [{"role": "user", "content": "Say OK"}]}
            status, _, raw = call("POST", "/v1/chat/completions", bearer=key, body=payload)
            assert status == 200
            completed = json.loads(raw)
            assert completed["model"] == "fixture-model"
            assert completed["choices"][0]["message"]["content"] == "OK"
            assert completed["usage"]["total_tokens"] == 12

            payload.update(stream=True, stream_options={"include_usage": True})
            status, headers, raw = call("POST", "/v1/chat/completions", bearer=key, body=payload)
            assert status == 200 and headers["Content-Type"].startswith("text/event-stream")
            *events, done = [
                line.removeprefix(b"data: ") for line in raw.splitlines() if line.startswith(b"data: ")
            ]
            assert done == b"[DONE]"
            chunks = [json.loads(event) for event in events]
            assert chunks[1]["choices"][0]["delta"]["content"] == "OK"
            assert chunks[-1]["usage"]["total_tokens"] == 12

            assert call("POST", "/auth/logout", cookie=cookie)[0] == 200
            assert call("GET", "/v1/models", bearer=key)[0] == 401
        finally:
            app.shutdown()
            listener.join(timeout=5)

    assert "ChatGPT device sign-in completed" in caplog.messages
    assert "Chat completion returned successfully" in caplog.messages
    assert "Streamed chat completion returned successfully" in caplog.messages
    assert "upstream-access" not in caplog.text
