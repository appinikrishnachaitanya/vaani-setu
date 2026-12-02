class PCMProcessor extends AudioWorkletProcessor {
  constructor() {
    super();
    this.samples = [];
    this.phase = 0;
  }
  process(inputs) {
    const channel = inputs[0]?.[0];
    if (!channel) return true;
    // Integrating resampler averages source samples into each 16 kHz output bin.
    const ratio = sampleRate / 16000;
    for (const sample of channel) {
      this.samples.push(sample);
      this.phase++;
      if (this.phase >= ratio) {
        const average =
          this.samples.reduce((sum, value) => sum + value, 0) /
          this.samples.length;
        this.samples = [];
        this.phase -= ratio;
        if (!this.chunk) this.chunk = [];
        this.chunk.push(
          Math.max(-32768, Math.min(32767, Math.round(average * 32767))),
        );
        if (this.chunk.length === 1600) {
          const pcm = new ArrayBuffer(3200);
          const view = new DataView(pcm);
          this.chunk.forEach((value, index) =>
            view.setInt16(index * 2, value, true),
          );
          this.port.postMessage(pcm, [pcm]);
          this.chunk = [];
        }
      }
    }
    return true;
  }
}
registerProcessor("pcm-processor", PCMProcessor);
