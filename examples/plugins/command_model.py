"""Use any program that reads a prompt and prints an answer as a model.

    [plugins.settings.command_model]
    command = ["ollama", "run", "llama3"]
    context_window = 8000

Then pick it with `/model command`. It talks; it cannot call tools.

Shows: a provider of your own, and a model that /model offers next to the
configured one.
"""

import asyncio
import codecs

from agt.providers.base import ProviderError, StreamEvent

version = "1.0"


def as_text(request):
    """The conversation as plain text; a program on a pipe knows no roles."""
    parts = [request.system]
    for message in request.messages:
        content = message["content"]
        if not isinstance(content, str):
            # agt.providers.base.ContentBlock: text, and what earlier tool calls returned
            content = "\n".join(block.text or block.content for block in content)
        parts.append(f"{message['role']}: {content}")
    return "\n\n".join([*parts, "assistant:"])


def activate(api):
    command = api.config.get("command")
    if not command:
        raise ValueError("set command in [plugins.settings.command_model]")

    class CommandProvider:
        name = "command"

        def __init__(self, config):
            self.timeout = config.timeout

        async def stream(self, request):
            pipe = asyncio.subprocess.PIPE
            process = await asyncio.create_subprocess_exec(*command, stdin=pipe, stdout=pipe, stderr=pipe)
            # Fed and drained in the background: a full pipe would stop both sides.
            feeding = asyncio.create_task(feed(process.stdin, as_text(request)))
            errors = asyncio.create_task(process.stderr.read())
            decoder = codecs.getincrementaldecoder("utf-8")("replace")
            try:
                async with asyncio.timeout(self.timeout):
                    while chunk := await process.stdout.read(4096):
                        yield StreamEvent(kind="text", text=decoder.decode(chunk))
                    if await process.wait():
                        said = (await errors).decode(errors="replace").strip()
                        raise ProviderError(f"{command[0]} failed: {said or f'exit {process.returncode}'}")
            except TimeoutError:
                raise ProviderError(f"{command[0]} took longer than {self.timeout:.0f}s") from None
            finally:  # also when the user interrupts the turn
                if process.returncode is None:
                    process.kill()
                    await process.wait()
                feeding.cancel()
                errors.cancel()
            yield StreamEvent(kind="done", stop_reason="end_turn")

    api.registry("providers").add("command", CommandProvider)
    api.registry("models").add(
        "command",
        {
            "protocol": "command",
            "provider": command[0],
            "context_window": int(api.config.get("context_window", 8000)),
            "input_price": 0.0,
            "output_price": 0.0,
        },
    )


async def feed(stdin, text):
    try:
        stdin.write(text.encode())
        await stdin.drain()
        stdin.close()
    except OSError:  # it answered, or failed, without reading everything
        pass
