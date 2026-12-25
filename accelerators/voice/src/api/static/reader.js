/** Reads the simulator's replies aloud. Only voices installed on this device are used, so the text goes nowhere else. */

export class Reader {
  read = new Map();  // how much of each line has been read so far

  static voice() {
    const voices = (window.speechSynthesis?.getVoices() ?? []).filter((voice) => voice.localService);
    return voices.find((voice) => voice.lang === "en-US" && voice.default) ?? voices.find((voice) => voice.lang === "en-US")
      ?? voices.find((voice) => voice.lang.startsWith("en"));
  }

  /** Reads each sentence as soon as all of it is there, unless somebody cut in. */
  follow({ id, text, final, cut }) {
    if (cut) return;
    const from = this.read.get(id) ?? 0;
    const ready = final ? text.slice(from) : text.slice(from).match(/^.*[.?!](?=\s)/s)?.[0] ?? "";
    if (!ready.trim()) return;
    this.read.set(id, from + ready.length);
    speechSynthesis.speak(Object.assign(new SpeechSynthesisUtterance(ready), { voice: Reader.voice() }));
  }

  get speaking() {
    return speechSynthesis.speaking;
  }

  stop() {
    speechSynthesis.cancel();
  }
}
