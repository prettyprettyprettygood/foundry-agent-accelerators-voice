class PCMFrame extends AudioWorkletProcessor {
  frame = new Int16Array(480);
  offset = 0;
  ratio = 24000 / sampleRate;
  phase = 0;
  sum = 0;
  count = 0;
  process(inputs) {
    for (const value of inputs[0]?.[0] ?? []) {
      this.sum += value;
      this.count++;
      this.phase += this.ratio;
      while (this.phase >= 1) {
        const average = this.count ? this.sum / this.count : value;
        const sample = Math.max(-1, Math.min(1, average));
        this.frame[this.offset++] = sample < 0 ? sample * 32768 : sample * 32767;
        this.phase--;
        this.sum = 0;
        this.count = 0;
        if (this.offset === this.frame.length) {
          this.port.postMessage(this.frame.buffer, [this.frame.buffer]);
          this.frame = new Int16Array(480);
          this.offset = 0;
        }
      }
    }
    return true;
  }
}
registerProcessor('pcm-frame', PCMFrame);
