"""Every Codex tool that is no shell and no patch, turned into its Claude Code twin."""

from __future__ import annotations

import unittest
from typing import Any

from payloads import names, read


def given(tool: str, tool_input: object) -> Any:
    """The input of the one payload a call becomes."""
    (payload,) = read(tool, tool_input)
    return payload["tool_input"]


class TestSearch(unittest.TestCase):
    def test_web_search_is_websearch_and_each_opened_url_is_webfetch(self) -> None:
        page = "https://example.com/a"
        asked = {"search_query": [{"q": "codex hooks"}], "open": [{"ref_id": page}]}
        out = read("web_search", asked)
        self.assertEqual([each["tool_name"] for each in out], ["WebSearch", "WebFetch"])
        self.assertEqual(out[0]["tool_input"]["query"], "codex hooks")
        self.assertEqual(out[1]["tool_input"]["url"], page)

    def test_every_query_is_in_the_one_search(self) -> None:
        asked = {"search_query": [{"q": "a"}, {"q": 2}, "b", None], "image_query": {"q": "c"}}
        for tool in ("web_search", "webrun", "web__run"):
            with self.subTest(tool=tool):
                self.assertEqual(given(tool, asked), {"query": "a | 2 | c"})

    def test_opening_an_earlier_result_is_a_search_with_no_words(self) -> None:
        opened = [{"ref_id": "turn0search1"}, {}]
        self.assertEqual(given("web_search", {"open": opened}), {"query": ""})

    def test_opening_a_page_alone_is_no_search(self) -> None:
        out = read("web_search", {"open": "https://example.com"})
        self.assertEqual([each["tool_name"] for each in out], ["WebFetch"])


class TestQuestions(unittest.TestCase):
    def test_user_input_request_is_askuserquestion(self) -> None:
        asked = {"questions": [{"question": "Which?", "options": ["a", "b"]}]}
        out = read("request_user_input", asked)
        self.assertEqual(out[0]["tool_name"], "AskUserQuestion")
        options = out[0]["tool_input"]["questions"][0]["options"]
        self.assertEqual([option["label"] for option in options], ["a", "b"])

    def test_a_question_in_any_shape_becomes_the_one_claude_code_uses(self) -> None:
        asked = {
            "title": "Go on?",
            "id": "a-very-long-identifier",
            "options": [{"label": "Yes", "description": 1}, {"value": 2}, 3],
        }
        options = [{"label": "Yes", "description": "1"}, {"label": "", "description": ""}]
        self.assertEqual(
            given("request_user_input_async", {"questions": [asked, "not a question"]}),
            {"questions": [{"question": "Go on?", "header": "a-very-long-", "options": options}]},
        )


class TestAgents(unittest.TestCase):
    def test_spawn_agent_is_agent_with_its_brief_as_the_prompt(self) -> None:
        brief = {"agent_type": "reviewer", "message": [{"text": "check it"}]}
        for tool in ("spawn_agent", "collaborationspawn_agent"):
            with self.subTest(tool=tool):
                out = read(tool, brief)
                self.assertEqual(out[0]["tool_name"], "Agent")
                self.assertEqual(out[0]["tool_input"]["subagent_type"], "reviewer")
                self.assertEqual(out[0]["tool_input"]["prompt"], "check it")

    def test_an_agent_with_no_type_is_a_general_one(self) -> None:
        self.assertEqual(
            given("spawn_agent", {"prompt": "go", "task_name": "build", "model": "small"}),
            {
                "subagent_type": "general-purpose",
                "model": "small",
                "prompt": "go",
                "description": "build",
            },
        )

    def test_a_message_is_text_whatever_it_is_wrapped_in(self) -> None:
        for message, text in (
            ("hi", "hi"),
            ({"content": [{"text": "a"}, None, 3]}, "a\n\n3"),
            ({"message": {"text": "deep"}}, "deep"),
            (None, ""),
        ):
            with self.subTest(message=message):
                sent = given("followup_task", {"target": "a1", "message": message})
                self.assertEqual(sent, {"to": "a1", "message": text})


class TestNames(unittest.TestCase):
    def test_view_image_is_a_read(self) -> None:
        out = read("view_image", {"path": "file:///tmp/shot.png"})
        self.assertEqual(names(out), [("Read", "/tmp/shot.png")])

    def test_mcp_tools_keep_their_names(self) -> None:
        out = read("mcp__github__create_issue", {"title": "x"})
        self.assertEqual(out[0]["tool_name"], "mcp__github__create_issue")

    def test_both_connector_spellings_come_out_the_same(self) -> None:
        for spelled, name in {
            "gmail_send_email": "gmail__send_email",
            "gmail__send_email": "gmail__send_email",
            "google_drive_get_file": "google_drive__get_file",
            "an_app_not_known_here": "an_app_not_known_here",
        }.items():
            with self.subTest(spelled=spelled):
                (payload,) = read(f"mcp__codex_apps__{spelled}", {})
                self.assertEqual(payload["tool_name"], f"mcp__codex_apps__{name}")

    def test_an_unknown_tool_passes_through_under_its_own_name(self) -> None:
        self.assertEqual(read("update_plan", {"plan": []})[0]["tool_name"], "update_plan")


if __name__ == "__main__":
    unittest.main()
