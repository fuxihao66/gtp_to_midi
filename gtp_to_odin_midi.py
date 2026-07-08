#!/usr/bin/env python
from __future__ import annotations

import argparse
import copy
import json
import re
import sys
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from typing import Any

import guitarpro
from guitarpro import models
from mido import Message, MetaMessage, MidiFile, MidiTrack, bpm2tempo


PPQ = models.Duration.quarterTime


DEFAULT_PROFILE: dict[str, Any] = {
    "articulation_mode": "swift",
    "midi_channel": 0,
    "program": None,
    "normal_velocity_range": [72, 96],
    "swift_velocities": {
        "dead": 18,
        "palm_mute": 34,
        "natural_harmonic": 112,
        "pinch_harmonic": 124,
    },
    "duration_scale": {
        "dead": 0.35,
        "staccato": 0.5,
    },
    "keyswitch_velocity": 100,
    "keyswitch_duration_ticks": 60,
    "keyswitch_lead_ticks": 12,
    "hold_keyswitches": False,
    "keyswitches": {
        "normal": None,
        "dead": None,
        "palm_mute": None,
        "staccato": None,
        "slide": None,
        "hammer": None,
        "bend": None,
        "natural_harmonic": None,
        "pinch_harmonic": None,
        "tremolo_picking": None,
        "vibrato": None,
        "tap": None,
        "slap": None,
        "pop": None,
    },
}


@dataclass
class NoteEvent:
    start: int
    end: int
    pitch: int
    velocity: int
    articulations: set[str]


def deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    result = copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = deep_merge(result[key], value)
        else:
            result[key] = value
    return result


def load_profile(path: Path | None) -> dict[str, Any]:
    profile = copy.deepcopy(DEFAULT_PROFILE)
    if path:
        with path.open("r", encoding="utf-8") as fh:
            profile = deep_merge(profile, json.load(fh))
    mode = profile["articulation_mode"]
    if mode not in {"swift", "keyswitch", "both"}:
        raise ValueError("articulation_mode must be one of: swift, keyswitch, both")
    return profile


def sanitize_filename(name: str) -> str:
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", name).strip(" .")
    return name or "track"


def ticks(value: int | float | Fraction) -> int:
    return max(0, int(round(float(value))))


def clamp(value: int, low: int = 1, high: int = 127) -> int:
    return max(low, min(high, value))


def scale_velocity(gp_velocity: int, low: int, high: int) -> int:
    gp_low = models.Velocities.minVelocity
    gp_high = models.Velocities.forteFortissimo
    ratio = (clamp(gp_velocity, gp_low, gp_high) - gp_low) / (gp_high - gp_low)
    return clamp(round(low + ratio * (high - low)))


NOTE_NAME_RE = re.compile(r"^([A-Ga-g])([#b]?)(-?\d+)$")
SEMITONES = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}


def note_name_to_midi(value: str | int | None) -> int | None:
    if value is None or isinstance(value, int):
        return value
    text = str(value).strip()
    if text.isdigit() or (text.startswith("-") and text[1:].isdigit()):
        return int(text)
    match = NOTE_NAME_RE.match(text)
    if not match:
        raise ValueError(f"invalid MIDI note name: {value!r}")
    note, accidental, octave_text = match.groups()
    semitone = SEMITONES[note.upper()]
    if accidental == "#":
        semitone += 1
    elif accidental == "b":
        semitone -= 1
    octave = int(octave_text)
    return (octave + 1) * 12 + semitone


def beat_start(beat: models.Beat, first_tick: int) -> int:
    if beat.start is None:
        return ticks(beat.voice.measure.start - first_tick)
    return ticks(beat.start - first_tick)


def note_duration(note: models.Note, profile: dict[str, Any]) -> int:
    duration = note.beat.duration.time * note.durationPercent
    scale = 1.0
    effect = note.effect
    if note.type == models.NoteType.dead:
        scale = min(scale, float(profile["duration_scale"]["dead"]))
    if effect.staccato:
        scale = min(scale, float(profile["duration_scale"]["staccato"]))
    return max(1, ticks(duration * scale))


def note_articulations(note: models.Note) -> set[str]:
    effect = note.effect
    beat_effect = note.beat.effect
    articulations: set[str] = set()

    if note.type == models.NoteType.dead:
        articulations.add("dead")
    if effect.palmMute:
        articulations.add("palm_mute")
    if effect.staccato:
        articulations.add("staccato")
    if effect.hammer:
        articulations.add("hammer")
    if effect.slides:
        articulations.add("slide")
    if effect.isBend:
        articulations.add("bend")
    if effect.isTremoloPicking:
        articulations.add("tremolo_picking")
    if effect.vibrato or beat_effect.vibrato:
        articulations.add("vibrato")
    if isinstance(effect.harmonic, models.PinchHarmonic):
        articulations.add("pinch_harmonic")
    elif isinstance(effect.harmonic, models.NaturalHarmonic):
        articulations.add("natural_harmonic")
    elif effect.isHarmonic:
        articulations.add("natural_harmonic")

    if beat_effect.slapEffect == models.SlapEffect.tapping:
        articulations.add("tap")
    elif beat_effect.slapEffect == models.SlapEffect.slapping:
        articulations.add("slap")
    elif beat_effect.slapEffect == models.SlapEffect.popping:
        articulations.add("pop")

    return articulations or {"normal"}


