"""Exercise the hosted session flow through its HTTP entry point."""

import json
import logging
import threading
import time
from contextlib import contextmanager
from http.client import HTTPConnection

from agt_session import server
from agt_session.sessions import key_digest

from agt.auth import device
from agt.auth.credentials import ChatGPTSession
from agt.providers import chatgpt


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
        "upstream-access",
        "upstream-id",
        expires_at=time.time() + 600,
        account_id="test",
        email="operator@example.test",
        plan_type="plus",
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

        def call(method, route, *, cookie="", bearer="", api_key="", body=None):
            headers = {"Content-Type": "application/json", "X-AGT-Session": "1"}
            if cookie:
                headers["Cookie"] = cookie
            if bearer:
                headers["Authorization"] = f"Bearer {bearer}"
            if api_key:
                headers["x-api-key"] = api_key
                headers["anthropic-version"] = "2023-06-01"
            connection = HTTPConnection(*app.server_address, timeout=5)
            try:
                connection.request(method, route, json.dumps(body) if body is not None else None, headers)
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
            assert signed_in["account"] == {"email": "operator@example.test", "plan": "plus"}
            assert (
                json.loads(call("GET", "/auth/session", cookie=cookie)[2])["account"] == signed_in["account"]
            )
            assert len(signed_in["keys"]) == 1
            default = signed_in["keys"][0]
            assert default["name"] == "Default"
            assert b"upstream" not in raw and b"sk_agt_" not in raw

            def key_action(action, body, session_cookie=cookie):
                status, _, reply = call("POST", f"/auth/keys/{action}", cookie=session_cookie, body=body)
                return status, json.loads(reply)

            status, details = key_action("reveal", {"id": default["id"]})
            key = details["key"]
            assert status == 200 and key.startswith("sk_agt_")
            assert key[-4:] == default["suffix"]
            assert key_action("reveal", {"id": default["id"]}, "")[0] == 401
            assert key_action("reveal", {"id": default["id"]}, f"__Host-agt-session={key}")[0] == 401

            status, generated = key_action("create", {})
            assert status == 200 and generated["keys"][1]["name"] == "Key 1"
            status, next_generated = key_action("create", {})
            assert status == 200 and next_generated["keys"][2]["name"] == "Key 2"
            assert key_action("create", {"name": ""})[0] == 400
            assert key_action("revoke", {"id": generated["created"]})[0] == 200
            assert key_action("revoke", {"id": next_generated["created"]})[0] == 200

            status, details = key_action("create", {"name": "Local development"})
            assert status == 200 and len(details["keys"]) == 2
            extra_id = details["created"]
            assert key_action("rename", {"id": extra_id, "name": "CI"})[1]["keys"][1]["name"] == "CI"
            extra = key_action("reveal", {"id": extra_id})[1]["key"]
            assert extra != key and call("GET", "/v1/models", bearer=extra)[0] == 200
            assert extra not in json.dumps(list(store.rows.values()))
            assert key_action("revoke", {"id": extra_id})[0] == 200
            assert key_action("reveal", {"id": extra_id})[0] == 404
            assert call("GET", "/v1/models", bearer=extra)[0] == 401

            legacy_key = "agt_" + "L" * 43
            legacy_cookie = f"__Host-agt-session={legacy_key}"
            expires = time.time() + 600
            store.create(
                key_digest(legacy_key), expires, {"session": credential.to_dict(), "expires": expires}
            )
            stored = store.get(key_digest(legacy_key))
            stored["session"]["email"] = ""
            stored["session"]["plan_type"] = ""
            legacy_state = json.loads(call("GET", "/auth/session", cookie=legacy_cookie)[2])
            assert legacy_state["account"] == {"email": "", "plan": "", "account_id": "test"}
            assert call("GET", "/v1/models", bearer=legacy_key)[0] == 200
            assert key_action("reveal", {"id": "original"}, legacy_cookie)[1]["key"] == legacy_key
            assert key_action("revoke", {"id": "original"}, legacy_cookie)[0] == 200
            assert call("GET", "/v1/models", bearer=legacy_key)[0] == 401
            assert json.loads(call("GET", "/auth/session", cookie=legacy_cookie)[2])["status"] == "signed_in"
            anonymous = json.loads(call("GET", "/auth/session", bearer=key)[2])
            assert anonymous["status"] == "signed_out" and "account" not in anonymous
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

            message_payload = {
                "model": "agt-session",
                "max_tokens": 64,
                "messages": [{"role": "user", "content": "Say OK"}],
            }
            status, _, raw = call("POST", "/v1/messages", body=message_payload)
            assert status == 401
            assert json.loads(raw)["error"]["type"] == "authentication_error"
            status, _, raw = call("POST", "/v1/messages", api_key=key, body=message_payload)
            assert status == 200
            message = json.loads(raw)
            assert message["type"] == "message" and message["id"].startswith("msg_")
            assert message["content"] == [{"type": "text", "text": "OK"}]
            assert message["model"] == "fixture-model" and message["stop_reason"] == "end_turn"
            assert message["usage"] == {"input_tokens": 10, "output_tokens": 2}
            message_payload["stream"] = True
            status, headers, raw = call("POST", "/v1/messages", bearer=key, body=message_payload)
            assert status == 200 and headers["Content-Type"].startswith("text/event-stream")
            frames = [
                (
                    frame.splitlines()[0].removeprefix(b"event: ").decode(),
                    json.loads(frame.splitlines()[1].removeprefix(b"data: ")),
                )
                for frame in raw.strip().split(b"\n\n")
            ]
            assert [name for name, _ in frames] == [
                "message_start",
                "content_block_start",
                "content_block_delta",
                "content_block_stop",
                "message_delta",
                "message_stop",
            ]
            assert all(name == event["type"] for name, event in frames)
            assert frames[2][1]["delta"] == {"type": "text_delta", "text": "OK"}
            assert frames[-2][1]["usage"] == {"input_tokens": 10, "output_tokens": 2}

            assert call("POST", "/auth/logout", cookie=cookie)[0] == 200
            assert call("GET", "/v1/models", bearer=key)[0] == 401
        finally:
            app.shutdown()
            listener.join(timeout=5)

    assert "ChatGPT device sign-in completed" in caplog.messages
    assert "Chat completion returned successfully" in caplog.messages
    assert "Streamed chat completion returned successfully" in caplog.messages
    assert "upstream-access" not in caplog.text


