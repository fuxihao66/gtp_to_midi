# Guitar Pro to Odin III MIDI

Split a classic Guitar Pro file into one MIDI file per track, with articulation handling intended for Solemn Tones Odin III.

## Install

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

## Usage

```powershell
python .\gtp_to_odin_midi.py .\song.gp5 -o .\out
```

By default the script uses Odin III's Swift Mode style: normal notes stay in a mid velocity range, palm mutes become low velocity notes, dead notes become very low velocity notes, and pinch harmonics become high velocity notes.

If you have the exact Odin III keyswitch table, copy `odin3_mapping.example.json`, fill the `keyswitches` values, then run:

```powershell
python .\gtp_to_odin_midi.py .\song.gp5 -o .\out -c .\my_odin3_mapping.json --articulation-mode both
```

Keyswitch values can be MIDI numbers like `24` or note names like `C0`. The script uses the common MIDI convention where `C4` is note 60.

## Notes

- Supported input: `.gp3`, `.gp4`, `.gp5`.
- Not supported directly: modern `.gp`, `.gpz`, `.gpx`. Export those from Guitar Pro as GP5 first.
- Each non-percussion Guitar Pro track becomes a separate `.mid`.
- Track tuning is read from the Guitar Pro file, so low tunings and extended-range guitars are preserved.
- Use `--include-percussion` if you also want drum tracks.
