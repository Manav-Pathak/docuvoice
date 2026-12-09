export class LiveVoice {
  constructor({ apiUrl, sessionId, onStatus, onEvent, onError }) {
    Object.assign(this, { apiUrl, sessionId, onStatus, onEvent, onError })
    this.stopped = false
    this.playing = new Set()
    this.nextPlayback = 0
  }

  async start() {
    this.onStatus('connecting')
    try {
      if (!navigator.mediaDevices?.getUserMedia || !window.AudioWorkletNode) {
        throw new Error('This browser cannot stream microphone audio. You can still type directly into the form fields.')
      }
      // Create/resume inside the user's click so browsers permit audio playback.
      this.context = new AudioContext()
      await this.context.resume()
      this.stream = await navigator.mediaDevices.getUserMedia({ audio: {
        channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true,
      } })
      if (this.stopped) { this.disposeAudio(); return }
      await this.context.audioWorklet.addModule(`${import.meta.env.BASE_URL}voice-input-worklet.js`)
      if (this.stopped) { this.disposeAudio(); return }
      const url = new URL(this.apiUrl)
      url.protocol = url.protocol === 'https:' ? 'wss:' : 'ws:'
      url.pathname = `${url.pathname.replace(/\/$/, '')}/ws/sessions/${this.sessionId}/live`
      this.socket = new WebSocket(url)
      this.socket.binaryType = 'arraybuffer'
      this.connectTimer = window.setTimeout(() => this.fail('Gemini voice took too long to connect. Try again, or type directly into the form fields.'), 20000)
      this.socket.onmessage = (event) => {
        if (this.stopped) return
        if (event.data instanceof ArrayBuffer) {
          window.clearTimeout(this.responseTimer)
          this.playAudio(event.data)
          return
        }
        try {
          const message = JSON.parse(event.data)
          if (message.type === 'ready') {
            window.clearTimeout(this.connectTimer)
            this.startMicrophone()
            this.onStatus('listening')
          } else if (message.type === 'error') {
            this.fail(message.message)
          } else if (message.type === 'interrupted') {
            this.clearPlayback()
            this.onStatus('listening')
          } else if (message.type === 'turn_complete') {
            window.clearTimeout(this.responseTimer)
            if (!this.playing.size) this.onStatus('listening')
          } else {
            if (message.type === 'preview') window.clearTimeout(this.responseTimer)
            if (message.type === 'transcript') {
              if (message.role === 'user') this.waitForResponse()
              else window.clearTimeout(this.responseTimer)
            }
            this.onEvent(message)
          }
        } catch {
          this.fail('The voice connection returned an unreadable response. You can reconnect or keep editing manually.')
        }
      }
      this.socket.onerror = () => this.fail('Could not connect to Gemini voice. Check the backend and try again, or type directly into the form fields.')
      this.socket.onclose = () => {
        if (!this.stopped) this.fail('Voice disconnected. Your form is preserved; tap the voice button to reconnect.')
      }
    } catch (error) {
      if (!this.stopped) this.fail(error.name === 'NotAllowedError'
        ? 'Microphone permission was denied. Allow it to use voice, or continue typing.'
        : error.message)
    }
  }

  startMicrophone() {
    this.source = this.context.createMediaStreamSource(this.stream)
    this.processor = new AudioWorkletNode(this.context, 'voice-input')
    this.silent = this.context.createGain()
    this.silent.gain.value = 0
    this.source.connect(this.processor)
    this.processor.connect(this.silent).connect(this.context.destination)
    this.processor.port.onmessage = ({ data }) => {
      if (this.socket?.readyState !== WebSocket.OPEN || this.stopped) return
      if (this.socket.bufferedAmount > 256000) {
        this.fail('The voice connection is too slow. Reconnect when the network improves; your form is preserved.')
        return
      }
      this.socket.send(data.audio)
      if (data.speech) this.waitForResponse()
    }
  }

  waitForResponse() {
    window.clearTimeout(this.responseTimer)
    this.responseTimer = window.setTimeout(() => this.fail('Gemini did not respond. Tap the voice button to retry, or type directly into the form fields.'), 30000)
  }

  sendPreviewResult(requestId, result) {
    if (this.stopped || this.socket?.readyState !== WebSocket.OPEN) return
    this.socket.send(JSON.stringify({ type: 'preview_result', request_id: requestId, ...result }))
    this.waitForResponse()
  }

  playAudio(data) {
    const pcm = new Int16Array(data)
    const buffer = this.context.createBuffer(1, pcm.length, 24000)
    const channel = buffer.getChannelData(0)
    for (let index = 0; index < pcm.length; index++) channel[index] = pcm[index] / 32768
    const source = this.context.createBufferSource()
    source.buffer = buffer
    source.connect(this.context.destination)
    this.playing.add(source)
    const start = Math.max(this.context.currentTime + 0.02, this.nextPlayback)
    this.nextPlayback = start + buffer.duration
    source.onended = () => {
      this.playing.delete(source)
      source.disconnect()
      if (!this.stopped && !this.playing.size) this.onStatus('listening')
    }
    source.start(start)
    this.onStatus('speaking')
  }

  clearPlayback() {
    for (const source of this.playing) {
      source.onended = null
      source.stop()
      source.disconnect()
    }
    this.playing.clear()
    this.nextPlayback = 0
  }

  disposeAudio() {
    this.stream?.getTracks().forEach((track) => track.stop())
    if (this.processor) this.processor.port.onmessage = null
    this.source?.disconnect()
    this.processor?.disconnect()
    this.silent?.disconnect()
    this.clearPlayback()
    if (this.context?.state !== 'closed') this.context?.close().catch(() => {})
  }

  stop() {
    if (this.stopped) return
    this.stopped = true
    window.clearTimeout(this.connectTimer)
    window.clearTimeout(this.responseTimer)
    if (this.socket?.readyState === WebSocket.OPEN) this.socket.send(JSON.stringify({ type: 'stop' }))
    this.socket?.close()
    this.disposeAudio()
    this.onStatus('off')
  }

  fail(message) {
    this.stop()
    this.onError(message)
  }
}