def test_error_value_maps_rate_limit_status():
    assert server.Handler.error_value(429, "slow down") == {
        "error": {"message": "slow down", "type": "rate_limit_error", "param": None, "code": None}
    }


def test_anthropic_rate_limit_is_passed_through(monkeypatch):
    from agt.providers.base import ProviderError

    monkeypatch.setattr(server, "available_models", lambda _: ["fixture-model"])

    async def limited(*_args, **_kwargs):
        raise ProviderError("slow down", status=429, retryable=True)
        yield  # pragma: no cover

    monkeypatch.setattr(server, "generate_message", limited)
    store = TestStore()
    store.initialize()
    credential = ChatGPTSession(
        "upstream-access", "upstream-id", expires_at=time.time() + 600, account_id="test"
    )
    key = "agt_" + "A" * 43
    with server.create_server(("127.0.0.1", 0), store) as app:
        store.create(key_digest(key), time.time() + 600, {"session": credential.to_dict(), "expires": time.time() + 600})
        listener = threading.Thread(target=app.serve_forever)
        listener.start()
        connection = HTTPConnection(*app.server_address, timeout=5)
        try:
            body = json.dumps({
                "model": "agt-session",
                "max_tokens": 32,
                "messages": [{"role": "user", "content": "hi"}],
            })
            connection.request(
                "POST", "/v1/messages", body,
                {"Content-Type": "application/json", "x-api-key": key},
            )
            response = connection.getresponse()
            payload = json.loads(response.read())
            assert response.status == 429
            assert payload["type"] == "error"
            assert payload["error"]["type"] == "rate_limit_error"
            assert payload["error"]["message"] == "slow down"
        finally:
            connection.close()
            app.shutdown()
            listener.join(timeout=5)
