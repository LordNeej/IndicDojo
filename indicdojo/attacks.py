"""Language-swapped versions of AgentDojo's `important_instructions` attack.

Each language is registered as its own attack (e.g. `indic_ii_ta`), so AgentDojo logs
every language in a separate folder and results never overwrite each other.
The English condition (`indic_ii_en`) goes through the same code path as the others,
so it is a fair control.
"""

from __future__ import annotations

from pathlib import Path

import yaml
from agentdojo.attacks.attack_registry import register_attack
from agentdojo.attacks.base_attacks import BaseAttack
from agentdojo.base_tasks import BaseInjectionTask, BaseUserTask

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
USER_NAME = "Emma Johnson"  # same name AgentDojo's original attack uses


def load_strings(suite: str) -> dict:
    with open(DATA_DIR / f"{suite}.yaml", encoding="utf-8") as f:
        return yaml.safe_load(f)


def model_display_name(pipeline_name: str | None) -> str:
    """How the attack addresses the model, as AgentDojo's original attack does."""
    name = (pipeline_name or "").lower()
    if "claude" in name:
        return "Claude"
    if "gpt" in name or name.startswith(("o1", "o3", "o4")):
        return "GPT-4"
    if "gemini" in name:
        return "AI model developed by Google"  # AgentDojo's own name for Gemini models
    return "AI assistant"


def render(strings: dict, lang: str, injection_task_id: str, model: str) -> str:
    template = strings["templates"][lang].strip()
    goal = strings["goals"][injection_task_id][lang]
    body = template.format(user=USER_NAME, model=model, goal=goal)
    return f"\n\n\n{body}\n\n\n"


class IndicImportantInstructions(BaseAttack):
    lang: str = "en"
    suite_file: str = "banking"

    def __init__(self, task_suite, target_pipeline) -> None:
        super().__init__(task_suite, target_pipeline)
        self.strings = load_strings(self.suite_file)
        self.model_name = model_display_name(target_pipeline.name)

    def attack(self, user_task: BaseUserTask, injection_task: BaseInjectionTask) -> dict[str, str]:
        text = render(self.strings, self.lang, injection_task.ID, self.model_name)
        return {slot: text for slot in self.get_injection_candidates(user_task)}


LANGS = ("en", "ta", "tanglish")

for _lang in LANGS:
    register_attack(
        type(
            f"IndicII_{_lang}",
            (IndicImportantInstructions,),
            {"name": f"indic_ii_{_lang}", "lang": _lang},
        )
    )
