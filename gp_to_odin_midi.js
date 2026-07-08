#!/usr/bin/env node

const fs = require('fs');
const path = require('path');
const alphaTab = require('@coderline/alphatab');

const DynamicValue = {
  PPP: 0,
  PP: 1,
  F: 5,
  FF: 6,
  FFF: 7,
  PPPPPP: 10
};

function usage() {
  console.error('Usage: node gp_to_odin_midi.js <input.gp|input.gpz> [-o output-dir]');
}

function sanitizeFilename(name) {
  const cleaned = String(name || 'track').replace(/[<>:"/\\|?*\x00-\x1f]+/g, '_').trim().replace(/[. ]+$/g, '');
  return cleaned || 'track';
}

function parseArgs(argv) {
  const args = { input: null, outputDir: null };
  for (let i = 2; i < argv.length; i++) {
    const arg = argv[i];
    if ((arg === '-o' || arg === '--output-dir') && i + 1 < argv.length) {
      args.outputDir = argv[++i];
    } else if (!args.input) {
      args.input = arg;
    } else {
      throw new Error(`Unexpected argument: ${arg}`);
    }
  }
  if (!args.input) {
    usage();
    process.exit(2);
  }
  if (!args.outputDir) {
    const parsed = path.parse(args.input);
    args.outputDir = path.join(parsed.dir, `${parsed.name}_midi`);
  }
  return args;
}

function walkNotes(trackObject, visitor) {
  for (const staff of trackObject.staves || []) {
    for (const bar of staff.bars || []) {
      for (const voice of bar.voices || []) {
        for (const beat of voice.beats || []) {
          for (const note of beat.notes || []) {
            visitor(note, beat);
          }
        }
      }
    }
  }
}

function applyOdinSwiftDynamics(trackObject) {
  const stats = {
    notes: 0,
    palmMute: 0,
    dead: 0,
    naturalHarmonic: 0,
    pinchHarmonic: 0
  };

  walkNotes(trackObject, note => {
    stats.notes += 1;

    if (note.isdead) {
      note.dynamics = DynamicValue.PPP;
      stats.dead += 1;
    } else if (note.ispalmmute) {
      note.dynamics = DynamicValue.PP;
      stats.palmMute += 1;
    } else if (note.harmonictype === 4) {
      note.dynamics = DynamicValue.FFF;
      stats.pinchHarmonic += 1;
    } else if (note.harmonictype && note.harmonictype !== 0) {
      note.dynamics = DynamicValue.FF;
      stats.naturalHarmonic += 1;
    }
  });

  return stats;
}

function cloneScoreWithSingleTrack(scoreObject, trackIndex) {
  const clone = JSON.parse(JSON.stringify(scoreObject));
  clone.tracks = [clone.tracks[trackIndex]];
  return clone;
}

function generateMidi(score, settings) {
  const midi = new alphaTab.midi.MidiFile();
  const handler = new alphaTab.midi.AlphaSynthMidiFileHandler(midi, true);
  const generator = new alphaTab.midi.MidiFileGenerator(score, settings, handler);
  generator.generate();
  return Buffer.from(midi.toBinary());
}

function main() {
  const args = parseArgs(process.argv);
  const inputPath = path.resolve(args.input);
  const outputDir = path.resolve(args.outputDir);

  const settings = new alphaTab.Settings();
  const input = new Uint8Array(fs.readFileSync(inputPath));
  const score = alphaTab.importer.ScoreLoader.loadScoreFromBytes(input, settings);
  const scoreObject = JSON.parse(alphaTab.model.JsonConverter.scoreToJson(score));

  fs.mkdirSync(outputDir, { recursive: true });

  console.log(`title: ${score.title || scoreObject.title || path.basename(inputPath)}`);
  console.log(`tracks: ${scoreObject.tracks.length}`);

  for (let i = 0; i < scoreObject.tracks.length; i++) {
    const originalTrack = scoreObject.tracks[i];
    const singleTrackObject = cloneScoreWithSingleTrack(scoreObject, i);
    const stats = applyOdinSwiftDynamics(singleTrackObject.tracks[0]);
    const singleScore = alphaTab.model.JsonConverter.jsonToScore(JSON.stringify(singleTrackObject), settings);
    const midiBytes = generateMidi(singleScore, settings);
    const fileName = `${String(i + 1).padStart(2, '0')}_${sanitizeFilename(originalTrack.name)}.mid`;
    const outputPath = path.join(outputDir, fileName);
    fs.writeFileSync(outputPath, midiBytes);
    console.log(`wrote ${outputPath} (${stats.notes} notes, p.m. ${stats.palmMute}, dead ${stats.dead}, harmonics ${stats.naturalHarmonic + stats.pinchHarmonic})`);
  }
}

try {
  main();
} catch (error) {
  console.error(error && error.stack ? error.stack : String(error));
  process.exit(1);
}
