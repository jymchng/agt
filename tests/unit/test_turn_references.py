"""The model sees a mentioned file's *contents*, not only its path (COMP-17).

The reference is stored on the user item and rendered into the model context at
request time, so the agent reads the file as it is when the turn runs. That is
the difference between "here is a path, go guessing" and Claude Code's ``@``
mention, and it is invisible unless it is asserted: an engine that stored the
reference and never rendered it would pass every test that only looks at the
payload.
"""

from __future__ import annotations

from types import SimpleNamespace

from agt.turns.engine import TurnEngine


class _Items:
    def __init__(self, items: list[dict]) -> None:
        self._items = items

    async def list(self, session_id: str, *, include_hidden: bool = False) -> list[dict]:
        _ = session_id, include_hidden
        return self._items


def _engine(items: list[dict], workspace: str | None) -> TurnEngine:
    async def resolve(session_id: str) -> str | None:
        _ = session_id
        return workspace

    runtime = SimpleNamespace(
        items=_Items(items),
        _resolve_session_workspace=resolve,
    )
    return TurnEngine(runtime, provider_factory=lambda config: None)


def _user_item(content: str, references: list[dict] | None = None) -> dict:
    payload: dict = {"source": "user"}
    if references is not None:
        payload["references"] = references
    return {
        "kind": "user",
        "content": content,
        "payload": payload,
        "compacted_at": None,
    }


async def test_a_referenced_file_is_rendered_into_the_user_message(tmp_path) -> None:
    (tmp_path / "a.py").write_text("print('from the file')\n")
    entry = _user_item("explain @a.py", [{"path": "a.py", "kind": "file"}])
    engine = _engine([entry], str(tmp_path))
    messages = await engine._messages("s_1", "a_1")
    assert len(messages) == 1
    content = messages[0]["content"]
    assert "explain @a.py" in content, "the user's words are unchanged"
    assert "print('from the file')" in content, "the file's contents are there"
    assert '<file-reference path="a.py">' in content


async def test_a_prompt_without_references_is_untouched(tmp_path) -> None:
    entry = _user_item("plain question")
    engine = _engine([entry], str(tmp_path))
    messages = await engine._messages("s_1", "a_1")
    assert messages[0]["content"] == "plain question"


async def test_a_session_without_a_workspace_falls_back_to_the_words(tmp_path) -> None:
    """A reference with nowhere to resolve is left as prose, not as a crash."""
    entry = _user_item("explain @a.py", [{"path": "a.py", "kind": "file"}])
    engine = _engine([entry], None)
    messages = await engine._messages("s_1", "a_1")
    assert messages[0]["content"] == "explain @a.py"


async def test_a_missing_referenced_file_is_named_in_the_block(tmp_path) -> None:
    entry = _user_item("explain @gone.py", [{"path": "gone.py", "kind": "file"}])
    engine = _engine([entry], str(tmp_path))
    messages = await engine._messages("s_1", "a_1")
    content = messages[0]["content"]
    assert "gone.py" in content
    assert "could not be read" in content
