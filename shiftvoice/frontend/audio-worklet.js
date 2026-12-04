// AudioWorkletProcessor: captures mic audio and downsamples to 16kHz 16-bit PCM mono
class PcmCaptureProcessor extends AudioWorkletProcessor {
  constructor(options) {
    super();
    this.targetSampleRate = (options.processorOptions && options.processorOptions.targetSampleRate) || 16000;
    this.buffer = [];
    this.chunkSize = 1600; // 100ms at 16kHz
  }

  process(inputs) {
    const input = inputs[0];
    if (!input || !input[0]) return true;

    const channelData = input[0];
    const ratio = sampleRate / this.targetSampleRate;

    if (Math.abs(ratio - 1) < 0.01) {
      for (let i = 0; i < channelData.length; i++) {
        this.buffer.push(channelData[i]);
      }
    } else {
      // Linear interpolation downsample
      const outLen = Math.floor(channelData.length / ratio);
      for (let i = 0; i < outLen; i++) {
        const srcIdx = i * ratio;
        const idx0 = Math.floor(srcIdx);
        const idx1 = Math.min(idx0 + 1, channelData.length - 1);
        const frac = srcIdx - idx0;
        const sample = channelData[idx0] * (1 - frac) + channelData[idx1] * frac;
        this.buffer.push(sample);
      }
    }

    while (this.buffer.length >= this.chunkSize) {
      const slice = this.buffer.splice(0, this.chunkSize);
      const pcm16 = new Int16Array(slice.length);
      for (let i = 0; i < slice.length; i++) {
        const s = Math.max(-1, Math.min(1, slice[i]));
        pcm16[i] = s < 0 ? s * 0x8000 : s * 0x7fff;
      }
      this.port.postMessage(pcm16.buffer, [pcm16.buffer]);
    }
    return true;
  }
}

registerProcessor('pcm-capture-processor', PcmCaptureProcessor);
