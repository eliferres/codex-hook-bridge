"""Every route accounted for: reached, unreachable with a reason, or accepted."""

from __future__ import annotations

import json
import pathlib
import unittest
from typing import Any

from scratch import ScratchCase, settings

from codex_hook_bridge.parity import Acceptance, check, failed, load_accepted, render
from codex_hook_bridge.reach import CLAUDE_ONLY_EVENTS, CLAUDE_ONLY_TOOLS
from codex_hook_bridge.settings import Route, SettingsError


def route(event: str, matcher: str, command: str = "check.sh", **fields: Any) -> Route:
    handler = {"type": "command", "command": command, **fields}
    return Route(event, matcher, handler, "settings.json")


def accept(event: str, matcher: str, reason: str, command: str = "check.sh") -> Acceptance:
    return {"event": event, "matcher": matcher, "command": command, "reason": reason}


def verdict(found: Route, *accepted: Acceptance) -> tuple[str, str]:
    """The status and the reason one route gets."""
    finding = check([found], accepted)[0]
    return finding.status, finding.reason


class TestReach(unittest.TestCase):
    def test_a_tool_matcher_is_reached_by_what_calls_are_translated_to(self) -> None:
        for matcher, way in (
            ("Bash", "via Bash"),
            ("Write|Edit|MultiEdit", "via Write, Edit"),
            ("", "every Codex tool call"),
            ("*", "every Codex tool call"),
        ):
            with self.subTest(matcher=matcher):
                self.assertEqual(verdict(route("PreToolUse", matcher)), ("reached", way))

    def test_mcp_matchers_are_reached_because_mcp_tools_keep_their_names(self) -> None:
        for matcher in ("mcp__github__.*", "^mcp__github__.*", "Grep|mcp__github__search_code"):
            with self.subTest(matcher=matcher):
                self.assertEqual(verdict(route("PreToolUse", matcher))[0], "reached")

    def test_a_claude_only_tool_or_event_is_unreachable_with_its_reason(self) -> None:
        searches = "Codex searches through its shell, so a search reaches Bash hooks instead"
        multi = "MultiEdit is no longer a Claude Code tool; each patch hunk arrives as an Edit"
        for event, matcher, reason in (
            ("PreToolUse", "Grep|Glob", searches),
            ("PreToolUse", "MultiEdit", multi),
            ("Notification", "", "Codex fires no notification event"),
            ("Interrupt", "user", "Codex has an Interrupt event, but the bridge does not carry it"),
            ("PreSkillShellCommand", "Bash", "Codex runs no commands when it loads a skill"),
        ):
            with self.subTest(event=event, matcher=matcher):
                self.assertEqual(verdict(route(event, matcher)), ("unreachable", reason))

    def test_a_bridged_lifecycle_event_is_reached(self) -> None:
        found = verdict(route("SessionStart", "startup"))
        self.assertEqual(found, ("reached", "Codex fires SessionStart"))

    def test_a_handler_type_the_bridge_does_not_run_is_unreachable(self) -> None:
        status, reason = verdict(Route("Stop", "", {"type": "prompt", "prompt": "check"}, "s"))
        self.assertEqual(status, "unreachable")
        self.assertIn("prompt hooks are skipped", reason)

    def test_what_nothing_explains_is_unaccounted_and_fails(self) -> None:
        compiled = "matcher is not a regular expression Python can evaluate"
        for found, why in (
            (route("PreToolUse", "Deploy"), "matches no tool"),
            (route("BeforeLunch", ""), "BeforeLunch is not a hook event this tool knows"),
            (route("PreToolUse", "(?<tool>Bash)"), compiled),
            (route("PreToolUse", "Bash", command=""), "it has no command, so it never runs"),
        ):
            with self.subTest(why=why):
                status, reason = verdict(found)
                self.assertEqual(status, "unaccounted")
                self.assertIn(why, reason)
                self.assertTrue(failed(check([found])))

    def test_a_matcher_is_not_read_for_an_event_that_takes_none(self) -> None:
        self.assertEqual(verdict(route("Stop", "(?<tool>Bash)"))[0], "reached")


class TestBudget(unittest.TestCase):
    def test_a_timeout_longer_than_the_budget_is_over_budget_and_fails(self) -> None:
        findings = check([route("PreToolUse", "Bash", timeout=60)])
        self.assertEqual(findings[0].status, "over-budget")
        self.assertIn("its timeout is 60s but the bridge gives all hooks", findings[0].reason)
        self.assertTrue(failed(findings))

    def test_a_timeout_too_long_for_a_clock_is_over_budget_too(self) -> None:
        self.assertEqual(verdict(route("Stop", "", timeout=10**400))[0], "over-budget")

    def test_a_timeout_inside_the_budget_or_none_is_reached(self) -> None:
        cases: list[dict[str, Any]] = [{"timeout": 10}, {"timeout": -5}, {}]
        for fields in cases:
            with self.subTest(fields=fields):
                self.assertEqual(verdict(route("PreToolUse", "Bash", **fields))[0], "reached")

    def test_the_budget_can_be_named_and_session_end_has_its_own_short_one(self) -> None:
        slow = route("PreToolUse", "Bash", timeout=60)
        self.assertEqual(check([slow], budget=90)[0].status, "reached")
        self.assertEqual(verdict(route("SessionEnd", "", timeout=5))[0], "over-budget")

    def test_an_over_budget_route_can_be_accepted(self) -> None:
        accepted = [accept("PreToolUse", "Bash", "slow but advisory")]
        findings = check([route("PreToolUse", "Bash", timeout=60)], accepted)
        self.assertEqual(findings[0][0::4], ("accepted", "slow but advisory"))
        self.assertFalse(failed(findings))


