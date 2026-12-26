#!/usr/bin/env python3
"""Tests for ai-sessions (stdlib unittest, Python 3.6+).

Run from the repo root:  python3 tests/test_ai_sessions.py

Every test points AI_SESSIONS_CLAUDE_DIR / AI_SESSIONS_CODEX_DIR / XDG_CACHE_HOME /
XDG_DATA_HOME at temporary directories, so the real ~/.claude, ~/.codex and ~/.cache are never read or
written. The fixture transcripts under fixtures/ai-sessions/ double as format
documentation for both tools.
"""

import calendar
import curses
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from typing import Any, Dict, List, Optional, Tuple, Union
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(os.path.dirname(HERE), "ai-sessions")
FIXTURES = os.path.join(HERE, "fixtures", "ai-sessions")


def _load_module() -> Any:
    """Import ai-sessions (no .py suffix) as a module."""
    from importlib.machinery import SourceFileLoader
    loader = SourceFileLoader("ai_sessions", SCRIPT)
    spec = importlib.util.spec_from_loader("ai_sessions", loader)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["ai_sessions"] = mod
    loader.exec_module(mod)
    return mod


ai = _load_module()


def pick(*names: str) -> Any:
    """First attribute of the module that exists (tolerates internal renames)."""
    for n in names:
        if hasattr(ai, n):
            return getattr(ai, n)
    raise AttributeError(names)


char_width = pick("char_width", "cw")
str_width = pick("str_width", "sw")


def role(m: Any) -> str:
    return m["role"] if isinstance(m, dict) else m.role


def mtext(m: Any) -> str:
    return m["text"] if isinstance(m, dict) else m.text


def ts_of(s: str) -> float:
    return float(calendar.timegm(
        tuple(int(x) for x in re.split(r"[-T: ]", s)) + (0, 0, 0)))  # type: ignore


def write_jsonl(path: str, records: List[Any]) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        for r in records:
            f.write((r if isinstance(r, str) else json.dumps(r)) + "\n")


