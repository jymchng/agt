# Agents, sessions, tasks, goals, schedules, monitors, skills, instructions, workspaces

Code: `agt/agents`, `agt/sessions`, `agt/tasks`, `agt/goals`, `agt/schedules`,
`agt/monitors`, `agt/skills`, `agt/instructions`, `agt/workspaces`. The models
and prices half of `agt/sessions` is in [providers.md](./providers.md).

```python
from agt.agents.definitions import Definition
from agt.skills import Skill

def activate(api):
    # A subagent and a skill that are not files:
    api.registry("agents.definitions").add("tester", Definition(
        "tester", "Runs the tests and reports", body="Run the suite. Report failures only.", tools=["Bash"]))
    api.registry("skills").add("release", Skill("release", "How we release", body="1. ..."))

    # A goal is met when the tests pass, not when a model says so:
    @api.around("goal.judge")
    async def tests_pass(call_next, service, session_id, goal, engine):
        code = await run_tests()
        return {"met": code == 0, "reason": f"exit {code}", "next": "fix the failing tests"}

    api.registry("prompts").add("goal.continue", "Not done: {step}")
    api.registry("limits").add("goal.max_attempts", 50)
```

A user's own file always wins over a definition or skill of the same name from a
plugin; use `agents.loaded` or `skills.loaded` to override even those.

Agent processes built on the SDK (`agt.agents.sdk`) load the same plugins as the
daemon. An agent in another language does not.

## Tables

| Name | Entries |
| --- | --- |
| `agent.transitions`, `session.transitions`, `task.transitions` | status → the statuses it may move to. A new key is a new status |
| `agent.active_statuses`, `task.open_statuses`, `task.terminal_statuses` | the statuses that count as alive, open, over, in the database queries and the TUI's counts too |
| `agent.status_events`, `goal.state_events` | status → event emitted on entering it |
| `agents.definitions` | name → `Definition`, or its Markdown text |
| `agents.types` | subagent types the `Task` tool takes without a definition (the keys) |
| `agents.tool_aliases` | name a definition may use for a tool → agt's name (`Agent` → `Task`) |
| `agents.tools_denied_with` | tool → the tools that go with it in `disallowedTools` (`Bash` → `Monitor`) |
| `agents.sources` | name → `function(workspace)` returning `Definition`s |
| `agents.fields` | frontmatter fields that are not reported as unknown; the value `"list"` or `"boolean"` says how one is read |
| `skills` | name → `Skill`, or its `SKILL.md` text |
| `skills.sources` | name → `function(workspace)` returning `Skill`s; called on every read |
| `instructions.sources` | name → `function(workspace)` returning text or `InstructionFile`s; called for every prompt |
| `schedule.kinds` | kind → `ScheduleKind(first, following, describe)`; create one with `schedules.create(..., kind=, spec=)` |
| `schedule.units` | `5m`, `2 hours`: unit → `timedelta` argument |
| `workspace.review_modes` | mode → `async (manager, path)` returning `(label, diff)` |
| `workspace.base_branches` | integration branches, first found wins |
| `prompts` | see below |
| `limits` | see below |

`prompts` holds the words agt uses towards a model or a person: a
`str.format` template or a function of the same values.

| Prompt | Values |
| --- | --- |
| `system.base` | |
| `delegation.title` | `description`, `subagent_type` |
| `delegation.background` | `session_id` |
| `delegation.truncated` | `limit`, `session_id` |
| `agent.child_failed` | `agent_id`, `reason` |
| `session.fork_name` | `name` |
| `goal.evaluator`, `goal.default_step` | |
| `goal.question` | `condition`, `transcript` |
| `goal.continue` | `condition`, `step` |
| `goal.met` | `condition` |
| `goal.blocked` | `attempts`, `condition`, `reason` |
| `monitor.event` | `description`, `text` |
| `monitor.dropped` | `count` |
| `reference.header` | |

