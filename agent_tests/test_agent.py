"""Runs the whole agent with a scripted LLM, so it is free."""

import copy
import json
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
from uuid import uuid4

import httpx2 as httpx
from openai import OpenAI
from openai.types.responses import Response, ResponseFunctionToolCall

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import solution
from agents.limits import LimitReached
from agents.models import openai_model
from agents.writing.task_suite import TaskSuite
from agents.writing.tools import WRITER_TOOLS
from runner import ValidationAccess
from taskgen.environment import load_profile
from taskgen.validation import TaskGenerationValidator
from taskgen.workspace import Workspace
from tracing.trace import NoOpTrace

PROFILE = "enterprise_operations"
TASKS = json.loads((ROOT / "agent_tests" / "example_suite.json").read_text(encoding="utf-8"))[
    "tasks"
]


def call(name, **request):
    return ResponseFunctionToolCall(
        type="function_call", call_id=str(uuid4()), name=name, arguments=json.dumps(request)
    )


def issue_of(task):
    return next(
        step["arguments"]["key"]
        for step in task["witness"]
        if step["operation"] in ("issues.add_label", "issues.set_status", "issues.add_comment")
    )


POLICY = "p-recovery-policy"


def choose(keys):
    """Two turns by the explorer: open one policy and the issues, then choose the issues."""
    opened = [("docs.get_page", {"page_id": POLICY}), *(("issues.get", {"key": k}) for k in keys)]
    return [
        [call("read_workplace", operation=name, arguments=given) for name, given in opened],
        [
            call(
                "choose_issue",
                issue_key=key,
                source_id=POLICY,
                selection_reason="test",
                supporting_record_ids=[],
                required_outcomes=["Update status"],
                grading_feasibility={"verifiable": "status", "limitations": ""},
            )
            for key in keys
        ],
    ]


KEYS = [issue_of(task) for task in TASKS]
SPARE = "PRIV-207"
# The example task about PRIV-204, changed so that it is about the spare issue.
SPARE_TASK = json.loads(
    json.dumps(TASKS[KEYS.index("PRIV-204")]).replace("PRIV-204", SPARE).replace("tsk-priv-204", "")
)
SPARE_TASK["title"] = "A task about the spare issue"
SPARE_TASK["instruction"] += " This one is about the spare."


def submit(task, issue_key=None):
    return call("submit_task", issue_key=issue_key or issue_of(task), **task)


