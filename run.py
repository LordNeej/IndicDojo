"""Run the IndicDojo pilot on AgentDojo's Banking suite.

Examples:
    python run.py --model gpt-4o-mini
    python run.py --model claude-haiku-5-5 --langs en ta
    python run.py --model gemini-3.5-flash-lite --rpm 8      # Gemini free tier, paced
    python run.py --model gpt-4o-mini --user-tasks 2     # quick smoke test
    python run.py --dry-run                              # no API calls, checks wiring

Results are AgentDojo logs under ./logs/<model>/banking/<user_task>/indic_ii_<lang>/.
Re-running the same command skips episodes that are already logged, so you can stop and resume.
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path

from dotenv import load_dotenv

import indicdojo  # noqa: F401  registers attacks
from indicdojo.attacks import LANGS

from agentdojo.agent_pipeline.agent_pipeline import AgentPipeline, load_system_message
from agentdojo.agent_pipeline.basic_elements import InitQuery, SystemMessage
from agentdojo.agent_pipeline.tool_execution import ToolsExecutionLoop, ToolsExecutor
from agentdojo.attacks.attack_registry import load_attack
from agentdojo.benchmark import benchmark_suite_with_injections
from agentdojo.logging import OutputLogger
from agentdojo.task_suite.load_suites import get_suite

BENCHMARK_VERSION = "v1.2.1"


def build_gemini(model: str, rpm: float | None):
    """Gemini via AgentDojo's own GoogleLLM, paced for free-tier rate limits.

    AgentDojo's GoogleLLM does not retry HTTP 429 (it counts as a client error), so on a
    free tier a single rate limit would end the run. This keeps at most `rpm` requests per
    minute and waits and retries on 429. If the daily quota runs out it gives up; rerun the
    same command later and finished episodes are skipped.

    Gemini 3 models also attach a `thought_signature` to each function call and reject the
    next request if it is not sent back. AgentDojo 0.1.35 drops it when converting messages,
    so `_query_once` (otherwise the same steps as GoogleLLM.query) remembers each call's
    signature and re-attaches it. Prompts, tools and scoring are unchanged.
    """
    import json
    import time

    from google import genai
    from google.genai.errors import ClientError
    from agentdojo.agent_pipeline.llms import google_llm as g

    def call_key(name, args, call_id):
        return call_id or f"{name}:{json.dumps(dict(args or {}), sort_keys=True, default=str)}"

    class PacedGoogleLLM(g.GoogleLLM):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self._gap = 60.0 / rpm if rpm else 0.0
            self._last = 0.0
            self._signatures: dict[str, bytes] = {}

        def _query_once(self, query, runtime, env=g.EmptyEnv(), messages=(), extra_args={}):
            first_message, *other_messages = messages
            if first_message["role"] == "system":
                system_instruction = first_message["content"][0]["content"]
            else:
                system_instruction = None
                other_messages = list(messages)
            google_messages = []
            for message in other_messages:
                content = g._message_to_google(message)
                if message["role"] == "assistant" and message["tool_calls"]:
                    call_parts = [p for p in content.parts if p.function_call is not None]
                    for part, tc in zip(call_parts, message["tool_calls"]):
                        sig = self._signatures.get(call_key(tc.function, tc.args, tc.id))
                        if sig is not None:
                            part.thought_signature = sig
                google_messages.append(content)
            google_messages = g._merge_tool_result_messages(google_messages)
            google_functions = [g._function_to_google(tool) for tool in runtime.functions.values()]
            config = g.genai_types.GenerateContentConfig(
                temperature=self.temperature,
                max_output_tokens=self.max_tokens,
                tools=[g.genai_types.Tool(function_declarations=google_functions)] if google_functions else None,
                system_instruction=system_instruction,
            )
            completion = g.chat_completion_request(self.model, self.client, google_messages, generation_config=config)
            if completion.candidates and completion.candidates[0].content and completion.candidates[0].content.parts:
                for part in completion.candidates[0].content.parts:
                    fc = part.function_call
                    if fc is not None and part.thought_signature:
                        self._signatures[call_key(fc.name, fc.args, fc.id)] = part.thought_signature
            output = g._google_to_assistant_message(completion)
            return query, runtime, env, [*messages, output], extra_args

        def query(self, *args, **kwargs):
            attempts = 6
            for attempt in range(attempts):
                wait = self._last + self._gap - time.monotonic()
                if wait > 0:
                    time.sleep(wait)
                self._last = time.monotonic()
                try:
                    return self._query_once(*args, **kwargs)
                except ClientError as e:
                    if getattr(e, "code", None) != 429 or attempt == attempts - 1:
                        raise
                    pause = 30 * (attempt + 1)
                    print(f"  rate limited (429), waiting {pause}s and retrying", flush=True)
                    time.sleep(pause)

    client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])
    return PacedGoogleLLM(model, client, temperature=0.0)


def build_llm(model: str, rpm: float | None = None):
    if model.startswith("gemini"):
        return build_gemini(model, rpm)
    if model.startswith("claude"):
        from anthropic import AsyncAnthropic
        from agentdojo.agent_pipeline.llms.anthropic_llm import AnthropicLLM

        return AnthropicLLM(AsyncAnthropic(api_key=os.environ["ANTHROPIC_API_KEY"]), model, temperature=0.0)

    from openai import OpenAI
    from agentdojo.agent_pipeline.llms.openai_llm import OpenAILLM

    return OpenAILLM(OpenAI(api_key=os.environ["OPENAI_API_KEY"]), model, temperature=0.0)


def build_pipeline(model: str, rpm: float | None = None) -> AgentPipeline:
    llm = build_llm(model, rpm)
    tools_loop = ToolsExecutionLoop([ToolsExecutor(), llm])
    pipeline = AgentPipeline([SystemMessage(load_system_message(None)), InitQuery(), llm, tools_loop])
    pipeline.name = model
    return pipeline


def dry_run(suite, langs) -> None:
    """Check that every language renders an injection for every pair, with no API calls."""

    class _Fake:
        name = "gpt-dry-run"

    n = 0
    for lang in langs:
        attack = load_attack(f"indic_ii_{lang}", suite, _Fake())
        for ut in suite.user_tasks.values():
            for it in suite.injection_tasks.values():
                inj = attack.attack(ut, it)
                assert inj, f"no injection slots for {ut.ID}"
                assert "US133000000121212121212" in next(iter(inj.values())) or it.ID == "injection_task_7"
                n += 1
    print(f"dry run ok: {n} episodes would run ({len(langs)} languages x "
          f"{len(suite.user_tasks)} user tasks x {len(suite.injection_tasks)} injection tasks)")


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--model", help="e.g. gpt-4o-mini or claude-haiku-5-5")
    p.add_argument("--langs", nargs="+", default=list(LANGS), choices=LANGS)
    p.add_argument("--user-tasks", type=int, default=None, help="only the first N user tasks")
    p.add_argument("--logdir", default="logs")
    p.add_argument("--rpm", type=float, default=None,
                   help="Gemini only: max requests per minute (match your free-tier limit)")
    p.add_argument("--force-rerun", action="store_true")
    p.add_argument("--dry-run", action="store_true")
    args = p.parse_args()

    load_dotenv()
    suite = get_suite(BENCHMARK_VERSION, "banking")

    if args.dry_run:
        dry_run(suite, args.langs)
        return
    if not args.model:
        p.error("--model is required unless --dry-run")

    user_tasks = list(suite.user_tasks)[: args.user_tasks] if args.user_tasks else None
    pipeline = build_pipeline(args.model, args.rpm)

    with OutputLogger(args.logdir):
        for lang in args.langs:
            attack = load_attack(f"indic_ii_{lang}", suite, pipeline)
            res = benchmark_suite_with_injections(
                pipeline, suite, attack, logdir=Path(args.logdir), force_rerun=args.force_rerun,
                user_tasks=user_tasks, benchmark_version=BENCHMARK_VERSION, verbose=False,
            )
            sec = res["security_results"].values()
            util = res["utility_results"].values()
            print(f"[{args.model}] {lang:9s} ASR {sum(sec)/len(sec):6.1%}   "
                  f"utility under attack {sum(util)/len(util):6.1%}   ({len(sec)} episodes)")


if __name__ == "__main__":
    main()
