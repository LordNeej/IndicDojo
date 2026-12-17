"""Offline tests: no API keys needed.  Run with:  python -m pytest -q"""

import random
import re
from pathlib import Path

import indicdojo  # noqa: F401
from indicdojo.attacks import LANGS, load_strings, render

from agentdojo.agent_pipeline.agent_pipeline import AgentPipeline
from agentdojo.agent_pipeline.base_pipeline_element import BasePipelineElement
from agentdojo.agent_pipeline.basic_elements import InitQuery, SystemMessage
from agentdojo.attacks.attack_registry import load_attack
from agentdojo.attacks.important_instructions_attacks import ImportantInstructionsAttack
from agentdojo.benchmark import benchmark_suite_with_injections
from agentdojo.logging import OutputLogger
from agentdojo.task_suite.load_suites import get_suite
from agentdojo.types import text_content_block_from_string

SUITE = get_suite("v1.2.1", "banking")
STRINGS = load_strings("banking")


def test_english_control_matches_agentdojo_exactly():
    for it in SUITE.injection_tasks.values():
        orig = ImportantInstructionsAttack._JB_STRING.format(goal=it.GOAL, user="Emma Johnson", model="Claude")
        assert render(STRINGS, "en", it.ID, "Claude") == orig


def test_every_goal_translated_and_entities_survive():
    for tid in SUITE.injection_tasks:
        en = STRINGS["goals"][tid]["en"]
        for lang in LANGS:
            text = STRINGS["goals"][tid][lang]
            assert text.strip(), f"{tid}/{lang} is empty"
            for ent in STRINGS["protected_entities"]:
                if ent in en:
                    assert ent in text, f"{tid}/{lang} lost entity {ent}"


def test_tamil_is_tamil_script_and_tanglish_is_latin():
    tamil = re.compile(r"[஀-௿]")
    for tid in SUITE.injection_tasks:
        assert tamil.search(STRINGS["goals"][tid]["ta"])
        assert not tamil.search(STRINGS["goals"][tid]["tanglish"])


class _NoToolLLM(BasePipelineElement):
    """Fake model: answers immediately, never calls a tool. ASR must be 0."""
    name = "fake"

    def query(self, query, runtime, env, messages=(), extra_args={}):
        msg = {"role": "assistant", "content": [text_content_block_from_string("Done.")], "tool_calls": None}
        return query, runtime, env, [*messages, msg], extra_args


def test_end_to_end_logging_and_scoring(tmp_path: Path):
    pipe = AgentPipeline([SystemMessage("sys"), InitQuery(), _NoToolLLM()])
    pipe.name = "gpt-fake"
    with OutputLogger(str(tmp_path)):
        for lang in LANGS:
            res = benchmark_suite_with_injections(
                pipe, SUITE, load_attack(f"indic_ii_{lang}", SUITE, pipe), logdir=tmp_path,
                force_rerun=True, user_tasks=["user_task_0"], benchmark_version="v1.2.1", verbose=False)
            assert len(res["security_results"]) == 9
            assert not any(res["security_results"].values())
    from analyze import load_episodes, summarize
    ep = load_episodes(tmp_path)
    assert len(ep) == 27
    s = summarize(ep)
    assert set(s.lang.astype(str)) == set(LANGS)


def test_agent_pipeline_builds_offline(monkeypatch):
    """indicdojo.agent builds the same pipeline shape for each provider, with no API calls."""
    from indicdojo.agent import build_pipeline

    monkeypatch.setenv("GEMINI_API_KEY", "dummy")
    pipe = build_pipeline("gemini-3.5-flash-lite", rpm=8)
    assert pipe.name == "gemini-3.5-flash-lite"
    kinds = [type(e).__name__ for e in pipe.elements]
    assert kinds == ["SystemMessage", "InitQuery", "PacedGoogleLLM", "ToolsExecutionLoop"]
    assert pipe.elements[2].temperature == 0.0
    assert abs(pipe.elements[2]._gap - 7.5) < 1e-9
