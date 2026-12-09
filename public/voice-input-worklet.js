// Capture mono PCM at 16 kHz without running audio processing on the UI thread.
class VoiceInputProcessor extends AudioWorkletProcessor {
  constructor() {
    super()
    this.samples = new Int16Array(1024)
    this.offset = 0
    this.phase = 0
    this.total = 0
    this.count = 0
    this.energy = 0
  }

  process(inputs) {
    const channel = inputs[0]?.[0]
    if (!channel) return true
    for (const sample of channel) {
      this.total += sample
      this.count += 1
      this.phase += 16000 / sampleRate
      if (this.phase >= 1) {
        this.phase -= 1
        const value = Math.max(-1, Math.min(1, this.total / this.count))
        this.samples[this.offset++] = Math.round(value * (value < 0 ? 32768 : 32767))
        this.energy += value * value
        this.total = 0
        this.count = 0
        if (this.offset === this.samples.length) {
          const audio = this.samples.buffer
          this.port.postMessage({ audio, speech: Math.sqrt(this.energy / this.offset) > 0.015 }, [audio])
          this.samples = new Int16Array(1024)
          this.offset = 0
          this.energy = 0
        }
      }
    }
    return true
  }
}

registerProcessor('voice-input', VoiceInputProcessor)
