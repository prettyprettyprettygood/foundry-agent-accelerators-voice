/** Reads aloud what has no sound of its own: the simulator's replies, and what the page has to say when the assistant can't. Only voices
 * installed on this device are used, so the text goes nowhere else. */

export class Reader {
  static calm = Promise.resolve();
  read = new Map();  // how much of each line has been read so far

  static voice() {
    const voices = (window.speechSynthesis?.getVoices() ?? []).filter((voice) => voice.localService);
    return voices.find((voice) => voice.lang === "en-US" && voice.default) ?? voices.find((voice) => voice.lang === "en-US")
      ?? voices.find((voice) => voice.lang.startsWith("en"));
  }

  /** Returns false if this device has no voice for it. */
  static say(text) {
    const voice = Reader.voice(), { calm } = Reader;
    if (voice) calm.then(() => {
      if (calm === Reader.calm) speechSynthesis.speak(Object.assign(new SpeechSynthesisUtterance(text), { voice }));
    });
    return voice !== undefined;
  }

  /** Browsers now and then swallow what they get right after this, so the next words wait for a moment. */
  static stop() {
    Reader.calm = new Promise((done) => setTimeout(done, 100));
    window.speechSynthesis?.cancel();
  }

  /** Reads each sentence as soon as all of it is there, unless somebody cut in. */
  follow({ id, text, final, cut }) {
    if (cut) return;
    const from = this.read.get(id) ?? 0;
    const ready = final ? text.slice(from) : text.slice(from).match(/^.*[.?!](?=\s)/s)?.[0] ?? "";
    if (!ready.trim()) return;
    this.read.set(id, from + ready.length);
    Reader.say(ready);
  }

  get speaking() {
    return speechSynthesis.speaking;
  }
}
