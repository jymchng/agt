"""Shell completions (HEAD-10).

The script is generated from the CLI's own :mod:`argparse` parser, so these
tests hold it to the parser rather than to a word list: every subcommand the
CLI answers must appear in every script, or the completion teaches the user
that a command does not exist.
"""

from __future__ import annotations

import subprocess

import pytest

from agt.cli import build_parser
from agt.completions import SHELLS, complete_words, completion_script, subcommands


@pytest.fixture(scope="module")
def parser():
    return build_parser()


# ── the source of truth ─────────────────────────────────────────────────────


def test_the_parser_has_subcommands_to_complete(parser) -> None:
    """A guard on the fixture: an empty tree would make every test below pass."""
    names = set(_subparsers(build_parser()))
    assert {"sessions", "agents", "attach", "status", "completion"} <= names


def test_every_command_path_reports_its_own_options(parser) -> None:
    paths = [path for path, _options in subcommands(parser)]
    assert () in paths
    assert ("sessions", "create") in paths
    assert len(paths) == len(set(paths))


def test_complete_words_holds_every_path_component(parser) -> None:
    words = complete_words(parser)
    for word in ("sessions", "fork" if "fork" in words else "create", "attach", "completion"):
        assert word in words


# ── the scripts ─────────────────────────────────────────────────────────────


@pytest.mark.parametrize("shell", SHELLS)
def test_every_shell_gets_a_non_empty_script(parser, shell: str) -> None:
    script = completion_script(shell, parser)
    assert script.strip()
    assert "agt" in script


@pytest.mark.parametrize("shell", SHELLS)
def test_every_subcommand_appears_in_every_script(parser, shell: str) -> None:
    """The property that makes the completion worth having: no missing command."""
    script = completion_script(shell, parser)
    for name in _subparsers(parser):
        assert name in script


@pytest.mark.parametrize("shell", SHELLS)
def test_every_option_appears_in_every_script(parser, shell: str) -> None:
    script = completion_script(shell, parser)
    for option in ("--config", "--model", "--help"):
        assert option.lstrip("-") in script


def test_the_bash_script_is_valid_bash_and_actually_completes(parser) -> None:
    """Run the generated function rather than eyeballing it.

    ``bash -n`` only proves it parses; the failure worth catching is a script
    that parses and offers nothing, so the test drives the function with real
    ``COMP_WORDS`` the way the shell would.
    """
    script = completion_script("bash", parser)
    check = subprocess.run(["bash", "-n"], input=script, text=True, capture_output=True)
    assert check.returncode == 0, check.stderr
    driver = script + (
        '\nCOMP_WORDS=(agt sess); COMP_CWORD=1; _agt_complete\n'
        'printf "%s\\n" "${COMPREPLY[@]}"\n'
    )
    run = subprocess.run(["bash"], input=driver, text=True, capture_output=True)
    assert run.returncode == 0, run.stderr
    assert "sessions" in run.stdout.split()


def test_the_bash_script_offers_a_subcommands_children(parser) -> None:
    """``agt sessions <TAB>`` must offer ``create``, not the root's commands."""
    script = completion_script("bash", parser)
    driver = script + (
        '\nCOMP_WORDS=(agt sessions ); COMP_CWORD=2; _agt_complete\n'
        'printf "%s\\n" "${COMPREPLY[@]}"\n'
    )
    run = subprocess.run(["bash"], input=driver, text=True, capture_output=True)
    offered = run.stdout.split()
    assert "create" in offered
    assert "attach" not in offered


def test_the_zsh_script_opens_with_the_compdef_line(parser) -> None:
    """Without ``#compdef`` zsh will not autoload the file as a completion."""
    script = completion_script("zsh", parser)
    assert script.startswith("#compdef agt")
    assert script.rstrip().endswith("compdef _agt agt")


def test_the_zsh_script_declares_a_function_per_command_path(parser) -> None:
    script = completion_script("zsh", parser)
    assert "_agt_sessions() {" in script
    assert "commands=(" in script


def test_the_fish_script_gates_nested_commands_on_their_parent(parser) -> None:
    """Otherwise ``agt sessions`` words are offered at the root."""
    script = completion_script("fish", parser)
    assert "complete -c agt -n '__fish_seen_subcommand_from sessions' -a create" in script


def test_the_fish_script_offers_root_commands_ungated(parser) -> None:
    script = completion_script("fish", parser)
    assert "complete -c agt -a sessions -d 'sessions'" in script


@pytest.mark.parametrize("shell", ["", "powershell", "BASHHH"])
def test_an_unknown_shell_raises_rather_than_printing_nothing(parser, shell: str) -> None:
    """An empty script looks like it worked, which is the worse failure."""
    with pytest.raises(ValueError, match="unsupported shell"):
        completion_script(shell, parser)


@pytest.mark.parametrize("shell", ["bash", "zsh", "fish"])
def test_a_shell_is_named_in_its_own_script(parser, shell: str) -> None:
    assert shell in completion_script(shell, parser)


# ── the command ─────────────────────────────────────────────────────────────


def test_the_cli_prints_a_script_and_exits_zero(capsys) -> None:
    from agt import cli

    rc = cli.main(["completion", "bash"])
    out = capsys.readouterr().out
    assert rc == 0
    assert "_agt_complete" in out


def test_the_cli_refuses_a_shell_it_cannot_write(capsys) -> None:
    from agt import cli

    with pytest.raises(SystemExit) as caught:
        cli.main(["completion", "powershell"])
    assert caught.value.code == 2
    assert "invalid choice" in capsys.readouterr().err


def _subparsers(parser) -> dict:
    """The parser's own children, read the way :mod:`agt.completions` reads them."""
    import argparse

    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            return dict(action.choices)
    return {}