class TestAccepting(ScratchCase):
    def test_an_accepted_route_counts_as_accounted_with_its_reason(self) -> None:
        findings = check(
            [route("PreToolUse", "Deploy")], [accept("PreToolUse", "Deploy", "our own tool")]
        )
        self.assertEqual(findings[0][0::4], ("accepted", "our own tool"))
        self.assertFalse(failed(findings))

    def test_accepting_a_reachable_route_is_reported_stale(self) -> None:
        findings = check([route("PreToolUse", "Bash")], [accept("PreToolUse", "Bash", "x")])
        self.assertEqual(findings[0].status, "stale-acceptance")
        self.assertTrue(failed(findings))

    def test_accepting_a_route_that_no_longer_exists_is_reported_gone(self) -> None:
        findings = check([], [accept("Stop", "", "x", command="old.sh")])
        self.assertEqual([finding.status for finding in findings], ["gone"])
        self.assertIn("0 routes: 1 gone", render(findings))

    def test_an_accept_file_may_leave_the_matcher_out(self) -> None:
        for entry in (
            {"event": "Notification", "command": "n.sh", "reason": "x"},
            {"event": "Notification", "matcher": None, "command": "n.sh", "reason": "x"},
        ):
            with self.subTest(entry=entry):
                accepted = load_accepted(self.write("accept.json", [entry]))
                found = route("Notification", "", command="n.sh")
                self.assertEqual(verdict(found, *accepted), ("accepted", "x"))

    def test_an_accept_file_with_anything_else_in_it_is_an_error(self) -> None:
        good = dict(accept("Stop", "", "x"))
        wrong: list[object] = [{}, [5], ["x"], [[]]]
        wrong += [[{**good, field: 5}] for field in good]
        wrong += [[{**good, "event": None}], [{**good, "reason": " "}]]
        for content in wrong:
            with self.subTest(content=content), self.assertRaises(SettingsError) as caught:
                load_accepted(self.write("accept.json", content))
            self.assertIn("must be a JSON list of objects with event", str(caught.exception))

    def test_a_route_accepted_twice_is_an_error(self) -> None:
        twice = [accept("PreToolUse", "Deploy", "one"), accept("PreToolUse", "Deploy", "two")]
        with self.assertRaises(SettingsError) as caught:
            load_accepted(self.write("accept.json", twice))
        self.assertIn("accepts PreToolUse [Deploy]: check.sh 2 times", str(caught.exception))


class TestReport(ScratchCase):
    def test_the_report_names_each_route_its_reason_and_the_counts(self) -> None:
        guard, deploy = (
            route("PreToolUse", "Bash", "guard.sh"),
            route("PreToolUse", "Deploy", "d.sh"),
        )
        self.assertEqual(
            render(check([guard, deploy])).splitlines(),
            [
                "reached      PreToolUse [Bash]: guard.sh",
                "             via Bash",
                "UNACCOUNTED  PreToolUse [Deploy]: d.sh",
                "             matches no tool a Codex call is translated to",
                "2 routes: 1 reached, 1 unaccounted (managed-policy and plugin hooks are not read)",
            ],
        )
        self.assertIn("1 route: 1 reached (", render(check([guard])))
        self.assertIn("0 routes: none (", render([]))

    def test_a_command_cannot_draw_lines_of_its_own(self) -> None:
        text = render(check([route("Stop", "", "a.sh\nreached      Stop: b.sh\x1b[2K")]))
        self.assertEqual(len(text.splitlines()), 3)
        self.assertIn(r"Stop: a.sh\nreached      Stop: b.sh\x1b[2K", text)

    def test_the_command_exits_1_on_an_unaccounted_route_and_0_once_accepted(self) -> None:
        path = self.write("s.json", settings("PreToolUse", "d.sh", matcher="Deploy"))
        done = self.bridge("parity", "--settings", path, "--json")
        report = json.loads(done.stdout)
        self.assertEqual((done.returncode, report["ok"]), (1, False))
        self.assertEqual(report["routes"][0]["status"], "unaccounted")
        self.assertEqual(
            report["not_read"],
            ["managed policy settings", "plugin hooks", "skill and subagent frontmatter hooks"],
        )
        accepted = self.write("a.json", [accept("PreToolUse", "Deploy", "ours", command="d.sh")])
        done = self.bridge("parity", "--settings", path, "--accept", accepted)
        self.assertEqual(done.returncode, 0)

    def test_the_command_takes_the_same_budget_option_as_hook(self) -> None:
        slow = {"type": "command", "command": "slow.sh", "timeout": 60}
        path = self.write("s.json", settings("PreToolUse", slow, matcher="Bash"))
        done = self.bridge("parity", "--settings", path)
        self.assertEqual(done.returncode, 1)
        self.assertIn("OVER-BUDGET", done.stdout)
        self.assertEqual(self.bridge("parity", "--settings", path, "--budget", "90").returncode, 0)

    def test_the_command_reads_the_project_it_runs_in(self) -> None:
        self.write(".claude/settings.json", settings("Stop", "a.sh"))
        self.assertIn("Stop: a.sh", self.bridge("parity").stdout)


class TestReadme(unittest.TestCase):
    def test_its_limitations_name_every_event_and_tool_that_codex_lacks(self) -> None:
        readme = (pathlib.Path(__file__).parent.parent / "README.md").read_text("utf-8")
        for start, table in (
            ("- **Claude Code events with no Codex counterpart", CLAUDE_ONLY_EVENTS),
            ("- **Claude Code tools with no Codex twin", CLAUDE_ONLY_TOOLS),
        ):
            with self.subTest(start=start):
                item = readme.partition(start)[2].partition("\n- **")[0]
                self.assertEqual([name for name in table if f"`{name}`" not in item], [])


if __name__ == "__main__":
    unittest.main()
