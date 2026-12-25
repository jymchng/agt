# The TUI shell

Pages, keys, CSS, widgets, timers, and what passes between the TUI and the
daemon. All of this runs in the TUI process. The tables are live: adding,
removing or reloading a plugin changes the screen that is open.

A plugin is loaded by the daemon too, which has no Textual, and before the TUI
has filled its tables. So import Textual, `agt.tui.app` and `agt.tui.pages` inside
the functions that need them, and `wrap` an entry of agt's instead of reading it
in `activate`. `agt.tui.keys` is safe to import anywhere. `api.process == "tui"`
tells the TUI apart.

## Tables

| Registry | Entry |
| --- | --- |
| `tui.pages` | name → `factory(app, params)`, usually a `PageBase` subclass. agt's pages can be replaced, wrapped or removed |
| `tui.keys` | `"<scope>:<key>"` → what the key does (below) |
| `tui.slots` | name → `{"slot", "widget", "pages"}`: a widget on every page, or on `pages` |
| `tui.css` | name → Textual CSS. Invalid CSS is reported and left out |
| `tui.timers` | name → `{"every": seconds, "run": f}` or `{"after": seconds, "run": f}`; `run(app)`, sync or async |
| `tui.settings` | key → a row of `/config` (below) |
| `tui.timings` | `notice`, `toast`, `quit_confirm`, `spinner`: seconds. `spinner` is read when the TUI starts |
| `tui.terminal.restore` | name → control sequence written when the TUI gives the terminal back |

### Pages

```python
def notes_page(app, params):
    from textual.widgets import Static

    from agt.tui.pages.base import PageBase

    class NotesPage(PageBase):
        page_name = "notes"
        BINDINGS = [("escape", "app.back", "Back")]

        def compose(self):
            yield from self.compose_base()
            yield Static("Buy milk")
            yield from self.compose_dock()

    return NotesPage(app, params)


def activate(agt):
    agt.registry("tui.pages").add("notes", notes_page)
    agt.registry("tui.commands").add("notes", {"page": "notes", "description": "My notes"})
    agt.registry("tui.keys").add("app:f11", ("goto('notes')", "Notes"))
```

`await app.navigator.navigate("notes", any="params")` opens a page from code. To
add to one of agt's pages, wrap it: `agt.registry("tui.pages").wrap("home", w)`,
where `w(page_class)` returns a subclass.

### Keys

The scope is `app`, a page's name (`session`), a dialog's class name
(`HelpDialog`), or `composer`. The key is Textual's name for it (`ctrl+k`, `f11`),
or the character. The entry is an action string, `run(app)`, a tuple
`(action, description)`, or an `agt.tui.keys.KeyBinding`.

```python
def activate(agt):
    keys = agt.registry("tui.keys")
    keys.add("app:ctrl+b", lambda app: app.show_notice("info", "hello"))
    keys.add("composer:ctrl+q", "app.composer_key('ctrl+u')")  # the same thing on another key
    keys.remove("composer:ctrl+u")
```

agt's own bindings are in the table too, so any of them can be replaced or
removed: the app's are in `GLOBAL_BINDINGS` (`agt/tui/app.py`), a page's in its
`BINDINGS`, the composer's in `COMPOSER_KEYS` (`agt/tui/keys.py`), where the
action `app.composer_key('<key>')` does what that key does. `?` shows a plugin's
keys that have a description, and drops the ones it removed. While the composer
has the focus, a printable key does something only in the `composer` scope;
`!` and `?` do so only while the prompt is empty.

### Widgets

The slots are `header`, `left` and `right` (full height), `above-footer`, and
`footer`, which is the default. `widget` is `factory(app)`, called for each page,
or something to show as it is: a string, or a Rich renderable. `None` from the
factory shows nothing.

```python
def clock(app):
    import time

    from textual.widgets import Static

    widget = Static(time.strftime("%H:%M"))
    widget.set_interval(1, lambda: widget.update(time.strftime("%H:%M")))
    return widget


def activate(agt):
    agt.registry("tui.slots").add("clock", {"slot": "right", "widget": clock, "pages": ["session"]})
    agt.registry("tui.css").add("clock", "#plugin-right { width: 12; border-left: solid gray; }")
```

