// Lucy Core mic tap: copies the microphone samples (mono Float32, blocks of 2048) to chat.js.
// Loaded with audioWorklet.addModule('/vendor/lucy-pcm-tap.js') by attachPcmTap() in ui/chat.js.
class LucyPcmTap extends AudioWorkletProcessor {
    constructor() { super(); this.buf = new Float32Array(2048); this.n = 0; }
    process(inputs) {
        const ch = inputs[0] && inputs[0][0];
        if (ch) for (let i = 0; i < ch.length; i++) {
            this.buf[this.n++] = ch[i];
            if (this.n === this.buf.length) { this.port.postMessage(this.buf.slice(0)); this.n = 0; }
        }
        return true;
    }
}
registerProcessor('lucy-pcm-tap', LucyPcmTap);
