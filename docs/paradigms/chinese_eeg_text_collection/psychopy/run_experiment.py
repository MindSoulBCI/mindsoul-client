#!/usr/bin/env python3
"""PsychoPy runner for combined Chinese keyword and intent imagined-speech EEG."""

from __future__ import annotations

import csv
import json
import re
import sys
from datetime import datetime
from pathlib import Path

from psychopy import core, event, gui, visual

from design import build_experiment, load_stimuli
from trigger import TriggerController


ROOT = Path(__file__).resolve().parent
PROTOCOL_ROOT = ROOT.parent


def load_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def validate_identifier(value: str, prefix: str) -> str:
    value = value.strip()
    if not re.fullmatch(rf"{prefix}-[A-Za-z0-9]+", value):
        raise ValueError(f"编号必须采用 {prefix}-001 形式，只能包含字母和数字")
    return value


def write_rows(path: Path, rows: list[dict], delimiter: str = ",") -> None:
    if not rows:
        return
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(dict.fromkeys(key for row in rows for key in row)), delimiter=delimiter)
        writer.writeheader()
        writer.writerows(rows)


def main() -> None:
    config = load_json(ROOT / "experiment_config.json")
    trigger_map = load_json(ROOT / "trigger_map.json")
    info = {
        "participant_id": "sub-001",
        "session_id": "ses-01",
        "operator_id": "op-001",
        "output_directory": str(ROOT / "data"),
        "full_screen": bool(config["display"]["full_screen"]),
    }
    dialog = gui.DlgFromDict(info, title="中文关键词与意图 EEG 实验")
    if not dialog.OK:
        return
    participant_id = validate_identifier(info["participant_id"], "sub")
    session_id = validate_identifier(info["session_id"], "ses")
    operator_id = validate_identifier(info["operator_id"], "op")

    keyword_stimuli = load_stimuli(PROTOCOL_ROOT / "stimuli_keywords.csv", "keyword")
    intent_stimuli = load_stimuli(PROTOCOL_ROOT / "stimuli_intents.csv", "intent")
    seed, blocks = build_experiment(
        keyword_stimuli,
        intent_stimuli,
        participant_id,
        session_id,
        int(config["base_seed"]),
        int(config["imagery_repetitions_per_class"]),
        int(config["soft_read_repetitions_per_active_class"]),
        int(config["blocks_per_task"]),
    )

    expected_ids = {item.class_id for item in keyword_stimuli + intent_stimuli}
    expected_active_ids = {class_id for class_id in expected_ids if not class_id.endswith("_rest")}
    if set(trigger_map["cue"]) != expected_ids or set(trigger_map["imagery"]) != expected_ids:
        raise ValueError("trigger_map.json classes do not match active stimulus CSV files")
    if set(trigger_map["soft_read"]) != expected_active_ids:
        raise ValueError("soft-read triggers must cover every non-rest class exactly once")

    timestamp = datetime.now().strftime("%Y%m%dT%H%M%S")
    session_date = datetime.now().date().isoformat()
    output_dir = Path(info["output_directory"]).expanduser().resolve() / participant_id / session_id
    output_dir.mkdir(parents=True, exist_ok=True)
    stem = f"{participant_id}_{session_id}_task-textimagery_{timestamp}"
    trial_path = output_dir / f"{stem}_trials.csv"
    events_path = output_dir / f"{stem}_events.tsv"
    metadata_path = output_dir / f"{stem}_metadata.json"

    display = config["display"]
    win = visual.Window(
        fullscr=bool(info["full_screen"]),
        screen=int(display["screen_index"]),
        color=display["background_rgb"],
        colorSpace="rgb",
        units="height",
        allowGUI=False,
    )
    text_kwargs = {
        "win": win,
        "color": display["text_rgb"],
        "colorSpace": "rgb",
        "wrapWidth": 1.5,
    }
    if display.get("font"):
        text_kwargs["font"] = display["font"]
    message = visual.TextStim(text_kwargs["win"], color=text_kwargs["color"], colorSpace="rgb", wrapWidth=1.5, height=0.055)
    cue = visual.TextStim(**text_kwargs, height=float(display["cue_height"]))
    imagery_symbol = visual.TextStim(**text_kwargs, text="●", height=float(display["symbol_height"]))
    soft_read_symbol = visual.TextStim(**text_kwargs, text="■", height=float(display["symbol_height"]))
    blank = visual.TextStim(**text_kwargs, text="")
    trigger = TriggerController(config["trigger"], core)
    global_clock = core.Clock()
    timing = config["timing_seconds"]
    trial_rows: list[dict] = []
    event_rows: list[dict] = []
    aborted = False

    def check_abort() -> None:
        nonlocal aborted
        if "escape" in event.getKeys(["escape"]):
            aborted = True
            raise KeyboardInterrupt

    def show_message(text: str, wait_for_space: bool = True) -> None:
        message.text = text
        message.draw()
        win.flip()
        event.clearEvents()
        if wait_for_space:
            while True:
                keys = event.waitKeys(keyList=["space", "escape"])
                if "escape" in keys:
                    raise KeyboardInterrupt
                if "space" in keys:
                    return

    def present_phase(stimulus, duration: float, event_name: str, code: int, context: dict) -> float:
        onset_box = {}

        def on_flip() -> None:
            onset_box["time"] = global_clock.getTime()
            trigger.send(code)

        stimulus.draw()
        win.callOnFlip(on_flip)
        win.flip()
        phase_clock = core.Clock()
        while phase_clock.getTime() < duration:
            stimulus.draw()
            win.flip()
            check_abort()
        onset = onset_box["time"]
        event_rows.append(
            {
                "onset": f"{onset:.6f}",
                "duration": f"{duration:.6f}",
                "trial_type": event_name,
                "value": code,
                **context,
            }
        )
        return onset

    metadata = {
        "participant_id": participant_id,
        "session_id": session_id,
        "operator_id": operator_id,
        "started_at_local": datetime.now().astimezone().isoformat(),
        "experiment_name": config["experiment_name"],
        "random_seed": seed,
        "task_order": [task for task, _ in blocks],
        "imagery_repetitions_per_class": config["imagery_repetitions_per_class"],
        "soft_read_repetitions_per_active_class": config[
            "soft_read_repetitions_per_active_class"
        ],
        "blocks_per_task": config["blocks_per_task"],
        "trigger_backend": config["trigger"]["backend"],
        "status": "running",
    }
    metadata_path.write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")

    try:
        show_message(
            "中文关键词与意图想象实验\n\n"
            "看到文字时先理解和记住，不要提前默念。\n"
            "圆点出现后，在心里自然说出该词一次，不要发声或动嘴。\n"
            "所有圆点区块结束后，看到方块时轻轻读出刚才的词一次。\n"
            "空白休息阶段可以自然眨眼。\n\n"
            "实验员确认已开始记录后按空格。先安静坐好约一分钟，自然呼吸，随后开始任务。"
        )
        trigger.send(int(trigger_map["experiment_start"]))
        present_phase(
            blank, float(timing["opening_rest"]), "opening_rest_onset",
            int(trigger_map["opening_rest_onset"]),
            {"participant_id": participant_id, "session_id": session_id,
             "date": session_date, "condition": "opening_rest"},
        )
        global_trial = 0
        previous_task = None
        for global_block, (task, trials) in enumerate(blocks, start=1):
            if task != previous_task:
                task_name = {"keyword": "关键词", "intent": "意图", "soft_read": "最后一组（■）"}[task]
                show_message(f"下面开始{task_name}。\n\n按空格继续。")
                previous_task = task
            show_message(
                f"准备开始第 {global_block}/{len(blocks)} 个block。\n"
                f"本block共 {len(trials)} 个试次。\n\n实验员确认信号和触发正常后按空格。"
            )
            trigger.send(int(trigger_map[f"block_start_{task}"]))
            for trial in trials:
                global_trial += 1
                context = {
                    "participant_id": participant_id,
                    "session_id": session_id,
                    "date": session_date,
                    "task": trial.task,
                    "condition": trial.condition,
                    "block": global_block,
                    "block_within_task": trial.block_within_task,
                    "trial_index": global_trial,
                    "trial_within_block": trial.trial_within_block,
                    "class_id": trial.class_id,
                    "class_name_zh": trial.class_name_zh,
                    "stimulus_text": trial.stimulus_text,
                }
                if trial.condition == "soft_read":
                    rest_duration = __import__("random").Random(seed + global_trial * 2 + 1).uniform(
                        float(timing["soft_read_rest_min"]),
                        float(timing["soft_read_rest_max"]),
                    )
                else:
                    rest_duration = __import__("random").Random(seed + global_trial * 2 + 1).uniform(
                        float(timing["rest_min"]), float(timing["rest_max"])
                    )
                cue.text = trial.stimulus_text
                cue_onset = present_phase(
                    cue, float(timing["cue"]), "cue_onset", int(trigger_map["cue"][trial.class_id]), context
                )
                delay_onset = present_phase(
                    blank, float(timing["delay"]), "delay_onset", int(trigger_map["delay_onset"]), context
                )
                if trial.condition == "imagery":
                    task_onset = present_phase(
                        imagery_symbol,
                        float(timing["imagery"]),
                        "imagery_onset",
                        int(trigger_map["imagery"][trial.class_id]),
                        context,
                    )
                    imagery_onset = f"{task_onset:.6f}"
                    soft_read_onset = ""
                    task_duration = timing["imagery"]
                else:
                    task_onset = present_phase(
                        soft_read_symbol,
                        float(timing["soft_read"]),
                        "soft_read_onset",
                        int(trigger_map["soft_read"][trial.class_id]),
                        context,
                    )
                    imagery_onset = ""
                    soft_read_onset = f"{task_onset:.6f}"
                    task_duration = timing["soft_read"]
                rest_onset = present_phase(
                    blank,
                    rest_duration,
                    "rest_onset",
                    int(trigger_map["rest_onset"]),
                    context,
                )
                trial_rows.append(
                    {
                        **context,
                        "random_seed": seed,
                        "baseline_onset": "",
                        "cue_onset": f"{cue_onset:.6f}",
                        "delay_onset": f"{delay_onset:.6f}",
                        "imagery_onset": imagery_onset,
                        "soft_read_onset": soft_read_onset,
                        "task_onset": f"{task_onset:.6f}",
                        "rest_onset": f"{rest_onset:.6f}",
                        "task_duration": task_duration,
                        "attention_probe": 0,
                        "probe_correct": "",
                        "completed": 1,
                        "exclude_reason": "",
                        "operator_note": "",
                    }
                )
            trigger.send(int(trigger_map["block_end"]))
            write_rows(trial_path, trial_rows)
            write_rows(events_path, event_rows, delimiter="\t")
            if global_block < len(blocks):
                show_message("本block结束。\n\n请休息，实验员确认后按空格继续。")
        trigger.send(int(trigger_map["experiment_end"]))
        show_message("实验结束，谢谢配合。\n\n实验员按空格关闭程序。")
        metadata["status"] = "completed"
    except KeyboardInterrupt:
        metadata["status"] = "aborted"
    except Exception as exc:
        metadata["status"] = "error"
        metadata["error"] = f"{type(exc).__name__}: {exc}"
        raise
    finally:
        metadata["finished_at_local"] = datetime.now().astimezone().isoformat()
        metadata["completed_trials"] = len(trial_rows)
        metadata["aborted"] = aborted or metadata["status"] == "aborted"
        write_rows(trial_path, trial_rows)
        write_rows(events_path, event_rows, delimiter="\t")
        metadata_path.write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")
        trigger.close()
        win.close()
        core.quit()


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"ERROR: {type(exc).__name__}: {exc}", file=sys.stderr)
        raise