class Env(unittest.TestCase):
    """Base: copies the fixtures to a temp dir and isolates all environment."""

    def setUp(self) -> None:
        self.tmp = tempfile.mkdtemp(prefix="ai-sessions-test-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.claude = os.path.join(self.tmp, "claude")
        self.codex = os.path.join(self.tmp, "codex")
        self.cache = os.path.join(self.tmp, "cache")
        self.data = os.path.join(self.tmp, "data")
        shutil.copytree(os.path.join(FIXTURES, "claude"), self.claude)
        shutil.copytree(os.path.join(FIXTURES, "codex"), self.codex)
        env = {"AI_SESSIONS_CLAUDE_DIR": self.claude, "AI_SESSIONS_CODEX_DIR": self.codex,
               "XDG_CACHE_HOME": self.cache, "XDG_DATA_HOME": self.data, "TZ": "UTC"}
        p = mock.patch.dict(os.environ, env)
        # time.localtime() only notices a changed TZ after tzset(). Cleanups run last to first,
        # so this one runs after p.stop has put the original TZ back.
        self.addCleanup(time.tzset)
        p.start()
        self.addCleanup(p.stop)
        time.tzset()
        # This suite may itself run inside Claude Code or Codex.
        for k in ("AI_SESSIONS_CLAUDE_CMD", "AI_SESSIONS_CODEX_CMD",
                  "CLAUDE_CODE_SESSION_ID", "CODEX_THREAD_ID"):
            os.environ.pop(k, None)
        for src in ai.SOURCE_LIST:
            src.cmd_override = None
            self.addCleanup(setattr, src, "cmd_override", None)

    def fx(self, *parts: str) -> str:
        return os.path.join(self.tmp, *parts)

    def sessions(self) -> Dict[str, Any]:
        return {s.id: s for s in ai.INDEX.load()}

    def stars_file(self) -> str:
        return os.path.join(self.data, "ai-sessions", "stars.json")

    def write_live(self, name: str, content: Any) -> None:
        """Write a Claude Code running-session marker (<claude dir>/../sessions/<name>) with the
        given content: a dict is written as JSON, a str as is."""
        path = os.path.join(self.tmp, "sessions", name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(content if isinstance(content, str) else json.dumps(content))

    def write_codex_daemon(self, pid: int, start: Optional[float] = None, raw: Optional[str] = None) -> None:
        """Write <codex dir>/app-server-daemon/daemon.pid: JSON with the pid and, if start is given,
        processIdentity.startSeconds; raw replaces the whole content."""
        path = os.path.join(self.codex, "app-server-daemon", "daemon.pid")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        data: Dict[str, Any] = {"pid": pid}
        if start is not None:
            data["processIdentity"] = {"startSeconds": start}
        with open(path, "w", encoding="utf-8") as f:
            f.write(raw if raw is not None else json.dumps(data))

    def write_codex_lock(self, name: str, mtime: Optional[float] = None) -> None:
        """Write an empty <codex dir>/thread-writer-locks/<name>, optionally with the given mtime."""
        path = os.path.join(self.codex, "thread-writer-locks", name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        open(path, "w").close()
        if mtime is not None:
            os.utime(path, (mtime, mtime))

    def read_stars_file(self) -> Dict[str, Any]:
        with open(self.stars_file()) as f:
            return json.load(f)["stars"]


A_ID = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
B_ID = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
C_ID = "cccccccc-1111-4ccc-8ccc-cccccccccccc"
D_ID = "dddddddd-dddd-4ddd-8ddd-dddddddddddd"
X_ID = "11111111-1111-4111-8111-111111111111"
Y_ID = "22222222-2222-4222-8222-222222222222"
# Fixture subagents: AGENT_ID (Claude, of A) and SPAWN_ID (Codex, of X).
AGENT_ID = "agent-a1b2c3"
SPAWN_ID = "44444444-4444-4444-8444-444444444444"


# ------------------------------------------------------------ parsing

class ClaudeParsing(Env):
    def parse(self, *parts: str) -> Any:
        return ai.SOURCES["claude"].parse(self.fx("claude", *parts))

    def test_full_session(self) -> None:
        summary, msgs = self.parse("-work-alpha", A_ID + ".jsonl")
        self.assertEqual(summary["source"], "claude")
        self.assertEqual(summary["id"], A_ID)
        self.assertEqual(summary["cwd"], "/work/alpha")
        # gitBranch "HEAD" (detached) is ignored; the sidechain's branch never counts.
        self.assertEqual(summary["branch"], "feature/x")
        self.assertEqual(summary["title"], "My custom title")
        self.assertEqual((summary["n_user"], summary["n_asst"]), (1, 2))
        self.assertEqual(summary["first_ts"], ts_of("2025-03-01T10:00:00"))
        self.assertEqual(summary["last_ts"], ts_of("2025-03-01T10:05:00"))
        # meta, sidechain, system-reminder and "Caveat:" records are all skipped.
        self.assertEqual([role(m) for m in msgs],
                         ["user", "cmd", "assistant", "tool", "result", "assistant"])
        self.assertEqual(mtext(msgs[0]), "Fix the frobnicator bug")
        self.assertEqual(mtext(msgs[1]), "/review src/foo.py --deep")
        self.assertEqual(mtext(msgs[2]), "I will look at the file.")
        self.assertEqual(mtext(msgs[3]), "Read: /work/alpha/foo.py")
        self.assertEqual(mtext(msgs[4]), "line one\nline two")
        self.assertEqual(mtext(msgs[5]), "Found it: the zebra widget.")
        joined = " ".join(mtext(m) for m in msgs)
        for bad in ("must not appear", "harness noise", "Caveat"):
            self.assertNotIn(bad, joined)
        # search text includes user/assistant text and tool names, lowercased
        self.assertIn("zebra widget", summary["blob"])
        self.assertIn("read", summary["blob"])
        self.assertEqual(summary["blob"], summary["blob"].lower())

    def test_title_priority(self) -> None:
        self.assertEqual(self.parse("-work-alpha", A_ID + ".jsonl")[0]["title"], "My custom title")
        self.assertEqual(self.parse("-work-alpha", B_ID + ".jsonl")[0]["title"],
                         "Only AI title wins over summary")
        self.assertEqual(self.parse("-work-beta", C_ID + ".jsonl")[0]["title"],
                         "Summary beats first prompt")
        self.assertEqual(self.parse("-work-beta", D_ID + ".jsonl")[0]["title"],
                         "First prompt becomes the title with a second paragraph")

    def test_first_prompt_title_truncated(self) -> None:
        p = self.fx("claude", "-x", "t.jsonl")
        write_jsonl(p, [{"type": "user", "message": {"content": "w" * 300}}])
        self.assertEqual(ai.SOURCES["claude"].parse(p)[0]["title"], "w" * 100)

    def test_string_content_for_assistant(self) -> None:
        _, msgs = self.parse("-work-alpha", B_ID + ".jsonl")
        self.assertEqual([role(m) for m in msgs], ["user", "assistant"])
        self.assertEqual(mtext(msgs[1]), "plain string assistant reply")

    def test_head_branch_only(self) -> None:
        p = self.fx("claude", "-x", "h.jsonl")
        write_jsonl(p, [{"type": "user", "gitBranch": "HEAD", "cwd": "/w",
                         "message": {"content": "hi"}}])
        s = ai.SOURCES["claude"].parse(p)[0]
        self.assertEqual(s["branch"], "")
        self.assertEqual(s["cwd"], "/w")

    def test_slash_command_without_args(self) -> None:
        p = self.fx("claude", "-x", "c.jsonl")
        write_jsonl(p, [{"type": "user", "message": {
            "content": "<command-name>/clear</command-name>\n<command-args></command-args>"}}])
        msgs = ai.SOURCES["claude"].parse(p)[1]
        self.assertEqual([(role(m), mtext(m)) for m in msgs], [("cmd", "/clear")])

    def test_garbage_lines_are_skipped(self) -> None:
        p = self.fx("claude", "-x", "g.jsonl")
        write_jsonl(p, ["not json", "[1,2]", "{bad", "",
                        {"type": "user", "message": {"content": "ok"}}])
        self.assertEqual(ai.SOURCES["claude"].parse(p)[0]["n_user"], 1)

    def test_tool_use_summaries(self) -> None:
        p = self.fx("claude", "-x", "tu.jsonl")
        write_jsonl(p, [{"type": "assistant", "message": {"content": [
            {"type": "tool_use", "name": "Bash", "input": {"command": "ls -l\nmore", "description": "d"}},
            {"type": "tool_use", "name": "Odd", "input": {"zzz": "fallback value"}},
            {"type": "tool_use", "name": "NoInput"}]}}])
        msgs = ai.SOURCES["claude"].parse(p)[1]
        self.assertEqual([mtext(m) for m in msgs],
                         ["Bash: ls -l", "Odd: fallback value", "NoInput"])


class CodexParsing(Env):
    X_PATH = os.path.join("sessions", "2025", "03", "02",
                          "rollout-2025-03-02T09-00-00-" + X_ID + ".jsonl")

    def test_full_session(self) -> None:
        summary, msgs = ai.SOURCES["codex"].parse(self.fx("codex", self.X_PATH))
        self.assertEqual(summary["source"], "codex")
        self.assertEqual(summary["id"], X_ID)
        self.assertEqual(summary["cwd"], "/work/codex-proj")
        self.assertEqual(summary["branch"], "main")
        self.assertEqual(summary["title"], "Refactor the quokka parser")
        self.assertEqual((summary["n_user"], summary["n_asst"]), (1, 2))
        self.assertEqual(summary["first_ts"], ts_of("2025-03-02T09:00:00"))
        self.assertEqual(summary["last_ts"], ts_of("2025-03-02T09:30:00"))
        self.assertEqual([role(m) for m in msgs],
                         ["user", "assistant", "tool", "result", "tool", "result", "assistant"])
        self.assertEqual(mtext(msgs[2]), "shell: bash -lc ls -la")
        self.assertEqual(mtext(msgs[3]), "file1\nfile2")
        self.assertEqual(mtext(msgs[4]), "apply_patch: *** Begin Patch")
        self.assertEqual(mtext(msgs[5]), "Patch applied")
        joined = " ".join(mtext(m) for m in msgs)
        for bad in ("developer text", "AGENTS.md", "environment_context", "be nice"):
            self.assertNotIn(bad, joined)

    def test_sid_from_filename_when_no_meta(self) -> None:
        uuid = "99999999-9999-4999-8999-999999999999"
        p = self.fx("codex", "sessions", "rollout-2025-01-01T00-00-00-" + uuid + ".jsonl")
        write_jsonl(p, [{"timestamp": "2025-01-01T00:00:00Z", "type": "response_item",
                         "payload": {"type": "message", "role": "assistant",
                                     "content": [{"type": "output_text", "text": "hi"}]}}])
        s, msgs = ai.SOURCES["codex"].parse(p)
        self.assertEqual(s["id"], uuid)
        # With no user prompt, the first assistant text titles the session.
        self.assertEqual(s["title"], "hi")
        self.assertEqual(len(msgs), 1)

    def test_turn_context_supplies_cwd(self) -> None:
        p = self.fx("codex", "sessions", "rollout-x-" + "0" * 36 + ".jsonl")
        write_jsonl(p, [{"type": "turn_context", "payload": {"cwd": "/tc"}},
                        {"type": "response_item", "payload": {
                            "type": "message", "role": "user", "content": "plain str"}}])
        s, msgs = ai.SOURCES["codex"].parse(p)
        self.assertEqual(s["cwd"], "/tc")
        self.assertEqual(mtext(msgs[0]), "plain str")

    def test_user_noise_detection(self) -> None:
        noise = ai.SOURCES["codex"]._user_noise
        self.assertTrue(noise("# AGENTS.md instructions for /x"))
        self.assertTrue(noise("<environment_context>\n</environment_context>"))
        self.assertTrue(noise("<turn_aborted>\n</turn_aborted>"))
        self.assertFalse(noise("<b>hello</b> world"))
        self.assertFalse(noise("fix the bug"))


class LoadSessions(Env):
    def test_visible_sessions(self) -> None:
        ss = self.sessions()
        # empty sessions (eeee..., 3333...) and the claude "memory" dir are omitted
        self.assertEqual(sorted(ss), sorted([A_ID, B_ID, C_ID, D_ID, X_ID, Y_ID, AGENT_ID, SPAWN_ID]))

    def test_codex_title_from_index(self) -> None:
        ss = self.sessions()
        self.assertEqual(ss[X_ID].title, "Quokka thread name")
        self.assertEqual(ss[Y_ID].title, "Second codex prompt about walruses")

    def test_session_fields(self) -> None:
        s = self.sessions()[A_ID]
        self.assertEqual(s.project, "alpha")
        self.assertEqual(s.cwd, "/work/alpha")
        s2 = ai.Session({"source": "claude", "id": "x", "path": "p", "cwd": "", "branch": "",
                         "title": "", "first_ts": 0, "last_ts": 0, "n_user": 1, "n_asst": 0,
                         "blob": ""})
        self.assertEqual((s2.project, s2.title), ("-", "(untitled)"))

    def cache_files(self) -> Dict[str, Any]:
        with open(os.path.join(self.cache, "ai-sessions", "index.json")) as f:
            return json.load(f)["files"]

    def test_first_load_parses_every_file_once(self) -> None:
        with mock.patch.object(ai, "parse_any", wraps=ai.parse_any) as pa:
            ai.INDEX.load()
            # 6 claude files (memory/ is skipped) + 4 codex rollouts, empty ones included
            self.assertEqual(pa.call_count, 10)
        self.assertEqual(len(self.cache_files()), 10)

    def test_cache_second_load_does_not_parse(self) -> None:
        ai.INDEX.load()
        with mock.patch.object(ai, "parse_any", wraps=ai.parse_any) as pa:
            self.assertEqual(len(ai.INDEX.load()), 8)
            self.assertEqual(pa.call_count, 0)

    def test_modified_file_is_reparsed(self) -> None:
        ai.INDEX.load()
        path = self.fx("claude", "-work-beta", D_ID + ".jsonl")
        with open(path, "a") as f:
            f.write(json.dumps({"type": "user", "message": {"content": "another"}}) + "\n")
        st = os.stat(path)
        os.utime(path, (st.st_atime, st.st_mtime + 10))
        with mock.patch.object(ai, "parse_any", wraps=ai.parse_any) as pa:
            ss = self.sessions()
            self.assertEqual(pa.call_count, 1)
        self.assertEqual(ss[D_ID].n_user, 2)

    def test_deleted_file_is_pruned(self) -> None:
        ai.INDEX.load()
        path = self.fx("claude", "-work-beta", D_ID + ".jsonl")
        os.remove(path)
        ss = self.sessions()
        self.assertNotIn(D_ID, ss)
        self.assertNotIn(path, self.cache_files())

    def test_prune_only_under_scanned_roots(self) -> None:
        ai.INDEX.load()
        cp = os.path.join(self.cache, "ai-sessions", "index.json")
        with open(cp) as f:
            data = json.load(f)
        data["files"]["/elsewhere/x.jsonl"] = {"mtime": 1, "size": 1, "summary": {"source": "claude"}}
        with open(cp, "w") as f:
            json.dump(data, f)
        os.remove(self.fx("claude", "-work-beta", D_ID + ".jsonl"))  # forces a cache rewrite
        ai.INDEX.load()
        self.assertIn("/elsewhere/x.jsonl", self.cache_files())

    def test_codex_index_change_applies_without_reparse(self) -> None:
        ai.INDEX.load()
        write_jsonl(self.fx("codex", "session_index.jsonl"),
                    [{"id": X_ID, "thread_name": "Renamed thread"}])
        with mock.patch.object(ai, "parse_any", wraps=ai.parse_any) as pa:
            ss = self.sessions()
            self.assertEqual(pa.call_count, 0)
        self.assertEqual(ss[X_ID].title, "Renamed thread")

    def test_index_version_mismatch_reparses(self) -> None:
        ai.INDEX.load()
        cp = os.path.join(self.cache, "ai-sessions", "index.json")
        with open(cp) as f:
            data = json.load(f)
        data["version"] = -1
        with open(cp, "w") as f:
            json.dump(data, f)
        with mock.patch.object(ai, "parse_any", wraps=ai.parse_any) as pa:
            ai.INDEX.load()
            self.assertGreater(pa.call_count, 0)

    def test_corrupt_cache_is_ignored(self) -> None:
        os.makedirs(os.path.join(self.cache, "ai-sessions"))
        with open(os.path.join(self.cache, "ai-sessions", "index.json"), "w") as f:
            f.write("{not json")
        self.assertEqual(len(ai.INDEX.load()), 8)

    def test_filter_and_sort(self) -> None:
        ss = list(self.sessions().values())
        ids = lambda xs: sorted(s.id for s in xs)  # noqa: E731
        self.assertEqual(ids(ai.SessionFilter("QUOKKA").select(ss)), [X_ID])   # case-insensitive
        self.assertEqual(ids(ai.SessionFilter("beta charlie").select(ss)), [C_ID])  # ANDed terms
        self.assertEqual(ids(ai.SessionFilter("", "codex").select(ss)), sorted([X_ID, Y_ID]))
        self.assertEqual(ids(ai.SessionFilter("", "all", "/work/beta").select(ss)), sorted([C_ID, D_ID]))
        self.assertEqual(ai.SessionFilter("zzzz-nothing").select(ss), [])
        self.assertEqual(ids(ai.SessionFilter("zebra").select(ss)), [A_ID])  # transcript text
        self.assertEqual([s.id for s in ai.SessionFilter().apply(ss)],
                         [D_ID, Y_ID, C_ID, X_ID, B_ID, A_ID])


# ------------------------------------------------------------ CLI

class Cli(Env):
    def run_cli(self, *args: str, expect: int = 0) -> subprocess.CompletedProcess:
        p = subprocess.run([sys.executable, SCRIPT] + list(args), stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, universal_newlines=True,
                           stdin=subprocess.DEVNULL, env=dict(os.environ))
        self.assertEqual(p.returncode, expect, p.stderr)
        return p

    def rows(self, out: str) -> List[List[str]]:
        return [ln.split("\t") for ln in out.splitlines()]

    def test_list(self) -> None:
        rows = self.rows(self.run_cli("--list").stdout)
        self.assertEqual([r[2] for r in rows], [D_ID, Y_ID, C_ID, X_ID, B_ID, A_ID])
        self.assertEqual(rows[0], ["2025-03-04 08:01", "claude", D_ID, "beta",
                                   "First prompt becomes the title with a second paragraph", "0"])
        self.assertEqual([r[5] for r in rows], ["0", "0", "0", "1", "0", "1"])
        self.assertEqual(rows[3][:4], ["2025-03-02 09:30", "codex", X_ID, "codex-proj"])
        self.assertEqual(rows[3][4], "Quokka thread name")

    def test_list_query_and_source(self) -> None:
        rows = self.rows(self.run_cli("--list", "quokka").stdout)
        self.assertEqual([r[2] for r in rows], [X_ID])
        rows = self.rows(self.run_cli("--list", "--search", "beta", "--source", "claude").stdout)
        self.assertEqual([r[2] for r in rows], [D_ID, C_ID])
        rows = self.rows(self.run_cli("--list", "--source", "codex").stdout)
        self.assertEqual([r[2] for r in rows], [Y_ID, X_ID])
        self.assertEqual(self.run_cli("--list", "nomatchatall").stdout, "")

    def test_show_exact_output(self) -> None:
        out = self.run_cli("--show", A_ID, "--tools").stdout
        expected = "\n".join([
            "My custom title",
            "Claude Code   " + A_ID,
            "Dir:     /work/alpha",
            "Branch:  feature/x",
            "Started: 2025-03-01 10:00   Updated: 2025-03-01 10:05",
            "Messages: 1 you, 2 claude",
            "Agents:  1",
            ai.rule_chars()[0] * 100,
            "",
            "You:  10:00",
            "  Fix the frobnicator bug",
            "  > /review src/foo.py --deep",
            "",
            "Claude:  10:00",
            "  I will look at the file.",
            "  %s Read: /work/alpha/foo.py" % ai.transcript_glyphs()[0],
            "    %s  line one" % ai.transcript_glyphs()[1],
            "       line two",
            "",
            "Claude:  10:05",
            "  Found it: the zebra widget.",
            ""])
        self.assertEqual(out, expected)

    def test_show_prefix_and_tools_flag(self) -> None:
        plain = self.run_cli("--show", "aaaaaaaa").stdout
        mark, elbow = ai.transcript_glyphs()
        self.assertIn(mark + " Read: /work/alpha/foo.py", plain)  # calls always shown
        self.assertNotIn(elbow, plain)                             # results hidden
        self.assertIn(elbow + "  line one", self.run_cli("--show", "aaaaaaaa", "--tools").stdout)

    def test_show_mine(self) -> None:
        out = self.run_cli("--show", A_ID, "--mine").stdout
        self.assertIn("Fix the frobnicator bug", out)
        self.assertIn("> /review src/foo.py --deep", out)
        self.assertNotIn("zebra", out)
        self.assertNotIn("Claude:", out)

    def test_show_codex(self) -> None:
        out = self.run_cli("--show", "1111", "--tools").stdout
        self.assertIn("Codex   " + X_ID, out)
        mark, elbow = ai.transcript_glyphs()
        self.assertIn(mark + " apply_patch: *** Begin Patch", out)
        self.assertIn(elbow + "  Patch applied", out)

    def test_show_missing_and_ambiguous(self) -> None:
        p = self.run_cli("--show", "zzz", expect=1)
        self.assertIn("no session matches", p.stderr)
        shutil.copy(self.fx("claude", "-work-alpha", A_ID + ".jsonl"),
                    self.fx("claude", "-work-alpha", "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaab.jsonl"))
        p = self.run_cli("--show", "aaaaaaaa", expect=1)
        self.assertIn("ambiguous", p.stderr)
        self.assertEqual(p.stdout, "")
        self.run_cli("--show", A_ID)  # an exact id is never ambiguous

    def test_tui_needs_terminal(self) -> None:
        p = self.run_cli(expect=2)
        self.assertIn("needs a terminal", p.stderr)


# ------------------------------------------------------------ stars
class Stars(Env):
    def test_roundtrip_and_set_star(self) -> None:
        self.assertEqual(ai.STARS.read(), {})
        ai.STARS._write({"a": 1.5})
        self.assertEqual(ai.STARS.read(), {"a": 1.5})
        self.assertEqual(ai.STARS.path(), self.stars_file())
        ai.STARS.set("b", True)
        self.assertEqual(sorted(ai.STARS.read()), ["a", "b"])
        first = ai.STARS.read()["b"]
        ai.STARS.set("b", True)  # idempotent, keeps the original timestamp
        self.assertEqual(ai.STARS.read()["b"], first)
        ai.STARS.set("a", False)
        ai.STARS.set("zzz", False)  # unstarring an unknown id is fine
        self.assertEqual(sorted(ai.STARS.read()), ["b"])
        with open(self.stars_file()) as f:
            self.assertEqual(json.load(f)["version"], 1)

    def test_corrupt_or_foreign_file(self) -> None:
        os.makedirs(os.path.dirname(self.stars_file()))
        for text in ("not json", "[]", '{"version": 2, "stars": {"a": 1}}',
                     '{"version": 1, "stars": []}'):
            with open(self.stars_file(), "w") as f:
                f.write(text)
            self.assertEqual(ai.STARS.read(), {}, text)
        with open(self.stars_file(), "w") as f:
            f.write('{"version": 1, "stars": {"a": 1, "b": "x", "c": null, "d": true}}')
        self.assertEqual(ai.STARS.read(), {"a": 1.0})

    def test_write_failure_raises(self) -> None:
        os.makedirs(self.data)
        with open(os.path.join(self.data, "ai-sessions"), "w") as f:  # a file where the dir should be
            f.write("")
        with self.assertRaises(OSError):
            ai.STARS.set("a", True)

    def test_load_sessions_marks_starred(self) -> None:
        ai.STARS.set(B_ID, True)
        ai.STARS.set("not-a-session", True)
        ss = self.sessions()
        self.assertEqual(sorted(i for i, s in ss.items() if s.starred), [B_ID])
        self.assertFalse(ai.Session({"source": "claude", "id": "x", "path": "p", "cwd": "",
                                     "branch": "", "title": "", "first_ts": 0, "last_ts": 0,
                                     "n_user": 1, "n_asst": 0, "blob": ""}).starred)
        # stars are not stored in the index cache
        with open(os.path.join(self.cache, "ai-sessions", "index.json"), "rb") as f:
            self.assertNotIn(b"starred", f.read())

    def test_filter_starred_only(self) -> None:
        ai.STARS.set(B_ID, True)
        ai.STARS.set(X_ID, True)
        ss = list(self.sessions().values())
        self.assertEqual(sorted(s.id for s in ai.SessionFilter(starred_only=True).select(ss)), [X_ID, B_ID])
        self.assertEqual([s.id for s in ai.SessionFilter(source="codex", starred_only=True).select(ss)], [X_ID])
        self.assertEqual(len(ai.SessionFilter().select(ss)), 6)

    def test_current_session_id(self) -> None:
        both = {"CODEX_THREAD_ID": "cx", "CLAUDE_CODE_SESSION_ID": "cc"}
        self.assertEqual(ai.current_session_id(None, both), "cx")
        self.assertEqual(ai.current_session_id("claude", both), "cc")
        self.assertEqual(ai.current_session_id("codex", both), "cx")
        self.assertEqual(ai.current_session_id(None, {"CLAUDE_CODE_SESSION_ID": "cc"}), "cc")
        self.assertIsNone(ai.current_session_id("codex", {"CLAUDE_CODE_SESSION_ID": "cc"}))
        self.assertIsNone(ai.current_session_id(None, {"CODEX_THREAD_ID": ""}))
        self.assertIsNone(ai.current_session_id(None, {}))
        self.assertIsNone(ai.current_session_id(None))  # real environment, cleared in setUp

    def test_find_session(self) -> None:
        ss = list(self.sessions().values())
        s, err = ai.find_session(ss, "aaaaaaaa")
        self.assertEqual((s.id, err), (A_ID, None))
        s, err = ai.find_session(ss, "zzz")
        self.assertEqual((s, err), (None, "ai-sessions: no session matches 'zzz'\n"))


def dead_pid() -> int:
    """The pid of a process that has already exited."""
    p = subprocess.Popen([sys.executable, "-c", "pass"])
    p.wait()
    return p.pid


class LiveSessions(Env):
    run_cli = Cli.run_cli
    rows = Cli.rows

    def test_live_sessions_reads_markers(self) -> None:
        self.write_live("%d.json" % os.getpid(), {"pid": os.getpid(), "sessionId": A_ID, "status": "busy"})
        self.write_live("%d.json" % (os.getpid() + 1), {"pid": os.getpid(), "sessionId": B_ID})
        self.write_live("%d.json" % (os.getpid() + 2), {"pid": os.getpid(), "sessionId": C_ID, "status": 7})
        self.assertEqual(ai.SOURCES["claude"].live_sessions(), {A_ID: "busy", B_ID: "", C_ID: ""})

    def test_live_sessions_skips_dead_pid(self) -> None:
        pid = dead_pid()
        self.write_live("%d.json" % pid, {"pid": pid, "sessionId": A_ID, "status": "idle"})
        self.assertEqual(ai.SOURCES["claude"].live_sessions(), {})

    def test_live_sessions_skips_bad_files(self) -> None:
        pid = os.getpid()
        self.write_live("%d.json" % pid, "{not json")
        self.write_live("1.json", [1, 2])
        self.write_live("2.json", {"pid": "x", "sessionId": A_ID})
        self.write_live("3.json", {"pid": pid})
        self.write_live("4.json", {"pid": pid, "sessionId": 5})
        self.write_live("%d.abc123.key" % pid, {"pid": pid, "sessionId": B_ID})
        self.write_live("notes.json", {"pid": pid, "sessionId": C_ID})
        self.assertEqual(ai.SOURCES["claude"].live_sessions(), {})

    def test_live_sessions_missing_dir_and_codex(self) -> None:
        self.assertEqual(ai.SOURCES["claude"].live_sessions(), {})
        self.assertEqual(ai.SOURCES["codex"].live_sessions(), {})

    def test_codex_live_sessions(self) -> None:
        now = time.time()
        self.write_codex_daemon(os.getpid(), now - 100)
        self.write_codex_lock(X_ID + ".lock", now - 10)
        self.write_codex_lock(".coordination.lock", now)
        self.write_codex_lock("notes.txt", now)
        self.write_codex_lock(Y_ID + ".lock", now - 500)  # older than the daemon: stale
        self.assertEqual(ai.SOURCES["codex"].live_sessions(), {X_ID: ""})

    def test_codex_live_sessions_needs_live_daemon(self) -> None:
        self.write_codex_lock(X_ID + ".lock")
        src = ai.SOURCES["codex"]
        self.assertEqual(src.live_sessions(), {})  # no daemon.pid
        for raw in ("{not json", "[1]", '{"pid": "x"}', '{"pid": true}', "{}"):
            self.write_codex_daemon(0, raw=raw)
            self.assertEqual(src.live_sessions(), {}, raw)
        self.write_codex_daemon(dead_pid(), time.time() - 100)
        self.assertEqual(src.live_sessions(), {})

    def test_codex_live_sessions_missing_locks_dir(self) -> None:
        self.write_codex_daemon(os.getpid(), time.time())
        self.assertEqual(ai.SOURCES["codex"].live_sessions(), {})

    def test_codex_live_sessions_falls_back_to_pid_file_mtime(self) -> None:
        now = time.time()
        self.write_codex_daemon(os.getpid())  # no startSeconds
        daemon_file = os.path.join(self.codex, "app-server-daemon", "daemon.pid")
        os.utime(daemon_file, (now - 100, now - 100))
        self.write_codex_lock(X_ID + ".lock", now - 50)
        self.write_codex_lock(Y_ID + ".lock", now - 300)
        self.assertEqual(ai.SOURCES["codex"].live_sessions(), {X_ID: ""})

    def test_codex_load_and_list_open(self) -> None:
        self.write_codex_daemon(os.getpid(), time.time() - 100)
        self.write_codex_lock(X_ID + ".lock", time.time())
        ss = self.sessions()
        self.assertEqual([i for i, s in ss.items() if s.live], [X_ID])
        self.assertEqual(ss[X_ID].live, "open")
        rows = self.rows(self.run_cli("--list", "--open").stdout)
        self.assertEqual([r[2] for r in rows], [X_ID])

    def test_pid_alive(self) -> None:
        self.assertTrue(ai.pid_alive(os.getpid()))
        self.assertFalse(ai.pid_alive(dead_pid()))
        with mock.patch("os.kill", side_effect=PermissionError):
            self.assertTrue(ai.pid_alive(12345))
        self.assertFalse(ai.pid_alive(0))

    def test_load_sets_live_and_does_not_cache_it(self) -> None:
        self.write_live("%d.json" % os.getpid(), {"pid": os.getpid(), "sessionId": A_ID, "status": "busy"})
        self.write_live("1.json", {"pid": os.getpid(), "sessionId": B_ID})
        ss = self.sessions()
        self.assertEqual({i: s.live for i, s in ss.items() if s.live}, {A_ID: "busy", B_ID: "open"})
        with open(os.path.join(self.cache, "ai-sessions", "index.json"), "rb") as f:
            self.assertNotIn(b"live", f.read())
        os.remove(os.path.join(self.tmp, "sessions", "%d.json" % os.getpid()))
        self.assertEqual([i for i, s in self.sessions().items() if s.live], [B_ID])

    def test_filter_live_only(self) -> None:
        self.write_live("%d.json" % os.getpid(), {"pid": os.getpid(), "sessionId": A_ID})
        ss = list(self.sessions().values())
        flt = ai.SessionFilter(live_only=True)
        self.assertEqual([s.id for s in flt.select(ss)], [A_ID])
        self.assertEqual(flt.describe(), ["open"])
        self.assertEqual(len(ai.SessionFilter().select(ss)), 6)

    def test_list_open(self) -> None:
        self.write_live("%d.json" % os.getpid(), {"pid": os.getpid(), "sessionId": A_ID, "status": "idle"})
        rows = self.rows(self.run_cli("--list", "--open").stdout)
        self.assertEqual([r[2] for r in rows], [A_ID])
        self.assertEqual(len(rows[0]), 6)  # columns unchanged
        self.assertEqual(self.run_cli("--list", "--open", "--source", "codex").stdout, "")
        self.run_cli("--open", expect=2)

    def test_render_header_line(self) -> None:
        s = self.sessions()[A_ID]
        base = ai.render(s, [], 60, False)
        s.live = "busy"
        lines, start = ai.render(s, [], 60, False)
        self.assertEqual(start, base[1] + 1)
        self.assertIn(("Open:    in another terminal (busy)", "meta", ()), lines)
        s.live = "open"
        self.assertIn(("Open:    in another terminal", "meta", ()), ai.render(s, [], 60, False)[0])


class StarCli(Env):
    run_cli = Cli.run_cli
    rows = Cli.rows

    def test_star_prefix_and_unstar(self) -> None:
        out = self.run_cli("--star", "aaaaaaaa").stdout
        self.assertEqual(out, "starred claude %s My custom title\n" % A_ID)
        self.assertEqual(list(self.read_stars_file()), [A_ID])
        out = self.run_cli("--unstar", "aaaa").stdout
        self.assertEqual(out, "unstarred claude %s My custom title\n" % A_ID)
        self.assertEqual(self.read_stars_file(), {})

    def test_star_status(self) -> None:
        out = self.run_cli("--star-status", "aaaa").stdout
        self.assertEqual(out, "not starred claude %s My custom title\n" % A_ID)
        self.assertFalse(os.path.exists(self.stars_file()))  # reporting never writes
        self.run_cli("--star", "aaaa")
        out = self.run_cli("--star-status", "aaaa").stdout
        self.assertEqual(out, "starred claude %s My custom title\n" % A_ID)
        os.environ["CLAUDE_CODE_SESSION_ID"] = A_ID
        out = self.run_cli("--star-status").stdout
        self.assertEqual(out, "starred claude %s My custom title\n" % A_ID)
        os.environ.pop("CLAUDE_CODE_SESSION_ID")
        self.run_cli("--star-status", expect=2)
        self.run_cli("--star-status", "zzz", expect=1)
        self.run_cli("--star-status", "--star", expect=2)
        self.run_cli("--star-status", "--list", expect=2)

    def test_star_errors(self) -> None:
        p = self.run_cli("--star", "zzz", expect=1)
        self.assertIn("no session matches 'zzz'", p.stderr)
        self.run_cli("--star", "a", "--unstar", "b", expect=2)
        self.run_cli("--star", A_ID, "--list", expect=2)
        self.run_cli("--starred", expect=2)
        self.assertFalse(os.path.exists(self.stars_file()))

    def test_star_without_id_uses_environment(self) -> None:
        os.environ["CLAUDE_CODE_SESSION_ID"] = B_ID
        out = self.run_cli("--star").stdout
        self.assertTrue(out.startswith("starred claude %s " % B_ID), out)
        os.environ["CODEX_THREAD_ID"] = X_ID  # codex wins
        out = self.run_cli("--star").stdout
        self.assertEqual(out, "starred codex %s Quokka thread name\n" % X_ID)
        out = self.run_cli("--unstar", "--source", "claude").stdout  # only the claude variable
        self.assertTrue(out.startswith("unstarred claude %s " % B_ID), out)
        self.assertEqual(list(self.read_stars_file()), [X_ID])

    def test_star_unknown_environment_id_is_stored(self) -> None:
        os.environ["CODEX_THREAD_ID"] = "feedface-0000-4000-8000-000000000000"
        out = self.run_cli("--star").stdout
        self.assertEqual(out, "starred feedface-0000-4000-8000-000000000000\n")
        self.assertIn("feedface-0000-4000-8000-000000000000", self.read_stars_file())

    def test_star_without_id_or_environment(self) -> None:
        p = self.run_cli("--star", expect=2)
        self.assertIn("no session id given", p.stderr)
        self.assertFalse(os.path.exists(self.stars_file()))

    def test_star_write_failure_exits_1(self) -> None:
        os.makedirs(self.data)
        with open(os.path.join(self.data, "ai-sessions"), "w") as f:  # a file where the dir should be
            f.write("")
        p = self.run_cli("--star", A_ID, expect=1)
        self.assertIn("cannot save stars", p.stderr)

    def test_list_starred(self) -> None:
        self.run_cli("--star", A_ID)
        self.run_cli("--star", X_ID)
        rows = self.rows(self.run_cli("--list", "--starred").stdout)
        self.assertEqual([r[2] for r in rows], [X_ID, A_ID])
        self.assertEqual(len(rows[0]), 6)  # columns unchanged
        rows = self.rows(self.run_cli("--list", "--starred", "--source", "claude").stdout)
        self.assertEqual([r[2] for r in rows], [A_ID])


# ------------------------------------------------------------ units

class Units(unittest.TestCase):
    def test_parse_ts(self) -> None:
        base = ts_of("2025-03-01T10:00:00")
        p = ai.parse_ts
        self.assertEqual(p("2025-03-01T10:00:00Z"), base)
        self.assertEqual(p("2025-03-01 10:00:00"), base)
        self.assertAlmostEqual(p("2025-03-01T10:00:00.500Z"), base + 0.5)
        self.assertEqual(p("2025-03-01T10:00:00+02:00"), base - 7200)
        self.assertEqual(p("2025-03-01T10:00:00-0530"), base + 5.5 * 3600)
        self.assertEqual(p(1700000000), 1700000000.0)          # seconds
        self.assertEqual(p(1700000000000), 1700000000.0)       # milliseconds
        self.assertEqual(p(1700000000.5), 1700000000.5)
        for bad in ("garbage", "", None, [], {}, "2025-13-45T99:99:99Z"):
            self.assertIsNone(p(bad), bad)

    def test_stripe_color(self) -> None:
        sc = lambda n, env, bg=None: ai.Theme(bg, env)._stripe(n)
        self.assertEqual(sc(256, {}), 236)
        self.assertEqual(sc(256, {"COLORFGBG": "0;15"}), 255)
        self.assertEqual(sc(256, {"COLORFGBG": "0;default;7"}), 255)
        self.assertEqual(sc(256, {"COLORFGBG": "15;0"}), 236)
        self.assertIsNone(sc(8, {}))
        self.assertEqual(sc(256, {"AI_SESSIONS_STRIPE": "238"}), 238)
        self.assertEqual(sc(8, {"AI_SESSIONS_STRIPE": "7"}), 7)
        self.assertIsNone(sc(8, {"AI_SESSIONS_STRIPE": "238"}))
        self.assertIsNone(sc(256, {"AI_SESSIONS_STRIPE": "off"}))
        self.assertEqual(sc(256, {}, (255, 255, 255)), 255)
        self.assertEqual(sc(256, {}, (0, 0, 0)), 236)
        self.assertEqual(sc(256, {"COLORFGBG": "7;0"}, (255, 255, 255)), 255)
        self.assertIsNone(sc(256, {"AI_SESSIONS_STRIPE": "off"}, (255, 255, 255)))
        self.assertIsNone(sc(8, {}, (255, 255, 255)))

    def test_background_is_light(self) -> None:
        f = lambda env, bg=None: ai.Theme(bg, env)._is_light()
        self.assertFalse(f({}))
        self.assertTrue(f({}, (255, 255, 255)))
        self.assertFalse(f({}, (30, 30, 30)))
        self.assertTrue(f({"COLORFGBG": "0;15"}))
        self.assertTrue(f({"COLORFGBG": "0;default;7"}))
        self.assertFalse(f({"COLORFGBG": "15;0"}))
        self.assertFalse(f({"COLORFGBG": "0;15"}, (0, 0, 0)))  # real color beats COLORFGBG
        self.assertTrue(f({"COLORFGBG": "15;0"}, (250, 250, 250)))

    def test_pick_palette(self) -> None:
        pp = lambda n, env, bg=None: ai.Theme(bg, env)._palette(n)
        dark, light = ai.Theme.PALETTES["dark"], ai.Theme.PALETTES["light"]
        self.assertEqual(set(dark), set(light))
        self.assertIs(pp(256, {}), dark)
        self.assertIs(pp(256, {"COLORFGBG": "0;15"}), light)
        self.assertIs(pp(256, {}, (255, 255, 255)), light)
        self.assertIs(pp(256, {"COLORFGBG": "0;15"}, (0, 0, 0)), dark)
        self.assertIsNone(pp(256, {"AI_SESSIONS_THEME": "basic"}))
        self.assertIsNone(pp(256, {"AI_SESSIONS_THEME": " Basic "}))
        self.assertIsNone(pp(8, {}))
        self.assertIsNone(pp(88, {"AI_SESSIONS_THEME": "claude"}))
        self.assertIs(pp(256, {"AI_SESSIONS_THEME": "claude"}), dark)
        self.assertIs(pp(256, {"AI_SESSIONS_THEME": "bogus"}), dark)

    def test_transcript_glyphs(self) -> None:
        with mock.patch.object(ai.locale, "getpreferredencoding", return_value="UTF-8"):
            self.assertEqual(ai.transcript_glyphs(), ("\u23fa", "\u23bf"))
        with mock.patch.object(ai.locale, "getpreferredencoding", return_value="ANSI_X3.4-1968"):
            self.assertEqual(ai.transcript_glyphs(), ("*", "|"))

    def test_stripe_for_background(self) -> None:
        f = ai.Theme._stripe_for_background
        self.assertEqual(f((0, 0, 0)), 236)
        self.assertEqual(f((255, 255, 255)), 255)
        self.assertEqual(f((30, 30, 30)), 239)
        self.assertIn(f((253, 246, 227)), range(252, 256))

    def test_parse_osc11_reply(self) -> None:
        p = ai.Theme._parse_osc11_reply
        self.assertEqual(p("\x1b]11;rgb:ffff/ffff/ffff\x1b\\"), (255, 255, 255))
        self.assertEqual(p("\x1b]11;rgb:1e/1e/1e\x07"), (30, 30, 30))
        self.assertEqual(p("\x1b]11;rgb:0000/8080/ffff\x07\x1b[?62;22c"), (0, 128, 255))
        self.assertEqual(p("\x1b[?62;22c\x1b]11;rgb:1e/1e/1e\x07"), (30, 30, 30))
        self.assertEqual(p("\x1b]11;rgb:FFFF/AAAA/0000\x07"), (255, 170, 0))
        self.assertIsNone(p("\x1b[?62;22c"))
        self.assertIsNone(p("\x1b]11;rgb:zz/00/00\x07"))
        self.assertIsNone(p(""))

    def test_widths_clip_pad(self) -> None:
        self.assertEqual(char_width("a"), 1)
        self.assertEqual(char_width("漢"), 2)
        self.assertEqual(char_width("́"), 0)
        self.assertEqual(str_width("漢a"), 3)
        self.assertEqual(ai.clip("漢字abc", 3), "漢")
        self.assertEqual(ai.clip("漢字abc", 4), "漢字")
        self.assertEqual(ai.clip("abc", 0), "")
        self.assertEqual(ai.pad("漢", 4), "漢  ")
        self.assertEqual(ai.pad("abcdef", 3), "abc")
        self.assertEqual(str_width(ai.pad("漢字字", 5)), 5)

    def test_clean(self) -> None:
        self.assertEqual(ai.clean("a\tb\r\nc\x00d\x7fe"), "a    b\nc d e")

    def test_wrap(self) -> None:
        self.assertEqual(ai.wrap("aaa bbb ccc", 7), ["aaa bbb", "ccc"])
        long_word = ai.wrap("a" * 25, 10)
        self.assertEqual(long_word, ["a" * 10, "a" * 10, "a" * 5])
        wide = ai.wrap("漢" * 10, 10)
        self.assertEqual(wide, ["漢" * 5, "漢" * 5])
        self.assertEqual(ai.wrap("a\n\n\n\nb", 20), ["a", "", "b"])
        self.assertEqual(ai.wrap("\n\na\n\n", 20), ["a"])
        ind = ai.wrap("    hello world foo bar", 14)
        self.assertEqual(ind, ["    hello", "    world foo", "    bar"])
        self.assertTrue(all(str_width(x) <= 14 for x in ind))
        self.assertEqual(ai.wrap("", 20), [])

    def test_summarize_tool_and_content_text(self) -> None:
        # TOOL_KEYS order decides which argument is shown ("path" before "pattern")
        self.assertEqual(ai.Source._summarize_tool("Grep", {"pattern": "foo", "path": "/x"}), "Grep: /x")
        self.assertEqual(ai.Source._summarize_tool("Bash", {"command": "echo hi"}), "Bash: echo hi")
        self.assertEqual(ai.Source._summarize_tool("sh", '{"cmd": ["ls", "-l"]}'), "sh: ls -l")
        self.assertEqual(ai.Source._summarize_tool("raw", "just text\nsecond"), "raw: just text")
        self.assertEqual(ai.Source._summarize_tool(None, None), "tool")
        self.assertEqual(ai.Source._content_text("s"), "s")
        self.assertEqual(ai.Source._content_text([{"type": "text", "text": "a"}, "b", {"x": 1}]), "a\nb")
        self.assertEqual(ai.Source._content_text(None), "")

    def test_shell_quote(self) -> None:
        self.assertEqual(ai.shell_quote("abc-1/x.y"), "abc-1/x.y")
        self.assertEqual(ai.shell_quote("a b"), "'a b'")
        self.assertEqual(ai.shell_quote("it's"), "'it'\\''s'")
        self.assertEqual(ai.shell_quote(""), "''")

    def test_render_and_hit_lines(self) -> None:
        s = ai.Session({"source": "claude", "id": "i", "path": "p", "cwd": "/w/proj", "branch": "",
                        "title": "T", "first_ts": 0, "last_ts": 0, "n_user": 1, "n_asst": 1,
                        "blob": ""})
        msgs = [{"role": "user", "text": "hello world", "ts": None},
                {"role": "tool", "name": "Read", "text": "Read: /x", "ts": None},
                {"role": "result", "text": "\n".join("r%d" % i for i in range(9)), "ts": None},
                {"role": "assistant", "text": "bye", "ts": None}]
        if not isinstance(ai.SOURCES["claude"].parse, type(None)) and hasattr(ai, "Msg") and \
                not isinstance(getattr(ai, "Msg"), type(Dict)) and hasattr(ai.Msg, "_fields"):
            msgs = [ai.Msg(*[m.get(f) for f in ai.Msg._fields]) for m in msgs]  # type: ignore
        lines, start = ai.render(s, msgs, 40, True)
        texts = [t for t, _, _ in lines]
        self.assertEqual(texts[0], "T")
        self.assertTrue(start > 0 and texts[start - 1].startswith(ai.rule_chars()[0] * 3))
        elbow = ai.transcript_glyphs()[1]
        self.assertIn("    %s  r0" % elbow, texts)          # elbow on the first row only
        self.assertIn("       r5", texts)                    # later rows indented to match
        self.assertIn("       ... (3 more lines)", texts)    # 6 result lines shown
        self.assertNotIn("       r6", texts)
        self.assertEqual(texts.count("    %s  r0" % elbow), 1)
        self.assertFalse(any(elbow in t for t in texts if t.startswith("       ")))
        hidden = [t for t, _, _ in ai.render(s, msgs, 40, False)[0]]
        self.assertFalse(any(elbow in t for t in hidden))
        kinds = dict((t, k) for t, k, _ in lines)
        self.assertEqual(kinds["  hello world"], "prompt")  # your message body
        self.assertEqual(kinds["  bye"], "text")             # assistant body
        self.assertEqual(kinds["  %s Read: /x" % ai.transcript_glyphs()[0]], "tool")
        self.assertEqual(ai.hit_lines(lines, start, ["hello"]),
                         [texts.index("  hello world")])
        self.assertEqual(ai.hit_lines(lines, start, ["world"]),
                         [i for i in range(start, len(lines)) if "world" in lines[i][0]])
        self.assertEqual(ai.hit_lines(lines, start, []), [])
        # header lines (meta) are never hits
        self.assertEqual(ai.hit_lines(lines, start, ["claude code"]), [])


class MarkdownRendering(unittest.TestCase):
    """MarkdownRenderer.lines / _parse_inline / render for assistant replies."""

    def rows(self, text: str, width: int = 60) -> List[Any]:
        return ai.MarkdownRenderer.lines(text, width, "  ")

    def texts(self, text: str, width: int = 60) -> List[str]:
        return [t for t, _, _ in self.rows(text, width)]

    def spans_of(self, row: Any) -> List[Tuple[str, str]]:
        t, _, spans = row
        return [(t[a:b], style) for a, b, style in spans]

    def test_heading(self) -> None:
        rows = self.rows("intro\n## The *title*\nbody")
        self.assertEqual([(t, k) for t, k, _ in rows],
                         [("  intro", "text"), ("", "text"), ("  The title", "heading"),
                          ("  body", "text")])
        self.assertEqual(self.spans_of(rows[2]), [("title", "italic")])
        self.assertEqual(self.rows("# First")[0][:2], ("  First", "heading"))
        self.assertEqual(self.texts("#nospace"), ["  #nospace"])

    def test_inline_spans(self) -> None:
        row = self.rows("a **bold** b *it* c `co*de` d ***both***")[0]
        self.assertEqual(row[0], "  a bold b it c co*de d both")
        self.assertEqual(self.spans_of(row), [("bold", "bold"), ("it", "italic"),
                                              ("co*de", "code"), ("both", "bold"),
                                              ("both", "italic")])
        self.assertEqual(self.spans_of(self.rows("__b__ and _i_")[0]),
                         [("b", "bold"), ("i", "italic")])
        self.assertEqual(self.spans_of(self.rows("``a ` b``")[0]), [("a ` b", "code")])

    def test_literal_markers(self) -> None:
        for text in ("snake_case_name and file_path.py", "2 * 3 = 6", "a *b", "lone ** x",
                     "my_var_ and _x"):
            row = self.rows(text)[0]
            self.assertEqual(row[0], "  " + text)
            self.assertEqual(row[2], ())
        self.assertEqual(self.texts(r"\*not\* \_x\_ \` \[a\] \# \| \\"),
                         ["  *not* _x_ ` [a] # | \\"])
        self.assertEqual(self.rows(r"\*not\*")[0][2], ())

    def test_links(self) -> None:
        row = self.rows("see [docs](http://x.io/a) and [http://u](http://u) and <https://z.io>")[0]
        self.assertEqual(row[0], "  see docs (http://x.io/a) and http://u and https://z.io")
        self.assertEqual(self.spans_of(row), [("docs", "link"), (" (http://x.io/a)", "dim"),
                                              ("http://u", "link"), ("https://z.io", "link")])

    def test_fenced_code(self) -> None:
        text = "before\n```python\n  indented = **not bold**\n\nlong line " + "word " * 20 + \
               "\n```\nafter"
        rows = self.rows(text, 40)
        self.assertNotIn("```", "".join(t for t, _, _ in rows))
        code = [r for r in rows if r[1] == "code"]
        self.assertEqual(code[0][0], "    " + "  indented = **not bold**")
        self.assertEqual(code[0][2], ())
        self.assertTrue(all(ai.str_width(r[0]) <= 40 for r in rows))
        self.assertEqual(rows[0][0], "  before")
        self.assertEqual(rows[-1][:2], ("  after", "text"))
        # hard wrapped by characters, not words: the pieces re-join into the original
        joined = "".join(r[0][4:] for r in code[2:])
        self.assertEqual(joined, ("long line " + "word " * 20).rstrip())
        # a tilde fence, and an unclosed fence runs to the end
        rows = self.rows("~~~\nx\ny")
        self.assertEqual([(t, k) for t, k, _ in rows], [("    x", "code"), ("    y", "code")])

    def test_bullets_and_numbers(self) -> None:
        bullet = ai.markdown_glyphs()[0]
        rows = self.rows("- one two three four five six seven\n  - nested\n* star\n+ plus", 20)
        self.assertEqual([t for t, _, _ in rows],
                         ["  %s one two three" % bullet, "    four five six", "    seven",
                          "    %s nested" % bullet, "  %s star" % bullet, "  %s plus" % bullet])
        rows = self.rows("1. alpha beta gamma delta\n2) second\n10. ten", 18)
        self.assertEqual([t for t, _, _ in rows],
                         ["  1. alpha beta", "     gamma delta", "  2) second", "  10. ten"])
        self.assertEqual(self.spans_of(self.rows("- a **b**")[0]), [("b", "bold")])

    def test_quote_and_rule(self) -> None:
        bar = ai.markdown_glyphs()[1]
        rows = self.rows("> hello *there*\n> more\n\n---\n***\ntext", 20)
        self.assertEqual([(t, k) for t, k, _ in rows],
                         [("  %s hello there" % bar, "quote"), ("  %s more" % bar, "quote"),
                          ("", "text"), ("  " + ai.rule_chars()[0] * 18, "dim"),
                          ("  " + ai.rule_chars()[0] * 18, "dim"), ("  text", "text")])
        self.assertEqual(self.spans_of(rows[0]), [("there", "italic")])

    def table_rows(self, width: int) -> List[Any]:
        text = ("| Name | Qty | Note |\n|:--|--:|:-:|\n| apple | 3 | a fairly long **note** here |\n"
                "| \u65e5\u672c\u8a9e | 12 | ok |\n")
        return [r for r in self.rows(text, width) if r[1] == "table"]

    def test_table(self) -> None:
        h, v = ai.rule_chars()
        rows = self.table_rows(80)
        self.assertEqual(len(rows), 6)
        self.assertEqual(len(set(ai.str_width(r[0]) for r in rows)), 1)
        self.assertTrue(rows[0][0].startswith("  " + ("\u250c" if h == "\u2500" else "+")))
        self.assertIn("Name", rows[1][0])
        self.assertIn(("Name", "bold"), self.spans_of(rows[1]))
        self.assertNotIn("---", rows[2][0])
        self.assertIn("apple", rows[3][0])
        self.assertNotIn("**", rows[3][0])
        self.assertIn(("note", "bold"), self.spans_of(rows[3]))
        self.assertIn(v + "   3 " + v, rows[3][0])        # right aligned
        self.assertIn("  ok  ", rows[4][0])                # centered
        for r in rows[1:3] + rows[3:]:
            self.assertTrue(any(s == "dim" for _, s in self.spans_of(r)))

    def test_table_narrow_wraps_cells(self) -> None:
        wide = self.table_rows(80)
        narrow = self.table_rows(32)
        self.assertGreater(len(narrow), len(wide))
        self.assertEqual(len(set(ai.str_width(r[0]) for r in narrow)), 1)
        self.assertLessEqual(ai.str_width(narrow[0][0]), 32)
        body = " ".join(r[0] for r in narrow)
        for word in ("fairly", "long", "here", "apple"):
            self.assertIn(word, body)
        # spans stay on the right characters after wrapping inside cells
        for r in narrow:
            for frag, style in self.spans_of(r):
                if style == "bold":
                    self.assertIn(frag.strip(), ("Name", "Qty", "Note", "note"))

    def test_table_needs_separator(self) -> None:
        self.assertEqual(self.texts("a | b\nc | d"), ["  a | b", "  c | d"])

    def test_wrapping_keeps_spans(self) -> None:
        rows = self.rows("alpha **bold words here** omega", 18)
        self.assertEqual([t for t, _, _ in rows], ["  alpha bold words", "  here omega"])
        self.assertEqual(self.spans_of(rows[0]), [("bold words", "bold")])
        self.assertEqual(self.spans_of(rows[1]), [("here", "bold")])
        rows = self.rows("x `a_very_long_inline_code_span` y", 14)
        for r in rows:
            self.assertLessEqual(ai.str_width(r[0]), 14)
        self.assertEqual("".join(f for r in rows for f, st in self.spans_of(r) if st == "code"),
                         "a_very_long_inline_code_span")

    def test_wide_chars(self) -> None:
        rows = self.rows("\u65e5\u672c\u8a9e\u306e\u30c6\u30ad\u30b9\u30c8 **\u592a\u5b57\u3067\u3059** end", 12)
        for r in rows:
            self.assertLessEqual(ai.str_width(r[0]), 12)
        flat = "".join(t[2:] for t, _, _ in rows).replace(" ", "")
        self.assertEqual(flat, "\u65e5\u672c\u8a9e\u306e\u30c6\u30ad\u30b9\u30c8\u592a\u5b57\u3067\u3059end")
        self.assertEqual("".join(f for r in rows for f, st in self.spans_of(r) if st == "bold"),
                         "\u592a\u5b57\u3067\u3059")

    def test_blank_runs_collapse(self) -> None:
        self.assertEqual(self.texts("\n\na\n\n\n\nb\n\n"), ["  a", "", "  b"])
        self.assertEqual(self.rows(""), [])

    def test_render_uses_markdown_for_assistant_only(self) -> None:
        s = ai.Session({"source": "claude", "id": "i", "path": "p", "cwd": "/w", "branch": "",
                        "title": "T", "first_ts": 0, "last_ts": 0, "n_user": 1, "n_asst": 1,
                        "blob": ""})
        msgs = [{"role": "user", "text": "# keep **raw**", "ts": None},
                {"role": "assistant", "text": "# Head\nsome **bold**", "ts": None}]
        lines, start = ai.render(s, msgs, 40, False)
        body = lines[start:]
        by_text = dict((t, (k, sp)) for t, k, sp in body)
        self.assertEqual(by_text["  # keep **raw**"], ("prompt", ()))
        self.assertEqual(by_text["  Head"], ("heading", ()))
        self.assertEqual(by_text["  some bold"], ("text", ((7, 11, "bold"),)))
        hits = ai.hit_lines(lines, start, ["head"])
        self.assertEqual([lines[i][0] for i in hits], ["  Head"])
        shown = ai.hit_lines(ai.MarkdownRenderer.lines("```\ncode here\n```", 40, "  "), 0, ["code"])
        self.assertEqual(shown, [0])


class ResumeArgv(Env):
    def test_defaults(self) -> None:
        self.assertEqual(ai.SOURCES["claude"].resume_argv("S1"), (["claude", "--resume", "S1"], None))
        self.assertEqual(ai.SOURCES["codex"].resume_argv("S1"), (["codex", "resume", "S1"], None))

    def test_id_substitution(self) -> None:
        os.environ["AI_SESSIONS_CODEX_CMD"] = "codex resume {id} --yolo"
        self.assertEqual(ai.SOURCES["codex"].resume_argv("S1")[0], ["codex", "resume", "S1", "--yolo"])

    def test_args_appended(self) -> None:
        os.environ["AI_SESSIONS_CLAUDE_CMD"] = "claude --model opus"
        self.assertEqual(ai.SOURCES["claude"].resume_argv("S1")[0],
                         ["claude", "--model", "opus", "--resume", "S1"])

    def test_cli_override_beats_env(self) -> None:
        os.environ["AI_SESSIONS_CLAUDE_CMD"] = "fromenv"
        ai.SOURCES["claude"].cmd_override = "fromcli {id}"
        self.assertEqual(ai.SOURCES["claude"].resume_argv("S1")[0], ["fromcli", "S1"])
        self.assertEqual(ai.SOURCES["codex"].resume_argv("S1")[0], ["codex", "resume", "S1"])

    def test_bad_and_empty_templates_warn(self) -> None:
        os.environ["AI_SESSIONS_CLAUDE_CMD"] = 'claude "unterminated'
        argv, warn = ai.SOURCES["claude"].resume_argv("S1")
        self.assertEqual(argv, ["claude", "--resume", "S1"])
        self.assertIn("bad claude command", warn or "")
        os.environ["AI_SESSIONS_CLAUDE_CMD"] = "  "
        argv, warn = ai.SOURCES["claude"].resume_argv("S1")
        self.assertEqual(argv, ["claude", "--resume", "S1"])
        self.assertIn("empty claude command", warn or "")

    def test_session_resume_cmd(self) -> None:
        s = self.sessions()[A_ID]
        self.assertEqual(s.resume_cmd(), "cd /work/alpha && claude --resume " + A_ID)
        s2 = self.sessions()[X_ID]
        self.assertEqual(s2.resume_cmd(), "cd /work/codex-proj && codex resume " + X_ID)

    def sessions(self) -> Dict[str, Any]:
        return {s.id: s for s in ai.INDEX.load()}


# ------------------------------------------------------------ TUI

class KeysExhausted(Exception):
    pass


Key = Union[str, int]


class FakeScr(object):
    """Just enough of a curses window to drive App without a terminal."""

    def __init__(self, keys: List[Key], h: int = 30, w: int = 120) -> None:
        self.h, self.w = h, w
        self.keys = list(keys)
        self.frames = []  # type: List[str]
        self.erase()

    def getmaxyx(self) -> Any:
        return self.h, self.w

    def erase(self) -> None:
        self.cells = [[" "] * self.w for _ in range(self.h)]

    def keypad(self, flag: bool) -> None:
        pass

    def _put(self, y: int, x: int, s: str) -> None:
        if not (0 <= y < self.h) or x < 0:
            raise curses.error("out of range")
        for c in s:
            if x >= self.w:
                raise curses.error("out of range")
            self.cells[y][x] = c
            wd = char_width(c)
            if wd == 2 and x + 1 < self.w:
                self.cells[y][x + 1] = ""
            x += max(wd, 1)

    def addstr(self, y: int, x: int, s: str, attr: int = 0) -> None:
        # Like real curses, writing through the bottom-right cell raises.
        self._put(y, x, s)
        if y == self.h - 1 and x + str_width(s) >= self.w:
            raise curses.error("bottom-right")

    def addch(self, y: int, x: int, c: str, attr: int = 0) -> None:
        self._put(y, x, c)
        if y == self.h - 1 and x == self.w - 1:
            raise curses.error("bottom-right")

    def refresh(self) -> None:
        self.frames.append(self.screen())

    def screen(self) -> str:
        return "\n".join("".join(r).rstrip() for r in self.cells)

    def get_wch(self) -> Key:
        if not self.keys:
            raise KeysExhausted()
        return self.keys.pop(0)

    def any_frame(self, needle: str) -> bool:
        return any(needle in f for f in self.frames)


class Tui(Env):
    def make(self, keys: List[Key], query: str = "", source: str = "all",
             h: int = 30, w: int = 120) -> Any:
        self.scr = FakeScr(keys, h, w)
        return ai.App(self.scr, list(ai.INDEX.load()), query, source)

    def run_keys(self, keys: List[Key], **kw: Any) -> Any:
        app = self.make(keys, **kw)
        app.run()
        self.assertEqual(self.scr.keys, [], "unconsumed keys")
        return app

    def test_text_draws_spans_and_highlight(self) -> None:
        app = self.make([])
        drawn = []  # type: List[Tuple[int, str, int]]
        app.screen.put = lambda y, x, s, attr=0: drawn.append((x, s, attr))  # type: ignore
        app.screen.attrs.update({"bold": 1, "code": 2, "hl": 8})
        app.screen.text(0, 5, "ab cd ef", 20, 0, re.compile("ef"), ((0, 2, "bold"), (3, 5, "code")))
        self.assertEqual(drawn, [(5, "ab", 1), (7, " ", 0), (8, "cd", 2), (10, " ", 0),
                                 (11, "ef", 8)])
        del drawn[:]
        app.screen.text(0, 0, "abcdef", 3, 0, None, ((1, 99, "bold"),))   # spans beyond the clip are cut
        self.assertEqual(drawn, [(0, "a", 0), (1, "bc", 1)])

    def test_viewer_shows_markdown(self) -> None:
        app = self.make(["\n", "q", "q"], query="")
        # drive the real renderer for an assistant reply through draw_line
        lines = ai.MarkdownRenderer.lines("# Head\n**b** `c`", 40, "  ")
        for i, (t, kind, spans) in enumerate(lines):
            app.screen.draw_line(i, 0, t, 40, kind, None, spans)
        self.assertIn("  Head", self.scr.screen())
        self.assertIn("  b c", self.scr.screen())

    def test_init_colors_without_terminal(self) -> None:
        app = self.make([])
        self.assertIn("hl", app.screen.attrs)  # swallowed curses.error

    def colored_attrs(self, ncolors: int, env: Dict[str, str]) -> Dict[str, int]:
        """_init_colors on a fake color terminal; returns app.screen.attrs (color_pair(n) is n << 8)."""
        app = self.make([])
        pairs: Dict[int, Any] = {}
        with mock.patch.object(curses, "has_colors", return_value=True), \
                mock.patch.object(curses, "start_color"), \
                mock.patch.object(curses, "use_default_colors"), \
                mock.patch.object(curses, "curs_set"), \
                mock.patch.object(curses, "COLORS", ncolors, create=True), \
                mock.patch.object(curses, "COLOR_PAIRS", 256, create=True), \
                mock.patch.object(curses, "init_pair", side_effect=lambda n, f, b: pairs.update({n: (f, b)})), \
                mock.patch.object(curses, "color_pair", side_effect=lambda n: n << 8), \
                mock.patch.dict(os.environ, env):
            app.background = None
            app._init_colors()
        self.pairs = pairs
        return app.screen.attrs

    def test_init_colors_claude_theme(self) -> None:
        a = self.colored_attrs(256, {"AI_SESSIONS_THEME": "claude", "COLORFGBG": "15;0"})
        pal = ai.Theme.PALETTES["dark"]
        self.assertEqual(self.pairs[a["prompt"] >> 8], (-1, pal["prompt_bg"]))
        self.assertEqual(self.pairs[a["sel"] >> 8 & 0xff], (pal["select_fg"], pal["select_bg"]))
        self.assertEqual(self.pairs[a["sel_cc"] >> 8 & 0xff], (pal["brand"], pal["select_bg"]))
        self.assertEqual(self.pairs[a["tool"] >> 8], (pal["tool"], -1))
        self.assertFalse(a["dim"] & curses.A_DIM)
        self.assertFalse(a["sel"] & curses.A_REVERSE)
        self.assertLessEqual(max(self.pairs), 256)

    def test_init_colors_basic_theme(self) -> None:
        for env, ncolors in (({"AI_SESSIONS_THEME": "basic"}, 256), ({}, 8)):
            a = self.colored_attrs(ncolors, env)
            self.assertNotIn("prompt", a)
            self.assertEqual(a["sel"], curses.A_REVERSE)
            self.assertEqual(a["sel_cc"], a["cc"] | curses.A_REVERSE)
            self.assertEqual(self.pairs[a["cc"] >> 8 & 0xff], (curses.COLOR_GREEN, -1))
            self.assertTrue(a["sel_dim"] & curses.A_REVERSE and a["dim"] == curses.A_DIM)

    def test_initial_view_and_draw(self) -> None:
        app = self.make(["q"])
        app.run()
        self.assertEqual([s.id for s in app._view], [D_ID, Y_ID, C_ID, X_ID, B_ID, A_ID])
        scr = self.scr.frames[0]
        self.assertIn("ai-sessions  6/6 sessions  filter: none  sort: last activity", scr)
        self.assertIn("First prompt becomes the title", scr)
        self.assertIn("2025-03-04 08:01", scr)
        self.assertIn("CC", scr)
        self.assertIn("CX", scr)
        self.assertIn(ai.rule_chars()[1], scr)  # side-by-side separator at 120 cols
        self.assertIn("Claude Code   " + D_ID, scr)  # preview pane

    def test_move_keys(self) -> None:
        app = self.run_keys(["j", "j", "q"])
        self.assertEqual(app._current().id, C_ID)
        app = self.run_keys(["j", "j", "j", "k", "q"])
        self.assertEqual(app._current().id, C_ID)
        app = self.run_keys([curses.KEY_DOWN, curses.KEY_UP, curses.KEY_UP, "q"])
        self.assertEqual(app._current().id, D_ID)
        app = self.run_keys(["G", "q"])
        self.assertEqual(app._current().id, A_ID)
        app = self.run_keys([curses.KEY_END, "g", "q"])
        self.assertEqual(app._current().id, D_ID)
        app = self.run_keys([curses.KEY_NPAGE, "q"])
        self.assertEqual(app._current().id, A_ID)  # page larger than the list
        app = self.run_keys([curses.KEY_NPAGE, curses.KEY_PPAGE, "q"])
        self.assertEqual(app._current().id, D_ID)

    def test_resize_ignored(self) -> None:
        app = self.run_keys([curses.KEY_RESIZE, "j", "q"])
        self.assertEqual(app._current().id, Y_ID)

    def test_key_names(self) -> None:
        app = self.make([curses.KEY_UP, curses.KEY_BACKSPACE, "\n", "\x1b", "\t", "\x15", "x", 99999])
        self.assertEqual([app.screen.key() for _ in range(8)],
                         ["UP", "BS", "ENTER", "ESC", "TAB", "CU", "x", "UNKNOWN"])

    def test_click_moves_selection_without_opening(self) -> None:
        # Side-by-side at 120x30: list rows start at screen row 1, columns 0-53.
        app = self.make([curses.KEY_MOUSE, curses.KEY_MOUSE, curses.KEY_MOUSE, "q"])
        events = [(5, 3, curses.BUTTON1_PRESSED),    # third row -> C_ID
                  (80, 1, curses.BUTTON1_PRESSED),   # preview pane: ignored
                  (5, 20, curses.BUTTON1_PRESSED)]   # below the last session: ignored
        app._mouse_event = lambda: events.pop(0)
        app.run()
        self.assertEqual(self.scr.keys, [])
        self.assertEqual(app._current().id, C_ID)
        self.assertFalse(self.scr.any_frame("Press any key."))
        self.assertIsNone(app.resume)

    def test_click_respects_scroll_offset(self) -> None:
        # 80x8 stacked: the list shows 3 rows; after G it is scrolled to the last three.
        app = self.make(["G", curses.KEY_MOUSE, "q"], h=8, w=80)
        app._mouse_event = lambda: (2, 1, curses.BUTTON1_PRESSED)
        app.run()
        self.assertEqual(app._top, 3)
        self.assertEqual(app._current().id, app._view[3].id)

    def test_unknown_special_key_is_ignored(self) -> None:
        # Regression: unmapped keys (e.g. F1) used to be named "?" and opened help.
        app = self.run_keys([curses.KEY_F1, "j", "q"])
        self.assertFalse(self.scr.any_frame("Press any key."))
        self.assertEqual(app._current().id, Y_ID)
        buf, ok = self.make([curses.KEY_F1, "a", "\n"]).screen.prompt("/", "")
        self.assertEqual((buf, ok), ("a", True))

    def test_filter_enter_and_esc(self) -> None:
        app = self.run_keys(["/"] + list("quokka") + ["\n", "q"])
        self.assertEqual(app.filter.query, "quokka")
        self.assertEqual([s.id for s in app._view], [X_ID])
        self.assertTrue(self.scr.any_frame("filter: /quokka"))
        app = self.run_keys(["/"] + list("quokka") + ["\n", "\x1b", "q"])
        self.assertEqual(app.filter.query, "")
        self.assertEqual(len(app._view), 6)

    def test_filter_live_and_edit_keys(self) -> None:
        app = self.make(["/", "w", "a", "l", "x", "\x7f", "r", "\n", "q"])
        app.run()
        self.assertEqual(app.filter.query, "walr")
        self.assertEqual([s.id for s in app._view], [Y_ID])
        app = self.run_keys(["/", "z", "z", "\x15", "b", "r", "a", "v", "o", "\n", "q"])
        self.assertEqual(app.filter.query, "bravo")
        self.assertEqual([s.id for s in app._view], [B_ID])

    def test_filter_cancel_with_esc_clears(self) -> None:
        app = self.run_keys(["/"] + list("beta") + ["\x1b", "q"])
        self.assertEqual(app.filter.query, "")
        self.assertEqual(len(app._view), 6)

    def test_filter_terms_anded(self) -> None:
        app = self.run_keys(["/"] + list("beta charlie") + ["\n", "q"])
        self.assertEqual([s.id for s in app._view], [C_ID])

    def test_tab_cycles_source(self) -> None:
        app = self.run_keys(["\t", "q"])
        self.assertEqual((app.filter.source, len(app._view)), ("claude", 4))
        app = self.run_keys(["\t", "\t", "q"])
        self.assertEqual((app.filter.source, len(app._view)), ("codex", 2))
        app = self.run_keys(["\t", "\t", "\t", "q"])
        self.assertEqual((app.filter.source, len(app._view)), ("all", 6))
        self.assertTrue(self.scr.any_frame("filter: none"))

    def test_project_toggle(self) -> None:
        app = self.run_keys(["p", "q"])
        self.assertEqual(app.filter.project, "/work/beta")
        self.assertEqual([s.id for s in app._view], [D_ID, C_ID])
        self.assertTrue(self.scr.any_frame("project=beta"))
        app = self.run_keys(["p", "p", "q"])
        self.assertIsNone(app.filter.project)
        self.assertEqual(len(app._view), 6)

    def test_sort_toggle_keeps_selection(self) -> None:
        app = self.run_keys(["j", "j", "j", "s", "q"])
        self.assertEqual(app.filter.sort, "start")
        self.assertEqual(app._current().id, X_ID)  # selection follows the session
        self.assertTrue(self.scr.any_frame("sort: start time"))
        app = self.run_keys(["s", "s", "q"])
        self.assertEqual(app.filter.sort, "last")

    def test_toggles_show_in_header_and_status(self) -> None:
        app = self.run_keys(["t", "u", "q"])
        self.assertTrue(app.show_results and app.mine_only)
        self.assertTrue(self.scr.any_frame("tool results shown"))
        self.assertTrue(self.scr.any_frame("showing only your input"))
        self.assertTrue(self.scr.any_frame("[results]"))
        self.assertTrue(self.scr.any_frame("[mine]"))

    def test_resume(self) -> None:
        with mock.patch("os.path.isdir", return_value=True):
            app = self.run_keys(["j", "r"])
        self.assertEqual(app.resume.id, Y_ID)
        self.assertIsNone(app.resume_override)

    def test_resume_missing_cwd(self) -> None:
        app = self.run_keys(["r", "q"])
        self.assertIsNone(app.resume)
        self.assertTrue(self.scr.any_frame("cwd no longer exists: /work/beta"))

    def test_edit_resume(self) -> None:
        with mock.patch("os.path.isdir", return_value=True):
            app = self.run_keys(["e", "\n"])
            self.assertEqual(app.resume.id, D_ID)
            self.assertEqual(app.resume_override, ["claude", "--resume", D_ID])
            app = self.run_keys(["e", "\x15"] + list("mycmd --x {id}") + ["\n"])
            self.assertEqual(app.resume_override, ["mycmd", "--x", "{id}"])
        self.assertTrue(self.scr.any_frame("resume: mycmd --x {id}"))

    def test_edit_resume_cancel_and_bad_quote(self) -> None:
        with mock.patch("os.path.isdir", return_value=True):
            app = self.run_keys(["e", "\x1b", "q"])
            self.assertIsNone(app.resume)
            self.assertTrue(self.scr.any_frame("resume cancelled"))
            # a bad shlex line re-prompts with the text kept; then fix it
            app = self.run_keys(["e", "\x15", '"', "\n", "\x15", "x", "\n"])
            self.assertEqual(app.resume_override, ["x"])
            self.assertTrue(self.scr.any_frame("bad command"))
            # empty line cancels
            app = self.run_keys(["e", "\x15", "\n", "q"])
            self.assertIsNone(app.resume)

    def test_edit_missing_cwd(self) -> None:
        app = self.run_keys(["e", "q"])
        self.assertTrue(self.scr.any_frame("cwd no longer exists"))
        self.assertIsNone(app.resume)

    def test_copy(self) -> None:
        with mock.patch.object(ai, "copy_clipboard", return_value="fakeclip") as cc:
            self.run_keys(["y", "q"])
        cc.assert_called_once_with("cd /work/beta && claude --resume " + D_ID)
        self.assertTrue(self.scr.any_frame("copied via fakeclip"))
        with mock.patch.object(ai, "copy_clipboard", return_value=None):
            self.run_keys(["y", "q"])
        self.assertTrue(self.scr.any_frame("no clipboard tool found"))

    def test_rescan(self) -> None:
        app = self.make(["R", "q"])
        os.remove(self.fx("claude", "-work-beta", D_ID + ".jsonl"))
        app.run()
        self.assertEqual(len(app._view), 5)
        self.assertTrue(self.scr.any_frame("rescanned: 5 sessions"))

    def test_help(self) -> None:
        self.run_keys(["?", "x", "q"])
        self.assertTrue(self.scr.any_frame("ai-sessions - browse Claude Code and Codex transcripts"))
        self.assertTrue(self.scr.any_frame("Press any key to close."))
        self.assertTrue(self.scr.any_frame("Session list"))

    def test_help_scrolls_when_short(self) -> None:
        # On a short screen j scrolls the help instead of closing it; x then closes it.
        app = self.make(["?", "j", "x", "q"], h=12)
        app.run()
        self.assertTrue(self.scr.any_frame("j/k scroll"))
        helps = [f for f in self.scr.frames if "Press any key to close." in f]
        self.assertEqual(len(helps), 2)                 # before and after one j
        self.assertIn(ai.HELP_TITLE, helps[0])
        self.assertNotIn(ai.HELP_TITLE, helps[1])       # scrolled past the title

    def test_preview_scroll(self) -> None:
        # With a query the preview starts scrolled to the first hit (here: near the end),
        # so K scrolls up and J scrolls back down.
        app = self.make(["K", "q"], query="zebra", h=12)
        app.run()
        self.assertNotEqual(self.scr.frames[0], self.scr.frames[1])
        app = self.make(["K", "J", "q"], query="zebra", h=12)
        app.run()
        self.assertEqual(self.scr.frames[0], self.scr.frames[2])

    def test_viewer_open_and_back(self) -> None:
        app = self.run_keys(["\n", "q", "q"])
        self.assertTrue(self.scr.any_frame("q back"))
        app = self.run_keys(["v", "\x1b", "q"])
        self.assertTrue(self.scr.any_frame("q back"))

    def test_viewer_toggles_persist(self) -> None:
        app = self.run_keys(["\n", "t", "u", "q", "q"])
        self.assertTrue(app.show_results)
        self.assertTrue(app.mine_only)

    def test_viewer_scroll_keys(self) -> None:
        self.run_keys(["\n", "j", "k", " ", "b", "G", "g", curses.KEY_NPAGE, curses.KEY_PPAGE,
                       "q", "q"])
        self.run_keys(["\n"] + ["j"] * 30 + ["q", "q"], query="zebra")

    def test_viewer_search_and_hit_navigation(self) -> None:
        # "the" appears on three body lines of the alpha transcript
        self.run_keys(["\n", "/", "\x15"] + list("the") + ["\n", "n", "N", "N", "q", "q"],
                      query="zebra")
        frames = self.scr.frames
        want = ["hit 1/3", "hit 2/3", "hit 1/3", "hit 3/3"]  # after search, n, N, N (wraps)
        seen = [next(m for m in re.findall(r"hit \d/3", f) ) for f in frames
                if re.search(r"hit \d/3", f)]
        # collapse consecutive repeats (prompt redraws) and compare
        dedup = [x for i, x in enumerate(seen) if i == 0 or seen[i - 1] != x]
        self.assertEqual(dedup[:4], want)

    def test_viewer_initial_query_hits_and_no_hits(self) -> None:
        self.run_keys(["\n", "q", "q"], query="zebra")
        self.assertTrue(self.scr.any_frame("hit 1/1"))
        self.run_keys(["\n", "/", "\x15"] + list("nothingmatches") + ["\n", "q", "q"], query="zebra")
        self.assertTrue(self.scr.any_frame("no hits"))

    def test_viewer_search_cancel_keeps_query(self) -> None:
        self.run_keys(["\n", "/", "x", "\x1b", "q", "q"], query="zebra")
        self.assertTrue(self.scr.any_frame("hit 1/1"))
        self.assertFalse(self.scr.any_frame("no hits"))

    def test_viewer_resume(self) -> None:
        with mock.patch("os.path.isdir", return_value=True):
            app = self.run_keys(["j", "\n", "r"])
        self.assertEqual(app.resume.id, Y_ID)
        self.assertIsNone(app.resume_override)

    def test_viewer_resume_missing_cwd(self) -> None:
        app = self.run_keys(["\n", "r", "e", "q", "q"])
        self.assertIsNone(app.resume)
        self.assertTrue(self.scr.any_frame("cwd no longer exists: /work/beta"))

    def test_viewer_edit_resume(self) -> None:
        with mock.patch("os.path.isdir", return_value=True):
            app = self.run_keys(["\n", "e", "\x15"] + list("mycmd {id}") + ["\n"])
            self.assertEqual(app.resume.id, D_ID)
            self.assertEqual(app.resume_override, ["mycmd", "{id}"])
            self.assertTrue(self.scr.any_frame("resume: mycmd {id}"))
            app = self.run_keys(["\n", "e", "\x1b", "q", "q"])
            self.assertIsNone(app.resume)
            self.assertTrue(self.scr.any_frame("resume cancelled"))

    def test_viewer_copy(self) -> None:
        with mock.patch.object(ai, "copy_clipboard", return_value="fakeclip") as cc:
            self.run_keys(["\n", "y", "q", "q"])
        cc.assert_called_once_with("cd /work/beta && claude --resume " + D_ID)
        self.assertTrue(self.scr.any_frame("copied via fakeclip"))
        with mock.patch.object(ai, "copy_clipboard", return_value=None):
            self.run_keys(["\n", "y", "q", "q"])
        self.assertTrue(self.scr.any_frame("no clipboard tool found"))

    def test_viewer_help(self) -> None:
        app = self.run_keys(["\n", "?", "x", "q", "q"])
        self.assertTrue(self.scr.any_frame("Press any key to close."))
        self.assertIsNone(app.resume)

    def test_viewer_shows_results_when_toggled(self) -> None:
        self.run_keys(["\n", "t", "q", "q"], query="zebra")
        self.assertTrue(self.scr.any_frame(ai.transcript_glyphs()[1] + "  line one"))

    def test_narrow_and_wide_layouts(self) -> None:
        app = self.run_keys(["j", "q"], w=80)
        frame = self.scr.frames[0]
        self.assertIn(ai.rule_chars()[0] * 20, frame)   # horizontal separator, stacked layout
        self.assertIn("ai-sessions", frame)
        self.run_keys(["j", "q"], w=99)
        self.run_keys(["j", "q"], w=100)
        self.assertIn(ai.rule_chars()[1], self.scr.frames[0])
        self.run_keys(["j", "\n", "q", "q"], w=60, h=14)

    def test_split_toggle(self) -> None:
        hz, vt = ai.rule_chars()
        app = self.run_keys(["l", "q"], w=80)  # auto-stacked at 80 cols -> list only
        self.assertEqual(app._split, "list")
        self.assertNotIn(vt, self.scr.frames[-1])
        self.assertNotIn(hz * 20, self.scr.frames[-1])
        self.assertTrue(self.scr.any_frame("layout: list only"))
        app = self.run_keys(["l", "l", "q"], w=80)  # list only -> side
        self.assertEqual(app._split, "side")
        self.assertIn(vt, self.scr.frames[-1])
        self.assertTrue(self.scr.any_frame("layout: list beside preview"))
        app = self.run_keys(["l", "q"], w=120)  # auto side at 120 cols -> stacked
        self.assertEqual(app._split, "stack")
        self.assertIn(hz * 20, self.scr.frames[-1])
        self.assertNotIn(vt, self.scr.frames[-1])
        app = self.run_keys(["l", "l", "l", "q"], w=120)  # full cycle back to side
        self.assertEqual(app._split, "side")

    def test_star_key_toggles_and_persists(self) -> None:
        app = self.run_keys(["*", "j", "*", "*", "q"])
        self.assertEqual(sorted(ai.STARS.read()), [D_ID])
        self.assertTrue(app._view[0].starred)
        self.assertFalse(app._view[1].starred)
        self.assertTrue(self.scr.any_frame(" starred: First prompt becomes the title"))
        self.assertTrue(self.scr.any_frame(" unstarred: Second codex prompt about walruses"))
        row = [ln for ln in self.scr.frames[1].splitlines() if "2025-03-04 08:01" in ln][0]
        self.assertIn("2025-03-04 08:01 *  CC", row)

    def test_live_marker_and_o_key(self) -> None:
        self.write_live("%d.json" % os.getpid(), {"pid": os.getpid(), "sessionId": D_ID, "status": "busy"})
        app = self.run_keys(["o", "o", "q"])
        mark = ai.live_marker()
        row = [ln for ln in self.scr.frames[0].splitlines() if "2025-03-04 08:01" in ln][0]
        self.assertIn("2025-03-04 08:01  %s CC" % mark, row)
        self.assertIn("Open:    in another terminal (busy)", self.scr.frames[0])
        self.assertTrue(self.scr.any_frame(" showing only open sessions"))
        self.assertTrue(self.scr.any_frame("filter: open"))
        self.assertTrue(self.scr.any_frame(" showing all sessions"))
        self.assertEqual(len(app._view), 6)
        app = self.run_keys(["o", "q"])
        self.assertEqual([s.id for s in app._view], [D_ID])

    def test_live_marker_with_star(self) -> None:
        ai.STARS.set(D_ID, True)
        self.write_live("%d.json" % os.getpid(), {"pid": os.getpid(), "sessionId": D_ID})
        self.run_keys(["q"])
        self.assertIn("2025-03-04 08:01 *%s CC" % ai.live_marker(), self.scr.frames[0])

    def test_live_attrs_in_themes(self) -> None:
        a = self.colored_attrs(256, {"AI_SESSIONS_THEME": "claude", "COLORFGBG": "15;0"})
        for prefix in ("", "stripe_", "sel_"):
            self.assertIn(prefix + "live", a)
        self.assertIn((ai.Theme.PALETTES["dark"]["live"], -1), self.pairs.values())
        a = self.colored_attrs(8, {"AI_SESSIONS_THEME": "basic"})
        self.assertIn((curses.COLOR_GREEN, -1), self.pairs.values())
        self.assertIn("sel_live", a)

    def test_resume_live_asks_first(self) -> None:
        self.write_live("%d.json" % os.getpid(), {"pid": os.getpid(), "sessionId": D_ID})
        with mock.patch("os.path.isdir", return_value=True):
            app = self.run_keys(["r", "\n", "q"])           # Enter alone declines
            self.assertIsNone(app.resume)
            self.assertTrue(self.scr.any_frame("session is open in another terminal; resume anyway? (y/N)"))
            self.assertTrue(self.scr.any_frame(" resume cancelled"))
            app = self.run_keys(["r", "n", "\n", "q"])
            self.assertIsNone(app.resume)
            app = self.run_keys(["r", "\x1b", "q"])
            self.assertIsNone(app.resume)
            app = self.run_keys(["r", "y", "\n"])
            self.assertEqual(app.resume.id, D_ID)
            app = self.run_keys(["e", "Y", "\n", "\n"])
            self.assertEqual(app.resume.id, D_ID)
            # a session that is not open resumes without asking
            app = self.run_keys(["j", "r"])
            self.assertEqual(app.resume.id, Y_ID)

    def test_viewer_resume_live_asks_first(self) -> None:
        self.write_live("%d.json" % os.getpid(), {"pid": os.getpid(), "sessionId": D_ID})
        with mock.patch("os.path.isdir", return_value=True):
            app = self.run_keys(["\n", "r", "\n", "q", "q"])
            self.assertIsNone(app.resume)
            self.assertTrue(self.scr.any_frame("resume anyway? (y/N)"))
            self.assertTrue(self.scr.any_frame("resume cancelled"))
            self.assertTrue(self.scr.any_frame(" CC %s " % ai.live_marker()))
            app = self.run_keys(["\n", "r", "y", "\n"])
            self.assertEqual(app.resume.id, D_ID)

    def test_star_key_write_failure_shows_status(self) -> None:
        with mock.patch.object(ai.STARS, "set", side_effect=OSError("disk full")):
            app = self.run_keys(["*", "q"])
        self.assertFalse(app._view[0].starred)
        self.assertTrue(self.scr.any_frame("could not save stars: disk full"))

    def test_starred_only_filter(self) -> None:
        ai.STARS.set(B_ID, True)
        ai.STARS.set(X_ID, True)
        app = self.run_keys(["S", "q"])
        self.assertEqual(sorted(s.id for s in app._view), [X_ID, B_ID])
        self.assertTrue(self.scr.any_frame("filter: starred"))
        app = self.run_keys(["S", "S", "q"])
        self.assertEqual(len(app._view), 6)
        # unstarring while filtered removes the row
        app = self.run_keys(["S", "*", "q"])
        self.assertEqual(len(app._view), 1)
        self.assertEqual(len(ai.STARS.read()), 1)

    def test_rescan_rereads_stars(self) -> None:
        app = self.make(["R", "q"])
        ai.STARS.set(A_ID, True)  # e.g. done by the skill while the TUI is open
        app.run()
        self.assertTrue([s for s in app._all if s.id == A_ID][0].starred)
        # and toggling another session does not clobber it
        app = self.run_keys(["*", "q"])
        self.assertEqual(sorted(ai.STARS.read()), sorted([A_ID, D_ID]))

    def test_eight_stars_like_asterisk(self) -> None:
        app = self.run_keys(["8", "j", "8", "8", "q"])
        self.assertEqual(sorted(ai.STARS.read()), [D_ID])
        app = self.run_keys(["\n", "8", "q", "q"])
        self.assertEqual(sorted(ai.STARS.read()), [])
        self.assertFalse(app._view[0].starred)

    def test_star_in_viewer(self) -> None:
        app = self.run_keys(["\n", "*", "q", "q"])
        self.assertEqual(sorted(ai.STARS.read()), [D_ID])
        self.assertTrue(self.scr.any_frame(" starred: First prompt"))
        self.assertTrue(self.scr.any_frame(" CC * First prompt"))
        self.assertTrue(app._view[0].starred)

    def test_help_mentions_star_keys(self) -> None:
        keys = [b.label for b in ai.KEY_BINDINGS if b.text]
        self.assertEqual(keys.count("* 8"), 2)
        self.assertIn("S", keys)

    def test_too_small_terminal(self) -> None:
        self.run_keys(["q"], h=5, w=20)
        self.assertTrue(self.scr.any_frame("terminal too small"))

    def test_empty_results(self) -> None:
        self.run_keys(["/"] + list("nomatchzzz") + ["\n", "\n", "r", "e", "y", "p", "q"])
        self.assertTrue(self.scr.any_frame("(no matching sessions)"))

    def test_ctrl_c_quits(self) -> None:
        self.run_keys(["\x03"])

    def test_last_column_fill_does_not_raise(self) -> None:
        # fill() paints the bottom-right cell with addch; FakeScr raises like curses would.
        self.run_keys(["q"], h=10, w=40)


# ------------------------------------------------------------ subagents

class SubagentParsing(Env):
    def agent_path(self, name: str = AGENT_ID) -> str:
        return self.fx("claude", "-work-alpha", A_ID, "subagents", name + ".jsonl")

    def rollout(self, meta: Dict[str, Any]) -> Any:
        p = self.fx("codex", "sessions", "rollout-x-" + SPAWN_ID + ".jsonl")
        write_jsonl(p, [{"type": "session_meta", "payload": meta},
                        {"type": "response_item", "payload": {
                            "type": "message", "role": "user", "content": "do the thing"}}])
        return ai.SOURCES["codex"].parse(p)[0]

    def test_claude_subagent(self) -> None:
        summary, msgs = ai.SOURCES["claude"].parse(self.agent_path())
        self.assertEqual((summary["id"], summary["parent"], summary["agent"], summary["title"]),
                         (AGENT_ID, A_ID, "general-purpose", "Audit the log parser"))
        self.assertEqual([role(m) for m in msgs], ["user", "assistant"])  # sidechain kept
        self.assertEqual(summary["cwd"], "/work/alpha")

    def test_claude_bad_meta(self) -> None:
        meta = self.agent_path()[:-len(".jsonl")] + ".meta.json"
        for content in (None, "{oops", "[1]", '{"agentType": 5, "description": ["x"]}',
                        '{"description": "  "}'):
            if content is None:
                os.remove(meta)
            else:
                with open(meta, "w") as f:
                    f.write(content)
            summary = ai.SOURCES["claude"].parse(self.agent_path())[0]
            self.assertEqual((summary["agent"], summary["title"], summary["parent"]),
                             ("", "Look for the narwhal in the logs", A_ID), content)

    def test_claude_discover(self) -> None:
        subagents = os.path.dirname(self.agent_path())
        write_jsonl(os.path.join(subagents, "model-calls", "agent-nested.jsonl"), [{}])
        write_jsonl(os.path.join(subagents, "other.jsonl"), [{}])
        found = ai.SOURCES["claude"].discover()
        self.assertEqual([p for p in found if "subagents" in p], [self.agent_path()])

    def test_normal_session_has_no_parent_and_skips_sidechain(self) -> None:
        summary, msgs = ai.SOURCES["claude"].parse(
            self.fx("claude", "-work-alpha", A_ID + ".jsonl"))
        self.assertEqual((summary["parent"], summary["agent"]), ("", ""))
        self.assertNotIn("subagent chatter", " ".join(mtext(m) for m in msgs))

    def test_codex_subagent(self) -> None:
        summary = self.sessions()[SPAWN_ID]
        self.assertEqual((summary.parent, summary.agent, summary.title),
                         (X_ID, "Jason", "check_pangolin"))

    def test_codex_parent_fields(self) -> None:
        spawn = {"subagent": {"thread_spawn": {"parent_thread_id": "p", "agent_role": "explorer"}}}
        s = self.rollout({"id": SPAWN_ID, "session_id": "p", "source": spawn})
        self.assertEqual((s["id"], s["parent"], s["agent"], s["title"]),
                         (SPAWN_ID, "p", "explorer", "do the thing"))
        for meta in ({"source": "cli"}, {"source": {"subagent": "review"}},
                     {"source": {"subagent": {"thread_spawn": []}}}, {"parent_thread_id": 7},
                     {"session_id": "p", "agent_nickname": "n", "agent_path": "/a/b"}):
            s = self.rollout(meta)
            self.assertEqual((s["parent"], s["agent"], s["title"]), ("", "", "do the thing"), meta)

    def test_codex_index_name_wins(self) -> None:
        write_jsonl(self.fx("codex", "session_index.jsonl"),
                    [{"id": SPAWN_ID, "thread_name": "Named"}])
        self.assertEqual(self.sessions()[SPAWN_ID].title, "Named")


class SubagentBase(Env):
    def add_agent(self, parent: str, name: str, minute: int = 3, text: str = "hello",
                  under: Optional[str] = None) -> str:
        """Write a Claude subagent transcript of session `parent` (in project `under`, default
        -work-alpha) and return its id."""
        write_jsonl(self.fx("claude", under or "-work-alpha", parent, "subagents",
                            "agent-%s.jsonl" % name),
                    [{"type": "user", "isSidechain": True, "cwd": "/work/alpha",
                      "timestamp": "2025-03-01T10:%02d:00Z" % minute,
                      "message": {"content": text}}])
        return "agent-" + name

    def codex_spawn(self, sid: str, parent: str) -> None:
        write_jsonl(self.fx("codex", "sessions", "rollout-x-" + sid + ".jsonl"), [
            {"type": "session_meta", "payload": {"id": sid, "parent_thread_id": parent}},
            {"timestamp": "2025-03-01T00:00:00Z", "type": "response_item", "payload": {
                "type": "message", "role": "assistant", "content": "ok"}}])


class SubagentLinking(SubagentBase):
    def test_linked(self) -> None:
        ss = self.sessions()
        self.assertEqual([a.id for a in ss[A_ID].agents], [AGENT_ID])
        self.assertIs(ss[AGENT_ID].parent_session, ss[A_ID])
        self.assertIs(ss[SPAWN_ID].parent_session, ss[X_ID])
        self.assertIsNone(ss[A_ID].parent_session)
        self.assertEqual(ss[B_ID].agents, [])

    def test_agents_oldest_first(self) -> None:
        later = self.add_agent(A_ID, "later", 4)
        early = self.add_agent(A_ID, "early", 0)
        self.assertEqual([a.id for a in self.sessions()[A_ID].agents], [early, AGENT_ID, later])

    def test_nested_orphan_and_cycle(self) -> None:
        one, two, three, four, five = [c * 36 for c in "56789"]
        self.codex_spawn(one, SPAWN_ID)   # nested below X's subagent
        self.codex_spawn(two, "gone")     # orphan
        self.codex_spawn(three, two)      # child of an orphan
        self.codex_spawn(four, four)      # its own parent
        self.codex_spawn(five, "a" * 36)
        self.codex_spawn("a" * 36, five)  # loop
        ss = self.sessions()
        self.assertEqual(sorted(a.id for a in ss[X_ID].agents), sorted([SPAWN_ID, one]))
        self.assertIs(ss[one].parent_session, ss[X_ID])
        self.assertIsNone(ss[two].parent_session)
        self.assertIs(ss[three].parent_session, ss[two])
        for sid in (four, five, "a" * 36):
            self.assertIsNone(ss[sid].parent_session)
            self.assertEqual(ss[sid].agents, [])
        listed = [s.id for s in ai.SessionFilter().apply(list(ss.values()))]
        for sid in (two, four, five, "a" * 36):
            self.assertIn(sid, listed)

    def test_parent_is_matched_within_its_source(self) -> None:
        self.codex_spawn("5" * 36, A_ID)  # a Claude id is not a Codex parent
        self.assertIsNone(self.sessions()["5" * 36].parent_session)

    def test_links_are_not_cached(self) -> None:
        self.sessions()
        os.remove(self.fx("claude", "-work-alpha", A_ID + ".jsonl"))
        self.assertIsNone(self.sessions()[AGENT_ID].parent_session)

    def test_filter_family_rules(self) -> None:
        def ids(flt: Any) -> List[str]:
            return sorted(s.id for s in flt.select(list(self.sessions().values())))

        self.assertEqual(len(ids(ai.SessionFilter())), 6)
        self.assertEqual(ids(ai.SessionFilter("narwhal")), [A_ID])
        self.assertEqual(ids(ai.SessionFilter("pangolin")), [X_ID])
        # all terms must be in one member: "zebra" is the parent's, "narwhal" the subagent's
        self.assertEqual(ids(ai.SessionFilter("zebra narwhal")), [])
        ai.STARS.set(AGENT_ID, True)
        self.assertEqual(ids(ai.SessionFilter(starred_only=True)), [A_ID])
        self.assertEqual(ids(ai.SessionFilter("zebra", starred_only=True)), [A_ID])
        self.write_codex_daemon(os.getpid(), time.time() - 100)
        self.write_codex_lock(SPAWN_ID + ".lock", time.time())
        self.assertEqual(ids(ai.SessionFilter(live_only=True)), [X_ID])
        # source and project look at the parent only
        moved = self.add_agent(B_ID, "moved", text="elsewhere")
        ss = self.sessions()
        ss[moved].cwd = "/somewhere/else"
        self.assertEqual(ai.SessionFilter(project="/somewhere/else").select(list(ss.values())), [])


class SubagentCli(SubagentBase):
    run_cli = Cli.run_cli
    rows = Cli.rows

    def test_list(self) -> None:
        rows = self.rows(self.run_cli("--list").stdout)
        self.assertEqual([r[2] for r in rows], [D_ID, Y_ID, C_ID, X_ID, B_ID, A_ID])
        rows = self.rows(self.run_cli("--list", "narwhal").stdout)
        self.assertEqual([(r[2], r[5]) for r in rows], [(A_ID, "1")])

    def test_list_agents(self) -> None:
        rows = self.rows(self.run_cli("--list", "--agents").stdout)
        self.assertEqual([r[2] for r in rows],
                         [D_ID, Y_ID, C_ID, X_ID, SPAWN_ID, B_ID, A_ID, AGENT_ID])
        prefix = ai.agent_glyphs()[2]
        self.assertEqual(rows[4][4:], [prefix + "check_pangolin (Jason)", "0"])
        self.assertEqual(rows[7][4:], [prefix + "Audit the log parser (general-purpose)", "0"])

    def test_agents_needs_list(self) -> None:
        self.assertIn("--agents requires --list", self.run_cli("--agents", expect=2).stderr)

    def test_show_subagent(self) -> None:
        out = self.run_cli("--show", AGENT_ID).stdout
        for line in ("Messages: 1 parent, 1 claude", "Agent:   general-purpose",
                     "Parent:  %s  My custom title" % A_ID, "Parent:  10:01"):
            self.assertIn(line, out)
        self.assertNotIn("You:", out)
        self.assertIn("Agents:  1\n", self.run_cli("--show", A_ID).stdout)

    def test_star_subagent(self) -> None:
        self.run_cli("--star", AGENT_ID)
        rows = self.rows(self.run_cli("--list", "--starred").stdout)
        self.assertEqual([r[2] for r in rows], [A_ID])


class SubagentTui(SubagentBase):
    # Top-level order: D, Y, C, X, B, A
    def make(self, keys: List[Key], h: int = 30, w: int = 120) -> Any:
        self.scr = FakeScr(keys, h, w)
        return ai.App(self.scr, list(ai.INDEX.load()), "")

    def run_keys(self, keys: List[Key], **kw: Any) -> Any:
        app = self.make(keys, **kw)
        app.run()
        self.assertEqual(self.scr.keys, [], "unconsumed keys")
        return app

    def row(self, frame: str, when: str) -> str:
        return [ln for ln in frame.splitlines() if ln.startswith(when)][0]

    def ids(self, app: Any) -> List[str]:
        return [s.id for s in app._view]

    def test_count_column(self) -> None:
        self.run_keys(["q"], w=80)
        collapsed = ai.agent_glyphs()[0]
        self.assertIn("CC %s1   alpha" % collapsed, self.row(self.scr.frames[0], "2025-03-01 10:05"))
        self.assertIn("CC  0   beta", self.row(self.scr.frames[0], "2025-03-04 08:01"))
        self.assertIn("6/6 sessions", self.scr.frames[0])

    def test_toggle_on_parent_and_subagent(self) -> None:
        down = ["j"] * 3  # X
        app = self.run_keys(down + ["a", "q"], w=80)
        self.assertEqual(self.ids(app), [D_ID, Y_ID, C_ID, X_ID, SPAWN_ID, B_ID, A_ID])
        self.assertEqual(app._current().id, X_ID)
        self.assertTrue(self.scr.any_frame(" 1 subagent shown"))
        frame = self.scr.frames[-1]
        self.assertIn("CX %s1" % ai.agent_glyphs()[1], self.row(frame, "2025-03-02 09:30"))
        self.assertIn("CX      codex-proj", self.row(frame, "2025-03-02 09:11"))
        self.assertIn(ai.agent_glyphs()[2] + "check_pangolin (Jason)", frame)
        self.assertIn("6/6 sessions", frame)
        app = self.run_keys(down + ["a", "a", "q"])
        self.assertEqual(len(app._view), 6)
        self.assertTrue(self.scr.any_frame(" subagents hidden"))
        app = self.run_keys(down + ["a", "j", "a", "q"])
        self.assertEqual(len(app._view), 6)
        self.assertEqual(app._current().id, X_ID)

    def test_plural_and_none(self) -> None:
        self.add_agent(D_ID, "one", under="-work-beta")
        self.add_agent(D_ID, "two", under="-work-beta")
        self.run_keys(["a", "q"])
        self.assertTrue(self.scr.any_frame(" 2 subagents shown"))
        app = self.run_keys(["j", "a", "q"])
        self.assertTrue(self.scr.any_frame(" no subagents"))
        self.assertEqual(len(app._view), 6)

    def test_expansion_survives_rescan_sort_and_filter(self) -> None:
        app = self.run_keys(["G", "a", "R", "s", "/"] + list("narwhal") + ["\n", "q"])
        self.assertEqual(self.ids(app), [A_ID, AGENT_ID])
        self.assertTrue(self.scr.any_frame("rescanned: 6 sessions"))
        self.assertTrue(self.scr.any_frame("1/6 sessions"))

    def test_lost_subagent_row_selects_parent(self) -> None:
        app = self.make(["G", "a", "j", "R", "q"])
        real_load = ai.INDEX.load

        def load_without_agent(include_archived: bool = False) -> List[Any]:
            os.remove(self.fx("claude", "-work-alpha", A_ID, "subagents", AGENT_ID + ".jsonl"))
            return real_load(include_archived=include_archived)

        with mock.patch.object(ai.INDEX, "load", side_effect=load_without_agent):
            app.run()
        self.assertEqual(app._current().id, A_ID)

    def test_scroll_shows_new_rows(self) -> None:
        for name in ("p", "q"):
            self.add_agent(A_ID, name)
        # 80x10 stacked: the list shows 4 rows; G leaves A on the last one.
        app = self.run_keys(["G", "a", "q"], h=10, w=80)
        height = app._list_height()
        self.assertEqual(height, 4)
        self.assertEqual(app._current().id, A_ID)
        self.assertEqual(app._top, app._sel)  # 3 subagents + the parent fill the list
        self.assertEqual(sum(ai.agent_glyphs()[2] in ln
                             for ln in self.scr.frames[-1].splitlines()[1:5]), 3)
        # more subagents than fit: the parent stays on the first row
        for name in ("r", "s", "t"):
            self.add_agent(A_ID, name)
        app = self.run_keys(["G", "a", "q"], h=10, w=80)
        self.assertEqual(app._top, app._sel)
        # when they already fit, the list does not scroll
        app = self.run_keys(["j", "j", "j", "a", "q"], h=30)
        self.assertEqual(app._top, 0)

    def test_project_toggle_on_subagent(self) -> None:
        app = self.make(["G", "a", "j", "p", "q"])
        app._all[[s.id for s in app._all].index(AGENT_ID)].cwd = "/elsewhere"
        app.run()
        self.assertEqual(app.filter.project, "/work/alpha")

    def test_star_subagent_row(self) -> None:
        app = self.run_keys(["G", "a", "j", "*", "q"])
        self.assertEqual(sorted(ai.STARS.read()), [AGENT_ID])
        app = self.run_keys(["S", "q"])
        self.assertEqual(self.ids(app), [A_ID])
        app = self.run_keys(["S", "a", "j", "*", "q"])  # unstarring the only star drops the family
        self.assertEqual(app._view, [])

    def test_resume_and_copy_use_parent(self) -> None:
        with mock.patch("os.path.isdir", return_value=True):
            app = self.run_keys(["G", "a", "j", "r"])
            self.assertEqual(app.resume.id, A_ID)
            app = self.run_keys(["G", "a", "j", "e", "\n"])
            self.assertEqual(app.resume_override, ["claude", "--resume", A_ID])
            app = self.run_keys(["G", "a", "j", "\n", "r"])  # from the viewer
            self.assertEqual(app.resume.id, A_ID)
        with mock.patch.object(ai, "copy_clipboard", return_value="clip") as copy:
            self.run_keys(["G", "a", "j", "y", "q"])
        copy.assert_called_once_with("cd /work/alpha && claude --resume " + A_ID)

    def test_resume_subagent_confirms_live_parent(self) -> None:
        self.write_live("%d.json" % os.getpid(), {"pid": os.getpid(), "sessionId": A_ID})
        with mock.patch("os.path.isdir", return_value=True):
            app = self.run_keys(["G", "a", "j", "r", "n", "\n", "q"])
        self.assertIsNone(app.resume)
        self.assertTrue(self.scr.any_frame("resume anyway?"))

    def test_orphan_cannot_resume(self) -> None:
        os.remove(self.fx("claude", "-work-alpha", A_ID + ".jsonl"))
        with mock.patch.object(ai, "copy_clipboard") as copy:
            app = self.run_keys(["G", "r", "e", "y", "\n", "r", "q", "q"])
        self.assertEqual(app._current().id, AGENT_ID)
        self.assertIsNone(app.resume)
        copy.assert_not_called()
        self.assertTrue(self.scr.any_frame(" parent session not found: cannot resume a subagent"))

    def test_narrow_list_rows_stay_inside(self) -> None:
        app = self.make([])
        app._expanded.update(s.path for s in app._all)
        app._refilter()
        for width in range(20, 45):
            self.scr.erase()
            app._draw_list((0, 0, 10, width), None)
            for line in self.scr.screen().splitlines():
                self.assertLessEqual(str_width(line), width - 1, (width, line))

    def test_help_and_footer(self) -> None:
        self.run_keys(["?", "x", "q"], h=60)
        self.assertTrue(self.scr.any_frame("show / hide the session's subagents"))
        self.assertTrue(self.scr.any_frame("a agents"))


class Archives(Env):
    run_cli = Cli.run_cli
    rows = Cli.rows

    def archive_claude(self) -> str:
        """Copy the archive marker next to A's subagent directory and return its path."""
        path = self.fx("claude", "-work-alpha", A_ID, "archived.json")
        shutil.copyfile(os.path.join(FIXTURES, "archives", "claude-archived.json"), path)
        return path

    def archive_codex(self, sid: str) -> str:
        """Move a Codex fixture rollout to a nested archive directory and return its path."""
        active = self.fx("codex", "sessions", "2025", "03", "02")
        filename = next(name for name in os.listdir(active) if name.endswith(sid + ".jsonl"))
        dest = self.fx("codex", "archived_sessions", "nested", filename)
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        shutil.move(os.path.join(active, filename), dest)
        return dest

    def test_list_show_and_star(self) -> None:
        self.archive_claude()
        self.archive_codex(X_ID)
        hidden = {A_ID, AGENT_ID, X_ID, SPAWN_ID}
        rows = self.rows(self.run_cli("--list", "--agents").stdout)
        self.assertFalse(hidden.intersection(r[2] for r in rows))
        rows = self.rows(self.run_cli("--list", "--agents", "--include-archived").stdout)
        self.assertEqual({r[2] for r in rows if "[archived]" in r[4]}, hidden)
        self.assertTrue(all(len(r) == 6 for r in rows))
        self.assertEqual({r[2]: r[5] for r in rows if r[2] in (A_ID, X_ID)}, {A_ID: "1", X_ID: "1"})
        self.assertEqual(self.run_cli("--list", "narwhal").stdout, "")
        rows = self.rows(self.run_cli("--list", "narwhal", "--source", "claude",
                                      "--include-archived").stdout)
        self.assertEqual([r[2] for r in rows], [A_ID])
        self.run_cli("--show", X_ID, expect=1)
        self.assertIn("quokka", self.run_cli("--show", X_ID, "--include-archived").stdout.lower())
        self.run_cli("--star", AGENT_ID, "--include-archived")
        self.assertEqual(self.run_cli("--list", "--starred").stdout, "")
        rows = self.rows(self.run_cli("--list", "--starred", "--include-archived").stdout)
        self.assertEqual([r[2] for r in rows], [A_ID])

    def test_codex_archived_child_absent_from_active_parent(self) -> None:
        self.archive_codex(SPAWN_ID)
        self.assertEqual(self.sessions()[X_ID].agents, [])
        self.assertEqual(self.run_cli("--list", "pangolin").stdout, "")
        rows = self.rows(self.run_cli("--list", "pangolin", "--agents", "--include-archived").stdout)
        self.assertEqual([r[2] for r in rows], [X_ID, SPAWN_ID])
        self.assertNotIn("[archived]", rows[0][4])
        self.assertIn("[archived]", rows[1][4])

    def test_codex_active_copy_takes_precedence(self) -> None:
        archived = self.archive_codex(X_ID)
        active = self.fx("codex", "sessions", "2025", "03", "02", os.path.basename(archived))
        shutil.copy2(archived, active)
        self.assertIn(X_ID, self.sessions())
        matches = [s for s in ai.INDEX.load(include_archived=True) if s.id == X_ID]
        self.assertEqual([(s.path, s.archived) for s in matches], [(active, False)])

    def test_claude_marker_fresh_and_new_prompt_reopens(self) -> None:
        self.sessions()
        marker = self.archive_claude()
        with mock.patch.object(ai, "parse_any", wraps=ai.parse_any) as parse:
            self.assertNotIn(A_ID, self.sessions())  # later assistant, tool result and subagent text
            self.assertEqual(parse.call_count, 0)
        write_jsonl(marker, [{"archived": False, "at": "2025-03-01T10:00:06Z"}])
        self.assertIn(A_ID, self.sessions())
        self.archive_claude()
        with open(self.fx("claude", "-work-alpha", A_ID + ".jsonl"), "a", encoding="utf-8") as f:
            f.write(json.dumps({"type": "user", "timestamp": "2025-03-01T10:10:00Z",
                                "message": {"content": "New prompt"}}) + "\n")
        self.assertIn(A_ID, self.sessions())
        self.assertIn(AGENT_ID, self.sessions())
        write_jsonl(marker, ["invalid json"])
        self.assertIn(A_ID, self.sessions())

    def test_archive_cache_retained_until_included_scan(self) -> None:
        path = self.archive_codex(X_ID)
        with mock.patch.object(ai, "parse_any", wraps=ai.parse_any) as parse:
            ai.INDEX.load()
            self.assertNotIn(path, [call[0][1] for call in parse.call_args_list])
        ai.INDEX.load(include_archived=True)
        os.remove(path)
        cp = self.fx("cache", "ai-sessions", "index.json")
        # Force an active cache write while the vanished archive path is unscanned.
        os.remove(self.fx("claude", "-work-alpha", B_ID + ".jsonl"))
        ai.INDEX.load()
        with open(cp, encoding="utf-8") as f:
            self.assertIn(path, json.load(f)["files"])
        ai.INDEX.load(include_archived=True)
        with open(cp, encoding="utf-8") as f:
            self.assertNotIn(path, json.load(f)["files"])

    def test_browser_toggle_and_rescan(self) -> None:
        self.archive_claude()
        scr = FakeScr(["A", "R", "A", "q"], 30, 180)
        app = ai.App(scr, ai.INDEX.load(), "narwhal", "claude")
        app.run()
        self.assertTrue(scr.any_frame("1/6 sessions  filter: including archived source=Claude Code /narwhal"))
        self.assertTrue(scr.any_frame("[archived] My custom title"))
        self.assertTrue(scr.any_frame("rescanned: 6 sessions"))
        self.assertTrue(scr.any_frame("A archived"))
        self.assertEqual(app._view, [])
        self.assertIn("0/5 sessions", scr.frames[-1])

    def test_browser_archives_and_unarchives_claude(self) -> None:
        marker = self.fx("claude", "-work-alpha", A_ID, "archived.json")
        transcript = self.fx("claude", "-work-alpha", A_ID + ".jsonl")
        with open(transcript, "rb") as f:
            original = f.read()
        scr = FakeScr(["x", "q"], 30, 180)
        app = ai.App(scr, ai.INDEX.load(), "narwhal", "claude")
        app.run()
        self.assertEqual(app._view, [])
        self.assertTrue(scr.any_frame("archived: My custom title"))
        with open(marker, encoding="utf-8") as f:
            data = json.load(f)
        self.assertIs(data["archived"], True)
        self.assertEqual(data["by"], "sdk")
        self.assertRegex(data["at"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z$")

        scr = FakeScr(["A", "a", "j", "x", "k", "x", "q"], 30, 180)
        app = ai.App(scr, ai.INDEX.load(), "narwhal", "claude")
        app.run()
        self.assertTrue(scr.any_frame("select the parent session to archive or unarchive"))
        self.assertTrue(scr.any_frame("unarchived: My custom title"))
        self.assertEqual([row.id for row in app._view], [A_ID, AGENT_ID])
        self.assertEqual(app._current().id, A_ID)
        with open(marker, encoding="utf-8") as f:
            self.assertIs(json.load(f)["archived"], False)
        with open(transcript, "rb") as f:
            self.assertEqual(f.read(), original)

    def test_browser_confirms_open_session_archive(self) -> None:
        scr = FakeScr(["x", "\n", "x", "y", "\n", "q"], 30, 180)
        with mock.patch.object(ai.SOURCES["claude"], "live_sessions", return_value={A_ID: "busy"}):
            app = ai.App(scr, ai.INDEX.load(), "narwhal", "claude")
            app.run()
        self.assertTrue(scr.any_frame("Archiving may interrupt it. Continue? (y/N)"))
        self.assertTrue(scr.any_frame("archive cancelled"))
        self.assertTrue(scr.any_frame("archived: My custom title"))
        self.assertEqual(scr.keys, [])

    def test_claude_archive_refuses_symlinked_session_directory(self) -> None:
        transcript = self.fx("claude", "-work-alpha", A_ID + ".jsonl")
        directory = os.path.splitext(transcript)[0]
        renamed = directory + "-target"
        os.rename(directory, renamed)
        os.symlink(renamed, directory)
        session = next(row for row in ai.INDEX.load() if row.id == A_ID)
        with self.assertRaises(OSError):
            ai.SOURCES["claude"].set_archived(session, True)
        self.assertFalse(os.path.exists(os.path.join(renamed, "archived.json")))

    def test_browser_codex_archive_roundtrip_keeps_selection(self) -> None:
        active_dir = self.fx("codex", "sessions", "2025", "03", "02")
        original = next(row.path for row in ai.INDEX.load() if row.id == X_ID)
        archived_path = self.fx("codex", "archived_sessions", "nested", os.path.basename(original))
        scr = FakeScr(["a", "x", "x", "q"], 30, 180)
        app = ai.App(scr, ai.INDEX.load(include_archived=True), "quokka", "codex",
                     include_archived=True)

        def run(argv: List[str], **kwargs: Any) -> Any:
            """Emulate the native Codex command's move between isolated fixture directories."""
            self.assertEqual(kwargs["env"]["CODEX_HOME"], self.fx("codex"))
            self.assertEqual(kwargs["stdin"], subprocess.DEVNULL)
            self.assertEqual(argv[::2], ["codex", X_ID])
            if argv[1] == "archive":
                self.assertEqual(self.archive_codex(X_ID), archived_path)
            else:
                self.assertEqual(argv[1], "unarchive")
                shutil.move(archived_path, active_dir)
            return subprocess.CompletedProcess(argv, 0, b"", b"")

        with mock.patch.object(ai.subprocess, "run", side_effect=run) as called:
            app.run()
        self.assertEqual(called.call_count, 2)
        self.assertTrue(scr.any_frame("[archived]"))
        self.assertTrue(scr.any_frame("unarchived:"))
        self.assertTrue(scr.any_frame("x archive"))
        self.assertEqual(app._current().path, original)
        self.assertEqual([row.id for row in app._view], [X_ID, SPAWN_ID])
        self.assertEqual(app.filter.query, "quokka")

    def test_browser_codex_archive_failure_reports_error(self) -> None:
        scr = FakeScr(["x", "q"], 30, 180)
        app = ai.App(scr, ai.INDEX.load(), "quokka", "codex")
        error = b"warning: example warning\nerror: unrecognized subcommand 'archive'\n"
        with mock.patch.object(ai.subprocess, "run",
                               return_value=subprocess.CompletedProcess([], 2, b"", error)):
            app.run()
        self.assertTrue(scr.any_frame("could not archive: error: unrecognized subcommand 'archive'"))
        self.assertEqual(app._current().id, X_ID)
        self.assertFalse(app._current().archived)


if __name__ == "__main__":
    unittest.main()