def odin_velocity(note: models.Note, articulations: set[str], profile: dict[str, Any]) -> int:
    mode = profile["articulation_mode"]
    if mode == "keyswitch":
        velocity = int(note.velocity)
    else:
        low, high = profile["normal_velocity_range"]
        velocity = scale_velocity(int(note.velocity), int(low), int(high))
        swift = profile["swift_velocities"]
        if "dead" in articulations:
            velocity = int(swift["dead"])
        elif "palm_mute" in articulations:
            velocity = int(swift["palm_mute"])
        elif "pinch_harmonic" in articulations:
            velocity = int(swift["pinch_harmonic"])
        elif "natural_harmonic" in articulations:
            velocity = int(swift["natural_harmonic"])

    if note.effect.heavyAccentuatedNote:
        velocity += 14
    elif note.effect.accentuatedNote:
        velocity += 8
    if note.effect.ghostNote:
        velocity -= 18
    return clamp(velocity)


def collect_note_events(
    track: models.Track,
    first_tick: int,
    profile: dict[str, Any],
) -> list[NoteEvent]:
    events: list[NoteEvent] = []
    active_ties: dict[tuple[int, int], int] = {}

    for measure in track.measures:
        for voice in measure.voices:
            for beat in voice.beats:
                start = beat_start(beat, first_tick)
                for note in beat.notes:
                    if note.type == models.NoteType.rest:
                        continue
                    pitch = clamp(int(note.realValue), 0, 127)
                    end = start + note_duration(note, profile)
                    key = (int(note.string), pitch)

                    if note.type == models.NoteType.tie:
                        existing = active_ties.get(key)
                        if existing is not None and events[existing].end >= start - 2:
                            events[existing].end = max(events[existing].end, end)
                        continue

                    articulations = note_articulations(note)
                    velocity = odin_velocity(note, articulations, profile)
                    events.append(NoteEvent(start, end, pitch, velocity, articulations))
                    active_ties[key] = len(events) - 1

    return events


def collect_tempo_events(song: models.Song, first_tick: int) -> list[tuple[int, int]]:
    tempos: dict[int, int] = {0: int(song.tempo or 120)}
    for track in song.tracks:
        for measure in track.measures:
            for voice in measure.voices:
                for beat in voice.beats:
                    change = beat.effect.mixTableChange
                    if change and change.tempo:
                        tempos[beat_start(beat, first_tick)] = int(change.tempo.value)
    return sorted(tempos.items())


def collect_time_signatures(song: models.Song, first_tick: int) -> list[tuple[int, int, int]]:
    signatures: dict[int, tuple[int, int]] = {}
    for header in song.measureHeaders:
        start = ticks(header.start - first_tick)
        signature = header.timeSignature
        signatures[start] = (int(signature.numerator), int(signature.denominator.value))
    return [(start, num, den) for start, (num, den) in sorted(signatures.items())]


def add_event(events: list[tuple[int, int, Message | MetaMessage]], tick: int, priority: int, message: Message | MetaMessage) -> None:
    events.append((max(0, tick), priority, message))


def articulation_order(articulations: set[str]) -> list[str]:
    order = [
        "dead",
        "palm_mute",
        "pinch_harmonic",
        "natural_harmonic",
        "staccato",
        "slide",
        "hammer",
        "bend",
        "tremolo_picking",
        "vibrato",
        "tap",
        "slap",
        "pop",
    ]
    return [name for name in order if name in articulations]


