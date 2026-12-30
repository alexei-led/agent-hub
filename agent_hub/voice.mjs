// Speech to text with tinyasr (WebAssembly): node voice.mjs FOLDER TERMS SOUND prints the text.
import { execFileSync } from "node:child_process";
import { mkdtempSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const [folder, terms, sound] = process.argv.slice(2);
const LANGUAGES = "ru,en,uk";
const TERM_SCORE = 2; // from 3 on, the terms push out what the user said
const now = () => performance.now() / 1000;
const part = (name) => new Uint8Array(readFileSync(join(folder, name)));
const fail = (why) => {
  console.error(why);
  process.exit(1);
};

// tinyasr reads mono samples of 32 bits at 16 kHz.
function samples(file) {
  const place = mkdtempSync(join(tmpdir(), "agent-hub-voice-"));
  try {
    const wave = join(place, "sound.wav");
    execFileSync("afconvert", ["-f", "WAVE", "-d", "LEF32@16000", "-c", "1", file, wave], { stdio: "pipe" });
    const data = readFileSync(wave);
    for (let at = 12; at + 8 <= data.length; ) {
      const size = data.readUInt32LE(at + 4);
      if (data.toString("latin1", at, at + 4) === "data")
        return new Uint8Array(data.subarray(at + 8, at + 8 + size - (size % 4)));
      at += 8 + size + (size % 2);
    }
  } catch {
    // The user reads the line below, not the reason of afconvert.
  } finally {
    rmSync(place, { recursive: true, force: true });
  }
  return fail("cannot read this sound");
}

const pcm = samples(sound);
const { instance } = await WebAssembly.instantiate(part("tinyasr.wasm"), { env: { now } });
const lib = instance.exports;
const memory = () => new Uint8Array(lib.memory.buffer);
const put = (data) => {
  const at = lib.tinyasr_alloc(data.length);
  memory().set(data, at);
  return at;
};
const put0 = (text) => put(new TextEncoder().encode(`${text}\0`));
const read = (at) => {
  const all = memory();
  return new TextDecoder().decode(all.slice(at, all.indexOf(0, at)));
};

const why = lib.tinyasr_alloc(512);
const vad = part("silero_vad.onnx"),
  vadAt = put(vad);
const model = part("en-ru-uk.tzf");
const models = lib.tinyasr_load(put(model), model.length, vadAt, vad.length, why, 512);
if (!models) fail(read(why));
const paragraphs = part("tinypar.tpar");
lib.tinyasr_set_para(models, put(paragraphs), paragraphs.length, why, 512);
const pcmAt = put(pcm),
  length = pcm.length / 4;

// tinyasr takes one language, and it does not find the language itself.
const guess = part("tinylid.bin"),
  detector = lib.tinylid_load(put(guess), guess.length),
  language = lib.tinyasr_alloc(32);
if (!detector) fail("cannot load the language model");
lib.tinylid_set_vad(detector, vadAt, vad.length);
if (lib.tinylid_detect(detector, pcmAt, length, put0(LANGUAGES), language, 32, 0) !== 1)
  fail("no speech in the sound");

const file = lib.tinyasr_file_new(models, language, 0, why, 512);
if (!file) fail(read(why));
// The terms go in as a description: tinyasr joins the neighbours in a title into pairs.
if (terms.trim())
  lib.tinyasr_file_set_context(file, put0(""), put0(terms.split("\n").join(".\n")), put0(""), TERM_SCORE);
lib.tinyasr_file_push(file, pcmAt, length);
lib.tinyasr_file_finish(file);
let text = "";
for (let at = lib.tinyasr_file_next(file); at; at = lib.tinyasr_file_next(file))
  for (const word of JSON.parse(read(at))) text += /^\n+$/.test(word.text) ? word.text : ` ${word.text}`;
text = text.replace(/ *\n */g, "\n").trim();
if (!text) fail("no speech in the sound");
console.log(text);