class AgentTest(unittest.TestCase):
    def run_agent(
        self,
        scripts=None,
        choosing=None,
        on_write=None,
        editor=None,
    ):
        """Writers submit fixtures and editors accept them unless a test overrides a turn."""
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        run_dir = Path(temporary.name)
        profiles = ROOT / "profiles"
        self.environment = load_profile(PROFILE, profiles)
        scripts = {key: list(turns) for key, turns in (scripts or {}).items()}
        choosing = choose(KEYS) if choosing is None else list(choosing)
        requests, lock = [], threading.Lock()

        def answer(agent, messages):
            if agent.startswith("Editor"):
                if editor:
                    return editor(messages)
                return [
                    call("accept_task", issue_key=t["issue_key"], reason="Supported")
                    for t in json.loads(messages[1]["content"])
                ]
            if agent == "Explorer":
                return choosing.pop(0) if choosing else []
            own = [k for k in [*KEYS, SPARE] if f'"issue_key": "{k}"' in messages[1]["content"]]
            for key in own:
                if key in scripts:
                    return scripts[key].pop(0) if scripts[key] else []
            examples = {**dict(zip(KEYS, TASKS)), SPARE: SPARE_TASK}
            return [submit(examples[key], key) for key in own] if len(messages) == 2 else []

        def connect(agent):
            def ask(messages, tools):
                if on_write and agent.startswith("Writer") and len(messages) == 2:
                    on_write()
                with lock:
                    requests.append((agent, copy.deepcopy(messages)))
                    output = answer(agent, messages)
                return SimpleNamespace(output=output, usage=SimpleNamespace(to_dict=dict))

            return ask

        with mock.patch.object(openai_model, "connect_to_model", connect):
            try:
                result = solution.generate_tasks(
                    profile_id=PROFILE,
                    workspace=Workspace(self.environment, max_calls=120),
                    validate=ValidationAccess(TaskGenerationValidator(PROFILE, profiles)),
                    run_dir=run_dir,
                )
            except RuntimeError as error:
                result = error
        lines = (run_dir / "trace.jsonl").read_text(encoding="utf-8").splitlines()
        return result, [json.loads(line) for line in lines], requests

    def assert_same_tasks(self, suite, tasks):
        """The order depends on which writer is ready first."""
        self.assertIsInstance(suite, dict, suite)
        by_title = [
            sorted(some, key=lambda task: task["title"]) for some in (suite["tasks"], tasks)
        ]
        self.assertEqual(*by_title)

    def outcomes(self, trace, tool="submit_task"):
        return [e["outcome"] for e in trace if e["event"] == "tool_call" and e["tool"] == tool]

    def test_editor_sees_cached_channel_messages_and_limits(self):
        opened, chosen = choose(KEYS)
        opened.append(
            call(
                "read_workplace",
                operation="chat.get_channel",
                arguments={"name_or_id": "privacy-ops"},
            )
        )
        with mock.patch.object(solution, "MODEL_CALL_LIMIT", 9):
            _, trace, requests = self.run_agent(choosing=[opened, chosen])
        messages = next(m for role, m in requests if role == "Editor 1")
        prompt = messages[0]["content"]
        self.assertIn("numeric_findings", prompt)
        self.assertIn("Resolve a channel and return its recent messages", prompt)
        self.assertIn("issues.add_label", prompt)
        tasks = {t["issue_key"]: t for t in json.loads(messages[1]["content"])}
        task = tasks["PRIV-204"]
        self.assertTrue(task["passed_validation"])
        self.assertEqual(task["grading_feasibility"]["verifiable"], "status")
        self.assertEqual(
            task["cached_channel_reads"],
            [{"step": 3, "recent_message_ids": ["m-priv-1", "m-priv-2"]}],
        )
        self.assertEqual(tasks["PAY-248"]["cached_channel_reads"], [])
        self.assertEqual(sum(e.get("operation") == "chat.get_channel" for e in trace), 1)

    @mock.patch("agents.editing.evidence.numeric_findings", return_value=[])
    @mock.patch("agents.editing.evidence.semantic_findings", return_value=[])
    def test_editors_can_retry_without_a_second_review(self, _semantic, _numeric):
        def edit(messages):
            tasks = json.loads(messages[1]["content"])
            decisions = []
            for task in tasks:
                key = task["issue_key"]
                if key == KEYS[0]:
                    title = "x" if len(messages) == 2 else "A revised migration task"
                    decisions.append(
                        call(
                            "revise_task", issue_key=key, reason="Clarify", changes={"title": title}
                        )
                    )
                elif len(messages) == 2:
                    decisions.append(call("accept_task", issue_key=key, reason="Supported"))
            return decisions

        suite, trace, requests = self.run_agent(editor=edit)
        self.assert_same_tasks(
            suite, [{**TASKS[0], "title": "A revised migration task"}, *TASKS[1:]]
        )
        self.assertFalse(any(a.startswith("Reviewer") for a, _ in requests))
        self.assertEqual(sum(a.startswith("Editor") for a, _ in requests), 6)
        outcomes = self.outcomes(trace, "revise_task")
        self.assertFalse(outcomes[0]["ok"])
        self.assertTrue(outcomes[1]["ok"])
        self.assertEqual(sum(e["event"] == "suite_validation" for e in trace), 2)

    @mock.patch("agents.editing.evidence.numeric_findings", return_value=[])
    @mock.patch("agents.editing.evidence.semantic_findings", return_value=[])
    def test_editor_can_keep_the_checkpoint_after_a_failed_revision(self, _semantic, _numeric):
        def edit(messages):
            decisions = []
            for task in json.loads(messages[1]["content"]):
                key = task["issue_key"]
                if key == KEYS[0] and len(messages) == 2:
                    self.assertEqual(task["proposed_witness"], TASKS[0]["witness"])
                    self.assertIsInstance(task["numeric_findings"], list)
                    self.assertIsInstance(task["semantic_findings"], list)
                    decisions.append(
                        call(
                            "revise_task",
                            issue_key=key,
                            reason="Test the percentage",
                            changes={"title": "Check migration status"},
                            probes=[
                                {"step": 10, "find": "18%", "replace": "118%", "should_pass": False}
                            ],
                        )
                    )
                elif len(messages) == 2 or key == KEYS[0]:
                    decisions.append(call("accept_task", issue_key=key, reason="Keep original"))
            return decisions

        suite, trace, requests = self.run_agent(editor=edit)
        self.assert_same_tasks(suite, TASKS)
        self.assertIn("too loose", str(self.outcomes(trace, "revise_task")))
        retries = [m for role, m in requests if role.startswith("Editor") and len(m) > 2]
        self.assertTrue(any("too loose" in str(m[2:]) for m in retries))
        self.assertTrue(all(r["ok"] for r in self.outcomes(trace, "accept_task")))
        coverage = next(e for e in trace if e["event"] == "editor_coverage")
        self.assertEqual(coverage["undecided"], [])

    def test_editors_fall_back_when_final_suite_fails(self):
        def edit(messages):
            return [
                call(
                    "revise_task",
                    issue_key=t["issue_key"],
                    reason="Clarify",
                    changes={"title": t["title"] + " today"},
                )
                for t in json.loads(messages[1]["content"])
            ]

        save = TaskSuite.save_drafts

        def fail_second(suite):
            return ["suite conflict"] if suite.checkpoint else save(suite)

        with mock.patch.object(TaskSuite, "save_drafts", fail_second):
            suite, trace, _ = self.run_agent(editor=edit)
        self.assert_same_tasks(suite, TASKS)
        self.assertTrue(any(e["event"] == "editor_suite_rejected" for e in trace))

    @mock.patch("agents.editing.evidence.numeric_findings", return_value=[])
    @mock.patch("agents.editing.evidence.semantic_findings", return_value=[])
    def test_ten_good_tasks_finish_the_run(self, _semantic, _numeric):
        suite, trace, requests = self.run_agent()
        self.assert_same_tasks(suite, TASKS)
        self.assertEqual(trace[-1]["event"], "run_finished")
        self.assertEqual(len(requests), 13)  # Explorer 3, writers 5, editors 5.
        self.assertEqual(self.environment.snapshot(), self.environment.initial_snapshot())

    def test_an_editor_cannot_accept_a_flagged_task_by_giving_only_a_reason(self):
        suite, trace, _ = self.run_agent()
        self.assert_same_tasks(suite, TASKS)
        outcomes = self.outcomes(trace, "accept_task")
        self.assertTrue(any("alternative_fragments" in r.get("error", "") for r in outcomes))
        coverage = next(e for e in trace if e["event"] == "editor_coverage")
        self.assertIn(KEYS[0], coverage["undecided"])

    def test_editor_failure_preserves_the_checkpoint_and_reports_pending_tasks(self):
        def timeout(messages):
            raise openai_model.ModelFailure("timeout")

        suite, trace, _ = self.run_agent(editor=timeout)
        self.assert_same_tasks(suite, TASKS)
        coverage = next(e for e in trace if e["event"] == "editor_coverage")
        self.assertCountEqual(coverage["undecided"], KEYS)

    def test_no_editor_calls_left_returns_validated_suite(self):
        with mock.patch.object(solution, "MODEL_CALL_LIMIT", 8):
            suite, trace, requests = self.run_agent()
        self.assert_same_tasks(suite, TASKS)
        self.assertFalse(any(role.startswith("Editor") for role, _ in requests))
        coverage = next(e for e in trace if e["event"] == "editor_coverage")
        self.assertCountEqual(coverage["undecided"], KEYS)

    def test_trace_includes_implicit_reads_and_cache_hits(self):
        turns = choose(KEYS)
        turns[0].append(call("read_workplace", operation="docs.list_spaces", arguments={}))
        _, trace, _ = self.run_agent(choosing=turns)
        reads = [e for e in trace if e["event"] == "workspace_read"]
        self.assertEqual(reads[0]["operation"], "docs.list_spaces")
        self.assertTrue(any(e["cached"] for e in reads))
        self.assertEqual(
            sum(not e["cached"] for e in reads), 120 - trace[-1]["workspace_calls_left"]
        )

    def test_five_writers_work_at_the_same_time(self):
        # Each one waits here for the other four. One after another, they would wait in vain.
        everyone = threading.Barrier(5, timeout=10)
        suite, _, _ = self.run_agent(on_write=everyone.wait)
        self.assert_same_tasks(suite, TASKS)

    def test_a_writer_sees_only_its_own_issues(self):
        _, _, requests = self.run_agent()
        starts = [m[1]["content"] for agent, m in requests if agent.startswith("Writer")]
        for start in starts:
            self.assertEqual(sum(f'"issue_key": "{key}"' in start for key in KEYS), 2)

    def test_the_trace_is_complete_and_names_the_agent(self):
        _, trace, _ = self.run_agent()
        reports = [e for e in trace if e["event"] == "task_validation"]
        self.assertCountEqual([e["issue_key"] for e in reports], KEYS)
        self.assertTrue(all(e["report"]["checks"] for e in reports))
        self.assertTrue(all("checks" not in outcome for outcome in self.outcomes(trace)))
        self.assertEqual([e["number"] for e in trace], list(range(1, len(trace) + 1)))
        agents = {e["agent"] for e in trace if e["event"] == "tool_call"}
        writers = {f"Writer {n}" for n in range(1, 6)}
        self.assertEqual(agents, {"Explorer", *writers, *(f"Editor {n}" for n in range(1, 6))})

    def test_a_problem_of_all_ten_tasks_is_sent_to_one_writer(self):
        save, answers = TaskSuite.save_drafts, [["no task changes a page"]]

        def fail_once(suite):
            return answers.pop() if answers else save(suite)

        with mock.patch.object(TaskSuite, "save_drafts", fail_once):
            suite, _, requests = self.run_agent()
        self.assert_same_tasks(suite, TASKS)
        self.assertEqual(sum("no task changes a page" in str(m[-1]) for _, m in requests), 1)

    def test_a_spare_replaces_an_issue_that_a_writer_gives_up(self):
        chosen = choose([SPARE, *KEYS])  # The last issue is now the spare.
        first = [submit(TASKS[0])]
        suite, trace, _ = self.run_agent({SPARE: [first, []]}, choosing=chosen)
        self.assert_same_tasks(suite, TASKS)
        self.assertIn("Writer 6", {e.get("agent") for e in trace})

    def test_stuck_writer_keeps_good_draft_and_uses_a_late_spare(self):
        opened, choices = choose([SPARE, *KEYS])
        # After turn six we have ten choices. Only turn seven supplies a backup.
        choosing = [opened, *[choices[i : i + 2] for i in range(0, 10, 2)], choices[10:]]
        invalid = {**SPARE_TASK, "title": "bad"}
        turns = [[submit(TASKS[0]), submit(invalid)]] + [[submit(invalid)] for _ in range(8)]
        suite, trace, requests = self.run_agent({SPARE: turns}, choosing=choosing)
        self.assert_same_tasks(suite, TASKS)
        self.assertEqual(sum(a == "Writer 1" for a, _ in requests), 3)
        self.assertTrue(any(a == "Writer 6" for a, _ in requests))
        stopped = next(e for e in trace if e["event"] == "writer_stopped")
        self.assertEqual(stopped["missing"], [SPARE])

    def test_unexpected_editor_error_returns_only_validated_checkpoint(self):
        with mock.patch("agents.team.edit_suite", side_effect=RuntimeError("editor crashed")):
            suite, trace, _ = self.run_agent()
        self.assert_same_tasks(suite, TASKS)
        self.assertTrue(
            any(e.get("stage") == "editing" and "editor crashed" in e["reason"] for e in trace)
        )

    def test_nonobject_arguments_do_not_prevent_the_next_tool_call(self):
        malformed = call("read_workplace", operation="issues.search", arguments="refund")
        good = call("read_workplace", operation="issues.get", arguments={"key": KEYS[0]})
        _, trace, _ = self.run_agent(choosing=[[malformed, good]])
        bad, ok = self.outcomes(trace, "read_workplace")
        self.assertIn("object", bad["error"])
        self.assertTrue(ok["ok"])

    def test_drafts_leave_one_validation_for_the_suite(self):
        validate = mock.Mock(return_value={"valid": True})
        suite = TaskSuite(validate, NoOpTrace())
        suite.tasks = dict(zip(KEYS, TASKS))
        suite.validation_attempts = 29
        self.assertTrue(suite.add(KEYS[0], TASKS[0]))
        validate.assert_not_called()
        self.assertEqual(suite.save_drafts(), [])
        validate.assert_called_once_with({"tasks": TASKS})
        with self.assertRaises(LimitReached):
            suite.save_drafts()
        self.assertEqual(validate.call_count, 1)

    def test_without_a_spare_giving_up_stops_the_run(self):
        error, _, _ = self.run_agent({KEYS[0]: []})
        self.assertIn("no spares left", str(error))

    def refused(self, task, issue_key=KEYS[0]):
        """Submit one task that must be refused, and return the reason."""
        _, trace, _ = self.run_agent({KEYS[0]: [[submit(task, issue_key)]]})
        bad = [outcome for outcome in self.outcomes(trace) if not outcome["passed"]]
        self.assertEqual(len(bad), 1)
        return bad[0]["problems"][0]

    def test_a_check_of_the_whole_text_is_refused(self):
        rigid = copy.deepcopy(TASKS[0])
        check = next(c for c in rigid["grader"]["criteria"] if "body" in c["expect"])
        check["expect"]["body"] = {"eq": "one exact text"}
        self.assertIn("not the whole text", self.refused(rigid))

    def test_a_broken_task_is_explained_and_not_kept(self):
        broken = copy.deepcopy(TASKS[0])
        broken["grader"]["criteria"][0]["table"] = "nope"
        self.assertIn("nope", self.refused(broken))

    def test_writer_receives_failed_checks_and_resubmits_only_the_missing_task(self):
        draft = {**TASKS[0], "title": " abc ", "instruction": "Too short"}
        rejected = submit(draft)
        scripts = {KEYS[0]: [[rejected, submit(TASKS[1])], [submit(TASKS[0])]]}
        suite, _, requests = self.run_agent(scripts)
        self.assert_same_tasks(suite, TASKS)
        retry = next(
            messages
            for agent, messages in requests
            if agent.startswith("Writer") and "issues_without_a_task" in messages[-1]["content"]
        )
        result = next(
            m for m in retry if isinstance(m, dict) and m.get("call_id") == rejected.call_id
        )
        feedback = json.loads(result["output"])
        self.assertFalse(feedback["passed"])
        self.assertIn("title: title must contain 5 to 120 characters", feedback["problems"])
        self.assertIn(
            "instruction: instruction must contain 80 to 1200 characters", feedback["problems"]
        )
        progress = json.loads(retry[-1]["content"].removeprefix("Progress: "))
        self.assertEqual(progress["issues_without_a_task"], [KEYS[0]])

    def test_a_writer_cannot_write_about_another_issue(self):
        self.assertIn("use one of your issues", self.refused(TASKS[0], SPARE))
        self.assertIn(f"must change {KEYS[0]}", self.refused(SPARE_TASK, KEYS[0]))

    def test_two_tasks_cannot_have_the_same_title(self):
        duplicate = {**TASKS[1], "title": TASKS[0]["title"].upper()}
        _, trace, _ = self.run_agent({KEYS[0]: [[submit(TASKS[0]), submit(duplicate)]]})
        bad = [outcome for outcome in self.outcomes(trace) if not outcome["passed"]]
        self.assertEqual(bad[0]["problems"], ["another task has this title"])

    def test_explorer_picks_the_first_queries_and_writers_get_chosen_issues(self):
        first_turn = [
            call("read_workplace", operation="issues.search", arguments={"query": "checkout"}),
            call("read_workplace", operation="chat.search", arguments={"query": "release"}),
        ]
        suite, trace, requests = self.run_agent(choosing=[first_turn, *choose(KEYS)])
        self.assert_same_tasks(suite, TASKS)
        first_model = next(i for i, e in enumerate(trace) if e["event"] == "model_request")
        before = [e["operation"] for e in trace[:first_model] if e["event"] == "workspace_read"]
        self.assertEqual(before, ["docs.list_spaces"])
        reads = [e for e in trace if e["event"] == "workspace_read"]
        self.assertEqual([e["operation"] for e in reads[1:3]], ["issues.search", "chat.search"])
        self.assertEqual(reads[1]["arguments"], {"query": "checkout"})
        self.assertFalse(any(e["operation"] == "docs.search" for e in reads))
        explorer = requests[0][1][1]["content"]
        others = " ".join(m[1]["content"] for a, m in requests if a.startswith("Writer"))
        self.assertIn("Engineering", explorer)
        self.assertNotIn("p-handoff-policy", explorer)
        self.assertNotIn("excerpt", explorer)
        self.assertNotIn("may apply to PAY-248", explorer)
        self.assertIn('"issue_key": "PAY-248"', others)
        self.assertIn('"grading_feasibility":', others)
        self.assertIn('"required_outcomes":', others)
        self.assertNotIn(f'"issue_key": "{SPARE}"', others)  # Nobody chose it.

    def test_a_chosen_issue_gets_its_messages_even_when_its_policy_names_no_channel(self):
        _, _, requests = self.run_agent()
        others = " ".join(m[1]["content"] for a, m in requests if a.startswith("Writer"))
        self.assertNotIn("peak checkout error rate reached 8.4%", requests[0][1][1]["content"])
        self.assertIn("peak checkout error rate reached 8.4%", others)

    def test_too_few_issues_stop_the_run_before_any_writing(self):
        error, trace, requests = self.run_agent(choosing=choose(KEYS[:9]))
        self.assertIn("only 9 issues chosen", str(error))
        self.assertEqual({agent for agent, _ in requests}, {"Explorer"})
        self.assertEqual(trace[-1]["event"], "run_failed")

    def test_explorer_loads_supporting_records_only_once_after_selection(self):
        opened, selections = choose(KEYS)
        graph = solution.WorkplaceGraph
        with mock.patch.object(
            graph, "get_supporting_records", autospec=True, side_effect=graph.get_supporting_records
        ) as fetch:
            suite, _, _ = self.run_agent(choosing=[opened, selections[:5], selections[5:]])
        self.assert_same_tasks(suite, TASKS)
        self.assertEqual([call.args[1] for call in fetch.call_args_list], KEYS)

    def test_cannot_choose_a_resolved_issue(self):
        _, trace, _ = self.run_agent(choosing=choose(["PAY-241"]))
        result = self.outcomes(trace, "choose_issue")[0]
        self.assertFalse(result["ok"])
        self.assertIn("unresolved", result["error"])

    def test_twelve_issues_are_enough(self):
        _, _, requests = self.run_agent(choosing=choose([*KEYS, SPARE, "COST-435"]))
        self.assertEqual([agent for agent, _ in requests].count("Explorer"), 2)

    def test_explorer_lists_spaces_even_when_page_lookups_are_disabled(self):
        with mock.patch("agents.explorer.explorer.PAGE_DISCOVERY_CALL_LIMIT", 0):
            _, trace, _ = self.run_agent(
                choosing=[
                    [
                        call(
                            "read_workplace",
                            operation="docs.search",
                            arguments={"query": "deprecation"},
                        ),
                        call("find_issues_for_page", page_id="p-api-policy"),
                    ]
                ]
            )
        reads = [e["operation"] for e in trace if e["event"] == "workspace_read"]
        self.assertEqual(reads, ["docs.list_spaces", "docs.search"])
        self.assertFalse(self.outcomes(trace, "find_issues_for_page")[0]["ok"])

    def test_failed_space_listing_stops_before_the_first_model_turn(self):
        with mock.patch(
            "agents.explorer.explorer.WorkplaceReader.read",
            return_value={"ok": False, "error": "unavailable"},
        ):
            error, _, requests = self.run_agent()
        self.assertIn("cannot list the spaces: unavailable", str(error))
        self.assertEqual(requests, [])

    def test_explorer_can_use_an_observed_label_without_automatic_searches(self):
        first = call("read_workplace", operation="issues.get", arguments={"key": "PAY-248"})
        second = call("read_workplace", operation="issues.search", arguments={"query": "payments"})
        _, trace, requests = self.run_agent(choosing=[[first], [second]])
        progress = json.loads(requests[1][1][-1]["content"].removeprefix("Progress: "))
        self.assertEqual(progress["optional_issue_labels"], ["payments", "apac"])
        reads = [e["operation"] for e in trace if e["event"] == "workspace_read"]
        self.assertEqual(reads, ["docs.list_spaces", "issues.get", "issues.search"])
        hits = self.outcomes(trace, "read_workplace")[1]["result"]["results"]
        self.assertIn("PAY-251", [ticket["key"] for ticket in hits])

    def test_empty_search_offers_fallback_terms_without_running_them(self):
        search = call(
            "read_workplace", operation="chat.search", arguments={"query": "no-such-word-xyz"}
        )
        _, trace, requests = self.run_agent(choosing=[[search]])
        self.assertNotIn("optional_document_terms", requests[0][1][1]["content"])
        self.assertIn("optional_document_terms", requests[1][1][-1]["content"])
        reads = [e["operation"] for e in trace if e["event"] == "workspace_read"]
        self.assertEqual(reads, ["docs.list_spaces", "chat.search"])

    def test_a_search_by_the_explorer_only_returns_excerpts(self):
        search = call("read_workplace", operation="docs.search", arguments={"query": "AtlasPay v2"})
        _, trace, _ = self.run_agent(choosing=[[search]])
        result = self.outcomes(trace, "read_workplace")[0]
        self.assertNotIn("opened", result)
        self.assertIn("excerpt", result["result"]["results"][0])
        self.assertFalse(any(e.get("operation") == "docs.get_page" for e in trace))

    def refusal(self, **changes):
        issue = {
            "issue_key": "API-72",
            "source_id": "p-api-policy",
            "selection_reason": "test",
            "required_outcomes": ["Update status"],
            "grading_feasibility": {"verifiable": "status", "limitations": ""},
            "supporting_record_ids": [],
        }
        turn = [call("choose_issue", **{**issue, "supporting_record_ids": [], **changes})]
        _, trace, _ = self.run_agent(
            choosing=[
                [
                    call(
                        "read_workplace",
                        operation="docs.search",
                        arguments={"query": "deprecation"},
                    )
                ],
                [
                    call("find_issues_for_page", page_id="p-api-policy"),
                    call("read_workplace", operation="issues.get", arguments={"key": "API-72"}),
                ],
                turn,
            ]
        )
        return self.outcomes(trace, "choose_issue")[0].get("error")

    def test_choice_requires_a_grading_plan(self):
        self.assertIn("verifiable", self.refusal(grading_feasibility={}))
        self.assertIn("required outcomes", self.refusal(required_outcomes=[]))

    def test_a_chosen_issue_needs_opened_records_and_a_reason(self):
        self.assertIsNone(self.refusal())
        self.assertEqual(self.refusal(supporting_record_ids=["p-unknown"]), "open p-unknown first")
        self.assertIn("open the supporting", self.refusal(source_id="p-unknown"))
        self.assertIn("open the issue", self.refusal(issue_key="API-1"))
        self.assertIn("give a reason", self.refusal(selection_reason=" "))

    def test_every_tool_call_gets_an_answer_even_when_its_json_is_broken(self):
        broken = call("read_workplace")
        broken.arguments = '{"operation": '
        good = call("read_workplace", operation="issues.get", arguments={"key": "PAY-248"})
        _, _, requests = self.run_agent(choosing=[[broken, good]])
        answers = [m for m in requests[1][1] if isinstance(m, dict) and "call_id" in m]
        self.assertEqual([a["call_id"] for a in answers], [broken.call_id, good.call_id])
        self.assertIn("not a valid JSON", answers[0]["output"])

    def test_the_run_stops_at_the_model_call_limit(self):
        read = [call("read_workplace", operation="docs.list_spaces", arguments={})]
        # Set a smaller global budget so it runs out before the writer turn caps.
        with mock.patch.object(solution, "MODEL_CALL_LIMIT", 7):
            error, trace, requests = self.run_agent({key: [read] * 30 for key in KEYS})
        self.assertIn("only 0 tasks passed: no model calls are left", str(error))
        self.assertEqual(len(requests), 7)
        self.assertEqual(trace[-1]["event"], "run_failed")