def write_track_midi(
    song: models.Song,
    track: models.Track,
    output_path: Path,
    profile: dict[str, Any],
    preserve_gp_channel: bool,
) -> tuple[int, set[str]]:
    first_tick = int(song.measureHeaders[0].start) if song.measureHeaders else PPQ
    channel = int(track.channel.channel % 16) if preserve_gp_channel else int(profile["midi_channel"])
    midi = MidiFile(ticks_per_beat=PPQ)
    midi_track = MidiTrack()
    midi.tracks.append(midi_track)

    raw_events: list[tuple[int, int, Message | MetaMessage]] = []
    add_event(raw_events, 0, 0, MetaMessage("track_name", name=track.name or f"Track {track.number}", time=0))

    for start, bpm in collect_tempo_events(song, first_tick):
        add_event(raw_events, start, 0, MetaMessage("set_tempo", tempo=bpm2tempo(bpm), time=0))

    for start, numerator, denominator in collect_time_signatures(song, first_tick):
        add_event(
            raw_events,
            start,
            0,
            MetaMessage("time_signature", numerator=numerator, denominator=denominator, time=0),
        )

    program = profile["program"]
    if program is None and not track.isPercussionTrack:
        program = track.channel.instrument
    if program is not None:
        add_event(raw_events, 0, 1, Message("program_change", program=clamp(int(program), 0, 127), channel=channel, time=0))

    add_event(raw_events, 0, 1, Message("control_change", control=7, value=clamp(track.channel.volume, 0, 127), channel=channel, time=0))
    add_event(raw_events, 0, 1, Message("control_change", control=10, value=clamp(track.channel.balance, 0, 127), channel=channel, time=0))

    used_articulations: set[str] = set()
    missing_keyswitches: set[str] = set()
    note_events = collect_note_events(track, first_tick, profile)
    mode = profile["articulation_mode"]
    keyswitches = profile["keyswitches"]

    for event in note_events:
        used_articulations.update(event.articulations)

        if mode in {"keyswitch", "both"}:
            for articulation in articulation_order(event.articulations):
                key = note_name_to_midi(keyswitches.get(articulation))
                if key is None:
                    if articulation != "normal":
                        missing_keyswitches.add(articulation)
                    continue
                ks_start = max(0, event.start - int(profile["keyswitch_lead_ticks"]))
                if profile["hold_keyswitches"]:
                    ks_end = event.end
                else:
                    ks_end = ks_start + int(profile["keyswitch_duration_ticks"])
                add_event(raw_events, ks_start, 2, Message("note_on", note=key, velocity=int(profile["keyswitch_velocity"]), channel=channel, time=0))
                add_event(raw_events, ks_end, 0, Message("note_off", note=key, velocity=0, channel=channel, time=0))

        add_event(raw_events, event.start, 3, Message("note_on", note=event.pitch, velocity=event.velocity, channel=channel, time=0))
        add_event(raw_events, event.end, 0, Message("note_off", note=event.pitch, velocity=0, channel=channel, time=0))

    raw_events.sort(key=lambda item: (item[0], item[1]))
    last_tick = 0
    for tick, _priority, message in raw_events:
        message.time = tick - last_tick
        midi_track.append(message)
        last_tick = tick
    midi_track.append(MetaMessage("end_of_track", time=0))

    output_path.parent.mkdir(parents=True, exist_ok=True)
    midi.save(output_path)
    return len(note_events), missing_keyswitches


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Split a Guitar Pro file into one MIDI file per track, with Odin III friendly articulations.",
    )
    parser.add_argument("input", type=Path, help="Input .gp3/.gp4/.gp5 Guitar Pro file")
    parser.add_argument("-o", "--output-dir", type=Path, default=Path("out"), help="Directory for exported MIDI files")
    parser.add_argument("-c", "--config", type=Path, help="Optional JSON mapping based on odin3_mapping.example.json")
    parser.add_argument(
        "--articulation-mode",
        choices=["swift", "keyswitch", "both"],
        help="Override config articulation mode. swift uses Odin velocity ranges; keyswitch inserts configured notes.",
    )
    parser.add_argument("--include-percussion", action="store_true", help="Export percussion tracks too")
    parser.add_argument("--preserve-gp-channel", action="store_true", help="Keep each Guitar Pro track's original MIDI channel")
    parser.add_argument("--encoding", default="cp1252", help="Guitar Pro text encoding, default: cp1252")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    profile = load_profile(args.config)
    if args.articulation_mode:
        profile["articulation_mode"] = args.articulation_mode

    if args.input.suffix.lower() in {".gp", ".gpz", ".gpx"}:
        print(
            "This script uses pyguitarpro, which supports classic Guitar Pro formats such as .gp3/.gp4/.gp5. "
            "Please export this file from Guitar Pro as GP5 first.",
            file=sys.stderr,
        )
        return 2

    with args.input.open("rb") as fh:
        song = guitarpro.parse(fh, encoding=args.encoding)

    exported = 0
    for track in song.tracks:
        if track.isPercussionTrack and not args.include_percussion:
            continue
        filename = f"{track.number:02d}_{sanitize_filename(track.name)}.mid"
        output_path = args.output_dir / filename
        note_count, missing_keyswitches = write_track_midi(song, track, output_path, profile, args.preserve_gp_channel)
        exported += 1
        print(f"wrote {output_path} ({note_count} notes)")
        if missing_keyswitches:
            missing = ", ".join(sorted(missing_keyswitches))
            print(f"  warning: no keyswitch configured for: {missing}", file=sys.stderr)

    if exported == 0:
        print("No tracks exported. Use --include-percussion if the file only contains percussion tracks.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
