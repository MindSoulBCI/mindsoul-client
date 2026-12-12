"""Pure-Python trial design helpers for the Chinese EEG text experiment."""

from __future__ import annotations

import csv
import hashlib
import random
import re
from dataclasses import dataclass, asdict
from pathlib import Path


@dataclass(frozen=True)
class Stimulus:
    class_id: str
    class_name_zh: str
    task: str
    instruction: str


@dataclass(frozen=True)
class Trial:
    task: str
    condition: str
    block_within_task: int
    trial_within_block: int
    class_id: str
    class_name_zh: str
    stimulus_text: str
    is_practice: bool = False

    def to_dict(self) -> dict:
        return asdict(self)


def load_stimuli(path: Path, expected_task: str) -> list[Stimulus]:
    with path.open(encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))
    stimuli = []
    for row in rows:
        if row.get("active", "1").strip() not in {"1", "true", "True"}:
            continue
        if row["task"] != expected_task:
            raise ValueError(f"{path}: expected task={expected_task}, got {row['task']}")
        stimuli.append(
            Stimulus(
                class_id=row["class_id"].strip(),
                class_name_zh=row["class_name_zh"].strip(),
                task=row["task"].strip(),
                instruction=row["instruction"].strip(),
            )
        )
    if len(stimuli) < 2:
        raise ValueError(f"{path}: at least two active classes are required")
    if len({item.class_id for item in stimuli}) != len(stimuli):
        raise ValueError(f"{path}: duplicate class_id")
    return stimuli


def stable_seed(participant_id: str, session_id: str, base_seed: int) -> int:
    material = f"{participant_id}|{session_id}|{base_seed}".encode("utf-8")
    return int.from_bytes(hashlib.sha256(material).digest()[:8], "big")


def counterbalanced_task_order(participant_id: str) -> list[str]:
    match = re.search(r"(\d+)$", participant_id)
    if match is None:
        raise ValueError("participant_id must end in digits for task-order counterbalancing")
    # Odd IDs start with keywords; even IDs start with intents.
    return ["keyword", "intent"] if int(match.group(1)) % 2 else ["intent", "keyword"]


def _avoid_long_runs(
    items: list[tuple[Stimulus, str]], rng: random.Random, max_same: int = 2
) -> list[tuple[Stimulus, str]]:
    """Shuffle balanced items while avoiding more than max_same adjacent classes."""
    for _ in range(10_000):
        candidate = items.copy()
        rng.shuffle(candidate)
        valid = True
        run = 1
        for previous, current in zip(candidate, candidate[1:]):
            run = run + 1 if previous[0].class_id == current[0].class_id else 1
            if run > max_same:
                valid = False
                break
        if valid:
            return candidate
    raise RuntimeError("unable to generate constrained random order")


def build_task_blocks(
    stimuli: list[Stimulus],
    imagery_repetitions_per_class: int,
    blocks_per_task: int,
    rng: random.Random,
) -> list[list[Trial]]:
    if imagery_repetitions_per_class <= 0 or blocks_per_task <= 0:
        raise ValueError("imagery repetitions and blocks_per_task must be positive")
    if imagery_repetitions_per_class % blocks_per_task:
        raise ValueError("imagery repetitions must be divisible by blocks_per_task")
    imagery_per_block = imagery_repetitions_per_class // blocks_per_task
    blocks = []
    for block_number in range(1, blocks_per_task + 1):
        pool = [
            (stimulus, "imagery")
            for stimulus in stimuli
            for _ in range(imagery_per_block)
        ]
        ordered = _avoid_long_runs(pool, rng)
        blocks.append(
            [
                Trial(
                    task=stimulus.task,
                    condition=condition,
                    block_within_task=block_number,
                    trial_within_block=index,
                    class_id=stimulus.class_id,
                    class_name_zh=stimulus.class_name_zh,
                    stimulus_text=stimulus.class_name_zh,
                )
                for index, (stimulus, condition) in enumerate(ordered, start=1)
            ]
        )
    return blocks


def build_experiment(
    keyword_stimuli: list[Stimulus],
    intent_stimuli: list[Stimulus],
    participant_id: str,
    session_id: str,
    base_seed: int,
    imagery_repetitions_per_class: int,
    soft_read_repetitions_per_active_class: int,
    blocks_per_task: int,
) -> tuple[int, list[tuple[str, list[Trial]]]]:
    seed = stable_seed(participant_id, session_id, base_seed)
    rng = random.Random(seed)
    task_stimuli = {"keyword": keyword_stimuli, "intent": intent_stimuli}
    experiment = []
    for task in counterbalanced_task_order(participant_id):
        for block in build_task_blocks(
            task_stimuli[task],
            imagery_repetitions_per_class,
            blocks_per_task,
            rng,
        ):
            experiment.append((task, block))
    if soft_read_repetitions_per_active_class < 0:
        raise ValueError("soft-read repetitions cannot be negative")
    stimuli_by_id = {stimulus.class_id: stimulus for stimulus in keyword_stimuli + intent_stimuli}
    word_order = dict.fromkeys(
        trial.class_id for _, block in experiment for trial in block
        if not trial.class_id.endswith("_rest")
    )
    if soft_read_repetitions_per_active_class:
        experiment.append(("soft_read", [
            Trial(stimulus.task, "soft_read", blocks_per_task + 1, index,
                  stimulus.class_id, stimulus.class_name_zh, stimulus.class_name_zh)
            for index, stimulus in enumerate(
                (stimuli_by_id[class_id] for _ in range(soft_read_repetitions_per_active_class)
                 for class_id in word_order), 1
            )
        ]))
    return seed, experiment

