/** Runs on the audio thread. Everything on the connection is 24 kHz mono PCM16, the format the voice agent uses. */

const RATE = 24000;
const FRAME = 480;          // samples in each message: 20 ms
const ENOUGH = RATE * 0.06; // a person's voice arrives in real time, so collect a little before playing it
const TOO_MUCH = RATE * 0.5;
const KEEP = RATE * 0.1;    // when a person's voice falls behind, skip ahead to the last 100 ms
const PAUSE = RATE * 0.2;   // silence this long means it has stopped playing
const NEWS = RATE * 0.25;   // report how much was played this often
const END = RATE * 0.05;    // and when nothing more has come for this long

/** Microphone to PCM16, from whatever rate the device uses. A muted microphone sends silence, so the line stays open. */
class Capture extends AudioWorkletProcessor {
  frame = new Int16Array(FRAME);
  length = 0;
  previous = 0;
  position = 0;  // where the next output sample falls between the previous input sample and this one
  muted = false;

  constructor() {
    super();
    this.port.onmessage = ({ data }) => { this.muted = data.muted; };
  }

  process([[input]], [[output]]) {
    for (let i = 0; i < output.length; i++) {
      const sample = input && !this.muted ? input[i] : 0;
      for (; this.position < 1; this.position += sampleRate / RATE) {
        this.write(this.previous + (sample - this.previous) * this.position);
      }
      this.position -= 1;
      this.previous = sample;
    }
    return true;
  }

  write(value) {
    this.frame[this.length++] = Math.max(-1, Math.min(1, value)) * 32767;
    if (this.length === FRAME) {
      this.port.postMessage(this.frame.buffer, [this.frame.buffer]);
      this.frame = new Int16Array(FRAME);
      this.length = 0;
    }
  }
}

/** Plays PCM16 as it arrives, and reports how much has been played. The assistant's audio comes faster than it plays, so it
 * waits here until it's heard. */
class Playback extends AudioWorkletProcessor {
  queue = [];
  offset = 0;     // how much of the first chunk has been played
  waiting = 0;    // samples in the queue
  received = 0;   // samples since the call began
  reported = 0;
  running = false;
  last = 0;
  silence = PAUSE;
  playing = false;

  constructor() {
    super();
    this.port.onmessage = ({ data }) => (data.flush ? this.flush() : this.add(new Int16Array(data.pcm), data.live));
  }

  add(chunk, live) {
    this.queue.push(chunk);
    this.received += chunk.length;
    this.waiting += chunk.length;
    if (live && this.waiting > TOO_MUCH) while (this.waiting > KEEP) this.drop();
    this.running ||= !live || this.waiting >= ENOUGH;
  }

  drop() {
    this.waiting -= this.queue.shift().length - this.offset;
    this.offset = 0;
  }

  flush() {
    this.queue = [];
    this.offset = this.waiting = 0;
    this.running = false;
    this.silence = PAUSE;
  }

  process(_, [[output]]) {
    for (let i = 0; i < output.length; i++) {
      if (this.running && this.waiting) {
        this.last = this.queue[0][this.offset++] / 32768;
        this.waiting--;
        this.silence = 0;
        if (this.offset === this.queue[0].length) {
          this.queue.shift();
          this.offset = 0;
        }
      } else {
        this.running = false;
        this.last *= 0.97;  // fade out instead of stopping dead, which would click
        this.silence++;
      }
      output[i] = this.last;
    }
    if (this.playing !== (this.silence < PAUSE)) {
      this.playing = !this.playing;
      this.port.postMessage({ playing: this.playing });
    }
    const played = this.received - this.waiting, news = played - this.reported;  // what was dropped won't be heard any more
    if (news >= NEWS || (news && this.silence >= END)) {
      this.reported = played;
      this.port.postMessage({ played });
    }
    return true;
  }
}

registerProcessor("capture", Capture);
registerProcessor("playback", Playback);
