"""Collect cued viewing EEG and match new epochs to calibrated intent classes."""
import argparse
import csv
import json
import random
from pathlib import Path

ROOT = Path(__file__).resolve().parent
MIN_VIEW_SECONDS = 2.0
OPENING_REST_SECONDS = 60.0


def load_gallery():
    with (ROOT / "stimuli_manifest_intent.csv").open(encoding="utf-8-sig", newline="") as handle:
        gallery = {}
        for row in csv.DictReader(handle):
            key = int(row["stimulus_id"])
            image = (ROOT / row["file"]).resolve()
            if key in gallery or not image.is_relative_to(ROOT / "stimuli" / "intent") or not image.is_file():
                raise ValueError(f"Duplicate ID or invalid image path: {key}, {row['file']}")
            gallery[key] = row
        if not gallery:
            raise ValueError("Gallery manifest is empty.")
        return gallery


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["validate", "discover", "calibrate", "match"])
    parser.add_argument("--stream", help="Exact LSL EEG stream name")
    parser.add_argument("--profile", type=Path, default=Path("intent_profile.npz"))
    parser.add_argument("--ids", nargs="+", type=int, default=[26, 95, 94, 80])
    parser.add_argument("--repeats", type=int, default=12)
    parser.add_argument("--margin", type=float, default=0.1)
    parser.add_argument("--advance-key", default="space", type=str.lower,
                        help="Keyboard key used to advance after each EEG window (default: space)")
    args = parser.parse_args()
    if not args.advance_key.strip() or args.advance_key == "escape":
        parser.error("Choose an advance key other than Escape.")
    if args.mode != "discover":
        gallery = load_gallery()
    if args.mode == "validate":
        print(f"Validated {len(gallery)} gallery image paths.")
        return
    if args.repeats < 2 or args.margin < 0:
        parser.error("Use at least two repeats and a nonnegative margin.")

    import pylsl

    streams = pylsl.resolve_byprop("type", "EEG", timeout=4)
    for stream in streams:
        print(stream.name(), stream.source_id(), stream.channel_count(), stream.nominal_srate())
    if args.mode == "discover":
        if not streams:
            print("No LSL stream of type EEG found.")
        return
    selected = [stream for stream in streams if not args.stream or stream.name() == args.stream]
    if len(selected) != 1:
        parser.exit(1, "Expected one EEG stream. Run discover and specify --stream.\n")

    import numpy as np

    inlet = pylsl.StreamInlet(selected[0], processing_flags=pylsl.proc_clocksync)
    inlet.open_stream(timeout=5)
    try:
        info = inlet.info(timeout=5)
        rate = info.nominal_srate()
        if rate < 64:
            raise RuntimeError("Expected regularly sampled EEG at 64 Hz or higher.")
        signature = json.dumps([info.name(), info.source_id(), rate, info.channel_count(), info.desc().as_string()])

        def epoch(onset):
            samples, stamps = [], []
            deadline = onset + 4
            while pylsl.local_clock() < deadline:
                sample, stamp = inlet.pull_sample(timeout=0.15)
                if sample is None or stamp < onset:
                    continue
                if stamp >= onset + 1:
                    break
                samples.append(sample)
                stamps.append(stamp)
            values = np.asarray(samples)
            if (len(stamps) < rate * 0.85 or stamps[0] - onset > 0.06
                    or stamps[-1] - onset < 0.94 or np.max(np.diff(stamps)) > 0.06
                    or not np.isfinite(values).all()):
                raise RuntimeError("EEG window incomplete or invalid. Check the device stream.")
            return values, np.asarray(stamps) - onset

        def features(values, times):
            bins = np.array([values[(times >= start) & (times < start + 0.125)].mean(axis=0)
                             for start in np.arange(8) / 8])
            return (bins - bins.mean(axis=0)).ravel()

        if args.mode == "match":
            with np.load(args.profile, allow_pickle=False) as profile:
                if profile["signature"].item() != signature:
                    raise RuntimeError("EEG stream or channel configuration differs from calibration.")
                ids, center, scale, templates = (profile[key] for key in ("ids", "center", "scale", "templates"))
            ids = list(map(int, ids))
            def predict(values, times):
                distances = np.linalg.norm(templates - (features(values, times) - center) / scale, axis=1)
                order = np.argsort(distances)
                gap = (distances[order[1]] - distances[order[0]]) / max(distances[order[1]], 1e-9)
                print([(gallery[int(ids[index])]["concept"], round(float(distances[index]), 3)) for index in order[:3]])
                return ids[order[0]] if gap >= args.margin else None
        else:
            ids = sorted(set(args.ids))

        from psychopy import core, event, visual
        from psychopy.hardware import keyboard

        if len(ids) < 2 or any(key not in gallery for key in ids):
            parser.error("Select at least two valid gallery IDs.")
        if args.mode == "calibrate" and args.profile.exists():
            parser.error("Profile exists. Choose a new --profile path.")
        win = visual.Window(size=(1000, 800), units="pix", color="white", waitBlanking=True)
        advance_keyboard = keyboard.Keyboard()
        trials, labels, raw_windows, timestamps = [], [], [], []
        predictions = []
        try:
            pictures = {key: visual.ImageStim(win, image=str(ROOT / gallery[key]["file"]), size=(500, 500))
                        for key in ids}
            visual.TextStim(win, text="Watch the image. Wait for the prompt, then press once.\n"
                            "Operator: SPACE to begin; ESC to stop.", color="black").draw()
            advance_prompt = visual.TextStim(win, text=f"Press {args.advance_key.upper()} to continue",
                                             color="black", pos=(0, -305), height=24)
            win.flip()
            if event.waitKeys(keyList=["space", "escape"])[0] == "escape":
                return
            fixation = visual.TextStim(win, text="+", color="black", height=36)
            fixation.draw()
            win.flip()
            rest_deadline = pylsl.local_clock() + OPENING_REST_SECONDS
            while pylsl.local_clock() < rest_deadline:
                if event.getKeys(keyList=["escape"]):
                    return
                core.wait(0.01)
            event.clearEvents(eventType="keyboard")
            advance_keyboard.clearEvents()
            for _ in range(args.repeats):
                block = ids[:]
                random.shuffle(block)
                for key in block:
                    if event.getKeys(keyList=["escape"]):
                        return
                    win.flip()
                    core.wait(0.75)
                    inlet.flush()
                    pictures[key].draw()
                    onsets = []
                    win.callOnFlip(lambda: onsets.append(pylsl.local_clock()))
                    win.flip()
                    values, times = epoch(onsets[0])
                    while pylsl.local_clock() < onsets[0] + MIN_VIEW_SECONDS:
                        if advance_keyboard.getKeys(keyList=["escape"], waitRelease=False):
                            return
                        core.wait(0.01)
                    if advance_keyboard.getKeys(keyList=["escape"], waitRelease=False):
                        return
                    advance_keyboard.clearEvents()
                    pictures[key].draw()
                    advance_prompt.draw()
                    win.callOnFlip(advance_keyboard.clock.reset)
                    win.flip()
                    while True:
                        if advance_keyboard.getKeys(keyList=["escape"], waitRelease=False):
                            return
                        keys = advance_keyboard.getKeys(keyList=[args.advance_key], waitRelease=True)
                        if any(key.rt is not None and key.rt >= 0 for key in keys):
                            break
                        core.wait(0.01)
                    if args.mode == "match":
                        prediction = predict(values, times)
                        predictions.append((key, prediction))
                        print("Target:", gallery[key]["concept"], "Match:",
                              gallery[prediction]["concept"] if prediction is not None else "uncertain")
                        continue
                    trials.append(features(values, times))
                    labels.append(key)
                    raw_windows.append(values)
                    timestamps.append(times)
        finally:
            win.close()
        if args.mode == "match":
            print(f"Correct: {sum(target == prediction for target, prediction in predictions)}/{len(predictions)}")
            print(f"Rejected: {sum(prediction is None for _, prediction in predictions)}")
            return
        matrix = np.asarray(trials)
        center = matrix.mean(axis=0)
        scale = matrix.std(axis=0)
        scale[scale < max(scale.max() * 0.001, np.finfo(float).tiny)] = 1
        normalized = (matrix - center) / scale
        templates = [normalized[np.asarray(labels) == key].mean(axis=0) for key in ids]
        lengths = np.asarray([len(window) for window in raw_windows])
        with args.profile.open("xb") as handle:
            np.savez_compressed(handle, ids=ids, center=center, scale=scale, templates=templates,
                                signature=signature, labels=labels, lengths=lengths,
                                eeg=np.concatenate(raw_windows), time=np.concatenate(timestamps))
        print(f"Saved {len(labels)} labeled EEG windows to {args.profile}")
    finally:
        inlet.close_stream()


if __name__ == "__main__":
    main()