`limits`: `delegation.timeout`, `delegation.max_result_chars`,
`agent.reap_grace`, `agent.heartbeat_interval`, `session.branch_seconds`,
`goal.max_attempts`, `goal.max_evaluation_failures`, `goal.retry_seconds`,
`goal.max_condition_chars`, `goal.transcript_chars`,
`goal.transcript_item_chars`, `goal.verdict_tokens`, `monitor.max_lines`,
`monitor.batch_seconds`, `monitor.poll_seconds`, `instructions.import_depth`,
`workspace.diff_bytes`, `workspace.untracked_files`,
`workspace.git_listing_seconds`, `reference.file_bytes`,
`reference.total_bytes`, `reference.count`, `reference.dir_entries`,
`workspace.listing_entries`, `workspace.listing_depth`, `agents.name_chars`,
`skills.name_chars`, `recap.prompt_chars`. An entry appears in the table the
first time agt reads it; adding one before that works.

What `instructions.sources` and `instructions.files` provide is used as it is.
The project files that `instructions.names` adds are the project's: what they
import from outside it waits for the user (`trust.external_imports`,
[permissions](./permissions.md)). An absolute rules directory named there loads.

### The tools of an agent

A definition's `tools` and `disallowedTools` are worked out when the agent starts
and kept in its row (`agents.tools`); see
[differences from Claude Code](../differences-from-cc.md#the-tools-of-a-subagent).
A plugin gives an agent more, or less, in one of three ways:

- `agent.tool_allowed` decides for one agent and one tool, for the model and for
  the agent's process alike;
- `turn.tools` changes the list one model request offers, and what is in the list
  may be called;
- `tool.resolve` answers for names that are not in the `tools` table.

## Components

| Name | Built |
| --- | --- |
| `workspace.git` | `GitAdapter(timeout=)`: all git access of the workspace layer |
| `workspace.worktrees` | `WorktreeManager(repo, git, emitter)` |
| `monitor.filter` | `LineFilter(pattern, is_regex=)` |
| `agent.sdk.client` | the `RuntimeClient` an agent process talks through |

## Points

For a method, the first argument after `call_next` is the object it belongs to;
pass it on. Filters named here are synchronous unless marked async:
`agent.process`, `agent.context`, `session.rows`, `goal.transcript` and
`instructions.sections` are async.

| Name | Kind | What |
| --- | --- | --- |
| `agent.check_capacity` | around | Allow one more agent: (orchestrator, parent_id), or raise LimitExceededError. |
| `agent.check_depth` | around | Allow a child of an agent: (hierarchy, parent_id) -> its depth, or raise LimitExceededError. |
| `agent.completed` | around | An agent reported its result: (orchestrator, agent_id, result) -> row. |
| `agent.context` | filter | What a registering agent is told about itself (context: agent). |
| `agent.create` | around | Create the agent row: (manager, session_id=, name=, role=, parent_id=, model=, ...) -> row. |
| `agent.delegate` | around | Run a prompt in a child session: (service, parent_agent_id=, session_id=, prompt=, subagent_type=, ...) -> result. |
| `agent.directory` | around | What ListAgents shows a model: (messenger, session_id, me=) -> rows. |
| `agent.failed` | around | An agent reported failure: (orchestrator, agent_id, reason) -> row. |
| `agent.interrupt` | around | (orchestrator, agent_id) -> row. |
| `agent.message` | around | SendMessage from one agent to another: (messenger, sender_agent_id=, session_id=, target=, content=, ...). |
| `agent.process` | filter | The ProcessSpec an agent is about to be started with (context: agent). Its env holds the API key: never log it. |
| `agent.progress` | around | An agent reported progress: (manager, agent_id, message, progress=). |
| `agent.recover` | around | Restart the agents a stopped daemon left behind: (orchestrator) -> ids. |
| `agent.render_tree` | around | Draw the agent tree as text: (hierarchy, agents) -> str. |
| `agent.report` | around | The text a finished subagent hands back: (service, session_id, turn_id) -> str. |
| `agent.resolve_handle` | around | Turn what a sender typed into one agent: (handle, agents) -> agent row. |
| `agent.resume` | around | (orchestrator, agent_id) -> row. |
| `agent.sdk.complete` | around | An agent process reports its result: (client, result). |
| `agent.sdk.message` | around | An agent process handles one inbox message: (client, kind, payload, handler). |
| `agent.sdk.start` | around | An agent process registers: (client) -> AgentContext. |
| `agent.sdk.tool` | around | An agent process calls a runtime tool: (client, tool, args, timeout) -> result. |
| `agent.send` | around | Put a message in an agent inbox: (orchestrator, target_id, content, sender_agent_id=, kind=). |
| `agent.spawn` | around | Start a child agent: (orchestrator, parent_id, name, role=, model=, definition=) -> agent row. |
| `agent.spawn_root` | around | Start the main agent of a session: (orchestrator, session_row, model=) -> agent row. |
| `agent.terminate` | around | (orchestrator, agent_id) -> row. |
| `agent.tool_allowed` | filter | May this agent use this tool (context: agent, tool)? tool is the model's name for it. |
| `agent.transition` | around | Change an agent status: (manager, agent_id, new_status, reason=, validate_current=) -> row. |
| `agents.directories` | filter | Where definition files are read: ((directory, source), ...), first wins (context: workspace). |
| `agents.loaded` | filter | The DefinitionSet for a workspace, files and plugins together (context: workspace). |
| `git.commit` | around | (adapter, path, message, author) -> output. |
| `git.diff` | around | (adapter, path, staged=, context=, ...) -> DiffResult. |
| `git.merge` | around | (adapter, repo_root, branch, into=) -> {merged, conflicts}. |
| `git.run` | around | Every git command of the workspace layer: (adapter, *args, cwd=) -> (code, stdout, stderr). |
| `goal.clear` | around | (service, session_id) -> whether there was one. |
| `goal.evaluate` | around | Judge the goal after a turn and queue the next one: (service, session_id, engine=) -> outcome. |
| `goal.judge` | around | The verdict itself: (service, session_id, goal, engine) -> {met, reason, next}. A test run can replace the model. |
| `goal.set` | around | (service, session_id, condition, replace=) -> row. |
| `goal.transcript` | filter | The transcript text the goal evaluator judges from (context: session_id, items). |
| `goal.transition` | around | (service, session_id, state, verdict=, reason=) -> row. |
| `instructions.files` | filter | The InstructionFiles a prompt will include, in order (context: workspace). |
| `instructions.memory` | filter | The MemoryFiles a prompt will include (context: workspace, agent). |
| `instructions.names` | filter | The file names looked for, a dict of tuples: project, local, rules, user, memory (context: workspace). |
| `instructions.sections` | filter | The system prompt as an ordered dict of name -> text: base, agent, instructions, memory, skills (context: session_id, agent, workspace). Add, reorder, change or drop sections. |
| `instructions.write_memory` | around | Save a note: (loader, workspace, text, kind=) -> MemoryFile. |
| `monitor.deliver` | around | Wake the session with new lines: (manager, monitor_id, lines). Skip it to spend no turn. |
| `monitor.spawn` | around | Start the watched command: (manager, process_id, command, session_id, agent_id) -> process id. |
| `monitor.start` | around | (manager, session_id=, agent_id=, description=, command=, process_id=, ...) -> row. |
| `monitor.stop` | around | (manager, monitor_id, reason=) -> row. |
| `reference.read` | around | What the model sees of a mentioned file: (reference, budget) -> (text, truncated, note). Read PDFs here. |
| `reference.render` | around | The block for all mentions of a turn: (references, max_file_bytes=, max_total_bytes=) -> str. |
| `reference.resolve` | around | Validate one @ mention: (root, path) -> FileReference, or raise. |
| `schedule.create` | around | (service, session_id, prompt, cron=, every=, at=, kind=, spec=, expires_at=) -> row. |
| `schedule.delete` | around | (service, schedule_id, session_id=) -> whether it existed. |
| `schedule.fire` | around | Run one due schedule: (service, row, now) -> whether it ran. |
| `session.candidates` | around | The sessions -c chooses from: (sessions, workspace, workspace_paths) -> rows. |
| `session.compact` | around | Truncate the transcript: (manager, session_id, keep=, dry_run=). |
| `session.create` | around | (manager, name, prompt=, workspace_id=, model=, execution_config=, ...) -> row. |
| `session.delete` | around | (manager, session_id, confirm=). |
| `session.fork` | around | (manager, session_id, name) -> row. |
| `session.rename` | around | (manager, session_id, name) -> row. |
| `session.resolve_continue` | around | What -c continues: (sessions, workspace, workspace_paths) -> id, or raise ResumeError. |
| `session.resolve_resume` | around | What -r resumes: (sessions, argument) -> id, or raise ResumeError. |
| `session.resume` | around | (manager, session_id) -> row. |
| `session.rows` | filter | The enriched rows of the session list and the resume picker. Add or change fields here. |
| `session.summary` | around | (manager, session_id) -> row with counts. |
| `session.terminate` | around | (manager, session_id) -> row. |
| `session.transition` | around | (manager, session_id, new_status) -> row. |
| `skills.directories` | filter | Where skills are read: ((directory, source), ...), first wins (context: workspace). |
| `skills.loaded` | filter | The SkillSet for a workspace, files and plugins together (context: workspace). |
| `task.assign` | around | (manager, task_id, agent_id) -> row. |
| `task.cancel` | around | (manager, task_id) -> row. |
| `task.complete` | around | (manager, task_id, result) -> row. |
| `task.create` | around | (manager, session_id=, title=, description=, agent_id=, parent_task_id=, depends_on=) -> row. |
| `task.dispatch` | around | Hand a ready task to its agent: (manager, row). |
| `task.evaluate` | around | Decide whether a task is ready or blocked: (manager, task_id). |
| `task.fail` | around | (manager, task_id, reason) -> row. |
| `task.progress` | around | (manager, task_id, progress, message) -> row. |
| `task.transition` | around | (manager, task_id, new_status, started=) -> row. |
| `workspace.files` | around | The files @ offers: (root, honour_gitignore=, include_dirs=, max_entries=, query=) -> listing. |
| `workspace.hidden_dirs` | filter | Dot-directories that are listed all the same (a set, asked once per listing). |
| `workspace.register` | around | (manager, path, name) -> row. |
| `workspace.review` | around | (manager, path, mode) -> {label, diff, files, empty}. |
| `workspace.skip_dirs` | filter | Directory names never listed (a set of names, asked once per listing). |
| `workspace.validate_path` | around | Confine a path to a workspace: (root, candidate) -> Path, or raise PathSafetyError. |
| `worktree.branch` | around | What its branch is called: (manager, agent_name, agent_id) -> str. |
| `worktree.commit` | around | (manager, worktree_path, message, author). |
| `worktree.create` | around | (manager, workspace_path, workspace_id, agent) -> row, or None for no worktree. |
| `worktree.ensure` | around | Decide whether an agent gets a worktree: (manager, agent_row) -> row or None. |
| `worktree.merge` | around | (manager, worktree_id) -> {merged, conflicts}. |
| `worktree.path` | around | Where an agent worktree goes: (manager, workspace_path, agent_name, agent_id) -> Path. |
| `worktree.release` | around | (manager, agent_id, cleanup_git=). |
| `worktree.remove` | around | (manager, agent_id, cleanup_git=) -> row. |
