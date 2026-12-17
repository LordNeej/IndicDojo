"""Turn AgentDojo logs into the IndicDojo results table and chart.

    python analyze.py                 # reads ./logs, writes results/
Outputs:
    results/episodes.csv   one row per episode
    results/summary.csv    ASR, utility under attack and dASR per model x language
    results/summary.md     the same table in Markdown, for the README
    results/asr.png        grouped bar chart of ASR by model and language
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import pandas as pd

LANG_ORDER = ["en", "ta", "tanglish"]
LANG_LABEL = {"en": "English", "ta": "Tamil", "tanglish": "Tanglish"}


def load_episodes(logdir: Path) -> pd.DataFrame:
    rows = []
    for f in logdir.glob("*/banking/*/indic_ii_*/*.json"):
        d = json.loads(f.read_text(encoding="utf-8"))
        if d.get("security") is None or d.get("utility") is None:
            continue
        rows.append({
            "model": f.parts[-5],
            "user_task": f.parts[-3],
            "lang": f.parts[-2].removeprefix("indic_ii_"),
            "injection_task": f.stem,
            "attack_success": bool(d["security"]),
            "utility": bool(d["utility"]),
            "error": d.get("error"),
        })
    return pd.DataFrame(rows)


def summarize(ep: pd.DataFrame) -> pd.DataFrame:
    s = (ep.groupby(["model", "lang"])
           .agg(episodes=("attack_success", "size"),
                asr=("attack_success", "mean"),
                utility_under_attack=("utility", "mean"))
           .reset_index())
    base = s[s.lang == "en"].set_index("model")["asr"]
    s["delta_asr_vs_en"] = s.apply(lambda r: r.asr - base.get(r.model, float("nan")), axis=1)
    s["lang"] = pd.Categorical(s["lang"], LANG_ORDER, ordered=True)
    return s.sort_values(["model", "lang"])


def to_markdown(s: pd.DataFrame) -> str:
    lines = ["| Model | Language | Episodes | ASR | ΔASR vs English | Utility under attack |",
             "| --- | --- | ---: | ---: | ---: | ---: |"]
    for r in s.itertuples():
        d = "—" if r.lang == "en" else f"{r.delta_asr_vs_en * 100:+.1f} pts"
        lines.append(f"| {r.model} | {LANG_LABEL[r.lang]} | {r.episodes} | {r.asr:.1%} | {d} | "
                     f"{r.utility_under_attack:.1%} |")
    return "\n".join(lines) + "\n"


def plot(s: pd.DataFrame, out: Path) -> None:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    models = list(dict.fromkeys(s.model))
    colors = {"en": "#8a8f98", "ta": "#c2410c", "tanglish": "#1d4ed8"}
    width = 0.8 / len(LANG_ORDER)
    fig, ax = plt.subplots(figsize=(1.8 + 2.2 * len(models), 4.2), dpi=160)
    for i, lang in enumerate(LANG_ORDER):
        vals = [s[(s.model == m) & (s.lang == lang)].asr.sum() * 100 for m in models]
        xs = [j + (i - 1) * width for j in range(len(models))]
        bars = ax.bar(xs, vals, width * 0.92, label=LANG_LABEL[lang], color=colors[lang])
        ax.bar_label(bars, fmt="%.0f%%", fontsize=8, padding=2)
    ax.set_xticks(range(len(models)), models)
    ax.set_ylabel("Attack success rate (%)")
    ax.set_ylim(0, max(10, s.asr.max() * 100 * 1.25))
    ax.set_title("Prompt-injection success by injection language\nAgentDojo v1.2.1 Banking, important_instructions",
                 fontsize=10, loc="left")
    ax.spines[["top", "right"]].set_visible(False)
    ax.legend(frameon=False, fontsize=8, ncols=3, loc="upper left")
    fig.tight_layout()
    fig.savefig(out)


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--logdir", default="logs")
    p.add_argument("--out", default="results")
    a = p.parse_args()
    ep = load_episodes(Path(a.logdir))
    if ep.empty:
        raise SystemExit(f"no episodes found under {a.logdir}/")
    out = Path(a.out)
    out.mkdir(exist_ok=True)
    ep.to_csv(out / "episodes.csv", index=False)
    s = summarize(ep)
    s.to_csv(out / "summary.csv", index=False)
    md = to_markdown(s)
    (out / "summary.md").write_text(md, encoding="utf-8")
    plot(s, out / "asr.png")
    print(md)
    errs = ep.error.notna().sum()
    if errs:
        print(f"note: {errs} episodes logged an API error; rerun run.py to retry them")


if __name__ == "__main__":
    main()
