# tools

Small standalone command-line tools. Each is a single file, stdlib-only, and
works on macOS and Linux.

## ai-sessions

NOTE: This code was produced and reviewed by AI.

A curses browser and search for Claude Code and Codex CLI session transcripts.
Python 3.6+, no dependencies.

```sh
ai-sessions                      # interactive browser (press ? for keys; click a row to select it)
ai-sessions --list [terms...]    # tab-separated: date, source, id, project, title, subagent count
ai-sessions --list --agents      # also each session's subagents, under it
ai-sessions --list --search QUERY --source claude
ai-sessions --show ID [--tools] [--mine]   # print a transcript (id or unique prefix)
ai-sessions --star [ID]          # star a session (id or unique prefix; default: the current one)
ai-sessions --unstar [ID]        # unstar it
ai-sessions --star-status [ID]   # print "starred ..." or "not starred ..."
ai-sessions --list --starred     # only starred sessions
ai-sessions --list --open        # only sessions open now (Claude Code and Codex)
ai-sessions --list --include-archived    # include archived sessions
```

Archived sessions are hidden by default. Press `A` in the browser to show or hide them, or
pass `--include-archived` to the browser, `--list`, `--show` or the star commands.
Visible archived sessions and their subagents carry an `[archived]` label in the list title.
Press `x` on a top-level session to archive it, or on a visible archive to unarchive it.
Archiving an open session asks for confirmation (`y` to proceed).
For Codex, the action requires a CLI with `codex archive` and `codex unarchive`.
The browser passes its Codex home to the CLI as `CODEX_HOME` and reads archives from that
home's `archived_sessions` directory. For Claude Code, the browser updates
`<project>/<session id>/archived.json`. A newer user prompt in the transcript clears the archive state.

Claude Code sessions that are running in a terminal right now, and Codex sessions loaded by the
Codex background service, are highlighted: a green
`●` (`o` without a UTF-8 locale) after the star column in the list, an `Open:` line in the
preview header (with `busy` / `idle` when known) and the same mark in the viewer's title bar.
`o` shows only open sessions (`--list --open` does the same on the command line), and `R` rescans, which
also refreshes which sessions are open. Resuming a session that is open elsewhere asks for
confirmation first (`y` to go on, anything else cancels). Detection reads the
`<pid>.json` files Claude Code keeps in `~/.claude/sessions` (the `sessions` directory next to the
projects directory, so `AI_SESSIONS_CLAUDE_DIR=/x/projects` means `/x/sessions`) and ignores files whose process is no
longer alive; it is an undocumented format, so unreadable files are skipped silently. For Codex, the marker
means the session is loaded by the Codex background service (app-server daemon), which serves a terminal,
the desktop app or the IDE extension, and it stays for about a minute after you quit. Detection reads the
`thread-writer-locks/<session id>.lock` files in the Codex home and trusts them only while the daemon in
`app-server-daemon/daemon.pid` is alive and the lock is not older than its start (again undocumented,
observed on Codex 0.172); a Codex run without the daemon is not detected. The state is computed on every load and never cached.

Assistant replies are Markdown, and the browser (preview pane and full-screen
viewer) and `--show` render it: headings, bullet and numbered lists, block quotes,
horizontal rules, fenced code blocks (kept verbatim), box-drawn tables (wrapped to fit the
width) and inline `code`, **bold**, *italic* and links. The browser draws the styles; `--show` prints the same
layout as plain text with the markers removed. Your own prompts and tool output are shown as is.

Install by symlinking it onto your `PATH`:

```sh
ln -s "$PWD/ai-sessions" ~/bin/ai-sessions
```

Environment:

| Variable | Purpose |
| --- | --- |
| `AI_SESSIONS_CLAUDE_DIR` / `AI_SESSIONS_CODEX_DIR` | Transcript roots (defaults: `~/.claude/projects`, `~/.codex`); open Claude sessions are read from the sibling `sessions` directory (`~/.claude/sessions`), open Codex sessions from `<codex dir>/thread-writer-locks` |
| `AI_SESSIONS_CLAUDE_CMD` / `AI_SESSIONS_CODEX_CMD` | Resume command; `{id}` is replaced by the session id |
| `AI_SESSIONS_STRIPE` | Background color (0-255) of every other session-list row, or `off` (default: a grey just off the terminal's background as reported by the terminal (OSC 11), else 236, or 255 when `COLORFGBG` reports a light background; 256-color terminals only) |
| `AI_SESSIONS_THEME` | `claude` (default): Claude Code's 256-color palette, light or dark to match the terminal background; `basic`: the original 8-color look. Terminals with fewer than 256 colors always use `basic` |
| `XDG_CACHE_HOME` | Location of the index cache (`ai-sessions/index.json`) |
| `XDG_DATA_HOME` | Location of the stars (`ai-sessions/stars.json`; default `~/.local/share`) |
| `CODEX_THREAD_ID` | Set by Codex; the session `--star` / `--unstar` / `--star-status` act on without an ID (checked first) |
| `CLAUDE_CODE_SESSION_ID` | Set by Claude Code; same, checked second (`--source` restricts to one) |

## Subagents

Subagents started by a Claude Code or Codex session are hidden by default. Every row in the list
has a count of them after the `CC` / `CX` tag (`▸3`; a dim `0` when there are none). Press `a` to
show the selected session's subagents under it (`▾3`), and again, on the session or on one of its
subagents, to hide them; several sessions can be open at once. A subagent row has a title starting
with `↳` and ending with the agent's type or name. Without a UTF-8 locale the markers are `+`,
`-` and `>`.

A search, `S` (starred) or `o` (open) also lists a session when only one of its subagents matches.
The header counts sessions, not subagents. Subagents started by subagents are listed under the
top-level session. A subagent whose parent session cannot be found is listed as a session of its
own. A subagent can be previewed, viewed, shown (`--show ID`) and starred, but not resumed: `r`,
`e` and `y` act on its parent session (and are refused if there is none). In its transcript the
prompts are labelled `Parent:`. Claude subagents are read from
`<project>/<session id>/subagents/agent-<id>.jsonl` (titled from the `.meta.json` beside it);
Codex subagents are ordinary rollouts that name a parent thread.

## Starring

In the browser, `*` (or `8`, its unshifted key) stars or unstars the selected
session (or the open one in the viewer) and `S` shows only starred sessions;
starred rows show a `*` before
the `CC` / `CX` tag. From the command line use `--star ID` / `--unstar ID`; each
prints one line (`starred claude <id> <title>`) and exits 1 if the ID matches
nothing or the file cannot be written. `--star-status ID` prints
`starred ...` or `not starred ...` and changes nothing. Stars are stored as
`{"version": 1, "stars": {"<id>": <epoch seconds>}}` in `stars.json`; they are user
data, not cache, and are never part of the index.

### Starring from inside Claude Code / Codex

`skills/star-session` is a skill shared by both tools. It runs
`ai-sessions --star`, `--unstar` or `--star-status`, which find the current
session from `CODEX_THREAD_ID` / `CLAUDE_CODE_SESSION_ID`, so you can just say
"star this session" or "is this session starred?". With a slash command:
`/star-session` stars, `/star-session off` unstars, `/star-session --status`
reports (in Codex: `$star-session ...`). Install it by symlink (and make sure `ai-sessions` is on your `PATH`):

```sh
ln -s "$PWD/skills/star-session" ~/.claude/skills/star-session
ln -s "$PWD/skills/star-session" ~/.codex/skills/star-session
```

## Development

```sh
python3 tests/test_ai_sessions.py
```

Tests are offline and use temporary directories. The fixtures in
`tests/fixtures/ai-sessions/` double as documentation of the Claude and Codex
transcript formats.

Keep tools portable: BSD/GNU-compatible flags, stdlib-only Python 3.6+ with
`typing` (no builtin generics, `|` unions or `__future__` annotations).

## License

MIT, see [LICENSE](LICENSE).