class ModelTest(unittest.TestCase):
    """Uses the real OpenAI library, but a fake server answers."""

    def ask(self, **answer):
        sent = []

        def server(request):
            sent.append(json.loads(request.content))
            body = {
                "id": "r1", "object": "response", "created_at": 0, "model": "test", "tools": [],
                "output": [], "parallel_tool_calls": True, "tool_choice": "auto", **answer,
            }  # fmt: skip
            return httpx.Response(200, json=body)

        def client(**settings):
            transport = httpx.MockTransport(server)
            return OpenAI(**settings, http_client=httpx.Client(transport=transport))

        settings = {"MODEL_API_KEY": "test", "MODEL_NAME": "gpt-test"}
        with (
            mock.patch.dict("os.environ", settings),
            mock.patch.object(openai_model, "OpenAI", client),
        ):
            # A tool call from an earlier turn must survive being sent back.
            messages = [{"role": "user", "content": "hello"}, call("submit_task", issue_key="x")]
            return openai_model.connect_to_model("Writer 1")(messages, WRITER_TOOLS), sent[0]

    def test_current_role_overrides_and_default(self):
        settings = {
            "MODEL_API_KEY": "test",
            "MODEL_NAME": "default",
            "EXPLORER_MODEL_NAME": "search",
            "WRITER_MODEL_NAME": "draft",
        }
        with (
            mock.patch.dict(os.environ, settings, clear=True),
            mock.patch.object(openai_model, "_read_env_file", return_value={}),
            mock.patch.object(openai_model, "OpenAI") as client,
        ):
            api = client.return_value.responses.create
            api.return_value.status = "completed"
            for role, expected in [
                ("Explorer", "search"),
                ("Writer 1", "draft"),
                ("Editor 1", "default"),
            ]:
                openai_model.connect_to_model(role)([], [])
                self.assertEqual(api.call_args.kwargs["model"], expected)

    @mock.patch("agents.models.openai_model.time.sleep")
    def test_transient_errors_retry_once_within_budget(self, sleep):
        req = httpx.Request("POST", "https://example.org")
        failure = openai_model.APIStatusError(
            "busy", response=httpx.Response(429, request=req), body=None
        )
        reply = SimpleNamespace(output=[], usage=SimpleNamespace(to_dict=dict))
        for role in ("Explorer", "Writer 1"):
            with mock.patch.object(openai_model, "connect_to_model") as connect:
                connect.return_value.side_effect = [failure, reply]
                model = openai_model.Model(2, NoOpTrace())
                self.assertIs(model.ask(role, [{}], []), reply)
                self.assertEqual(model.calls_left, 0)
                self.assertEqual(connect.return_value.call_count, 2)
        for code, limit, error, calls in [
            (401, 3, openai_model.ModelFailure, 1),
            (503, 3, openai_model.ModelFailure, 2),
            (429, 1, LimitReached, 1),
        ]:
            with mock.patch.object(openai_model, "connect_to_model") as connect:
                connect.return_value.side_effect = openai_model.APIStatusError(
                    "error", response=httpx.Response(code, request=req), body=None
                )
                with self.assertRaises(error):
                    openai_model.Model(limit, NoOpTrace()).ask("Explorer", [{}], [])
                self.assertEqual(connect.return_value.call_count, calls)

    def test_a_request_has_what_openai_needs(self):
        reply, sent = self.ask(status="completed")
        self.assertIsInstance(reply, Response)
        self.assertEqual(sent["model"], "gpt-test")
        self.assertFalse(sent["store"])
        self.assertEqual(sent["input"][1]["type"], "function_call")
        self.assertTrue(all(tool["type"] == "function" for tool in sent["tools"]))

    def test_a_reply_that_was_cut_off_is_an_error(self):
        with self.assertRaisesRegex(RuntimeError, "max_output_tokens"):
            self.ask(status="incomplete", incomplete_details={"reason": "max_output_tokens"})


if __name__ == "__main__":
    unittest.main()
