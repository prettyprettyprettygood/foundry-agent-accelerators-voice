/** The microphone and the speaker, both as 24 kHz mono PCM16. Open them from a click, or the browser keeps them silent. */

import { toast } from "./dom.js";

const WORKLETS = "/static/worklets.js";

const WHY = {
  NotAllowedError: "The browser is blocking the microphone. You can allow it next to the page's address.",
  NotFoundError: "No microphone was found.",
  NotReadableError: "Another app is using the microphone.",
};

/** A device can open and then do nothing, while the context says "running". Its clock only moves if it works. */
async function starts(context) {
  const giveUp = performance.now() + 3000;
  while (context.currentTime < 0.05) {
    if (performance.now() > giveUp) throw new Error("The device doesn't respond.");
    await new Promise((done) => setTimeout(done, 20));
  }
}

/** How loud it is right now, from 0 to about 1. */
class Meter {
  constructor(context) {
    this.node = new AnalyserNode(context, { fftSize: 512 });
    this.samples = new Float32Array(this.node.fftSize);
  }

  read() {
    this.node.getFloatTimeDomainData(this.samples);
    const power = this.samples.reduce((sum, value) => sum + value * value, 0) / this.samples.length;
    return Math.min(1, Math.sqrt(power) * 5);
  }
}

class Speaker {
  /** `onReport` gets `{playing}` when sound starts and when it has stopped, and `{played}`: how many samples so far. */
  static async open(onReport) {
    const speaker = new Speaker();
    speaker.context = new AudioContext({ sampleRate: 24000, latencyHint: "interactive" });
    try {
      await speaker.context.audioWorklet.addModule(WORKLETS);
      await starts(speaker.context);
    } catch (error) {
      speaker.close();
      throw error;
    }
    speaker.player = new AudioWorkletNode(speaker.context, "playback", { numberOfInputs: 0, outputChannelCount: [1] });
    speaker.player.port.onmessage = ({ data }) => onReport(data);
    speaker.meter = new Meter(speaker.context);
    speaker.player.connect(speaker.meter.node).connect(speaker.context.destination);
    return speaker;
  }

  /** `live` is for a person's voice, which must stay close to real time. The assistant's is played in full. */
  play(pcm, live) {
    this.player.port.postMessage({ pcm, live }, [pcm]);
  }

  flush() {
    this.player.port.postMessage({ flush: true });
  }

  close() {
    this.context.close();
  }
}

class Microphone {
  /** `onFrame` gets 20 ms at a time, `onLost` is called if the device goes away. Fails with a sentence to show. */
  static async open(onFrame, onLost) {
    const microphone = new Microphone();
    microphone.context = new AudioContext({ latencyHint: "interactive" });
    try {
      microphone.stream = await navigator.mediaDevices.getUserMedia({
        audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true } });
      await microphone.context.audioWorklet.addModule(WORKLETS);
      await starts(microphone.context);
    } catch (error) {
      microphone.close();
      throw new Error(WHY[error.name] ?? "The microphone couldn't be started.");
    }
    microphone.connect(onFrame);
    microphone.stream.getAudioTracks()[0].onended = onLost;
    return microphone;
  }

  connect(onFrame) {
    this.capture = new AudioWorkletNode(this.context, "capture", { outputChannelCount: [1] });
    this.capture.port.onmessage = ({ data }) => onFrame(data);
    this.meter = new Meter(this.context);
    const source = this.context.createMediaStreamSource(this.stream);
    const filters = this.context.sampleRate > 24000 ? this.antiAliasing() : [];
    [...filters, this.meter.node, this.capture].reduce((from, to) => from.connect(to), source)
      .connect(this.context.destination);  // silent, but some browsers only run what leads somewhere
  }

  /** Takes out what 24 kHz can't represent: a fourth-order Butterworth low-pass, as two filters with Q in decibels. */
  antiAliasing() {
    return [-5.33, 2.32].map((Q) => new BiquadFilterNode(this.context, { type: "lowpass", frequency: 10500, Q }));
  }

  set muted(muted) {
    this.capture.port.postMessage({ muted });
  }

  close() {
    this.stream?.getTracks().forEach((track) => track.stop());
    this.context.close();
  }
}

/** The sound of one call. If the speaker or microphone doesn't work, it says so and the call goes on in writing. */
export class Sound {
  speaker = null;
  microphone = null;
  muted = false;
  playing = false;
  closed = false;
  opening = {};  // what the browser is still working on
  missed = 0;    // samples that came before there was a speaker

  /** `onFrame` gets what the microphone hears, 20 ms at a time. `onChange` runs when the speaker or microphone comes or goes.
   * `onPlayed` gets the number of samples that are done so far, a few times a second while the speaker plays. */
  constructor(onFrame, onChange, onPlayed = () => {}) {
    this.onFrame = onFrame;
    this.onChange = onChange;
    this.onPlayed = onPlayed;
  }

  /** Must run straight from a click. Opens what isn't open yet. */
  async open({ microphone }) {
    await Promise.all([this.once("speaker", () => this.openSpeaker()), microphone && this.once("microphone", () => this.openMicrophone())]);
  }

  /** Another click while the browser asks for permission waits for the same microphone. A second one would stay on, and nobody would know. */
  once(device, open) {
    return this[device] ?? (this.opening[device] ??= open().finally(() => {
      delete this.opening[device];
      if (this.closed) this.close();  // the call ended meanwhile
      else this.onChange();
    }));
  }

  async openSpeaker() {
    try {
      this.speaker = await Speaker.open(({ playing, played }) => {
        if (played === undefined) this.playing = playing;
        else this.onPlayed(this.missed + played);
      });
    } catch {
      toast("This browser can't play sound, so the call goes on in writing.", "bad");
    }
  }

  async openMicrophone() {
    try {
      this.microphone = await Microphone.open(this.onFrame, () => {
        this.dropMicrophone();
        toast("The microphone was disconnected. You can type, or turn it on again.", "bad");
        this.onChange();
      });
    } catch (error) {
      toast(`${error.message} You can type instead.`, "bad");
    }
  }

  dropMicrophone() {
    this.microphone?.close();
    this.microphone = null;
    this.muted = false;
  }

  toggleMute() {
    this.muted = this.microphone.muted = !this.muted;
  }

  play(pcm, live) {
    if (this.speaker) this.speaker.play(pcm, live);
    else this.missed += pcm.byteLength / 2;
  }

  flush() {
    this.speaker?.flush();
  }

  /** How loud whoever is talking is. */
  level() {
    return Math.max(this.playing ? this.speaker?.meter.read() ?? 0 : 0, this.microphone && !this.muted ? this.microphone.meter.read() : 0);
  }

  close() {
    this.closed = true;
    this.dropMicrophone();
    this.speaker?.close();
    this.speaker = null;
    this.playing = false;
  }
}

/** What the microphone button should look like: icon, label, and whether it needs attention. */
export function microphoneButton(sound) {
  if (!sound) return { shape: "micOff", label: "Turn on sound" };  // the page was loaded during the call, and nobody has clicked yet
  if (!sound.microphone) return { shape: "micOff", label: "Turn on microphone" };
  return sound.muted ? { shape: "micOff", label: "Unmute" } : { shape: "mic", label: "Mute" };
}
