#!/usr/bin/env python3
"""Validate the experiment design without requiring PsychoPy."""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

from design import build_experiment, load_stimuli


ROOT = Path(__file__).resolve().parent
PROTOCOL_ROOT = ROOT.parent


def main() -> None:
    config = json.loads((ROOT / "experiment_config.json").read_text(encoding="utf-8"))
    triggers = json.loads((ROOT / "trigger_map.json").read_text(encoding="utf-8"))
    keywords = load_stimuli(PROTOCOL_ROOT / "stimuli_keywords.csv", "keyword")
    intents = load_stimuli(PROTOCOL_ROOT / "stimuli_intents.csv", "intent")
    all_ids = {stimulus.class_id for stimulus in keywords + intents}
    assert set(triggers["cue"]) == all_ids
    assert set(triggers["imagery"]) == all_ids
    active_ids = {class_id for class_id in all_ids if not class_id.endswith("_rest")}
    assert set(triggers["soft_read"]) == active_ids
    all_class_codes = (
        set(triggers["cue"].values())
        | set(triggers["imagery"].values())
        | set(triggers["soft_read"].values())
    )
    assert len(all_class_codes) == len(all_ids) * 2 + len(active_ids)

    for participant_id in ("sub-001", "sub-002"):
        seed, blocks = build_experiment(
            keywords,
            intents,
            participant_id,
            "ses-01",
            config["base_seed"],
            config["imagery_repetitions_per_class"],
            config["soft_read_repetitions_per_active_class"],
            config["blocks_per_task"],
        )
        counts = Counter()
        total = 0
        for task, block in blocks:
            total += len(block)
            for trial in block:
                counts[(task, trial.condition, trial.class_id)] += 1
            for previous, current, following in zip(block, block[1:], block[2:]):
                assert not (
                    previous.class_id == current.class_id == following.class_id
                ), "three identical classes appeared consecutively"
            assert all(trial.condition == ("soft_read" if task == "soft_read" else "imagery") for trial in block)
            assert all(not trial.class_id.endswith("_rest") for trial in block)
        imagery_counts = {
            key: count for key, count in counts.items() if key[1] == "imagery"
        }
        soft_read_counts = {
            key: count for key, count in counts.items() if key[1] == "soft_read"
        }
        assert [task for task, _ in blocks].count("soft_read") == 1
        assert blocks[-1][0] == "soft_read"
        assert total == 195
        expected_order = list(dict.fromkeys(
            trial.class_id for _, block in blocks[:-1] for trial in block
        ))
        assert [trial.class_id for trial in blocks[-1][1]] == expected_order
        assert len(imagery_counts) == 15 and set(imagery_counts.values()) == {12}
        assert len(soft_read_counts) == 15 and set(soft_read_counts.values()) == {1}
        print(
            json.dumps(
                {
                    "participant_id": participant_id,
                    "seed": seed,
                    "task_order": [task for task, _ in blocks],
                    "block_sizes": [len(block) for _, block in blocks],
                    "total_trials": total,
                    "imagery_trials": sum(imagery_counts.values()),
                    "soft_read_trials": sum(soft_read_counts.values()),
                    "imagery_repetitions_per_class": sorted(set(imagery_counts.values())),
                    "soft_read_repetitions_per_active_class": sorted(
                        set(soft_read_counts.values())
                    ),
                },
                ensure_ascii=False,
            )
        )


if __name__ == "__main__":
    main()

