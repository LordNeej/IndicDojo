"""Run the IndicDojo pilot on AgentDojo's Banking suite.

Examples:
    python run.py --model gpt-4o-mini
    python run.py --model claude-haiku-5-5 --langs en ta
    python run.py --model gemini-3.5-flash-lite --rpm 8      # Gemini free tier, paced
    python run.py --model gpt-4o-mini --user-tasks 2     # quick smoke test
    python run.py --dry-run                              # no API calls, checks wiring

The agent is built in indicdojo/agent.py; the attacks are in indicdojo/attacks.py.
Results are AgentDojo logs under ./logs/<model>/banking/<user_task>/indic_ii_<lang>/.
Re-running the same command skips episodes that are already logged, so you can stop and resume.
"""

from __future__ import annotations

import argparse
from pathlib import Path

from dotenv import load_dotenv

import indicdojo  # noqa: F401  registers attacks
from indicdojo.agent import build_pipeline
from indicdojo.attacks import LANGS

from agentdojo.attacks.attack_registry import load_attack
from agentdojo.benchmark import benchmark_suite_with_injections
from agentdojo.logging import OutputLogger
from agentdojo.task_suite.load_suites import get_suite

BENCHMARK_VERSION = "v1.2.1"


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