A slot's box is `#plugin-<slot>`. A side box is as wide as its content; one whose
content fills its width (a list, a log) needs a width in CSS.

### Settings rows

A row has a `label`, and either `values` to cycle through or a boolean value. Its
key is read from and saved to `config.toml`. With `get(app)` and `set(app, value)`
the value is the plugin's own.

## Components

| Name | Default |
| --- | --- |
| `tui.app` | `AgtApp`, the Textual app |
| `tui.state` | `UIState`, what the pages know of the runtime |
| `tui.runtime_client` | `TuiRuntimeClient`, the connection to the daemon |
| `tui.navigator` | `PageNavigator` |
| `tui.settings_dialog` | `SettingsDialog`, opened by `/status` |

`tui.app` is built before the TUI starts, so changing it takes a restart.

```python
def bigger(default):
    class MyApp(default):
        TITLE = "my agt"

    return MyApp


def activate(agt):
    agt.wrap_component("tui.app", bigger)
```

## Points

Handlers get the context as keyword arguments; take `**_` for the ones you do not
use.

| Point | Kind | Value or context |
| --- | --- | --- |
| `tui.mounted` | event | `app`; there is no page yet |
| `tui.ready` | event | `app`, `reloaded`: the first page is open, or plugins were reloaded |
| `tui.screen.changed` | event | `app`, `screen`, `page` |
| `tui.unmounted` | event | `app`; the terminal is already restored |
| `tui.landing` | around, async | `(call_next)` → `(page, params)` |
| `tui.navigate` | around, async | `(call_next, page, **params)` |
| `tui.key` | filter | the key's name → another key, or `NONE` to ignore it; `app`, `event` |
| `tui.prompt.submit` | filter, async | the text sent from a composer, commands included; `NONE` or `PluginVeto` keeps it; `app`, `page`, `files` |
| `tui.event` | filter, async | a runtime event; `NONE` drops it; `app` |
| `tui.event.refreshes` | filter | whether an event makes the session page read the daemon again; `envelope` |
| `tui.request` | around, async | `(call_next, method, payload, *, timeout)` → the reply |
| `tui.notice.show` | around | `(call_next, severity, message)` |
| `tui.toast` | around | `(call_next, text, seconds)` |
| `tui.status_state` | filter | the footer's `StatusState`; `app` |
| `tui.status.snapshot` | filter, async | what `/status` draws; `app` |
| `tui.shortcuts` | filter | the lines of `?` |
| `tui.window_title` | filter | the tab's title; `app` |
| `tui.terminal.write` | filter | a control sequence; `NONE` drops it; `app` |
| `tui.exit_line` | filter | what is printed after the TUI closes; `app` |
| `tui.clipboard.copy` | around | `(call_next, text, *, timeout)` → `(copied, message)` |
| `tui.scroll.rows` | filter | rows per wheel notch; `speed`, `streak`, `since_last`, `acceleration` |
| `tui.animation.marker` | filter | a running tool's marker; `frame`, `awaiting`, `replaying` |
| `tui.animation.flash` | filter | the tint of a row that just finished; `frame`, `since` |

`tui.event` runs for every token of an answer, and `tui.status_state`
and `tui.animation.*` several times a second: keep those handlers
short.

```python
from agt.plugins import NONE


def activate(agt):
    @agt.around("tui.request")
    async def log(call_next, method, payload=None, **kwargs):
        agt.log.info("-> %s", method)
        return await call_next(method, payload, **kwargs)

    @agt.filter("tui.event")
    def quiet(envelope, **_):
        return NONE if envelope["type"] == "agent.progress" else None
```

## When a plugin fails

An exception in a handler, key, timer or slot is reported in `/plugin` and the
rest goes on. A page or widget that raises is taken off the screen, with a
notice; where it replaced one of agt's components or pages, agt's own takes its
place.

The same holds while the TUI starts: a part or a first page that fails is
replaced by agt's own, and a notice names the plugin. If the app itself cannot
start because of a plugin, for example in `on_mount` of a `tui.app`
replacement, that plugin is unloaded in the TUI and agt starts again without it.
What fails while the app closes leaves the terminal restored, one line on stderr
that names the plugin, and exit code 1.
