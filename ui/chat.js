// Lucy Core chat UI logic.
// Loaded by chat.html (/chat.js). No API key anywhere in the page or in this file: the browser is signed in
// with the lucy_session cookie (HttpOnly), which same-origin fetch, EventSource, <img> and <audio> send by
// themselves. See docs/NETWORK_AND_LOGIN.md. The sandbox root comes from window.__SAFE_ROOT__.
// No inline on*="" handlers anywhere (the CSP forbids them): chat.html marks controls with data-click /
// data-change / data-input / data-submit, and bindUiActions() at the end of this file wires them up.

const SAFE_ROOT_POSIX = window.__SAFE_ROOT__ || ''; // set by the inline config block in chat.html

// Helper: default fetch headers (kept so callers do not change; auth is the session cookie)
function authHeaders(extra = {}) {
    return {...extra};
}

// Signed out (cookie expired or the key was changed): any 401 from our own API sends the page to /login.
(function watchForSignOut() {
    const origFetch = window.fetch.bind(window);
    let leaving = false;
    window.fetch = async function (input, init) {
        const resp = await origFetch(input, init);
        if (resp.status === 401 && !leaving) {
            const url = new URL(typeof input === 'string' ? input : input.url, location.href);
            if (url.origin === location.origin && url.pathname.startsWith('/api/')) {
                leaving = true;
                location.href = '/login?next=' + encodeURIComponent(location.pathname + location.search);
            }
        }
        return resp;
    };
})();

// In-page text prompt. window.prompt() does not exist in some app windows (it throws), which broke the
// approval PIN, Seal and the Library prompts there (2026-11-28). Resolves to the text, or null when cancelled.
function lucyPrompt(message, {password = false, value = '', okLabel = 'OK'} = {}) {
    return new Promise(resolve => {
        const back = document.createElement('div');
        back.className = 'lucy-dialog-backdrop';
        const box = document.createElement('div');
        box.className = 'lucy-dialog';
        box.setAttribute('role', 'dialog');
        box.setAttribute('aria-modal', 'true');
        const text = document.createElement('div');
        text.className = 'lucy-dialog-text';
        text.textContent = message;
        const input = document.createElement('input');
        input.className = 'lucy-dialog-input';
        input.type = password ? 'password' : 'text';
        input.value = value;
        input.autocomplete = password ? 'off' : 'on';
        const row = document.createElement('div');
        row.className = 'lucy-dialog-actions';
        const cancel = document.createElement('button');
        cancel.type = 'button';
        cancel.className = 'settings-row-btn';
        cancel.textContent = 'Cancel';
        const ok = document.createElement('button');
        ok.type = 'button';
        ok.className = 'settings-row-btn lucy-dialog-ok';
        ok.textContent = okLabel;
        row.append(cancel, ok);
        box.append(text, input, row);
        back.appendChild(box);
        const done = (v) => { back.remove(); resolve(v); };
        ok.addEventListener('click', () => done(input.value));
        cancel.addEventListener('click', () => done(null));
        back.addEventListener('click', (e) => { if (e.target === back) done(null); });
        input.addEventListener('keydown', (e) => {
            if (e.key === 'Enter') { e.preventDefault(); done(input.value); }
            if (e.key === 'Escape') { e.preventDefault(); done(null); }
        });
        document.body.appendChild(back);
        input.focus();
        input.select();
    });
}

// Approval PIN (optional, set with "python -m lucy.server.netguard set-pin"). Routes that need it answer
// 403 "pin_required" / "pin_wrong"; then we ask, retry, and remember the PIN for 2 minutes in memory only.
let _approvalPin = {pin: null, until: 0};
async function fetchWithPin(url, opts = {}) {
    const send = (pin) => fetch(url, {...opts,
        headers: {...(opts.headers || {}), ...(pin ? {'X-Approval-Pin': pin} : {})}});
    let pin = Date.now() < _approvalPin.until ? _approvalPin.pin : null;
    let resp = await send(pin);
    for (let tries = 0; resp.status === 403 && tries < 3; tries++) {
        const detail = await resp.clone().json().then(d => d.detail).catch(() => '');
        if (detail !== 'pin_required' && detail !== 'pin_wrong') break;
        _approvalPin = {pin: null, until: 0};
        pin = await lucyPrompt(detail === 'pin_wrong' || tries > 0 ? 'Wrong PIN. Approval PIN:' : 'Approval PIN:',
                               {password: true});
        if (!pin) break;
        resp = await send(pin);
    }
    if (resp.ok && pin) _approvalPin = {pin, until: Date.now() + 120000};
    return resp;
}

// --- HTML safety -------------------------------------------------------------------------------
// Text from the model, tools, files, web pages and the user can contain HTML. Everything that is
// rendered as HTML goes through sanitizeHtml() (DOMPurify, vendored in ui/vendor/): no scripts, no
// event handlers, no javascript: links, no forms, no inline styles, and no images from other sites
// (a remote <img> could leak data in its URL). If DOMPurify did not load, nothing is rendered as
// HTML at all: the text is shown escaped. Tests: tests/js/render_markdown.test.js.
const _SANITIZE_CFG = {
    ALLOWED_TAGS: ['a', 'b', 'blockquote', 'br', 'code', 'del', 'details', 'div', 'em', 'h1', 'h2', 'h3',
        'h4', 'h5', 'h6', 'hr', 'i', 'img', 'kbd', 'li', 'mark', 'ol', 'p', 'pre', 's', 'span', 'strong',
        'sub', 'summary', 'sup', 'table', 'tbody', 'td', 'tfoot', 'th', 'thead', 'tr', 'u', 'ul'],
    ALLOWED_ATTR: ['href', 'src', 'alt', 'title', 'class', 'colspan', 'rowspan', 'align', 'start', 'open'],
    ALLOW_DATA_ATTR: false,
    ALLOW_ARIA_ATTR: false,
};
// Classes the rendered markdown may keep (so model text cannot borrow the app's own UI classes,
// for example to fake an approval card).
const _SAFE_CLASS_RE = /^(language-[\w+#.-]+|hljs[\w-]*|md-media)$/;
let _sanitizerHooked = false;

function _isLocalUrl(url) {
    const u = String(url || '').trim();
    if (u.startsWith('#')) return true;
    if (u.startsWith('/') && !u.startsWith('//') && !u.startsWith('/\\')) return true;
    return /^data:image\/(png|jpe?g|gif|webp);base64,/i.test(u);
}

function _hookSanitizer() {
    if (_sanitizerHooked) return;
    _sanitizerHooked = true;
    DOMPurify.addHook('afterSanitizeAttributes', node => {
        if (node.hasAttribute('class')) {
            const keep = node.getAttribute('class').split(/\s+/).filter(c => _SAFE_CLASS_RE.test(c));
            if (keep.length) node.setAttribute('class', keep.join(' '));
            else node.removeAttribute('class');
        }
        if (node.tagName === 'IMG' && !_isLocalUrl(node.getAttribute('src'))) {
            node.removeAttribute('src');
            node.setAttribute('alt', '[image from another site blocked]');
        }
        if (node.tagName === 'A' && node.hasAttribute('href') && !_isLocalUrl(node.getAttribute('href'))) {
            node.setAttribute('target', '_blank');
            node.setAttribute('rel', 'noopener noreferrer nofollow');
        }
    });
}

function _hasSanitizer() {
    return typeof DOMPurify !== 'undefined' && typeof DOMPurify.sanitize === 'function'
        && DOMPurify.isSupported !== false;
}

// Returns safe HTML, or null when the sanitizer is not available (callers must then use text).
function sanitizeHtml(html) {
    if (!_hasSanitizer()) return null;
    _hookSanitizer();
    return DOMPurify.sanitize(String(html ?? ''), _SANITIZE_CFG);
}

// Old builds put a "Save to memory?" block of raw HTML into the reply text; it is now an SSE event
// (renderMemoryPrompt), so remove any leftover block from older messages.
const _LEGACY_MEMORY_PROMPT_RE = /<div class="memory-prompt"[\s\S]*?<\/button><\/div>/g;

// Render markdown for chat messages (assistant replies and the user's own messages). Always sanitized.
function renderMarkdown(text, keepLineBreaks) {
    text = String(text ?? '').replace(_LEGACY_MEMORY_PROMPT_RE, '');
    if (!_hasSanitizer()) {
        // Fail safe: without DOMPurify nothing is treated as HTML.
        return escapeHtml(text).replace(/\n/g, '<br>');
    }
    let html;
    if (typeof marked === 'undefined') {
        // Fallback when marked.js did not load: escape first, then a few markdown rules.
        html = parseMediaMarkers(escapeHtml(text))
            .replace(/^\s*\* (.+)$/gm, '<li>$1</li>')
            .replace(/(<li>.*<\/li>)/gs, '<ul>$1</ul>')
            .replace(/\*\*(.+?)\*\*/g, '<strong>$1</strong>')
            .replace(/\*(.+?)\*/g, '<em>$1</em>')
            .replace(/\n/g, '<br>');
    } else {
        // Parse MEDIA: markers into image tags BEFORE marked.js processes the text
        // so they survive innerHTML replacements during streaming.
        text = parseMediaMarkers(text);
        // keepLineBreaks: the user's own messages show every Shift+Enter line break as typed
        html = keepLineBreaks ? marked.parse(text, { breaks: true }) : marked.parse(text);
    }
    return sanitizeHtml(html);
}

// -- PCM audio playback for streaming TTS --

// AudioContext singleton — reused across all chunks to avoid clicks/pops.
// The AudioServer outputs 24 kHz s16LE PCM, so we hard-code that here.
let _audioCtx = null;

// Gapless scheduling state (browser fallback; the default path is server-side DirectSound).
// Frames are counted as integers so chunk N+1 starts on exactly the sample chunk N ends on.
const PCM_PREBUFFER_SEC = 1.00;   // lead before the first chunk of an utterance / after a stall (0.30 made a
                                  // chop at every join on this PC; V6 C0: a whole reply needs ~0.85 s even idle)
// V6 C3: while her text is still arriving the chat model shares the GPU and the voice runs ~9% slower than real time
// (voice bench, 4B writing ~34 tokens/s): 0.8 s gave one stutter right after her first words, 1.1-1.2 s none.
const PCM_WRITING_LEAD_SEC = 1.25;
const PCM_WRITING_WINDOW_MS = 1500; // text this recent = she is still writing
let _pcmTextAt = 0;               // performance.now() of the last text piece of a reply (main chat or avatar chat)
function pcmNoteText() { _pcmTextAt = performance.now(); }
function _pcmStartLead(textAgoMs) {
    // the head start before a reply's first sound: longer while the chat model is still writing (pure; tested)
    return textAgoMs >= 0 && textAgoMs < PCM_WRITING_WINDOW_MS ? PCM_WRITING_LEAD_SEC : PCM_PREBUFFER_SEC;
}
let _pcmBaseTime = 0;             // AudioContext time of scheduled frame 0
let _pcmFrames = 0;               // frames scheduled since _pcmBaseTime
let _pcmChain = Promise.resolve(); // chunks are scheduled strictly in arrival order
let _pcmSources = [];             // scheduled/playing chunks, so a barge-in can stop them (E1)
let _voiceAudios = new Set();     // WAV replies playing
let _hushSeq = 0;                 // bumped by hushSpeech(): chunks fetched before it are dropped
// V5 A2: no clicks, and a lead that grows when the voice can't keep up.
const PCM_FADE_SEC = 0.004;       // 4 ms fade where the sound stops or starts again (an underrun): no click
const PCM_RESUME_MAX_SEC = 2.5;   // after each stutter in one reply the restart lead grows x1.5, up to this
const PCM_NEW_UTTERANCE_SEC = 1.5; // the queue empty this long = a new reply, not a stutter
let _pcmResume = PCM_PREBUFFER_SEC;
let _pcmLastGain = null;          // gain node of the last scheduled chunk (its fade-out is cancelled when the next
let _pcmLastEnd = 0;              //   chunk joins seamlessly) and the AudioContext time it ends
window.__pcmStats = {chunks: 0, underruns: 0, resume: PCM_PREBUFFER_SEC, lastHold: 0, sentencePauses: 0};
// V5 B0: pauses only between sentences. Each piece of a reply (whole sentences) starts with {"piece": chars}. If the
// voice arrives slower than it plays (the chat model still writing on the same GPU), the page waits AT THE START of
// the piece, long enough that the whole piece then plays without running dry, instead of stopping mid-sentence.
const PCM_SEC_PER_CHAR = 0.055;   // measured: a 902-character story = 50 s of speech (voice bench)
const PCM_HOLD_MAX_SEC = 2.5;
const PCM_HOLD_MARGIN_SEC = 0.15;
let _pcmRate = 0;                 // wall seconds per second of audio, measured from chunk arrivals (0 = not yet)
let _pcmLastArrival = 0;          // performance.now()/1000 of the previous chunk
let _pcmLastDur = 0;              // its length in seconds
function _pcmPieceHold(pieceChars, firstChunkSec, rate) {
    // seconds to wait before a piece so it never runs dry: with audio arriving `rate` s per s of sound, playing D s
    // needs a head start of rate * (D - firstChunk) - D (pure; tested in the browser test)
    if (!(rate > 1) || !(pieceChars > 0)) return 0;
    const dur = pieceChars * PCM_SEC_PER_CHAR;
    const need = rate * Math.max(0, dur - firstChunkSec) - dur + PCM_HOLD_MARGIN_SEC;
    return Math.max(0, Math.min(PCM_HOLD_MAX_SEC, need));
}

// E1 barge-in: you pressed the mic while Lucy was talking. Stop her voice here AND on the PC speakers
// (DirectSound plays server-side), and the server stays silent for the rest of that reply.
function hushSpeech() {
    const playing = _pcmSources.length > 0 || _voiceAudios.size > 0 || isStreaming;
    _hushSeq++;
    _pcmSources.forEach(src => { try { src.stop(); } catch (e) { /* already ended */ } });
    _pcmSources = [];
    _pcmFrames = 0;
    _pcmLastGain = null;
    _pcmResume = PCM_PREBUFFER_SEC;
    _voiceAudios.forEach(a => { try { a.pause(); } catch (e) { /* ignore */ } });
    _voiceAudios.clear();
    if (playing) fetch('/api/tts/hush', {method: 'POST', headers: authHeaders()}).catch(() => {});
    return playing;
}

function _getAudioContext() {
    if (!_audioCtx) {
        // Explicitly lock to 24000 to match Cielvox 2.6 output exactly
        _audioCtx = new (window.AudioContext || window.webkitAudioContext)({ sampleRate: 24000 });
        if (window.Devices) window.Devices.applySpeaker(_audioCtx);          // V8 H: the speaker chosen in Settings > Devices
    }
    if (_audioCtx.state === 'suspended') {
        _audioCtx.resume();
    }
    return _audioCtx;
}

// Fetches start immediately (in parallel) but are SCHEDULED through a promise chain, so a small
// chunk that downloads faster can never jump ahead of an earlier one.
function playPcmChunk(fileUrl, sampleRate, channels) {
    const seq = _hushSeq;
    const fetched = fetch(fileUrl)
        .then(r => (r.ok ? r.arrayBuffer() : (console.warn(`PCM fetch failed: ${r.status}`), null)))
        .catch(e => (console.warn('PCM fetch error:', e), null));
    _pcmChain = _pcmChain.then(async () => {
        const ab = await fetched;
        if (ab && seq === _hushSeq) _schedulePcm(ab, sampleRate || 24000);
    }).catch(e => console.warn('PCM playback error:', e));
    return _pcmChain;
}

// V5 A2: a voice chunk that came inline in the chat's event stream ({"pcm": base64 s16LE}); no file, no request.
function playPcmBase64(b64, sampleRate, pieceChars) {
    const seq = _hushSeq;
    let ab = null;
    try {
        const bin = atob(b64);
        const bytes = new Uint8Array(bin.length);
        for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
        ab = bytes.buffer;
    } catch (e) {
        console.warn('PCM decode error:', e);
        return _pcmChain;
    }
    _pcmChain = _pcmChain.then(() => {
        if (seq === _hushSeq) _schedulePcm(ab, sampleRate || 24000, pieceChars || 0);
    }).catch(e => console.warn('PCM playback error:', e));
    return _pcmChain;
}

function _schedulePcm(arrayBuffer, sampleRate, pieceChars) {
    const ctx = _getAudioContext();
    const samples = new Int16Array(arrayBuffer, 0, arrayBuffer.byteLength >> 1);
    if (!samples.length) return;
    const f32 = new Float32Array(samples.length);
    for (let i = 0; i < samples.length; i++) f32[i] = samples[i] / 32768;
    const buf = ctx.createBuffer(1, f32.length, sampleRate);   // mono; Web Audio upmixes
    buf.copyToChannel(f32, 0);

    const now = ctx.currentTime;
    // B0: how fast is the voice arriving? (wall time between chunks / length of the chunk before)
    const arrival = performance.now() / 1000;
    if (_pcmLastArrival && !pieceChars && _pcmLastDur > 0 && arrival - _pcmLastArrival < 5) {
        const inst = Math.max(0.2, Math.min(3, (arrival - _pcmLastArrival) / _pcmLastDur));
        _pcmRate = _pcmRate ? 0.7 * _pcmRate + 0.3 * inst : inst;
    }
    _pcmLastArrival = arrival;
    _pcmLastDur = buf.duration;
    let start = _pcmBaseTime + _pcmFrames / sampleRate;
    let resumed = false;
    if (pieceChars > 0 && _pcmFrames > 0 && now - start < PCM_NEW_UTTERANCE_SEC) {
        // the first chunk of a new piece: if the voice is behind, wait here (a pause between sentences)
        const hold = _pcmPieceHold(pieceChars, buf.duration, _pcmRate);
        const queued = Math.max(0, start - now);                // what is still playing from the piece before
        const wait = Math.max(0, hold - queued);
        window.__pcmStats.lastHold = wait;
        if (start < now + 0.005 || wait > 0) {
            if (start < now + 0.005) window.__pcmStats.sentencePauses++;   // ran out exactly at a sentence end
            _pcmBaseTime = Math.max(start, now + 0.02) + wait;
            _pcmFrames = 0;
            start = _pcmBaseTime;
            resumed = true;                                     // fade in, but it is NOT counted as a stutter
        }
    } else if (_pcmFrames === 0 || start < now + 0.005) {
        // First chunk, or the queue ran dry: restart with a lead so the next chunks can arrive.
        const dryFor = now - start;
        if (_pcmFrames > 0 && dryFor < PCM_NEW_UTTERANCE_SEC) {
            // a stutter inside a reply: the voice is slower than real time right now (e.g. the chat model is still
            // writing on the same GPU), so wait longer this time and fade in instead of clicking
            console.warn(`[pcm] underrun: queue ran dry ${Math.round(dryFor * 1000)} ms ago`);
            window.__pcmStats.underruns++;
            _pcmResume = Math.min(PCM_RESUME_MAX_SEC, _pcmResume * 1.5);
            resumed = true;
        } else {
            _pcmResume = PCM_PREBUFFER_SEC;          // a new reply starts with the normal lead
        }
        window.__pcmStats.resume = _pcmResume;
        // B0: a reply's first piece also waits long enough for itself when the voice is known to run behind
        const firstHold = !resumed && pieceChars > 0 ? _pcmPieceHold(pieceChars, buf.duration, _pcmRate) : 0;
        const lead = _pcmStartLead(_pcmTextAt ? performance.now() - _pcmTextAt : -1);    // V6 C3
        window.__pcmStats.startLead = resumed ? null : lead;
        _pcmBaseTime = now + (resumed ? _pcmResume : Math.max(lead, firstHold));
        _pcmFrames = 0;
        start = _pcmBaseTime;
    }
    const src = ctx.createBufferSource();
    src.buffer = buf;
    const gain = ctx.createGain();
    const end = start + buf.duration;
    if (resumed) {                                   // fade in after a gap
        gain.gain.setValueAtTime(0, start);
        gain.gain.linearRampToValueAtTime(1, start + PCM_FADE_SEC);
    }
    // fade out at the end, in case nothing follows in time; cancelled below when the next chunk joins seamlessly
    gain.gain.setValueAtTime(1, Math.max(start + PCM_FADE_SEC, end - PCM_FADE_SEC));
    gain.gain.linearRampToValueAtTime(0, end);
    if (_pcmLastGain && Math.abs(_pcmLastEnd - start) < 0.002 && _pcmLastEnd - PCM_FADE_SEC > now) {
        _pcmLastGain.gain.cancelScheduledValues(_pcmLastEnd - PCM_FADE_SEC);
        _pcmLastGain.gain.setValueAtTime(1, _pcmLastEnd - PCM_FADE_SEC);
    }
    _pcmLastGain = gain;
    _pcmLastEnd = end;
    window.__pcmStats.chunks++;
    src.connect(gain);
    gain.connect(_voiceBus(ctx));                    // -> speakers, and tapped for Lucy Avatar's mouth (V4)
    src.onended = () => { _pcmSources = _pcmSources.filter(x => x !== src); };
    _pcmSources.push(src);
    src.start(start);
    avatarAudioAt(Math.max(0, (start - ctx.currentTime) * 1000));   // V4: face actions start with this chunk
    _pcmFrames += f32.length;
}

// V4 lip sync: every voice chunk goes through one bus; an AnalyserNode on it measures what is being HEARD right now,
// and while Lucy Avatar is open that level drives her mouth (same-origin iframe, window.lucyAvatar.mouth).
let _voiceBusNode = null, _voiceAnalyser = null, _voiceBuf = null, _mouthRaf = 0;
const LIP = {gate: 0.01, gain: 7.0};                 // the bridge's [lipsync] defaults
function _voiceBus(ctx) {
    if (!_voiceBusNode) {
        _voiceBusNode = ctx.createGain();
        _voiceAnalyser = ctx.createAnalyser();
        _voiceAnalyser.fftSize = 1024;
        _voiceBuf = new Float32Array(_voiceAnalyser.fftSize);
        _voiceBusNode.connect(ctx.destination);
        _voiceBusNode.connect(_voiceAnalyser);
    }
    return _voiceBusNode;
}

function voiceLevel() {
    if (!_voiceAnalyser) return 0;
    _voiceAnalyser.getFloatTimeDomainData(_voiceBuf);
    let sum = 0;
    for (let i = 0; i < _voiceBuf.length; i++) sum += _voiceBuf[i] * _voiceBuf[i];
    const rms = Math.sqrt(sum / _voiceBuf.length);
    return Math.min(1, Math.max(0, (rms - LIP.gate) * LIP.gain));
}

function _mouthLoop() {
    _mouthRaf = 0;
    if (!avatarIsOpen()) return;
    const frame = document.getElementById('avatarFrame');
    const api = frame && frame.contentWindow && frame.contentWindow.lucyAvatar;
    if (api) {
        try { api.mouth(voiceLevel()); } catch (e) { /* the page is (re)loading */ }
    }
    _mouthRaf = requestAnimationFrame(_mouthLoop);
}

function parseMediaMarkers(text) {
    if (!text) return '';
    // Replace MEDIA:path tokens (optionally followed by a caption) with <img> tags.
    // Handles both "MEDIA:path caption" and standalone "MEDIA:path" on its own line.
    // PCM files are excluded here — they are handled by playPcmChunk() in the SSE handler.
    return text.replace(/MEDIA:([^ \n]+)(?: (.+?))?(?=\n|$)/g, function(match, mediaPath, caption) {
        if (/\.pcm$/i.test(mediaPath)) return '';
        const fileName = mediaPath.split(/[\\/]/).pop();
        const fileUrl = `/api/file/${encodeURIComponent(mediaPath)}`;
        let html = `<img class="md-media" src="${fileUrl}" alt="${escapeHtml(fileName)}"`;
        if (caption) {
            html += ` title="${escapeHtml(caption)}"`;
        }
        html += '>';
        return html;
    });
}

// Escapes text for HTML element content AND quoted attribute values.
function escapeHtml(text) {
    return String(text ?? '').replace(/[&<>"']/g, c => (
        {'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
}

const chatContainer = document.getElementById('chatContainer');
const messageInput = document.getElementById('messageInput');
const sendButton = document.getElementById('sendButton');
const statusText = document.getElementById('statusText');
const statusIndicator = document.getElementById('statusIndicator');
const chatHistoryEl = document.getElementById('chatHistory');
const settingsOverlay = document.getElementById('settingsOverlay');
const fileInput = document.getElementById('fileInput');
const filePreviewContainer = document.getElementById('filePreviewContainer');
const uploadBtn = document.getElementById('uploadBtn');

let selectedFiles = [];
let isStreaming = false;
let currentAbort = null;   // AbortController for the in-flight /api/chat request
let messageQueue = [];     // messages typed while a reply is still being produced
let queueSeq = 0;
let currentSessionId = null;   // null = the start page (a draft). No session exists until the first message is sent.
let sessions = {};
let currentActivity = null;
let sidebarCollapsed = false;

// Sidebar toggle
const sidebar = document.getElementById('sidebar');
const sidebarToggleBtn = document.getElementById('sidebarToggle');
const mobileMenuBtn = document.getElementById('mobileMenuBtn');
const sidebarBackdrop = document.getElementById('sidebarBackdrop');
const mobileQuery = window.matchMedia('(max-width: 768px)');

function openMobileSidebar() {
    sidebar.classList.add('mobile-open');
    sidebarBackdrop.classList.add('active');
}

function closeMobileSidebar() {
    sidebar.classList.remove('mobile-open');
    sidebarBackdrop.classList.remove('active');
}

if (sidebarToggleBtn && sidebar) {
    sidebarToggleBtn.addEventListener('click', () => {
        if (mobileQuery.matches) {
            // On mobile the same button just closes the drawer
            closeMobileSidebar();
        } else {
            sidebarCollapsed = !sidebarCollapsed;
            sidebar.classList.toggle('collapsed', sidebarCollapsed);
        }
    });
}

if (mobileMenuBtn) {
    mobileMenuBtn.addEventListener('click', () => {
        if (sidebar.classList.contains('mobile-open')) {
            closeMobileSidebar();
        } else {
            openMobileSidebar();
        }
    });
}

if (sidebarBackdrop) {
    sidebarBackdrop.addEventListener('click', closeMobileSidebar);
}

messageInput.focus();

// ---- Path Helpers ----
function pathToRelative(filePath) {
    let relativePath = filePath;
    relativePath = relativePath.replace(/\\/g, '/');
    // Strip the server's sandbox root (injected by the server at page load)
    const root = SAFE_ROOT_POSIX.replace(/\/+$/, '');
    if (root && relativePath.toLowerCase().startsWith(root.toLowerCase() + '/')) {
        relativePath = relativePath.slice(root.length + 1);
    }
    return relativePath;
}

// ---- Session Management via API ----
async function loadSessions() {
    try {
        const resp = await fetch('/api/sessions', {headers: authHeaders()});
        if (resp.ok) {
            const data = await resp.json();
            // Merge instead of replace: keeps messages already loaded for a session. The list carries no messages.
            for (const [id, meta] of Object.entries(data.sessions || {})) {
                const prev = sessions[id] || {};
                sessions[id] = Object.assign({messages: prev.messages || []}, prev, meta);
            }
            renderHistory();
        }
    } catch (e) {
        console.error('Failed to load sessions:', e);
    }
}

// The start page. Nothing is created on the server here: a session only exists once you send a message
// from it (see ensureSession), so refreshing the page or clicking "Create New Session" leaves no empty sessions.
function newSession() {
    closeLibrary();
    detachStream();
    switchSeq++;                       // cancel a session load that may still be in flight
    currentSessionId = null;
    chatContainer.innerHTML = '';
    renderHistory();
    if (window.deskOnSwitch) deskOnSwitch();
    messageInput.focus();
    if (mobileQuery.matches) closeMobileSidebar();
}

async function ensureSession() {
    if (currentSessionId) return currentSessionId;
    let id = null, updated = null;
    try {
        const resp = await fetch('/api/sessions', {method: 'POST', headers: authHeaders()});
        if (resp.ok) {
            const data = await resp.json();
            id = data.session_id;
            updated = data.updated_at;
        }
    } catch (e) {
        console.error('Failed to create session:', e);
    }
    if (!id) id = 'session_' + Date.now();
    currentSessionId = id;
    sessions[id] = {
        title: 'New Session', message_count: 0, messages: [],
        updated_at: updated || localNow()
    };
    renderHistory();
    return id;
}

// "YYYY-MM-DD HH:MM:SS" on this PC's clock (not UTC: UTC was the 8 h shift on just-sent messages)
function localNow() {
    const d = new Date(), p = n => String(n).padStart(2, '0');
    return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}`;
}

function formatTime(ts) {
    if (!ts) return null;
    const d = new Date(ts);
    if (isNaN(d.getTime())) {
        const fixed = ts.replace(' ', 'T');
        const d2 = new Date(fixed);
        if (isNaN(d2.getTime())) return null;
        return d2.toLocaleTimeString([], {hour: '2-digit', minute: '2-digit'});
    }
    return d.toLocaleTimeString([], {hour: '2-digit', minute: '2-digit'});
}

function formatTimestamp(ts) {
    if (!ts) return '';
    const d = new Date(ts.replace(' ', 'T'));
    if (isNaN(d.getTime())) return ts;
    // Stored times are the server PC's local clock ("YYYY-MM-DD HH:MM:SS"): show them exactly as they are.
    const options = {month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit', hour12: true};
    return d.toLocaleString(navigator.language || 'en-US', options);
}

async function renderHistory() {
    const allSessions = [];
    for (const [id, session] of Object.entries(sessions)) {
        if (!window.deskShowSession || deskShowSession(id)) allSessions.push({id, ...session});
    }
    allSessions.sort((a, b) => {
        if (!!a.pinned !== !!b.pinned) return a.pinned ? -1 : 1;     // D1: pinned chats first
        const ta = a.updated_at || '';
        const tb = b.updated_at || '';
        if (!ta && !tb) return 0;
        if (!ta) return -1;
        if (!tb) return 1;
        return tb.localeCompare(ta);
    });
    chatHistoryEl.innerHTML = '';
    allSessions.forEach(session => {
        const item = document.createElement('div');
        item.className = 'history-item' + (session.id === currentSessionId ? ' active' : '') + (session.pinned ? ' pinned' : '');
        item.onclick = () => switchSession(session.id);
        item.tabIndex = 0;
        item.setAttribute('role', 'button');
        item.addEventListener('keydown', (e) => {
            if (e.target === item && (e.key === 'Enter' || e.key === ' ')) { e.preventDefault(); switchSession(session.id); }
        });
        const title = escapeHtml(session.title || 'New Session');
        const timeDisplay = formatTimestamp(session.updated_at) || '';
        item.innerHTML = `
            <span class="history-icon"><svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><path d="M21 12a8 8 0 0 1-11.6 7.1L4 20l1.1-4.4A8 8 0 1 1 21 12z"/><path d="M8.5 12h.01M12 12h.01M15.5 12h.01"/></svg></span>
            <div class="history-body">
                <div class="history-title">${title}</div>
                <div class="history-meta">${timeDisplay ? `<span class="history-time">${timeDisplay}</span>` : ``}</div>
            </div>
            <button type="button" class="session-menu-btn" title="Session options" aria-label="Session options" aria-haspopup="menu">
                <svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="5" r="1.6"/><circle cx="12" cy="12" r="1.6"/><circle cx="12" cy="19" r="1.6"/></svg>
            </button>
            <div class="session-menu" role="menu">
                <button type="button" class="session-menu-item rename" role="menuitem">
                    <svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><path d="M4 20h4L19 9l-4-4L4 16v4zM14 6l4 4"/></svg>Rename
                </button>
                <button type="button" class="session-menu-item pin" role="menuitem">
                    <svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><path d="m12 3 2.6 5.6 6.1.6-4.6 4.1 1.3 6L12 16.3 6.6 19.3l1.3-6L3.3 9.2l6.1-.6z"/></svg>${session.pinned ? 'Unpin' : 'Pin to top'}
                </button>
                <button type="button" class="session-menu-item danger" role="menuitem">
                    <svg class="ico" viewBox="0 0 24 24" aria-hidden="true"><path d="M4 7h16M10 11v6M14 11v6M6 7l1 13h10l1-13M9 7V4h6v3"/></svg>Delete session
                </button>
            </div>
        `;
        item.querySelector('.session-menu-btn').addEventListener('click', toggleSessionMenu);
        item.querySelector('.session-menu-item.danger').addEventListener('click', (e) => deleteSession(session.id, e));
        item.querySelector('.session-menu-item.rename').addEventListener('click', (e) => renameSession(session.id, e));
        item.querySelector('.session-menu-item.pin').addEventListener('click', (e) => togglePinSession(session.id, e));
        if (window.deskDecorateSession) deskDecorateSession(item, session.id);
        chatHistoryEl.appendChild(item);
    });
}

// A message's saved attachments (files, images, code) -> the file objects the chat renders.
function attachmentToFile(a) {
    if (!a) return null;
    if (a.kind === 'sticker') {                       // Lucy's stickers are not cached: they live in assets/stickers
        const rel = pathToRelative(a.path || '');
        return {sticker: true, path: a.path, name: a.name || 'sticker', type: 'image/png',
                url: `/api/file/${encodeURIComponent(rel)}`};
    }
    const name = a.name || 'file';
    if (a.missing) return {name: `${name} (removed)`, size: a.size, missing: true, type: 'application/octet-stream', url: null};
    return {name, size: a.size, sha: a.sha, type: a.type || getMimeType(name), url: libraryFileUrl(a.sha)};
}

// V7 A: "Context compacted" lines (like Claude). A long chat folds its oldest messages into one summary; the line
// shows where that happened, and a click shows the summary she now works from. Text only through renderMarkdown().
function renderCompactDivider(c) {
    const box = document.createElement('div');
    box.className = 'compact-divider';
    const head = document.createElement('button');
    head.type = 'button';
    head.className = 'compact-label';
    const n = Number(c.messages) || 0;
    head.textContent = `Context compacted \u00b7 ${n} earlier message${n === 1 ? '' : 's'} summarized` +
        (c.mechanical ? ' (short note: the model was busy)' : '');
    head.setAttribute('aria-expanded', 'false');
    const body = document.createElement('div');
    body.className = 'compact-summary';
    body.hidden = true;
    body.innerHTML = renderMarkdown(String(c.summary || ''));
    head.addEventListener('click', () => {
        body.hidden = !body.hidden;
        head.setAttribute('aria-expanded', body.hidden ? 'false' : 'true');
    });
    box.append(head, body);
    return box;
}

function placeCompactDividers(list) {
    for (const c of list) {
        const at = chatContainer.querySelector(`.message-row[data-mid="${CSS.escape(String(c.at_rid))}"]`);
        if (at) chatContainer.insertBefore(renderCompactDivider(c), at);
        else chatContainer.appendChild(renderCompactDivider(c));
    }
}

function renderStoredMessage(msg) {
    const isUser = msg.role === 'user';
    const content = msg.content || '';
    const stepAtt = (msg.attachments || []).find(a => a && a.kind === 'steps');
    const steps = (stepAtt && stepAtt.items) || [];
    const files = (msg.attachments || []).filter(a => a && a.kind !== 'steps').map(attachmentToFile).filter(Boolean);
    // history written by older versions kept delivered files as "MEDIA:path" lines in the text
    const legacy = (content.match(/MEDIA:[^\s]+/g) || []).filter(m => !/\.pcm$/i.test(m));
    legacy.forEach(m => {
        const mediaPath = m.replace('MEDIA:', '');
        const relativePath = pathToRelative(mediaPath);
        const fileName = mediaPath.split(/[\\/]/).pop();
        files.push({path: mediaPath, name: fileName, type: getMimeType(fileName),
                    url: `/api/file/${encodeURIComponent(relativePath)}`});
    });
    const _bub = addMessage(content.replace(/\nMEDIA:[^\s]+/g, '').trim(), isUser, files, msg.timestamp);
    if (steps.length) toolGroupSteps(getFileGroup(_bub), steps);
    if (window.deskTagRow) deskTagRow(_bub, msg);
}

let switchSeq = 0;
async function switchSession(id, force) {
    closeLibrary();
    if (id === currentSessionId && !force) return;
    detachStream();
    const mySeq = ++switchSeq;
    currentSessionId = id;
    try {
        // The server answers with an ETag: a session you already opened comes back as a tiny 304 (browser cache).
        const resp = await fetch(`/api/sessions/${encodeURIComponent(id)}`, {headers: authHeaders()});
        if (resp.ok) {
            const data = await resp.json();
            const session = sessions[id] || {title: data.title || 'Session', messages: []};
            if (data.title) session.title = data.title;
            session.messages = data.messages || [];
            session.compactions = data.compactions || [];
            sessions[id] = session;
        }
    } catch (e) {
        console.error('Failed to load session:', e);
    }
    if (mySeq !== switchSeq) return;                  // you clicked something else meanwhile

    const session = sessions[id];
    detachStream();                                   // a live reply may have attached while this was loading
    chatContainer.innerHTML = '';
    if (session && session.messages) session.messages.forEach(renderStoredMessage);
    placeCompactDividers((sessions[id] && sessions[id].compactions) || []);

    scrollToBottom();
    messageInput.focus();
    renderHistory();
    if (window.deskOnSwitch) deskOnSwitch();
    if (mobileQuery.matches) closeMobileSidebar();
    followTurn(id);
}

// ---- D1: rename, pin, import ----------------------------------------------------------------------------
async function patchSession(id, body) {
    const resp = await fetch(`/api/sessions/${encodeURIComponent(id)}`, {
        method: 'PATCH', headers: authHeaders({'Content-Type': 'application/json'}), body: JSON.stringify(body)});
    if (!resp.ok) throw new Error((await resp.json().catch(() => ({}))).detail || resp.statusText);
}

async function renameSession(id, event) {
    event.stopPropagation();
    closeSessionMenus();
    const old = (sessions[id] && sessions[id].title) || '';
    const title = await lucyPrompt('New name for this chat:', {value: old});
    if (title === null || !title.trim() || title.trim() === old) return;
    try {
        await patchSession(id, {title: title.trim()});
        if (sessions[id]) sessions[id].title = title.trim();
        renderHistory();
    } catch (e) { alert('Rename failed: ' + e.message); }
}

async function togglePinSession(id, event) {
    event.stopPropagation();
    closeSessionMenus();
    const pinned = !(sessions[id] && sessions[id].pinned);
    try {
        await patchSession(id, {pinned});
        if (sessions[id]) sessions[id].pinned = pinned;
        renderHistory();
    } catch (e) { alert('Pin failed: ' + e.message); }
}

async function importChatFile(ev) {
    const input = ev.target;
    const file = input.files && input.files[0];
    const status = document.getElementById('chatImportStatus');
    input.value = '';
    if (!file) return;
    status.textContent = 'Importing...';
    try {
        const resp = await fetch('/api/sessions/import', {method: 'POST',
            headers: authHeaders({'Content-Type': 'application/json'}), body: await file.text()});
        const data = await resp.json().catch(() => ({}));
        if (!resp.ok) throw new Error(data.detail || resp.statusText);
        status.textContent = `Imported "${data.title}" (${data.count} messages).`;
        await loadSessions();
        closeSettings();
        switchSession(data.session_id, true);
    } catch (e) {
        status.textContent = 'Import failed: ' + e.message;
    }
}

// ---- D3: tool rules (Settings > Safety) --------------------------------------------------------------------
let toolRulesData = null;
const TOOL_RULE_LABELS = {default: 'Default', auto: 'Auto', ask: 'Ask', deny: 'Off'};

// V5 B4: the Tools / Audit tables once showed up empty. Now: "Loading..." right away, a time limit, up to 3 tries
// (also when the server answers with an empty tool list, as it can while it is still starting), an answer that comes
// late can never overwrite a newer one, and reopening Settings on the Safety tab loads them again.
async function fetchJsonRetry(url, {tries = 3, timeoutMs = 15000, waitMs = 1500, isEmpty = null} = {}) {
    let last = null;
    for (let i = 0; i < tries; i++) {
        const ctl = new AbortController();
        const timer = setTimeout(() => ctl.abort(), timeoutMs);
        try {
            const resp = await fetch(url, {headers: authHeaders(), signal: ctl.signal, cache: 'no-store'});
            if (!resp.ok) throw new Error(resp.statusText || ('HTTP ' + resp.status));
            const data = await resp.json();
            if (isEmpty && isEmpty(data) && i < tries - 1) { last = data; throw new Error('empty'); }
            return data;
        } catch (e) {
            last = e.name === 'AbortError' ? new Error('the server took too long') : e;
            if (i < tries - 1) await new Promise(r => setTimeout(r, waitMs));
        } finally {
            clearTimeout(timer);
        }
    }
    if (last && !(last instanceof Error)) return last;      // still empty after every try: show it as it is
    throw last || new Error('no answer');
}

let toolRulesSeq = 0;
async function loadToolRules() {
    const body = document.getElementById('toolRulesBody');
    if (!body) return;
    const seq = ++toolRulesSeq;
    if (!toolRulesData) body.replaceChildren(settingsEmptyRow(4, 'Loading...'));
    try {
        const data = await fetchJsonRetry('/api/safety/tools', {isEmpty: d => !(d && d.tools && d.tools.length)});
        if (seq !== toolRulesSeq) return;
        toolRulesData = data && Array.isArray(data.tools) ? data : {tools: []};
        renderToolRules();
    } catch (e) {
        if (seq !== toolRulesSeq) return;
        body.replaceChildren(settingsEmptyRow(4, 'Could not load the tools: ' + e.message + ' (open the tab again to retry)'));
    }
}

function settingsEmptyRow(cols, text) {
    const tr = document.createElement('tr');
    const td = document.createElement('td');
    td.colSpan = cols;
    td.className = 'settings-table-empty';
    td.textContent = text;
    tr.appendChild(td);
    return tr;
}

function renderToolRules() {
    const body = document.getElementById('toolRulesBody');
    if (!body || !toolRulesData) return;
    const f = (document.getElementById('toolRulesFilter').value || '').trim().toLowerCase();
    const rows = toolRulesData.tools.filter(t => !f || t.name.toLowerCase().includes(f) || (t.label || '').toLowerCase().includes(f));
    body.replaceChildren();
    if (!rows.length) { body.appendChild(settingsEmptyRow(4, 'No tool matches.')); return; }
    rows.forEach(t => {
        const tr = document.createElement('tr');
        const name = document.createElement('td');
        name.textContent = t.name;
        name.title = `${t.label || ''} (built-in: ${t.tier})`;
        const ruleTd = document.createElement('td');
        const sel = document.createElement('select');
        sel.className = 'tool-rule-select';
        sel.setAttribute('aria-label', 'Rule for ' + t.name);
        (toolRulesData.rules || ['default', 'auto', 'ask', 'deny']).forEach(r => {
            const o = document.createElement('option');
            o.value = r;
            o.textContent = TOOL_RULE_LABELS[r] || r;
            sel.appendChild(o);
        });
        sel.value = t.rule;
        sel.addEventListener('change', () => setToolRule(t, sel));
        ruleTd.appendChild(sel);
        const calls = document.createElement('td');
        calls.textContent = String(t.calls || 0);
        const ok = document.createElement('td');
        ok.textContent = t.success_rate == null ? '-' : Math.round(t.success_rate * 100) + '%';
        if (t.last_error) ok.title = t.last_error;
        tr.append(name, ruleTd, calls, ok);
        body.appendChild(tr);
    });
}

async function setToolRule(tool, sel) {
    const before = tool.rule;
    sel.disabled = true;
    try {
        const resp = await fetchWithPin('/api/safety/tools', {method: 'POST',
            headers: authHeaders({'Content-Type': 'application/json'}), body: JSON.stringify({tool: tool.name, rule: sel.value})});
        if (!resp.ok) throw new Error((await resp.json().catch(() => ({}))).detail || resp.statusText);
        tool.rule = sel.value;
        loadAuditLog();
    } catch (e) {
        sel.value = before;
        alert('Could not change the rule: ' + e.message);
    } finally {
        sel.disabled = false;
    }
}

// ---- D4: audit log viewer (Settings > Safety) --------------------------------------------------------------
let auditTimer = null;

function queueAuditLoad() {
    clearTimeout(auditTimer);
    auditTimer = setTimeout(loadAuditLog, 300);
}

let auditSeq = 0;
async function loadAuditLog() {
    const body = document.getElementById('auditBody');
    if (!body) return;
    const q = document.getElementById('auditSearch').value.trim();
    const sel = document.getElementById('auditEvent');
    const params = new URLSearchParams({n: 200, q, event: sel.value});
    const seq = ++auditSeq;                                  // B4: a late answer never overwrites a newer one
    if (!body.querySelector('tr td:not(.settings-table-empty)')) body.replaceChildren(settingsEmptyRow(3, 'Loading...'));
    try {
        const data = await fetchJsonRetry('/api/safety/audit?' + params);
        if (seq !== auditSeq) return;
        const keep = sel.value;
        sel.replaceChildren();
        [''].concat(data.events || []).forEach(ev => {
            const o = document.createElement('option');
            o.value = ev;
            o.textContent = ev || 'All events';
            sel.appendChild(o);
        });
        sel.value = keep;
        const c = data.chain || {};
        document.getElementById('auditChain').textContent = c.ok
            ? `Tamper check: OK (${c.chained || 0} chained entries${c.legacy ? `, ${c.legacy} older unchained` : ''}).`
            : `Tamper check FAILED${c.line ? ' at line ' + c.line : ''}: ${c.problem || 'unknown problem'}`;
        body.replaceChildren();
        const rows = (data.entries || []).slice().reverse();
        if (!rows.length) { body.appendChild(settingsEmptyRow(3, q || keep ? 'Nothing matches.' : 'The log is empty.')); return; }
        rows.forEach(r => {
            const tr = document.createElement('tr');
            const when = document.createElement('td');
            when.textContent = r.ts || r.time || '';
            const ev = document.createElement('td');
            ev.textContent = r.event || (r.tool ? `${r.tool} (${r.decision || 'call'})` : '');
            const det = document.createElement('td');
            det.className = 'audit-detail';
            const rest = Object.fromEntries(Object.entries(r).filter(([k]) => !['ts', 'time', 'event', 'h', 'prev'].includes(k)));
            det.textContent = JSON.stringify(rest);
            tr.append(when, ev, det);
            body.appendChild(tr);
        });
    } catch (e) {
        if (seq !== auditSeq) return;
        body.replaceChildren(settingsEmptyRow(3, 'Could not load the audit log: ' + e.message + ' (open the tab again to retry)'));
    }
}

function exportAuditLog() {
    const a = document.createElement('a');
    a.href = '/api/safety/audit/export';
    a.download = 'lucy-audit.jsonl';
    document.body.appendChild(a);
    a.click();
    a.remove();
}

async function deleteSession(id, event) {
    event.stopPropagation();
    if (!confirm('Delete this session?')) return;
    try {
        const resp = await fetch(`/api/sessions/${encodeURIComponent(id)}`, {
            method: 'DELETE',
            headers: authHeaders()
        });
        if (resp.ok) {
            delete sessions[id];
            if (currentSessionId === id) newSession();       // back to the start page
            await renderHistory();
        } else {
            console.error('Failed to delete session:', resp.statusText);
        }
    } catch (e) {
        console.error('Failed to delete session:', e);
    }
}

// ---- Message Handling ----

// A sticker is sent as the text "[sticker: 7.png]" (that is what gets saved in the chat
// history) plus the PNG itself as an attachment, so the model can see it. Wherever a user
// message is exactly that text, the UI shows the picture instead of the text.
const STICKER_RE = /^\s*\[sticker:\s*([^\]\n]+?\.png)\s*\]\s*$/i;

function parseStickerMessage(text) {
    const m = typeof text === 'string' ? text.match(STICKER_RE) : null;
    return m ? m[1] : null;
}

function stickerUrl(name) {
    return `/api/stickers/User/${encodeURIComponent(name)}`;
}

function addMessage(text, isUser = false, files = [], timestamp = null) {
    const row = document.createElement('div');
    row.className = `message-row ${isUser ? 'user-message' : 'assistant-message'}`;

    const timeEl = document.createElement('div');
    timeEl.className = 'message-time';
    timeEl.textContent = formatTime(timestamp) || '';
    row.appendChild(timeEl);

    const contentWrapper = document.createElement('div');
    contentWrapper.className = 'message-content';
    contentWrapper.style.flexDirection = 'row';
    contentWrapper.style.flexWrap = 'wrap';
    contentWrapper.style.gap = '8px';
    // With flex-direction: row the CSS `align-items` only controls the VERTICAL position,
    // so the left/right side has to come from justify-content. (Without this line every
    // message, yours included, sits on the left.)
    contentWrapper.style.justifyContent = isUser ? 'flex-end' : 'flex-start';

    const stickerName = isUser ? parseStickerMessage(text) : null;
    // A message that is only files (no text) gets no empty text bubble.
    const skipBubble = !stickerName && !(text || '').trim() && files && files.length > 0 && !files.some(f => f.pendingText);
    const bubble = document.createElement('div');
    if (stickerName) {
        bubble.className = 'sticker-bubble';
        const img = document.createElement('img');
        img.className = 'sticker-img';
        img.src = stickerUrl(stickerName);
        img.alt = `Sticker ${stickerName}`;
        img.draggable = false;
        img.onerror = () => { bubble.textContent = `[sticker: ${stickerName}]`; };
        bubble.appendChild(img);
        files = [];   // the uploaded copy (for the model) is not shown a second time
    } else {
        bubble.className = `message-bubble ${isUser ? 'user-bubble' : 'assistant-bubble'}`;
        bubble.innerHTML = renderMarkdown(text, isUser);
        enhanceCodeBlocks(bubble);
    }
    if (!skipBubble) contentWrapper.appendChild(bubble);
    row.appendChild(contentWrapper);

    if (files && files.length > 0) {
        const fileGroup = document.createElement('div');
        fileGroup.className = 'file-group';
        fileGroup.style.display = 'flex';
        fileGroup.style.flexWrap = 'wrap';
        fileGroup.style.gap = '8px';
        fileGroup.style.maxWidth = '75%';
        fileGroup.style.marginTop = '4px';
        if (files.some(f => f.url && isTextFile(f.name || f.path || ''))) fileGroup.style.flexBasis = '100%';
        if (isUser) {                                  // V6 UI: your attachments sit under your text, on your side
            fileGroup.style.flexBasis = '100%';
            fileGroup.style.maxWidth = '100%';
            fileGroup.style.justifyContent = 'flex-end';
            fileGroup.classList.add('user-files');
        }
        files.forEach(f => {
            if (f.sticker) {                               // Lucy's stickers: shown as stickers, not as files
                const st = document.createElement('img');
                st.className = 'sticker-img';
                st.src = f.url;
                st.alt = f.name || 'sticker';
                st.draggable = false;
                fileGroup.appendChild(st);
                return;
            }
            const fileEl = renderFilePreview(f);
            if (f.missing) fileEl.classList.add('is-removed');
            fileGroup.appendChild(fileEl);
        });
        contentWrapper.appendChild(fileGroup);
    }

    chatContainer.appendChild(row);
    scrollToBottom();
    return bubble;
}

function getMimeType(fileName) {
    const ext = fileName.split('.').pop().toLowerCase();
    const map = {png: 'image/png', jpg: 'image/jpeg', jpeg: 'image/jpeg', gif: 'image/gif', webp: 'image/webp', bmp: 'image/bmp', svg: 'image/svg+xml', wav: 'audio/wav', mp3: 'audio/mpeg'};
    return map[ext] || 'application/octet-stream';
}

function renderFilePreview(fileData, isOutgoing = false) {
    // Code / text files that live on the server get the viewer card instead of a bare link.
    if (!isOutgoing && fileData.url && !(fileData.type || '').startsWith('image/') &&
        isTextFile(fileData.name || fileData.path || '')) {
        return renderFileCard(fileData);
    }
    const wrapper = document.createElement('div');
    wrapper.className = 'file-attachment';
    wrapper.style.margin = '6px 0';
    wrapper.style.clear = 'both';

    if (fileData.type && fileData.type.startsWith('image/')) {
        const img = document.createElement('img');
        img.src = fileData.url || fileData.path || fileData.data_url;
        img.alt = fileData.name || 'image';
        img.style.maxWidth = '200px';
        img.style.maxHeight = '200px';
        img.style.borderRadius = '12px';
        img.style.border = '1px solid var(--border)';
        img.style.cursor = 'pointer';
        wrapper.appendChild(img);

        const nameDiv = document.createElement('div');
        nameDiv.textContent = fileData.name || 'Image';
        nameDiv.style.fontSize = '11px';
        nameDiv.style.color = 'var(--text-faint)';
        nameDiv.style.marginTop = '4px';
        wrapper.appendChild(nameDiv);
    } else {
        const icon = getFileTypeIcon(fileData.name || fileData.path || '');
        const el = document.createElement('div');
        el.style.display = 'flex';
        el.style.alignItems = 'center';
        el.style.gap = '6px';
        el.style.padding = '8px 12px';
        el.style.background = 'var(--bg-sunken)';
        el.style.border = '1px solid var(--border)';
        el.style.borderRadius = '8px';

        const iconSpan = document.createElement('span');
        iconSpan.textContent = icon;
        iconSpan.style.fontSize = '16px';

        const nameSpan = document.createElement('span');
        nameSpan.textContent = (fileData.name || fileData.path || 'file');
        nameSpan.style.fontSize = '12px';
        nameSpan.style.color = 'var(--text-muted)';
        nameSpan.style.maxWidth = '180px';
        nameSpan.style.overflow = 'hidden';
        nameSpan.style.textOverflow = 'ellipsis';
        nameSpan.style.whiteSpace = 'nowrap';

        const downloadLink = document.createElement('a');
        downloadLink.href = fileData.url || fileData.path || '#';
        downloadLink.download = fileData.name || '';
        downloadLink.textContent = '\u2193';
        downloadLink.style.color = 'var(--accent)';
        downloadLink.style.fontSize = '14px';
        downloadLink.style.textDecoration = 'none';
        downloadLink.style.cursor = 'pointer';
        downloadLink.onclick = (e) => {
            e.stopPropagation();   // the arrow downloads; the rest of the chip opens the preview
            if (downloadLink.href === '#') e.preventDefault();
        };

        el.style.cursor = 'pointer';
        el.tabIndex = 0;
        el.setAttribute('role', 'button');
        el.title = 'Tap to preview';
        el.addEventListener('click', () => openGenericFileViewer(fileData));
        el.addEventListener('keydown', (e) => { if (e.target === el && (e.key === 'Enter' || e.key === ' ')) { e.preventDefault(); openGenericFileViewer(fileData); } });
        el.appendChild(iconSpan);
        el.appendChild(nameSpan);
        el.appendChild(downloadLink);
        wrapper.appendChild(el);

        if (fileData.size) {
            const sizeDiv = document.createElement('div');
            sizeDiv.textContent = formatFileSize(fileData.size);
            sizeDiv.style.fontSize = '11px';
            sizeDiv.style.color = 'var(--text-faint)';
            sizeDiv.style.marginTop = '2px';
            wrapper.appendChild(sizeDiv);
        }
    }

    return wrapper;
}

function getFileTypeIcon(filename) {
    const ext = filename.split('.').pop().toLowerCase();
    const icons = {
        'pdf': '\uD83D\uDCC4', 'doc': '\uD83D\uDCC4', 'docx': '\uD83D\uDCC4', 'txt': '\uD83D\uDCC4',
        'jpg': '\uD83D\uDFE0', 'jpeg': '\uD83D\uDFE0', 'png': '\uD83D\uDFE0', 'gif': '\uD83D\uDFE0',
        'mp3': '\uD83C\uDFAF', 'wav': '\uD83C\uDFAF', 'ogg': '\uD83C\uDFAF',
        'mp4': '\uD83D\uDCF9', 'mov': '\uD83D\uDCF9', 'webm': '\uD83D\uDCF9',
        'zip': '\uD83D\u9C8B', 'rar': '\uD83D\u9C8B', '7z': '\uD83D\u9C8B',
        'json': '\uD83D\uDDC4', 'yaml': '\uD83D\uDDC4', 'yml': '\uD83D\uDDC4',
        'py': '\uD83D\uA782', 'js': '\uD83D\uDD90', 'html': '\uD83D\uDCBB', 'css': '\uD83D\uDDEE',
    };
    return icons[ext] || '\uD83D\u9C96';
}

function formatFileSize(bytes) {
    if (bytes < 1024) return `${bytes} B`;
    if (bytes < 1048576) return `${(bytes / 1024).toFixed(1)} KB`;
    if (bytes < 1073741824) return `${(bytes / 1048576).toFixed(1)} MB`;
    return `${(bytes / 1073741824).toFixed(1)} GB`;
}

function handleFileSelect(event) {
    addFiles(Array.from(event.target.files));
    event.target.value = '';
}

// V7 C1: one way in for picked, dropped and pasted files (the server's upload rules still decide what is kept).
// Every file gets a chip; a file with the same name replaces the earlier one.
function addFiles(files) {
    for (const file of files) {
        selectedFiles = selectedFiles.filter(f => f.name !== file.name);
        const old = filePreviewContainer.querySelector(`.file-preview[data-filename="${CSS.escape(file.name)}"]`);
        if (old) old.remove();
        selectedFiles.push(file);
        if (file.type.startsWith('image/')) {
            const reader = new FileReader();
            reader.onload = (e) => addFilePreview(file, e.target.result);
            reader.readAsDataURL(file);
        } else {
            addFilePreview(file, null);
        }
    }
    updateSendButtonState();
}

// V7 C1: drag files from Explorer or a browser anywhere onto the window; folders are refused with a note.
function dropNote(text) {
    let n = document.getElementById('dropNote');
    if (!n) {
        n = document.createElement('div');
        n.id = 'dropNote';
        n.className = 'drop-note';
        n.setAttribute('role', 'status');
        document.body.appendChild(n);
    }
    n.textContent = text;
    n.classList.add('show');
    clearTimeout(n._t);
    n._t = setTimeout(() => n.classList.remove('show'), 4000);
}

(function setupDropAndPaste() {
    let depth = 0;
    const zone = document.createElement('div');
    zone.id = 'dropZone';
    zone.className = 'drop-zone';
    zone.innerHTML = '<div class="drop-zone-box"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 16V4"/><path d="m7 9 5-5 5 5"/><path d="M4 16v3a1 1 0 0 0 1 1h14a1 1 0 0 0 1-1v-3"/></svg><span>Drop files to attach</span></div>';
    document.body.appendChild(zone);
    const hasFiles = e => e.dataTransfer && Array.from(e.dataTransfer.types || []).includes('Files');
    const hide = () => { depth = 0; zone.classList.remove('active'); };
    window.addEventListener('dragenter', e => { if (!hasFiles(e)) return; e.preventDefault(); depth++; zone.classList.add('active'); });
    window.addEventListener('dragover', e => { if (!hasFiles(e)) return; e.preventDefault(); e.dataTransfer.dropEffect = 'copy'; });
    window.addEventListener('dragleave', e => { if (!hasFiles(e)) return; depth = Math.max(0, depth - 1); if (!depth) hide(); });
    window.addEventListener('drop', e => {
        if (!hasFiles(e)) return;
        e.preventDefault();                          // never let the browser open (or run) the dropped file
        hide();
        const items = Array.from(e.dataTransfer.items || []);
        const files = [], folders = [];
        if (items.length) {
            for (const it of items) {
                if (it.kind !== 'file') continue;
                const entry = it.webkitGetAsEntry ? it.webkitGetAsEntry() : null;
                const f = it.getAsFile();
                if (entry && entry.isDirectory) folders.push(entry.name);
                else if (f) files.push(f);
            }
        } else {
            files.push(...Array.from(e.dataTransfer.files || []));
        }
        if (files.length) addFiles(files);
        if (folders.length) dropNote(`Folders can't be attached (${folders.join(', ')}). Drop the files inside instead.`);
        else if (files.length) dropNote(`${files.length} file${files.length === 1 ? '' : 's'} attached.`);
        if (typeof messageInput !== 'undefined' && messageInput) messageInput.focus();
    });
    // paste: images / files from the clipboard become attachments; plain text pastes as usual
    if (typeof messageInput !== 'undefined' && messageInput) {
        messageInput.addEventListener('paste', e => {
            const files = Array.from((e.clipboardData && e.clipboardData.files) || []);
            if (!files.length) return;
            e.preventDefault();
            addFiles(files.map((f, i) => (f.name && f.name !== 'image.png') ? f
                : new File([f], `pasted-${Date.now()}-${i}.${(f.type.split('/')[1] || 'png').replace('jpeg', 'jpg')}`, {type: f.type})));
        });
    }
})();

// V8 N3: one card per attachment in the tray above the message box: image thumbnail or a file-type badge, name, size, remove.
function addFilePreview(file, dataUrl) {
    const preview = document.createElement('div');
    preview.className = 'file-preview';
    preview.dataset.filename = file.name;

    const thumb = document.createElement('span');
    thumb.className = 'fp-thumb';
    if (dataUrl && String(file.type || '').startsWith('image/')) {
        const img = document.createElement('img');
        img.src = dataUrl;
        img.alt = '';
        img.draggable = false;
        thumb.appendChild(img);
    } else {
        const dot = file.name.lastIndexOf('.');
        thumb.classList.add('fp-badge');
        thumb.textContent = (dot > 0 && dot < file.name.length - 1 ? file.name.slice(dot + 1, dot + 5) : 'FILE').toUpperCase();
    }

    const text = document.createElement('span');
    text.className = 'fp-text';
    const nameSpan = document.createElement('span');
    nameSpan.className = 'file-name';
    nameSpan.textContent = file.name;
    nameSpan.title = file.name;
    const sizeSpan = document.createElement('span');
    sizeSpan.className = 'file-size';
    sizeSpan.textContent = formatFileSize(file.size);
    text.append(nameSpan, sizeSpan);

    const removeBtn = document.createElement('button');
    removeBtn.type = 'button';
    removeBtn.className = 'remove-file';
    removeBtn.textContent = '\u00d7';
    removeBtn.setAttribute('aria-label', `Remove ${file.name}`);
    removeBtn.onclick = () => {
        selectedFiles = selectedFiles.filter(f => f.name !== file.name);
        preview.remove();
        updateSendButtonState();
    };

    preview.append(thumb, text, removeBtn);
    filePreviewContainer.appendChild(preview);
}

function updateSendButtonState() {
    uploadBtn.disabled = false;   // attachments can be prepared while a reply is running
    updateSendButton();
}

// The main button changes with context, like most chat apps:
//   idle                      -> "Send"
//   replying, box is empty    -> "Stop"  (abort the current reply)
//   replying, text typed      -> "Queue" (sent after the current reply finishes)
const SEND_ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M22 2 11 13"/><path d="M22 2 15 22l-4-9-9-4 20-7z"/></svg>';
const STOP_ICON = '<svg class="fill-icon" viewBox="0 0 24 24" aria-hidden="true"><rect x="6" y="6" width="12" height="12" rx="2"/></svg>';

function setSendButton(icon, label, extraClass) {
    // Only touch the DOM when something changed (this runs on every keystroke)
    if (sendButton.dataset.state !== label) {
        sendButton.dataset.state = label;
        sendButton.innerHTML = icon;
        sendButton.setAttribute('aria-label', label);
    }
    sendButton.classList.toggle('queue-mode', extraClass === 'queue-mode');
}

function updateSendButton() {
    const hasInput = messageInput.value.trim().length > 0 || selectedFiles.length > 0;
    sendButton.disabled = false;
    sendButton.classList.toggle('stop-mode', isStreaming && !hasInput);
    if (isStreaming && !hasInput) {
        setSendButton(STOP_ICON, 'Stop');
        sendButton.title = 'Stop the current reply (Esc)';
    } else if (isStreaming) {
        setSendButton(SEND_ICON, 'Queue', 'queue-mode');
        sendButton.title = 'Queue: send this after the current reply finishes';
    } else {
        setSendButton(SEND_ICON, 'Send');
        sendButton.title = 'Send (Enter)';
    }
}

function onSendClick() {
    const hasInput = messageInput.value.trim().length > 0 || selectedFiles.length > 0;
    if (isStreaming && !hasInput) {
        stopGeneration();
    } else {
        sendMessage();
    }
}

// V9 N: a reply lives on the server, so closing a window no longer stops it: Stop has to say so.
let stopPending = null;      // while the server saves the stopped reply
let streamRow = null;        // the row of the reply being shown
function stopGeneration() {
    if (!currentAbort) return;
    const sid = streamingSid, row = streamRow;
    currentAbort.abort();
    if (!sid) return;
    stopPending = fetch('/api/chat/stop', {method: 'POST', headers: authHeaders({'Content-Type': 'application/json'}),
                                           body: JSON.stringify({session_id: sid})})
        .then(r => (r.ok ? r.json() : null))
        .then(d => { if (d && d.last_id && row) row.dataset.mid = d.last_id; })
        .catch(() => { /* offline: she carries on, and the page picks her up again */ })
        .finally(() => { stopPending = null; });
}

// Stop showing a reply without stopping her (the chat on screen is changing).
function detachStream() {
    // with the voice on, the stream is what carries it: leave it playing
    if (!currentAbort || (!currentAbort.lucyFollow && voiceToggle && voiceToggle.checked)) return;
    currentAbort.lucyDetach = true;
    currentAbort.abort();
    currentAbort = null;
    cancelStreamRender();
    setSending(false);
}

// A reply already running in the chat on screen (sent from another device, or before this page was opened).
let followPending = false;
async function followTurn(sid) {
    if (!sid || followPending || isStreaming || sid !== currentSessionId) return;
    followPending = true;
    try {
        if (stopPending) await stopPending;
        const ctl = new AbortController();
        ctl.lucyFollow = true;
        const response = await fetch(`/api/live/${encodeURIComponent(sid)}`, {headers: authHeaders(), signal: ctl.signal});
        if (!response.ok || sid !== currentSessionId || isStreaming) { ctl.abort(); return; }
        const live = (response.headers.get('content-type') || '').includes('text/event-stream');
        chatContainer.querySelectorAll('.message-row.live-lost').forEach(r => r.remove());
        await syncOpenSession(sid);                                // her message goes above her reply
        if (!live || sid !== currentSessionId || isStreaming) return;
        sendMessage({follow: true, sid, response, ctl, message: '', files: []});
    } catch (e) {
        /* the next event or return to the page tries again */
    } finally {
        followPending = false;
    }
}

// ---- Queued messages ----
const queueTray = document.createElement('div');
queueTray.id = 'queueTray';
queueTray.className = 'queue-tray';
document.getElementById('chatForm').parentNode.insertBefore(queueTray, document.getElementById('chatForm'));

function renderQueue() {
    queueTray.innerHTML = '';
    queueTray.style.display = messageQueue.length ? 'flex' : 'none';
    messageQueue.forEach((item, idx) => {
        const row = document.createElement('div');
        row.className = 'queue-item';
        const label = document.createElement('span');
        label.className = 'queue-text';
        const queuedSticker = parseStickerMessage(item.message);
        const fileNote = (!queuedSticker && item.files.length) ? ` [+${item.files.length} file${item.files.length > 1 ? 's' : ''}]` : '';
        label.textContent = `${idx + 1}. ${queuedSticker ? '\u{1F5BC} Sticker ' + queuedSticker : (item.message || '(file)')}${fileNote}`;
        label.title = item.message;
        const now = document.createElement('button');
        now.type = 'button';
        now.className = 'queue-btn';
        now.textContent = 'Send now';
        now.title = 'Stop the current reply and send this next';
        now.onclick = () => sendQueuedNow(item.id);
        const del = document.createElement('button');
        del.type = 'button';
        del.className = 'queue-btn';
        del.textContent = '\u2715';
        del.title = 'Remove from queue';
        del.onclick = () => removeQueued(item.id);
        row.appendChild(label);
        row.appendChild(now);
        row.appendChild(del);
        queueTray.appendChild(row);
    });
}

function enqueueMessage(message, files) {
    messageQueue.push({id: ++queueSeq, message, files, sessionId: currentSessionId});
    renderQueue();
}

function removeQueued(id) {
    messageQueue = messageQueue.filter(q => q.id !== id);
    renderQueue();
}

function sendQueuedNow(id) {
    // Move it to the front and interrupt: the stream's finally-block then sends it.
    const idx = messageQueue.findIndex(q => q.id === id);
    if (idx > 0) messageQueue.unshift(messageQueue.splice(idx, 1)[0]);
    renderQueue();
    if (isStreaming) stopGeneration(); else processQueue();
}

function processQueue() {
    if (isStreaming || messageQueue.length === 0) return;
    const next = messageQueue.shift();
    renderQueue();
    if (next.sessionId !== currentSessionId) {
        // The user switched conversations meanwhile; don't post into the wrong one.
        processQueue();
        return;
    }
    sendMessage(next);
}

function scrollToBottom() {
    chatContainer.scrollTop = chatContainer.scrollHeight;
}

// V7 G2: the streamed reply was re-parsed (markdown + DOMPurify) and re-drawn on EVERY chunk: the cost grew with the
// square of the reply length and long answers stuttered on the phone. Now: at most one render per STREAM_RENDER_MS,
// in an animation frame, always the newest text; the end of the stream draws the final text at once.
const STREAM_RENDER_MS = 66;
const streamRender = {bubble: null, text: '', timer: null, last: 0, count: 0};
function drawStreamRender() {
    streamRender.timer = null;
    if (!streamRender.bubble) return;
    streamRender.bubble.innerHTML = renderMarkdown(streamRender.text);
    LucyDrawing.upgrade(streamRender.bubble, true);
    streamRender.last = performance.now();
    streamRender.count++;
}
function queueStreamRender(bubble, text) {
    streamRender.bubble = bubble;
    streamRender.text = text;
    if (streamRender.timer) return;
    const wait = Math.max(0, STREAM_RENDER_MS - (performance.now() - streamRender.last));
    streamRender.timer = setTimeout(() => requestAnimationFrame(drawStreamRender), wait);
}
function flushStreamRender() {
    if (streamRender.timer) { clearTimeout(streamRender.timer); drawStreamRender(); }
    streamRender.bubble = null;
}
function cancelStreamRender() {
    if (streamRender.timer) clearTimeout(streamRender.timer);
    streamRender.timer = null;
    streamRender.bubble = null;
}
let streamingSid = null;      // V7 C3: the chat this page is replying in (sync events about it are its own)
function setSending(sending) {
    isStreaming = sending;
    if (!sending) streamingSid = null;
    avatarOnSending(sending);                        // V4: "thinking" face while she works
    // The input stays usable while a reply is running so the next message
    // can be prepared, queued, or used to interrupt.
    messageInput.disabled = false;
    updateSendButton();
    if (!sending) {
        const ti = document.getElementById('thinkingIndicator');
        if (ti) {
            ti.remove();
        }
    }
}

async function sendMessage(queued) {
    const follow = !!(queued && queued.follow);                  // V9 N: only watching a reply that is running
    if (!queued && window.deskPreSend && deskPreSend()) return;     // P9: /commands are handled here
    const fromQueue = !!queued;
    const message = fromQueue ? queued.message : messageInput.value.trim();
    const sendFiles = fromQueue ? queued.files : selectedFiles;
    if (!follow && !message && sendFiles.length === 0) return;

    if (isStreaming && !fromQueue) {
        // A reply is still running: park this message instead of dropping it.
        enqueueMessage(message, [...selectedFiles]);
        messageInput.value = '';
        autosizeInput();
        selectedFiles = [];
        filePreviewContainer.innerHTML = '';
        updateSendButton();
        return;
    }

    // The start page is a draft: the session is only created now, by the first message you send.
    const sendSid = follow ? queued.sid : await ensureSession();
    streamingSid = sendSid;
    if (!follow && window.deskOnSession) await deskOnSession(sendSid);
    const deskOpts = !follow && window.deskTakeOpts ? deskTakeOpts() : {};

    currentActivity = null;
    window._toolShownAt = 0;
    if (window._pendingThink) { clearTimeout(window._pendingThink); window._pendingThink = null; }

    const imageFiles = sendFiles.filter(f => f.type.startsWith('image/'));
    if (imageFiles.length) await Promise.all(imageFiles.map(f => readFileAsDataURL(f)));

    const outgoingFiles = sendFiles.map(f => ({
        name: f.name,
        size: f.size,
        type: f.type,
        data_url: f.type.startsWith('image/') ? f._dataUrl : undefined,
        url: f.type.startsWith('image/') ? undefined : URL.createObjectURL(f),   // lets you preview / download what you just sent
        path: f._savedPath || null
    })).filter(f => f);

    const now = localNow();
    if (!follow) addMessage(message || '(file)', true, outgoingFiles, now);
    const filesToSend = [...sendFiles];
    sendFiles.forEach(f => delete f._dataUrl);
    if (!fromQueue) {
        // (a queued send must not wipe what the user is typing right now)
        selectedFiles = [];
        filePreviewContainer.innerHTML = '';
        messageInput.value = '';
        autosizeInput();
    }
    const ctl = follow ? queued.ctl : new AbortController();
    currentAbort = ctl;
    setSending(true);

    const thinkingIndicator = document.createElement('div');
    thinkingIndicator.className = 'thinking-indicator active';
    thinkingIndicator.id = 'thinkingIndicator';
    // "Reading..." until her first word: she is reading the prompt (chat, persona, tools). "Thinking..." only when
    // the model really reasons (the server sends activity "reasoning").
    thinkingIndicator.innerHTML = '<span class="dot"></span><span>Reading...</span>';

    let streamingBubble = addMessage('', false, [], now);
    const streamingRow = streamingBubble.closest('.message-row');
    streamRow = streamingRow;
    let gotStream = false, turnDone = false;
    if (streamingRow) {
        // V6: under her reply (text, approval cards, files all live inside the row), like Claude: while she is not
        // done, the dot is the last thing of the reply.
        streamingRow.parentNode.insertBefore(thinkingIndicator, streamingRow.nextSibling);
    }
    if (thinkingIndicator) {
        thinkingIndicator.scrollIntoView({behavior: 'auto', block: 'nearest'});
    }

    let fullResponse = '';
    const stepItems = [];                               // the tools she used, for the folded list
    let pendingMedia = [];
    let firstContentReceived = false;
    // Watchdog: the indicator is hidden while text streams. If the stream then goes quiet (the model is
    // generating a tool call, a retry round is running, a long prompt is being processed...) bring it back,
    // otherwise the UI looks frozen while the GPU is busy. Tool labels ("Searching: x") are left alone.
    let stallTimer = null;
    const STALL_MS = 1500;
    const armStall = () => {
        clearTimeout(stallTimer);
        stallTimer = setTimeout(() => {
            if (currentActivity !== 'think' && currentActivity !== null && currentActivity !== undefined) return;
            if (window._activityHideTimer) { clearTimeout(window._activityHideTimer); window._activityHideTimer = null; }
            currentActivity = 'think';
            const ti = document.getElementById('thinkingIndicator');
            if (ti) {
                ti.classList.add('active');
                const label = ti.querySelector('span:last-child');
                if (label) label.textContent = 'Reading...';
            }
        }, STALL_MS);
    };
    const voiceMode = !follow && voiceToggle && voiceToggle.checked;

    try {
        const formData = new FormData();
formData.append('message', message);
formData.append('session_id', sendSid);
formData.append('stream', 'true');
formData.append('voice_mode', voiceMode ? 'true' : 'false');
if (voiceMode) formData.append('voice_playback', 'browser');   // V5 A2: her voice plays on the device you chat on (+ lip sync)
if (avatarIsOpen()) formData.append('avatar_open', 'true');                        // V4: face tags + avatar_act tool
if (deskOpts.mode) formData.append('mode', deskOpts.mode);
if (deskOpts.reuse && deskOpts.reuse.length) formData.append('reuse_shas', JSON.stringify(deskOpts.reuse));
filesToSend.forEach(f => formData.append('files', f));

        const response = follow ? queued.response : await fetch(`/api/chat`, {
            method: 'POST',
            body: formData,
            signal: ctl.signal
        });

        if (!response.ok) {
            if (response.status === 409) setTimeout(() => followTurn(sendSid), 500);      // she is busy here: watch
            const errText = await response.text();
            throw new Error(`Server error: ${response.status} - ${errText}`);
        }

        const reader = response.body.getReader();
        gotStream = true;
        const decoder = new TextDecoder();
        // SSE events can straddle network chunk boundaries, so keep a
        // persistent buffer and only process COMPLETE events (ended by
        // a blank line). Without this, a split event fails JSON.parse
        // and is silently dropped — e.g. the "Reading: file" activity.
        let sseBuffer = '';

        while (true) {
            const {done, value} = await reader.read();
            if (done) { clearTimeout(stallTimer); break; }
            armStall();

            sseBuffer += decoder.decode(value, {stream: true});
            const lines = sseBuffer.split('\n\n');
            sseBuffer = lines.pop(); // trailing partial event stays buffered

            for (const line of lines) {
                if (line.startsWith('data: ')) {
                    try {
                        const data = JSON.parse(line.substring(6));
                        if (data.content) {
                            pcmNoteText();                       // V6 C3: she is still writing
                            firstContentReceived = true;
                            if (window._pendingThink) {
                                clearTimeout(window._pendingThink);
                                window._pendingThink = null;
                            }
                            if (currentActivity === 'think') {
                                thinkingIndicator.classList.remove('active');
                            }
                            fullResponse += data.content;
                            queueStreamRender(streamingBubble, fullResponse);   // V7 G2: at most ~15 renders a second
                            if (thinkingIndicator.classList.contains('active')) {
                                thinkingIndicator.scrollIntoView({behavior: 'smooth', block: 'nearest'});
                            } else {
                                scrollToBottom();
                            }
                        } else if (data.step) {
                            // what she says stays in the reply; only what she runs goes into the folded list
                            const item = {tools: data.step.tools || []};
                            stepItems.push(item);
                            toolGroupSteps(getFileGroup(streamingBubble), [item]);
                            scrollToBottom();
                        } else if (data.context) {
                            if (data.context.session_id === currentSessionId) deskShowMeter(data.context);
                        } else if (data.turn) {
                            if (!follow) deskTurn(streamingBubble, data.turn);
                        } else if (data.turn_done) {
                            turnDone = true;
                            deskTurnDone(streamingBubble, data.turn_done);
                        } else if (data.attachment) {
                            const _af = attachmentToFile(data.attachment);
                            if (_af) {
                                const _fg = getFileGroup(streamingBubble);
                                _fg.appendChild(renderFilePreview(_af));
                                if (!_af.sticker) toolGroupNoteFile(_fg, _af.name || String(_af.path || '').split(/[\\/]/).pop());
                            }
                            scrollToBottom();
                        } else if (data.approval_request) {
                            // Safety layer: the agent is waiting for your OK (Approve / Deny / Always allow).
                            getFileGroup(streamingBubble).appendChild(renderApprovalCard(data.approval_request, sendSid));
                            scrollToBottom();
                        } else if (data.approval_resolved) {
                            markApprovalResolved(data.approval_resolved.id, data.approval_resolved.decision);
                        } else if (data.compacted) {
                            // V7 A: the chat got long: older messages were folded into a summary (like Claude's
                            // "context compacted"). The line goes above this turn's message, where it happened.
                            const _row = streamingBubble.closest('.message-row');
                            let _u = _row ? _row.previousElementSibling : null;
                            while (_u && !(_u.classList.contains('message-row') && _u.classList.contains('user-message'))) _u = _u.previousElementSibling;
                            const _div = renderCompactDivider(data.compacted);
                            const _said = [...chatContainer.querySelectorAll('.compact-label')].map(e => e.textContent);
                            if (!follow || !_said.includes(_div.querySelector('.compact-label').textContent))
                                chatContainer.insertBefore(_div, _u || _row);
                        } else if (data.memory_prompt) {
                            // "Save to memory?" Yes/No, outside the bubble so re-renders keep it.
                            getFileGroup(streamingBubble).appendChild(renderMemoryPrompt(data.memory_prompt));
                            scrollToBottom();
                        } else if (data.error) {
                            streamingBubble.textContent = `Error: ${data.error}`;
                        } else if (data.avatar_act) {
                            queueAvatarAct(data.avatar_act);       // V4: fires when that part of the reply is heard
                        } else if (data.pcm) {
                            playPcmBase64(data.pcm, 24000, data.piece || 0);   // V5 A2 / B0: inline voice chunk
                        } else if (data.media) {
                            const mediaPath = data.media;
                            const relativePath = pathToRelative(mediaPath);
                            let fileUrl = `/api/file/${encodeURIComponent(relativePath)}`;
                            const fileName = mediaPath.split(/[\\/]/).pop();
                            const mimeType = getMimeType(fileName);

                            // Streaming TTS PCM chunk: play it only. Never render it in the chat,
                            // and never record it in pendingMedia (so it isn't saved to history).
                            if (fileName.toLowerCase().endsWith('.pcm')) {
                                playPcmChunk(fileUrl, 24000, 1);
                                continue;
                            }

                            const fileData = {path: mediaPath, name: fileName, url: fileUrl, type: mimeType};
                            pendingMedia.push(`MEDIA:${mediaPath}`);
                            if (!/\.(wav|mp3|ogg)$/i.test(fileName)) toolGroupNoteFile(getFileGroup(streamingBubble), fileName);   // V6 UI

                            if (isTextFile(fileName)) {
                                // Code / text file: show the viewer card (kept outside the bubble,
                                // so it is not wiped when later text re-renders the bubble)
                                getFileGroup(streamingBubble).appendChild(renderFileCard(fileData));
                            } else if (mimeType === 'application/octet-stream') {
                                // Not an image or audio (Word, PDF, Excel, zip...): a file chip with a download arrow.
                                // (An <img> pointing at a .docx just shows a broken-image icon.)
                                getFileGroup(streamingBubble).appendChild(renderFilePreview(fileData));
                            } else {
                                // Media image: render into the immortal file-group sibling so it
                                // survives the next streamingBubble.innerHTML = renderMarkdown(...) .
                                // (Appending directly to streamingBubble gets wiped on the next chunk.)
                                const img = document.createElement('img');
                                img.className = 'streamed-media';
                                img.src = fileUrl;
                                img.alt = fileName;
                                getFileGroup(streamingBubble).appendChild(img);
                            }

                            // Auto-play WAV audio — do NOT render a download link in the bubble
                            if (fileName.toLowerCase().endsWith('.wav')) {
                                const audio = new Audio(fileUrl);
                                if (window.Devices) window.Devices.applySpeaker(audio);
                                _voiceAudios.add(audio);
                                audio.onended = () => _voiceAudios.delete(audio);
                                audio.play().catch(e => console.warn('Voice autoplay failed:', e));
                            }
                            if (thinkingIndicator.classList.contains('active')) {
                                thinkingIndicator.scrollIntoView({behavior: 'smooth', block: 'nearest'});
                            } else {
                                scrollToBottom();
                            }
                        } else if (data.activity !== undefined) {
                            const activity = data.activity;
                            currentActivity = activity;
                            if (activity === null) {
                                if (window._activityHideTimer) {
                                    clearTimeout(window._activityHideTimer);
                                }
                                window._activityHideTimer = setTimeout(() => {
                                    thinkingIndicator.classList.remove('active');
                                    window._activityHideTimer = null;
                                }, 1500);
                            } else {
                                if (window._activityHideTimer) {
                                    clearTimeout(window._activityHideTimer);
                                    window._activityHideTimer = null;
                                }
                                thinkingIndicator.classList.add('active');
                                const text = thinkingIndicator.querySelector('span:last-child');
                                // Tools like read_local_file finish in milliseconds, so the server
                                // flips back to "think" almost instantly. Hold a tool label on
                                // screen for a minimum time so it is actually readable.
                                const MIN_TOOL_LABEL_MS = 1200;
                                if (window._pendingThink) {
                                    clearTimeout(window._pendingThink);
                                    window._pendingThink = null;
                                }
                                if (activity === 'think' && window._toolShownAt) {
                                    const remaining = MIN_TOOL_LABEL_MS - (Date.now() - window._toolShownAt);
                                    if (remaining > 0) {
                                        window._pendingThink = setTimeout(() => {
                                            window._pendingThink = null;
                                            window._toolShownAt = 0;
                                            if (text && currentActivity === 'think') text.textContent = 'Reading...';
                                        }, remaining);
                                        continue;
                                    }
                                }
                                window._toolShownAt = (activity !== 'think') ? Date.now() : 0;
                                if (text) {
                                    const labels = {
                                        'think': 'Reading...',
                                        'reasoning': 'Thinking...',
                                        'search': 'Searching...',
                                        'read': 'Reading...',
                                        'write': 'Writing...',
                                        'edit': 'Writing...', // kept for backward compat with old 'edit:' prefix
                                        'list': 'Listing...',
                                        'run': 'Running...',
                                        'send': 'Sending...',
                                        'analyze': 'Analyzing...',
                                        'speak': 'Speaking...',
                                        'load': 'Loading model...',
                                        'remember': 'Remembering...',
                                        'recall': 'Recalling...',
                                        'forget': 'Forgetting...',
                                        'history': 'Searching past chats...',
                                        'approval': 'Waiting for your OK...',
                                        'compact': 'Tidying memory...',
                                    };
                                    if (activity.includes(':')) {
                                        const splitIdx = activity.indexOf(':');
                                        const prefix = activity.substring(0, splitIdx);
                                        const path = activity.substring(splitIdx + 1);
                                        text.textContent = `${labels[prefix] || prefix}: ${path}`;
                                    } else {
                                        text.textContent = labels[activity] || activity;
                                    }
                                }
                            }
                        }
                    } catch (e) {
                        // Ignore parse errors
                    }
                }
            }
        }

        flushStreamRender();                 // V7 G2: the last chunk is always drawn in full
        // Highlight code blocks once, now that the reply is complete (doing it on every
        // streamed chunk would re-colour the growing block hundreds of times).
        enhanceCodeBlocks(streamingBubble);

        if (follow) {
            // stopped from somewhere, or failed: what was saved is drawn instead (in the finally below)
            if (!turnDone && streamingRow) streamingRow.remove();
            return;
        }
        if (window.deskAfterTurn) deskAfterTurn(streamingBubble, deskOpts, fullResponse);
        const sess = sessions[sendSid] || (sessions[sendSid] = {title: 'New Session', message_count: 0, messages: [], updated_at: now});
        sess.messages = sess.messages || [];
        sess.messages.push({role: 'user', content: message, timestamp: now});
        const assistantResponse = fullResponse + (pendingMedia.length > 0 ? '\n' + pendingMedia.join('\n') : '');
        sess.messages.push({role: 'assistant', content: assistantResponse, timestamp: now,
                            attachments: stepItems.length ? [{kind: 'steps', items: stepItems}] : []});
        sess.updated_at = now;
        renderHistory();

    } catch (error) {
        if (ctl.lucyDetach) return;
        if (error && error.name === 'AbortError') {
            // Stopped by the user: keep whatever was already streamed and mark it.
            const note = '\n\n*(stopped)*';
            cancelStreamRender();
            streamingBubble.innerHTML = renderMarkdown((fullResponse || '') + note);
            enhanceCodeBlocks(streamingBubble);
        } else if (gotStream) {
            // V9 N: the connection dropped (phone asleep, network changed). She is still working: pick her up again.
            console.warn('Lost the connection:', error);
            cancelStreamRender();
            streamingBubble.textContent = 'Connection lost. She carries on; reconnecting...';
            if (streamingRow) streamingRow.classList.add('live-lost');
            setTimeout(() => followTurn(sendSid), 2000);
        } else {
            console.error('Error:', error);
            streamingBubble.textContent = `Error: ${error.message || 'Could not connect to Lucy Core.'}`;
        }
    } finally {
        clearTimeout(stallTimer);
        if (ctl.lucyDetach) return;                 // detachStream already tidied up; another reply may be showing
        currentAbort = null;
        setSending(false);
        if (follow) setTimeout(() => syncOpenSession(sendSid), 0);
        else messageInput.focus();
        // The session is listed by the server once it has a message; titles are generated a moment later.
        loadSessions();
        [3000, 9000].forEach(ms => setTimeout(() => {
            if (sessions[sendSid] && sessions[sendSid].title === 'New Session') loadSessions();
        }, ms));
        // Send the next queued message, if any (also how "Send now" interrupts).
        setTimeout(processQueue, 0);
    }
}

async function readFileAsDataURL(file) {
    return new Promise((resolve) => {
        const reader = new FileReader();
        reader.onload = (e) => {
            file._dataUrl = e.target.result;
            resolve();
        };
        reader.readAsDataURL(file);
    });
}

// ---- Autosave (fires on every field change, no Save button needed) ----
const AUTOSAVE_FIELDS = [
    {id: 'fontSelect', key: 'font'},
    {id: 'fontSizeSelect', key: 'font_size'},
    {id: 'zoomSelect', key: 'zoom'},                              // V8 N2
    {id: 'densitySelect', key: 'density'},
    {id: 'chatWidthSelect', key: 'chat_width'},
    {id: 'animationsSelect', key: 'animations'},
    {id: 'languageSelect', key: 'language'},
    {id: 'providerSelect', key: 'provider'},
    {id: 'modelSelect', key: 'model'},
    {id: 'temperatureInput', key: 'temperature'},
    {id: 'reasoningSelect', key: 'reasoning'},
    {id: 'kvCacheSelect', key: 'kv_cache'},
    {id: 'flashAttnSelect', key: 'flash_attn'},                  // V6 B3
    {id: 'speedupSelect', key: 'speedup'},                       // V8 I
    {id: 'lucyModeSelect', key: 'mode'},                         // V6 E: lazy / proactive
    {id: 'ttsSelect', key: 'voice'},
];

function bindAutosave() {
    AUTOSAVE_FIELDS.forEach(({id, key}) => {
        const el = document.getElementById(id);
        if (!el) return;
        el.addEventListener('change', () => saveSetting(key, el.value));
    });
}

// ---- Theme (V5 D) ----
// Looks over the same layout, in tile order: animated (Circuit is the old dark look), then still, then seasonal.
// The choice is kept in Lucy (/api/ui/settings), so phone and PC show the same;
// the browser keeps a copy only so the inline script in chat.html can paint the right colours before the first request.
const THEME_KEY = 'lucy.theme';
const THEMES = [
    {id: 'circuit', name: 'Circuit', badge: 'Animated', bar: '#020a18'},
    {id: 'oilslick', name: 'Oilslick', badge: 'Animated', bar: '#050507'},
    {id: 'luxury', name: 'Luxury', badge: 'Animated', bar: '#0c0e13'},
    {id: 'rgb', name: 'RGB lights', badge: 'Animated', bar: '#0b0c11'},
    {id: 'glass', name: 'Glass', bar: '#0b1022'},
    {id: 'paper', name: 'Soft light', bar: '#f5efe4'},
    {id: 'minimal', name: 'Clean minimal dark', bar: '#111214'},
    {id: 'christmas', name: 'Christmas', badge: 'Seasonal', bar: '#0a1428'},
    {id: 'newyear', name: 'New Year', badge: 'Seasonal', bar: '#07091c'},
];
const THEME_OLD = {dark: 'circuit', light: 'paper'};

function normalizeTheme(t) {
    t = THEME_OLD[t] || t;
    return THEMES.some(x => x.id === t) ? t : 'circuit';
}

function getSavedTheme() {
    if (window.__LUCY_PREVIEW__) return normalizeTheme(window.__LUCY_PREVIEW__);       // the hover preview shows the tile's theme
    try { return normalizeTheme(localStorage.getItem(THEME_KEY)); } catch (e) { return 'circuit'; }
}

// ---- Motion preference (V8 N2): "reduce motion" of the system OR Settings > Appearance > Animations = Off ----
// The canvas themes (Oilslick, Luxury, RGB, Circuit gems...) ask this object instead of matchMedia, so one switch stops them all.
// Calm draws them at about 12 frames a second. Off also stops CSS animations (see chat.css, data-anim="off").
const MotionPref = (() => {
    const mq = window.matchMedia ? window.matchMedia('(prefers-reduced-motion: reduce)') : null;
    const fns = [], last = {};
    const fire = () => fns.slice().forEach(f => { try { f(); } catch (e) { /* one module failing must not stop the rest */ } });
    if (mq && mq.addEventListener) mq.addEventListener('change', fire);
    return {
        get matches() { return !!(mq && mq.matches) || document.documentElement.getAttribute('data-anim') === 'off'; },
        addEventListener(type, fn) { if (type === 'change') fns.push(fn); },
        skip(now, key) {                               // Calm: true = leave this frame out
            if (document.documentElement.getAttribute('data-anim') !== 'calm') return false;
            if (now - (last[key] || 0) < 83) return true;
            last[key] = now;
            return false;
        },
        fire,
    };
})();

// ---- Appearance (V8 N2): font, text size in chats, zoom, density, chat width, animations ----
// Kept in Lucy with the theme (/api/ui/settings), so phone and PC match; this browser keeps a copy so the early script in
// chat.html can paint it before the first request. A value equal to the default sets no attribute at all.
const APPEARANCE_KEY = 'lucy.appearance';
const APPEARANCE = {
    font:       {attr: 'data-font',      select: 'fontSelect',       def: 'theme',       all: ['theme', 'vt323', 'jetbrains-mono', 'space-mono', 'orbitron', 'ibm-plex-sans', 'courier-prime']},
    font_size:  {attr: 'data-font-size', select: 'fontSizeSelect',   def: 'medium',      all: ['small', 'medium', 'large', 'xlarge']},
    zoom:       {attr: 'data-zoom',      select: 'zoomSelect',       def: '100',         all: ['80', '90', '100', '110', '125', '150']},
    density:    {attr: 'data-density',   select: 'densitySelect',    def: 'comfortable', all: ['comfortable', 'compact']},
    chat_width: {attr: 'data-width',     select: 'chatWidthSelect',  def: 'normal',      all: ['narrow', 'normal', 'wide']},
    animations: {attr: 'data-anim',      select: 'animationsSelect', def: 'full',        all: ['full', 'calm', 'off']},
};
let appearanceNow = {};

function normalizeAppearance(key, value) {
    const a = APPEARANCE[key];
    if (!a) return null;
    const v = String(value == null ? '' : value).trim().toLowerCase().replace(/%$/, '');
    return a.all.includes(v) ? v : a.def;
}

function applyAppearance(settings) {
    const root = document.documentElement;
    for (const key of Object.keys(APPEARANCE)) {
        if (!settings || !(key in settings)) continue;
        const a = APPEARANCE[key], v = normalizeAppearance(key, settings[key]);
        appearanceNow[key] = v;
        if (v === a.def) root.removeAttribute(a.attr); else root.setAttribute(a.attr, v);
        const sel = document.getElementById(a.select);
        if (sel && sel.value !== v) sel.value = v;
    }
    MotionPref.fire();                                   // the canvas themes re-check Animations
}

function _rememberAppearance() {
    try { localStorage.setItem(APPEARANCE_KEY, JSON.stringify(appearanceNow)); } catch (e) { /* private mode: this session only */ }
}

function restoreAppearance() {
    let saved = {};
    try { saved = JSON.parse(localStorage.getItem(APPEARANCE_KEY) || '{}') || {}; } catch (e) { saved = {}; }
    applyAppearance(saved);
}

async function chooseAppearance(key, value) {
    const v = normalizeAppearance(key, value);
    if (v === null) return;
    applyAppearance({[key]: v});
    _rememberAppearance();
    try {
        const r = await fetch('/api/ui/settings', {method: 'POST', headers: authHeaders({'Content-Type': 'application/json'}),
                                                   body: JSON.stringify({[key]: key === 'zoom' ? Number(v) : v})});
        if (r.ok) flashSaved();
    } catch (e) { /* offline: this device keeps it until the next save */ }
}
restoreAppearance();

// ---- LOGO-FX-BEGIN: the animated logo frames of Circuit and Luxury (plan V7 C5) -------------------------------------------
// The logo has a metal hexagon painted into it, and the dark Lucy's horns reach out over it. Each theme draws its own frame
// in front of the picture, covering the painted rim, with a hole where a horn crosses so the horn stays on top.
// Christmas: an ice-crystal hexagon with snowflake arms and a Santa hat on the top corner. New Year: a double gold hexagon with
// sparkles. Circuit: a neon double hexagon with bracketed corners, circuit traces ending in nodes, clusters of small hexagons and
// sparkles, with light running round the outline. Luxury: a bezel of a hexagon-cut gemstone, its facets flashing one after
// another with spectral fire. The page's CSS (chat.css, themes.css) shows the right one for the theme and animates it; the
// other themes use the plain frame mask in chat.css. The numbers come from tools/gen_logo_frame.py (`... js`).
const LogoFx = (() => {
    const LOGO_GEO = {"main":{"outer":[[512,84],[869,289],[869,736],[512,941],[154,736],[154,289]],"rim":18,"horns":[[[698,181],[689,216],[741,246],[742,231],[736,203],[731,199],[727,199],[724,202],[723,196],[720,193]]]},"dark":{"outer":[[501,193],[735,323],[735,630],[501,760],[267,630],[267,323]],"rim":13,"horns":[[[623,247],[622,262],[615,283],[651,304],[651,281],[645,277],[639,279],[640,265],[638,256]],[[381,246],[366,255],[363,264],[365,281],[359,279],[353,283],[351,303],[388,282],[381,257]]]},"light":{"outer":[[516,190],[750,326],[750,621],[516,757],[282,621],[282,326]],"rim":12,"horns":[]}};
    let uid = 0;
    const f1 = n => Math.round(n * 10) / 10;
    const pts = p => p.map(q => f1(q[0]) + ',' + f1(q[1])).join(' ');
    const lerp = (a, b, t) => [a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t];

    // a convex polygon moved inward by d (negative: outward); each edge shifted, neighbours intersected
    function inset(poly, d) {
        const n = poly.length;
        let cx = 0, cy = 0;
        for (const p of poly) { cx += p[0]; cy += p[1]; }
        cx /= n; cy /= n;
        const L = [];
        for (let i = 0; i < n; i++) {
            const [x1, y1] = poly[i], [x2, y2] = poly[(i + 1) % n];
            const dx = x2 - x1, dy = y2 - y1, ln = Math.hypot(dx, dy);
            let nx = -dy / ln, ny = dx / ln;
            if (nx * (cx - x1) + ny * (cy - y1) < 0) { nx = -nx; ny = -ny; }
            L.push([x1 + nx * d, y1 + ny * d, dx, dy]);
        }
        return poly.map((_, i) => {
            const [px, py, dx, dy] = L[(i + n - 1) % n], [qx, qy, ex, ey] = L[i];
            const t = ((qx - px) * ey - (qy - py) * ex) / (dx * ey - dy * ex);
            return [px + dx * t, py + dy * t];
        });
    }

    function shape(kind) {
        const g = LOGO_GEO[kind] || LOGO_GEO.main;
        const xs = g.outer.map(p => p[0]), ys = g.outer.map(p => p[1]);
        const minx = Math.min(...xs), maxx = Math.max(...xs), miny = Math.min(...ys), maxy = Math.max(...ys);
        return {g, C: inset(g.outer, g.rim / 2), cx: (minx + maxx) / 2, cy: (miny + maxy) / 2, k: (maxx - minx) / 716, minx, maxx, miny, maxy};
    }

    // a four-point sparkle with concave sides, centred on (x, y), reaching s from the centre
    function spark(x, y, s, i, cls) {
        const c = s * 0.13;
        return `<path class="${cls || 'lf-spark'}" style="--i:${i}" d="M${f1(x)},${f1(y - s)} Q${f1(x + c)},${f1(y - c)} ${f1(x + s)},${f1(y)} Q${f1(x + c)},${f1(y + c)} ${f1(x)},${f1(y + s)} Q${f1(x - c)},${f1(y + c)} ${f1(x - s)},${f1(y)} Q${f1(x - c)},${f1(y - c)} ${f1(x)},${f1(y - s)}Z"/>`;
    }
    function hexagon(x, y, r, i) {
        const p = [];
        for (let j = 0; j < 6; j++) { const a = (-90 + 60 * j) * Math.PI / 180; p.push([x + r * Math.cos(a), y + r * Math.sin(a)]); }
        return `<polygon points="${pts(p)}" style="--i:${i}"/>`;
    }

    function circuit(F) {
        const {C, cx, cy, k, maxy, minx, miny} = F, P = pts(C);
        let bars = '', traces = '';
        for (let i = 0; i < 6; i++) {                                  // bright bars along each side, the corners left as brackets
            const a = lerp(C[i], C[(i + 1) % 6], 0.2), b = lerp(C[i], C[(i + 1) % 6], 0.8);
            const l = `x1="${f1(a[0])}" y1="${f1(a[1])}" x2="${f1(b[0])}" y2="${f1(b[1])}"`;
            bars += `<line class="lf-b0" ${l} stroke-width="${f1(64 * k)}"/><line class="lf-b1" ${l} stroke-width="${f1(42 * k)}"/><line class="lf-b2" ${l} stroke-width="${f1(24 * k)}"/><line class="lf-b3" ${l} stroke-width="${f1(9 * k)}"/>`;
        }
        for (const i of [1, 2, 4, 5]) {                                // a trace leaving each side corner, ending in a node
            const v = C[i], dx = v[0] - cx, dy = v[1] - cy, ln = Math.hypot(dx, dy);
            const a = [v[0] + dx / ln * 10 * k, v[1] + dy / ln * 10 * k], b = [v[0] + dx / ln * 64 * k, v[1] + dy / ln * 64 * k];
            traces += `<line class="lf-trace" x1="${f1(a[0])}" y1="${f1(a[1])}" x2="${f1(b[0])}" y2="${f1(b[1])}" stroke-width="${f1(2.4 * k)}"/><circle class="lf-node" cx="${f1(b[0])}" cy="${f1(b[1])}" r="${f1(5.5 * k)}" style="--i:${i}"/>`;
        }
        const H = [[-405, -14, 34], [-448, 78, 47], [-402, 160, 29], [402, -78, 34], [398, 62, 47], [380, 150, 22]]
            .map(([dx, dy, r]) => [cx + dx * k, cy + dy * k, r * k]);
        let deco = '';
        for (const [a, b] of [[0, 1], [1, 2], [3, 4], [4, 5]]) {
            deco += `<line class="lf-link" x1="${f1(H[a][0])}" y1="${f1(H[a][1] + H[a][2])}" x2="${f1(H[b][0])}" y2="${f1(H[b][1] - H[b][2])}" stroke-width="${f1(2 * k)}"/>`;
        }
        H.forEach((h, i) => { deco += hexagon(h[0], h[1], h[2], i); });
        return `<g class="lf-ring"><polygon class="lf-under" points="${P}" stroke-width="${f1(27 * k)}"/>${bars}`
            + `<polygon class="lf-hair" points="${P}" stroke-width="${f1(2.6 * k)}"/>`
            + `<polygon class="lf-inner" points="${pts(inset(C, 20 * k))}" stroke-width="${f1(1.6 * k)}"/>`
            + `<polygon class="lf-run" pathLength="100" points="${P}" stroke-width="${f1(7 * k)}"/>`
            + `<polygon class="lf-run lf-run2" pathLength="100" points="${P}" stroke-width="${f1(5 * k)}"/></g>`
            + `<g class="lf-deco" stroke-width="${f1(2 * k)}">${traces}${deco}</g>`
            + `<g class="lf-sparks">${spark(cx, miny - 10 * k, 46 * k, 0)}${spark(cx, maxy + 12 * k, 46 * k, 1)}</g>`;
    }

    // the bezel of a hexagon-cut gemstone: two rows of facets (a corner facet at each corner, two along each side, in each
    // row), lit from the top left, so the light and dark alternate like the crown of a cut stone
    function luxury(F) {
        const {C, k} = F;
        const rings = [inset(C, 11 * k), inset(C, -17 * k), inset(C, -46 * k)], a = 0.17, LIGHT = -2.35;
        const shade = b => {
            const t = Math.pow(Math.max(0, Math.min(1, b)), 1.25), lo = [30, 36, 52], hi = [255, 255, 255];
            return `rgb(${lo.map((v, j) => Math.round(v + (hi[j] - v) * t)).join(',')})`;
        };
        const facets = [];
        for (let row = 0; row < 2; row++) {
            const A = rings[row], B = rings[row + 1];
            const pa = (i, t) => lerp(A[i], A[(i + 1) % 6], t), pb = (i, t) => lerp(B[i], B[(i + 1) % 6], t);
            const bright = i => {                                      // how much side i faces the light
                const m1 = lerp(A[i], A[(i + 1) % 6], 0.5), m2 = lerp(B[i], B[(i + 1) % 6], 0.5);
                return 0.5 + 0.5 * Math.cos(Math.atan2(m2[1] - m1[1], m2[0] - m1[0]) - LIGHT);
            };
            const lift = row ? 0.16 : -0.1;                            // the outer row catches more light than the inner
            for (let i = 0; i < 6; i++) {
                const j = (i + 1) % 6, bi = bright(i), bj = bright(j);
                facets.push([[pa(i, a), pa(i, 0.5), pb(i, 0.5), pb(i, a)], bi + lift]);
                facets.push([[pa(i, 0.5), pa(i, 1 - a), pb(i, 1 - a), pb(i, 0.5)], bi * 0.62 + lift - 0.04]);
                facets.push([[pa(i, 1 - a), pb(i, 1 - a), B[j], pb(j, a), pa(j, a), A[j]], (bi + bj) / 2 * 0.8 + lift + (row ? 0.08 : -0.06)]);
            }
        }
        const HUES = [210, 28, 310, 160, 50, 265];
        let body = '', flash = '';
        facets.forEach(([p, b], n) => {
            body += `<polygon class="lf-facet" points="${pts(p)}" fill="${shade(b)}"/>`;
            flash += `<polygon class="lf-fl lf-fc" points="${pts(p)}" fill="hsl(${HUES[n % 6]},100%,62%)" style="--i:${n}"/>`
                  + `<polygon class="lf-fl" points="${pts(p)}" fill="#fff" style="--i:${n}"/>`;
        });
        const Out = rings[2];
        return `<g class="lf-bezel">${body}<polygon class="lf-edge" points="${pts(rings[0])}" stroke-width="${f1(1.8 * k)}"/>`
            + `<polygon class="lf-edge lf-edge2" points="${pts(Out)}" stroke-width="${f1(2.4 * k)}"/>${flash}</g>`
            + `<g class="lf-sparks">${spark(Out[0][0], Out[0][1], 44 * k, 0, 'lf-spark lf-gem')}${spark(Out[3][0], Out[3][1], 36 * k, 1, 'lf-spark lf-gem')}`
            + `${spark(Out[1][0], Out[1][1], 28 * k, 2, 'lf-spark lf-gem')}${spark(Out[5][0], Out[5][1], 24 * k, 3, 'lf-spark lf-gem')}</g>`;
    }

    // Christmas: an ice-crystal hexagon with snowflake arms at five corners, and a Santa hat sitting on the top corner
    function christmas(F) {
        const {C, cx, cy, k} = F, P = pts(C);
        let arms = '';
        for (const i of [1, 2, 3, 4, 5]) {
            const v = C[i], dx = v[0] - cx, dy = v[1] - cy, ln = Math.hypot(dx, dy), ux = dx / ln, uy = dy / ln, nx = -uy, ny = ux;
            const at = d => [v[0] + ux * d * k, v[1] + uy * d * k];
            const a = at(12), e = at(86);
            let d = `M${f1(a[0])},${f1(a[1])} L${f1(e[0])},${f1(e[1])}`;
            for (const [t, L] of [[44, 22], [66, 15]]) {                                  // two pairs of side branches
                const m = at(t);
                for (const s of [-1, 1]) d += ` M${f1(m[0])},${f1(m[1])} L${f1(m[0] + (ux * 0.55 + nx * s * 0.83) * L * k)},${f1(m[1] + (uy * 0.55 + ny * s * 0.83) * L * k)}`;
            }
            arms += `<path class="lf-arm" d="${d}" stroke-width="${f1(3.4 * k)}"/><circle class="lf-tip" cx="${f1(e[0])}" cy="${f1(e[1])}" r="${f1(5.5 * k)}" style="--i:${i}"/>`;
        }
        const hx = cx - 4 * k, hy = F.miny + 34 * k;
        const hat = `<g transform="translate(${f1(hx)} ${f1(hy)}) rotate(-9) scale(${f1(k * 1.02 * 100) / 100})">`
            + `<path d="M-112,2 C-108,-62 -70,-132 -8,-170 C32,-194 76,-184 90,-150 C44,-130 44,-90 112,2Z" fill="#d93a35"/>`
            + `<path d="M-112,2 C-108,-62 -70,-132 -8,-170 C-40,-110 -70,-50 -76,2Z" fill="#ef5a52" opacity="0.55"/>`
            + `<path d="M112,2 C44,-90 44,-130 90,-150 C108,-100 112,-40 112,2Z" fill="#a82420" opacity="0.7"/>`
            + `<rect x="-128" y="-20" width="256" height="44" rx="22" fill="#f7fbff"/><rect x="-128" y="6" width="256" height="18" rx="9" fill="#d5e3f2" opacity="0.8"/>`
            + `<circle cx="94" cy="-148" r="27" fill="#f7fbff"/><circle cx="98" cy="-142" r="19" fill="#d5e3f2" opacity="0.7"/></g>`;
        return `<g class="lf-ring"><polygon class="lf-iceglow" points="${P}" stroke-width="${f1(46 * k)}"/><polygon class="lf-ice" points="${P}" stroke-width="${f1(27 * k)}"/>`
            + `<polygon class="lf-icehair" points="${P}" stroke-width="${f1(3 * k)}"/></g>`
            + `<g class="lf-deco">${arms}</g><g class="lf-hat">${hat}</g>`;
    }

    // New Year: a double gold hexagon (a bold band over the painted rim, a thin line outside it), sparkles at the corners
    function newyear(F) {
        const {C, k} = F, P = pts(C), Out = inset(C, -30 * k);
        return `<g class="lf-ring"><polygon class="lf-under2" points="${P}" stroke-width="${f1(27 * k)}"/><polygon class="lf-gold" points="${P}" stroke-width="${f1(17 * k)}"/>`
            + `<polygon class="lf-goldhair" points="${pts(Out)}" stroke-width="${f1(3 * k)}"/><polygon class="lf-goldhair lf-goldhair2" points="${pts(inset(C, 22 * k))}" stroke-width="${f1(2 * k)}"/>`
            + `<polygon class="lf-run lf-grun" pathLength="100" points="${P}" stroke-width="${f1(8 * k)}"/></g>`
            + `<g class="lf-sparks">${spark(Out[0][0], Out[0][1], 40 * k, 0, 'lf-spark lf-ny')}${spark(Out[1][0], Out[1][1], 30 * k, 1, 'lf-spark lf-ny')}${spark(Out[3][0], Out[3][1], 36 * k, 2, 'lf-spark lf-ny')}${spark(Out[5][0], Out[5][1], 28 * k, 3, 'lf-spark lf-ny')}</g>`;
    }

    // the whole overlay for one logo: both themes' drawings (the CSS shows the one that matches the theme), the horn(s) cut out
    function markup(kind) {
        const F = shape(kind), id = 'lfm' + (++uid);
        const holes = F.g.horns.map(h => `<path d="M${h.map(q => q.join(',')).join(' L')} Z" fill="#000"/>`).join('');
        const mask = `<mask id="${id}" maskUnits="userSpaceOnUse" x="0" y="0" width="1024" height="1024"><rect width="1024" height="1024" fill="#fff"/>${holes}</mask>`;
        const wrap = (cls, inner) => {                                 // the ring is masked; decorations and sparkles are not
            const split = inner.indexOf('<g class="lf-deco"') >= 0 ? inner.indexOf('<g class="lf-deco"') : (inner.indexOf('<g class="lf-sparks"'));
            return `<g class="${cls}"><g mask="url(#${id})">${inner.slice(0, split)}</g>${inner.slice(split)}</g>`;
        };
        return `<svg class="logo-fx" viewBox="0 0 1024 1024" aria-hidden="true" focusable="false"><defs>${mask}</defs>`
            + wrap('lf-circuit', circuit(F)) + wrap('lf-luxury', luxury(F)) + wrap('lf-christmas', christmas(F)) + wrap('lf-newyear', newyear(F)) + '</svg>';
    }

    function apply(el, kind) {
        if (!el) return;
        const old = el.querySelector(':scope > .logo-fx');
        if (old) old.remove();
        el.insertAdjacentHTML('beforeend', markup(kind));
    }
    function init() {
        document.querySelectorAll('.hero-emblem, .brand-emblem').forEach(el => apply(el, el.dataset.logo || 'main'));
    }
    return {markup, apply, init, shape, inset, LOGO_GEO};
})();
// ---- LOGO-FX-END ---------------------------------------------------------------------------------------------------

// ---- SEASON-FX-BEGIN: the seasonal themes' moving scenery (plan V7 C5) --------------------------------------------------
// Christmas: snow falling in front of a night sky (two sizes of flakes and a few big crystals), a strip of decorated trees,
// snowmen and gifts above the message box, pine garlands with lights in the top corners. New Year: fireworks that launch from
// the bottom and burst at random places in the chat area, every second or two, then fade. The scenery is drawn here (the
// strip and garlands as SVG, the snow and fireworks on a canvas); the page's CSS (themes.css) shows it for the right theme.
// Nothing runs for other themes, hidden tabs or when the system asks for reduced motion (the strip and garlands then stay
// still, and snow and fireworks do not draw).
const SeasonFx = (() => {
    const TAU = Math.PI * 2;
    const reduce = typeof MotionPref !== 'undefined' ? MotionPref : (window.matchMedia ? window.matchMedia('(prefers-reduced-motion: reduce)') : null);
    const rng = seed => { let s = seed >>> 0; return () => ((s = (s * 1664525 + 1013904223) >>> 0) / 4294967296); };
    const f1 = n => Math.round(n * 10) / 10;
    const LIGHTS = ['#ff4a3d', '#ffd25a', '#5ab8ff', '#ff8fd0', '#fff4c8', '#7dffb0'];

    // ---- Christmas scenery as SVG -------------------------------------------------------------------------------------
    function star(x, y, R, r) {
        let d = '';
        for (let i = 0; i < 10; i++) { const a = -Math.PI / 2 + i * Math.PI / 5, q = i % 2 ? r : R; d += (i ? 'L' : 'M') + f1(x + q * Math.cos(a)) + ',' + f1(y + q * Math.sin(a)); }
        return d + 'Z';
    }
    function tree(x, base, h, id, rnd) {
        const w = h * 0.62, tiers = [[0, 0.46, 0.26], [0.2, 0.7, 0.38], [0.42, 0.9, 0.5]];       // top, bottom (as a share of h), half-width (share of w)
        const greens = ['#143f31', '#1a5340', '#216149'];
        let g = `<g class="v-tree">`, lights = '';
        g += `<rect x="${f1(x - w * 0.06)}" y="${f1(base - h * 0.12)}" width="${f1(w * 0.12)}" height="${f1(h * 0.12)}" fill="#4a2f1f"/>`;
        tiers.forEach(([t0, t1, hw], i) => {
            const ya = base - h * (1 - t0), yb = base - h * (1 - t1 - 0.0) - 0, half = w * hw, yBase = base - h * 0.1 - h * (0.9 - t1 * 0.9) * 0;
            const top = base - h + h * 0.9 * t0, bot = base - h + h * 0.9 * t1 + h * 0.1 * (i / 2);
            g += `<polygon points="${f1(x)},${f1(top)} ${f1(x - half)},${f1(bot)} ${f1(x + half)},${f1(bot)}" fill="${greens[i]}"/>`;
            const y35 = top + (bot - top) * 0.34, hx = half * 0.34;                         // snow on the shoulders of each tier
            g += `<polygon points="${f1(x)},${f1(top - 1)} ${f1(x - hx)},${f1(y35)} ${f1(x - hx * 0.5)},${f1(y35 - h * 0.018)} ${f1(x)},${f1(y35 + h * 0.012)} ${f1(x + hx * 0.5)},${f1(y35 - h * 0.018)} ${f1(x + hx)},${f1(y35)}" fill="#f3f8ff"/>`;
            const n = 3 + i * 2;                                                              // lights along a garland across the tier
            for (let k = 0; k < n; k++) {
                const t = (k + 0.5) / n, lx = x - half * 0.78 + half * 1.56 * t, ly = bot - (bot - top) * 0.2 - Math.abs(t - 0.5) * 0 + Math.sin(t * Math.PI) * (bot - top) * 0.1;
                lights += `<circle class="v-lt" cx="${f1(lx)}" cy="${f1(ly)}" r="${f1(3 + h * 0.012)}" fill="${LIGHTS[(k + i + id) % LIGHTS.length]}" style="--i:${(id * 5 + i * 3 + k) % 11}"/>`;
            }
        });
        return g + lights + `<path class="v-star" d="${star(x, base - h - 4, h * 0.075, h * 0.032)}" fill="#ffd86a"/></g>`;
    }
    function snowman(x, base, r, i, hat) {
        const y1 = base - r, y2 = base - r * 1.9 - r * 0.7 * 0.55, r2 = r * 0.72, y3 = y2 - r2 - r * 0.52 * 0.6, r3 = r * 0.52;
        const ball = (cx, cy, rr) => `<circle cx="${f1(cx)}" cy="${f1(cy)}" r="${f1(rr)}" fill="#f4f8ff"/><circle cx="${f1(cx + rr * 0.14)}" cy="${f1(cy + rr * 0.12)}" r="${f1(rr * 0.86)}" fill="rgba(150,175,215,0.28)"/>`;
        let s = `<g class="v-man" style="--i:${i}">`;
        s += `<path d="M${f1(x - r2 * 0.9)},${f1(y2)} L${f1(x - r * 1.5)},${f1(y2 - r * 0.55)} M${f1(x + r2 * 0.9)},${f1(y2)} L${f1(x + r * 1.5)},${f1(y2 - r * 0.7)}" stroke="#5b3a24" stroke-width="${f1(r * 0.07)}" stroke-linecap="round" fill="none"/>`;
        s += ball(x, y1, r) + ball(x, y2, r2) + ball(x, y3, r3);
        s += `<circle cx="${f1(x - r3 * 0.35)}" cy="${f1(y3 - r3 * 0.12)}" r="${f1(r3 * 0.09)}" fill="#1b2230"/><circle cx="${f1(x + r3 * 0.35)}" cy="${f1(y3 - r3 * 0.12)}" r="${f1(r3 * 0.09)}" fill="#1b2230"/>`;
        s += `<polygon points="${f1(x)},${f1(y3 + r3 * 0.05)} ${f1(x + r3 * 0.85)},${f1(y3 + r3 * 0.2)} ${f1(x)},${f1(y3 + r3 * 0.3)}" fill="#ff8a2a"/>`;
        for (let k = 0; k < 3; k++) s += `<circle cx="${f1(x)}" cy="${f1(y2 - r2 * 0.1 + k * r2 * 0.42)}" r="${f1(r * 0.07)}" fill="#1b2230"/>`;
        s += `<rect x="${f1(x - r3 * 1.05)}" y="${f1(y3 + r3 * 0.78)}" width="${f1(r3 * 2.1)}" height="${f1(r3 * 0.34)}" rx="${f1(r3 * 0.15)}" fill="#d8352f"/><rect x="${f1(x + r3 * 0.3)}" y="${f1(y3 + r3 * 0.9)}" width="${f1(r3 * 0.34)}" height="${f1(r3 * 0.9)}" rx="${f1(r3 * 0.12)}" fill="#c12a26"/>`;
        if (hat) s += `<rect x="${f1(x - r3 * 0.62)}" y="${f1(y3 - r3 * 1.55)}" width="${f1(r3 * 1.24)}" height="${f1(r3 * 1.05)}" fill="#1b2230"/><rect x="${f1(x - r3 * 0.95)}" y="${f1(y3 - r3 * 0.55)}" width="${f1(r3 * 1.9)}" height="${f1(r3 * 0.2)}" rx="${f1(r3 * 0.08)}" fill="#1b2230"/><rect x="${f1(x - r3 * 0.62)}" y="${f1(y3 - r3 * 0.85)}" width="${f1(r3 * 1.24)}" height="${f1(r3 * 0.2)}" fill="#d8352f"/>`;
        else s += `<path d="M${f1(x - r3 * 0.95)},${f1(y3 - r3 * 0.3)} Q${f1(x)},${f1(y3 - r3 * 2.1)} ${f1(x + r3 * 0.95)},${f1(y3 - r3 * 0.3)} Z" fill="#d8352f"/><rect x="${f1(x - r3 * 1.0)}" y="${f1(y3 - r3 * 0.45)}" width="${f1(r3 * 2.0)}" height="${f1(r3 * 0.3)}" rx="${f1(r3 * 0.14)}" fill="#f7fbff"/><circle cx="${f1(x)}" cy="${f1(y3 - r3 * 1.45)}" r="${f1(r3 * 0.2)}" fill="#f7fbff"/>`;
        return s + '</g>';
    }
    function gift(x, base, s, c1, c2) {
        return `<g class="v-gift"><rect x="${f1(x)}" y="${f1(base - s)}" width="${f1(s)}" height="${f1(s)}" rx="2" fill="${c1}"/><rect x="${f1(x + s * 0.42)}" y="${f1(base - s)}" width="${f1(s * 0.16)}" height="${f1(s)}" fill="${c2}"/><rect x="${f1(x)}" y="${f1(base - s * 0.58)}" width="${f1(s)}" height="${f1(s * 0.16)}" fill="${c2}"/><path d="M${f1(x + s * 0.5)},${f1(base - s)} q${f1(-s * 0.3)},${f1(-s * 0.34)} ${f1(-s * 0.32)},${f1(-s * 0.08)} q${f1(s * 0.3)},${f1(s * 0.08)} ${f1(s * 0.32)},${f1(s * 0.08)} q${f1(s * 0.02)},${f1(-s * 0.4)} ${f1(s * 0.32)},${f1(-s * 0.08)} q${f1(-s * 0.04)},${f1(s * 0.1)} ${f1(-s * 0.32)},${f1(s * 0.08)} z" fill="${c2}"/></g>`;
    }
    function village() {
        const rnd = rng(7), G = 236;
        let back = '', fore = '';
        for (let x = 20; x < 1600; x += 34 + rnd() * 40) {                                    // far pines, dark blue, no lights
            const h = 40 + rnd() * 52;
            back += `<polygon points="${f1(x)},${f1(G - h - 8)} ${f1(x - h * 0.22)},${f1(G - 8)} ${f1(x + h * 0.22)},${f1(G - 8)}" fill="#0b1f35"/>`;
        }
        fore += tree(70, G, 214, 1, rnd) + snowman(168, G, 31, 0, true) + tree(262, G, 150, 2, rnd) + gift(322, G, 24, '#d8352f', '#ffd25a') + gift(350, G, 17, '#2f8f6a', '#f7fbff')
            + snowman(404, G, 21, 1, false) + tree(462, G, 108, 3, rnd);
        fore += tree(1534, G, 220, 4, rnd) + snowman(1436, G, 33, 2, false) + tree(1340, G, 160, 5, rnd) + gift(1280, G, 22, '#3a7bd8', '#f7fbff') + gift(1304, G, 15, '#d8352f', '#ffd25a')
            + snowman(1196, G, 22, 3, true) + tree(1138, G, 112, 6, rnd);
        fore += tree(640, G, 72, 7, rnd) + tree(960, G, 78, 8, rnd) + gift(790, G, 16, '#d8352f', '#ffd25a') + tree(1064, G, 54, 9, rnd) + tree(540, G, 56, 10, rnd);
        const hills = `<path d="M0,${G + 10} L0,${G - 14} Q200,${G - 34} 420,${G - 12} T820,${G - 10} T1220,${G - 14} T1600,${G - 16} L1600,${G + 24} L0,${G + 24} Z" fill="#c9daf0"/>`
            + `<path d="M0,${G + 24} L0,${G - 2} Q260,${G - 20} 560,${G - 2} T1120,${G - 4} T1600,${G - 2} L1600,${G + 24} Z" fill="#f4f9ff"/>`;
        return `<svg class="v-svg" viewBox="0 0 1600 260" preserveAspectRatio="xMidYMax slice" aria-hidden="true" focusable="false">${back}${hills}${fore}</svg>`;
    }
    // a pine bough hanging in a top corner (the other corner is the same, mirrored), with holly, berries and a string of lights
    function garland() {
        const rnd = rng(19);
        let s = '', p = t => [-10 + 380 * t, 18 + 26 * Math.sin(t * Math.PI * 0.92) + 14 * t];
        for (let t = 0; t < 1; t += 0.011) {
            const [x, y] = p(t), [x2, y2] = p(t + 0.01), a = Math.atan2(y2 - y, x2 - x), L = (22 + rnd() * 10) * (1 - t * 0.55);
            for (const sgn of [-1, 1]) {
                const b = a + sgn * (0.75 + rnd() * 0.25);
                s += `<line x1="${f1(x)}" y1="${f1(y)}" x2="${f1(x + L * Math.cos(b))}" y2="${f1(y + L * Math.sin(b))}" stroke="${rnd() > 0.5 ? '#1b5a40' : '#124432'}" stroke-width="2.6" stroke-linecap="round"/>`;
            }
        }
        s += `<path d="M-10,18 ${Array.from({length: 24}, (_, i) => { const [x, y] = p((i + 1) / 24); return 'L' + f1(x) + ',' + f1(y); }).join(' ')}" fill="none" stroke="#10382a" stroke-width="4"/>`;
        for (const t of [0.1, 0.5, 0.86]) {                                                    // holly: two leaves and three berries
            const [x, y] = p(t);
            for (const [da, c] of [[-0.9, '#1f7a4f'], [0.9, '#17613f']]) {
                s += `<path d="M${f1(x)},${f1(y)} q${f1(Math.cos(da) * 18)},${f1(Math.sin(da) * 18 - 12)} ${f1(Math.cos(da) * 36)},${f1(Math.sin(da) * 30)} q${f1(-14)},${f1(10)} ${f1(-Math.cos(da) * 36)},${f1(-Math.sin(da) * 30)}z" fill="${c}"/>`;
            }
            for (const [dx, dy] of [[-5, 4], [5, 5], [0, 11]]) s += `<circle cx="${f1(x + dx)}" cy="${f1(y + dy)}" r="5" fill="#e0382f"/><circle cx="${f1(x + dx - 1.5)}" cy="${f1(y + dy - 1.8)}" r="1.5" fill="#ffd7cf"/>`;
        }
        s += `<ellipse cx="${f1(p(0.3)[0])}" cy="${f1(p(0.3)[1] + 10)}" rx="9" ry="13" fill="#6b4328"/><ellipse cx="${f1(p(0.72)[0])}" cy="${f1(p(0.72)[1] + 9)}" rx="8" ry="12" fill="#6b4328"/>`;
        for (let k = 0; k < 11; k++) {                                                         // the string of lights hangs below the bough
            const t = (k + 0.7) / 11.6, [x, y] = p(t), sag = Math.sin(t * Math.PI) * 6 + 20 + (k % 2) * 7;
            s += `<circle class="v-lt" cx="${f1(x)}" cy="${f1(y + sag)}" r="4.6" fill="${LIGHTS[k % LIGHTS.length]}" style="--i:${k}"/>`;
        }
        return `<svg class="g-svg" viewBox="0 0 400 120" aria-hidden="true" focusable="false">${s}</svg>`;
    }

    // ---- the canvas scenes --------------------------------------------------------------------------------------------
    function snowScene() {
        let flakes = [], crystals = [], W = 0, H = 0;
        const rnd = rng(3);
        const fill = (w, h) => {
            W = w; H = h;
            const n = Math.max(50, Math.min(210, Math.round(w * h / 6500)));
            flakes = Array.from({length: n}, () => { const d = rnd(); return {x: rnd() * w, y: rnd() * h, r: 0.8 + d * 2.4, vy: 14 + d * 40, sw: 6 + rnd() * 16, ph: rnd() * TAU, a: 0.35 + d * 0.55}; });
            crystals = Array.from({length: 7}, () => ({x: rnd() * w, y: rnd() * h, r: 7 + rnd() * 9, vy: 9 + rnd() * 9, ph: rnd() * TAU, rot: rnd() * TAU, spin: (rnd() - 0.5) * 0.5, a: 0.35 + rnd() * 0.3}));
        };
        return {
            resize: fill,
            step(dt, t) {
                for (const f of flakes) { f.y += f.vy * dt; f.x += Math.sin(t * 0.7 + f.ph) * f.sw * dt + 4 * dt; if (f.y > H + 4) { f.y = -4; f.x = rnd() * W; } if (f.x > W + 4) f.x = -4; }
                for (const c of crystals) { c.y += c.vy * dt; c.x += Math.sin(t * 0.4 + c.ph) * 10 * dt; c.rot += c.spin * dt; if (c.y > H + 20) { c.y = -20; c.x = rnd() * W; } }
            },
            draw(c, dim) {
                c.clearRect(0, 0, W, H);
                for (const f of flakes) { c.fillStyle = `rgba(255,255,255,${(f.a * dim).toFixed(3)})`; c.beginPath(); c.arc(f.x, f.y, f.r, 0, TAU); c.fill(); }
                c.lineCap = 'round';
                for (const k of crystals) {
                    c.save(); c.translate(k.x, k.y); c.rotate(k.rot); c.strokeStyle = `rgba(214,236,255,${(k.a * dim).toFixed(3)})`; c.lineWidth = 1.2;
                    c.beginPath();
                    for (let i = 0; i < 6; i++) {
                        c.save(); c.rotate(i * Math.PI / 3);
                        c.moveTo(0, 0); c.lineTo(k.r, 0); c.moveTo(k.r * 0.55, 0); c.lineTo(k.r * 0.8, k.r * 0.28); c.moveTo(k.r * 0.55, 0); c.lineTo(k.r * 0.8, -k.r * 0.28);
                        c.restore();
                    }
                    c.stroke(); c.restore();
                }
            },
        };
    }

    const PALETTES = [['#ffd36b', '#ffb84a', '#fff1c2'], ['#ffd36b', '#ffe9a8', '#ffffff'], ['#b48cff', '#d9c2ff', '#ffffff'], ['#5fe3e0', '#a8f5f2', '#ffffff'], ['#ff8fb0', '#ffc4d6', '#ffffff'], ['#ffd36b', '#ff9f43', '#ffe3a8']];
    function fireScene() {
        let W = 0, H = 0, t = 0, next = 0.6, rockets = [], parts = [], sparks = [], bursts = 0;
        const rnd = rng(Date.now() & 0xffff);
        const pick = a => a[Math.floor(rnd() * a.length)];
        function burst(x, y) {
            bursts++;
            const pal = pick(PALETTES), type = pick(['peony', 'peony', 'ring', 'willow']), n = type === 'ring' ? 70 : 80 + Math.floor(rnd() * 50);
            const sp = Math.min(W, H) * (0.34 + rnd() * 0.18);
            for (let i = 0; i < n; i++) {
                const a = type === 'ring' ? i / n * TAU : rnd() * TAU, v = type === 'ring' ? sp : sp * (0.3 + rnd() * 0.7);
                parts.push({x, y, vx: Math.cos(a) * v, vy: Math.sin(a) * v, age: 0, life: (type === 'willow' ? 2.2 : 1.5) + rnd() * 0.7, col: pick(pal), g: type === 'willow' ? 70 : 38, tr: [], w: 1.2 + rnd() * 0.9});
            }
            if (parts.length > 900) parts.splice(0, parts.length - 900);
        }
        return {
            stats() { return {bursts, parts: parts.length}; },
            resize(w, h) { W = w; H = h; sparks = Array.from({length: 26}, () => ({x: rnd() * w, y: rnd() * h, vy: -6 - rnd() * 10, ph: rnd() * TAU, r: 0.7 + rnd() * 1.1})); },
            step(dt, _t, calm) {
                t += dt;
                if (t >= next) {                                                                    // a rocket, then a burst somewhere in the chat area
                    const tx = W * (0.08 + rnd() * 0.84), ty = H * (0.1 + rnd() * 0.5);
                    rockets.push({x0: tx + (rnd() - 0.5) * 60, y0: H + 10, x1: tx, y1: ty, age: 0, dur: 0.6 + rnd() * 0.3, tr: []});
                    next = t + (calm ? 2.6 + rnd() * 2.4 : 0.9 + rnd() * 1.5);
                }
                for (const r of rockets) {
                    r.age += dt; const k = Math.min(1, r.age / r.dur), e = 1 - (1 - k) * (1 - k);
                    r.x = r.x0 + (r.x1 - r.x0) * e; r.y = r.y0 + (r.y1 - r.y0) * e; r.tr.push([r.x, r.y]); if (r.tr.length > 9) r.tr.shift();
                    if (k >= 1) { burst(r.x, r.y); r.done = true; }
                }
                rockets = rockets.filter(r => !r.done);
                for (const p of parts) {
                    const drag = Math.pow(0.1, dt);                                                       // the burst slows quickly, then the sparks drift down
                    p.age += dt; p.vx *= drag; p.vy = p.vy * drag + p.g * dt; p.x += p.vx * dt; p.y += p.vy * dt;
                    p.tr.push([p.x, p.y]); if (p.tr.length > 4) p.tr.shift();
                }
                parts = parts.filter(p => p.age < p.life);
                for (const s of sparks) { s.y += s.vy * dt; if (s.y < -4) { s.y = H + 4; s.x = rnd() * W; } }
            },
            draw(c, dim, tt) {
                c.clearRect(0, 0, W, H);
                c.globalCompositeOperation = 'lighter'; c.lineCap = 'round';
                for (const s of sparks) { c.fillStyle = `rgba(255,222,150,${(0.25 + 0.25 * Math.sin(tt * 1.6 + s.ph)) * dim})`; c.beginPath(); c.arc(s.x, s.y, s.r, 0, TAU); c.fill(); }
                for (const r of rockets) {
                    c.strokeStyle = `rgba(255,236,190,${0.8 * dim})`; c.lineWidth = 2; c.beginPath();
                    r.tr.forEach(([x, y], i) => i ? c.lineTo(x, y) : c.moveTo(x, y)); c.stroke();
                }
                for (const p of parts) {
                    const a = Math.pow(1 - p.age / p.life, 1.3) * dim;
                    c.strokeStyle = p.col; c.fillStyle = p.col; c.globalAlpha = Math.max(0, a); c.lineWidth = p.w; c.beginPath();
                    p.tr.forEach(([x, y], i) => i ? c.lineTo(x, y) : c.moveTo(x, y)); c.stroke();
                    c.beginPath(); c.arc(p.x, p.y, p.w * 1.15, 0, TAU); c.fill();                      // the bright head of each spark
                }
                c.globalAlpha = 1; c.globalCompositeOperation = 'source-over';
            },
        };
    }

    // ---- running a scene ----------------------------------------------------------------------------------------------
    let host = null, canvas = null, ctx = null, scene = null, raf = 0, last = 0, running = false, ro = null, built = false;
    let w = 0, h = 0, dpr = 1, clock = 0, kind = '';

    function resize() {
        if (!canvas || !host) return;
        const r = host.getBoundingClientRect();
        dpr = Math.min(window.devicePixelRatio || 1, 1.5);
        if (r.width * r.height * dpr * dpr > 2.4e6) dpr = Math.sqrt(2.4e6 / Math.max(1, r.width * r.height));
        w = Math.max(2, Math.round(r.width)); h = Math.max(2, Math.round(r.height));
        canvas.width = Math.round(w * dpr); canvas.height = Math.round(h * dpr);
        ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
        scene.resize(w, h);
    }
    function loop(now) {
        raf = 0;
        if (!running) return;
        if (reduce && reduce.skip && reduce.skip(now, 'l0')) { raf = requestAnimationFrame(loop); return; }   // Calm (Appearance > Animations)
        if (now - last >= 33) {
            const dt = Math.min(0.1, (now - last) / 1000); last = now; clock += dt;
            const stage = host.closest('.chat-stage'), empty = !stage || stage.classList.contains('is-empty');
            scene.step(dt, clock, !empty);
            scene.draw(ctx, empty ? 1 : 0.55, clock);
        }
        raf = requestAnimationFrame(loop);
    }
    function onVisible() {
        if (document.hidden) { if (raf) { cancelAnimationFrame(raf); raf = 0; } }
        else if (running && !raf) { last = performance.now(); raf = requestAnimationFrame(loop); }
    }
    function build() {                                                                         // the still scenery, once
        if (built) return;
        const v = document.querySelector('.fx-village'), g = document.querySelector('.fx-garland');
        if (v) v.innerHTML = village();
        if (g) g.innerHTML = '<div class="g-left">' + garland() + '</div><div class="g-right">' + garland() + '</div>';
        built = true;
    }
    function start(which) {
        if (running && kind === which) return;
        stop();
        if (which === 'christmas') build();
        if (reduce && reduce.matches) return;
        host = document.querySelector(which === 'christmas' ? '.fx-snow' : '.fx-fire');
        if (!host) return;
        scene = which === 'christmas' ? snowScene() : fireScene();
        canvas = document.createElement('canvas'); canvas.setAttribute('aria-hidden', 'true');
        ctx = canvas.getContext('2d'); if (!ctx) { canvas = null; return; }
        host.appendChild(canvas);
        kind = which; running = true; clock = Math.random() * 50; last = performance.now();
        resize();
        if (window.ResizeObserver) { ro = new ResizeObserver(resize); ro.observe(host); }
        document.addEventListener('visibilitychange', onVisible);
        raf = requestAnimationFrame(loop);
    }
    function stop() {
        running = false; kind = '';
        if (raf) cancelAnimationFrame(raf);
        raf = 0;
        if (ro) { ro.disconnect(); ro = null; }
        document.removeEventListener('visibilitychange', onVisible);
        if (canvas) canvas.remove();
        canvas = ctx = scene = null;
    }
    function sync(theme) {
        if (theme === 'christmas' || theme === 'newyear') start(theme === 'christmas' ? 'christmas' : 'newyear'); else stop();
    }
    if (reduce && reduce.addEventListener) reduce.addEventListener('change', () => sync(document.documentElement.getAttribute('data-theme')));
    return {sync, village, garland, snowScene, fireScene, rng};
})();
// ---- SEASON-FX-END ------------------------------------------------------------------------------------------------------

// ---- OIL-RINGS-BEGIN: the Oilslick theme's oil-spill rings around the logo frame (plan V7 C5) ------------------------------
// A real oil spill is nested bands of thin-film colour (violet, blue, green, yellow, orange, magenta, then the cycle again,
// fading to grey and brown at the edge), uneven, brighter on one side of each band, like crescents. This draws that around the
// logo's hexagon: bands that follow the hexagon's outline (rounded more and more with distance), wobble a little, are lit more
// strongly on a side that slowly turns, and move outward, new ones appearing at the frame as old ones fade. The radius is small.
// Nothing runs for other themes or hidden tabs; with reduced motion one still picture is drawn.
const OilRings = (() => {
    const TAU = Math.PI * 2;
    const PAL = [[106, 63, 176], [63, 134, 224], [53, 181, 138], [169, 200, 74], [217, 164, 65], [200, 80, 126], [138, 70, 184], [63, 160, 216], [70, 183, 154]];
    const EDGE = [138, 122, 96];                                  // the brown-grey of the outer edge of a spill
    const SAMPLES = 96, SPEED = 0.16;                             // points per ring; rings per second
    const MARGIN = 0.45;                                          // the canvas reaches this far past the logo box on every side
    let items = [], raf = 0, last = 0, clock = 0, running = false;
    const reduce = typeof MotionPref !== 'undefined' ? MotionPref : (window.matchMedia ? window.matchMedia('(prefers-reduced-motion: reduce)') : null);
    const mix = (a, b, t) => [a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, a[2] + (b[2] - a[2]) * t];
    const rgba = (c, a) => `rgba(${Math.round(c[0])},${Math.round(c[1])},${Math.round(c[2])},${a.toFixed(3)})`;

    // the point of the polygon that reaches furthest in direction ang, relative to c: moving it out by d along the direction
    // gives the outline of the polygon grown by d (straight edges, rounded corners)
    function support(poly, c, ang) {
        const dx = Math.cos(ang), dy = Math.sin(ang);
        let best = poly[0], bd = -1e9;
        for (const p of poly) { const d = (p[0] - c[0]) * dx + (p[1] - c[1]) * dy; if (d > bd) { bd = d; best = p; } }
        return [best[0] - c[0], best[1] - c[1]];
    }

    // draw one frame of rings. poly: the hexagon in picture units (1024 square); u: canvas pixels per picture unit;
    // (cx, cy): where the hexagon's centre is on the canvas; kind: step size and number of rings (small logos get bigger steps)
    function draw(c, poly, cx0, cy0, u, size, t, small) {
        c.clearRect(0, 0, size, size);
        const centre = [poly.reduce((s, p) => s + p[0], 0) / poly.length, poly.reduce((s, p) => s + p[1], 0) / poly.length];
        const step = (small ? 56 : 30) * u, N = small ? 6 : 9, T = t * SPEED, base = Math.floor(T), frac = T - base;
        c.globalCompositeOperation = 'screen';
        c.lineJoin = 'round';
        for (let j = N; j >= -1; j--) {                            // outermost first, so the inner bands sit on top
            const s = j + frac, d = Math.max(0, s) * step + 12 * u, id = j - base;
            const x = s / N;                                       // 0 at the frame, 1 at the rim of the spill
            const fade = Math.min(1, Math.max(0, s + 0.9)) * Math.pow(Math.max(0, 1 - x), 0.8);
            if (fade <= 0.01) continue;
            const col = mix(PAL[((id % PAL.length) + PAL.length) % PAL.length], EDGE, Math.min(1, x * x * 0.8));
            const pts = [], w = Math.min(1, x * 1.1), r0 = poly.reduce((m, p) => m + Math.hypot(p[0] - centre[0], p[1] - centre[1]), 0) / poly.length * u;
            for (let i = 0; i <= SAMPLES; i++) {
                const a = i / SAMPLES * TAU, sp = support(poly, centre, a);
                const wob = 1 + 0.1 * Math.sin(3 * a + t * 0.35 + id * 1.9) + 0.07 * Math.sin(5 * a - t * 0.27 + id * 0.8) + 0.045 * Math.sin(8 * a + t * 0.5 + id);
                const dd = d * wob, ca = Math.cos(a), sa = Math.sin(a);
                // near the frame the band follows the hexagon; further out it rounds into a circle, like a spill spreading
                pts.push([cx0 + (1 - w) * (sp[0] * u + ca * dd) + w * (r0 + dd) * ca, cy0 + (1 - w) * (sp[1] * u + sa * dd) + w * (r0 + dd) * sa, a]);
            }
            c.beginPath();
            pts.forEach(([px, py], i) => i ? c.lineTo(px, py) : c.moveTo(px, py));
            c.closePath();
            c.lineWidth = step * 1.3;
            // brighter on one side that turns slowly: the band reads as a crescent, and every band has its own side
            let style = rgba(col, 0.68 * fade);
            if (c.createConicGradient) {
                const g = c.createConicGradient(0, cx0, cy0);
                const turn = t * 0.11 + id * 1.3;
                for (let k = 0; k <= 16; k++) {
                    const m = 0.5 + 0.5 * Math.cos(k / 16 * TAU - turn);
                    g.addColorStop(k / 16, rgba(col, (0.06 + 0.94 * Math.pow(m, 2)) * 0.88 * fade));
                }
                style = g;
            }
            c.strokeStyle = style;
            c.stroke();
        }
        c.globalCompositeOperation = 'source-over';
    }

    function geometry(kind) {
        const g = (LogoFx.LOGO_GEO[kind] || LogoFx.LOGO_GEO.main);
        return g.outer;
    }
    function resize(it) {
        const r = it.el.getBoundingClientRect(), w = it.el.offsetWidth || 1;      // layout size: not the transformed one
        const dpr = Math.min(window.devicePixelRatio || 1, 1.5), size = Math.max(40, Math.round(w * (1 + 2 * MARGIN) * dpr));
        it.canvas.width = it.canvas.height = size;
        it.size = size; it.u = w / 1024 * dpr; it.w = w; it.dpr = dpr;
    }
    function paint(it, t) {
        const kind = it.el.dataset.logo || 'main', poly = geometry(kind);
        const cx = poly.reduce((s, p) => s + p[0], 0) / poly.length, cy = poly.reduce((s, p) => s + p[1], 0) / poly.length;
        const off = MARGIN * it.w * it.dpr;                                       // the canvas starts this far before the logo box
        draw(it.ctx, poly, off + cx * it.u, off + cy * it.u, it.u, it.size, t, it.el.classList.contains('brand-emblem'));
    }
    function loop(now) {
        raf = 0;
        if (!running) return;
        if (reduce && reduce.skip && reduce.skip(now, 'l1')) { raf = requestAnimationFrame(loop); return; }   // Calm (Appearance > Animations)
        if (now - last >= 40) {                                                   // 25 frames a second: slow bands need no more
            clock += Math.min(0.1, (now - last) / 1000); last = now;
            for (const it of items) paint(it, clock);
        }
        raf = requestAnimationFrame(loop);
    }
    function onVisible() {
        if (document.hidden) { if (raf) { cancelAnimationFrame(raf); raf = 0; } }
        else if (running && !raf) { last = performance.now(); raf = requestAnimationFrame(loop); }
    }
    function start() {
        if (running) return;
        items = [...document.querySelectorAll('.hero-emblem, .brand-emblem')].map(el => {
            const canvas = document.createElement('canvas');
            canvas.className = 'oil-rings'; canvas.setAttribute('aria-hidden', 'true');
            el.insertBefore(canvas, el.firstChild);
            const it = {el, canvas, ctx: canvas.getContext('2d')};
            if (!it.ctx) { canvas.remove(); return null; }
            resize(it);
            if (window.ResizeObserver) { it.ro = new ResizeObserver(() => { resize(it); paint(it, clock); }); it.ro.observe(el); }
            return it;
        }).filter(Boolean);
        running = true; clock = Math.random() * 40; last = performance.now();
        for (const it of items) paint(it, clock);
        if (reduce && reduce.matches) return;                                      // reduced motion: the one still picture
        document.addEventListener('visibilitychange', onVisible);
        raf = requestAnimationFrame(loop);
    }
    function stop() {
        running = false;
        if (raf) cancelAnimationFrame(raf);
        raf = 0;
        document.removeEventListener('visibilitychange', onVisible);
        for (const it of items) { if (it.ro) it.ro.disconnect(); it.canvas.remove(); }
        items = [];
    }
    function sync(theme) { if (theme === 'oilslick') start(); else stop(); }
    if (reduce && reduce.addEventListener) reduce.addEventListener('change', () => { const th = document.documentElement.getAttribute('data-theme'); stop(); sync(th); });
    return {sync, draw, support, PAL};
})();
// ---- OIL-RINGS-END ----------------------------------------------------------------------------------------------------

// ---- OIL-FLOW-BEGIN: the Oilslick theme's flowing oil (plan V7 C5) ----------------------------------------------------
// The Oilslick picture is one seamless tile of dark satin folds (--oil-img in themes.css, made by tools/gen_oil_texture.py).
// Sliding copies of it looked frozen, so this makes it flow: every frame the tile is read through a slowly changing flow
// field (the folds bend and glide like running oil, never a jump), a second, larger copy flows the other way and fades in
// and out, and the colour is turned a few degrees around grey that changes slowly across the picture, so the hues shift.
// It is drawn small (the picture is smooth) and stretched by the browser, about 20 times a second. Nothing runs for other
// themes, hidden tabs or when the system asks for reduced motion (the plain CSS copies in themes.css stay, still).
const OilFlow = (() => {
    const TS = 512;                          // the tile is read at this size (a power of two, so it wraps with a mask)
    const SPEED = 0.6;                       // 1 = brisk; 0.6 = slow running oil; raise it for more movement
    const AMP = 0.055;                       // how far the flow bends the folds, in tiles (the tile is about 1500 px wide)
    const HUE = 0.34;                        // how far the colour is turned, in radians, at most
    const GAIN = 0.76;
    let tile = null, host = null, canvas = null, ctx = null, raf = 0, last = 0, running = false, ro = null, loading = false;
    let w = 0, h = 0, t0 = 0, image = null;
    let div = 3.6, ema = 0, gap = 66;          // picture size divisor, smoothed cost of a frame (ms), ms between frames
    const reduce = typeof MotionPref !== 'undefined' ? MotionPref : (window.matchMedia ? window.matchMedia('(prefers-reduced-motion: reduce)') : null);
    const TAU = Math.PI * 2;

    // one layer: the flow that bends it, drawn with `weight` into the float buffer `acc` (3 numbers per pixel)
    const LAYERS = [
        {zoom: 0.80, drift: [0.0042, 0.0021], f: [1.1, 0.9, 0.8, 1.3], s: [0.021, 0.017, 0.013, 0.019], ph: 0.0, amp: 1.0},
        {zoom: 1.15, drift: [-0.0030, 0.0036], f: [0.7, 1.2, 1.1, 0.8], s: [0.015, 0.023, 0.018, 0.012], ph: 2.1, amp: 0.8},
    ];

    function frame(out, W, H, tl, t) {
        const n = W * H;
        const acc = frame.acc && frame.acc.length === n * 3 ? frame.acc : (frame.acc = new Float32Array(n * 3));
        acc.fill(0);
        const mask = TS - 1;
        const sx = new Float32Array(W), cx = new Float32Array(W), sx2 = new Float32Array(W), cx2 = new Float32Array(W);
        const sy = new Float32Array(H), cy = new Float32Array(H), sy2 = new Float32Array(H), cy2 = new Float32Array(H);
        const hx = new Float32Array(W), hy = new Float32Array(H), hxc = new Float32Array(W), hxs = new Float32Array(W);
        const ts = t * SPEED;
        LAYERS.forEach((L, li) => {
            const weight = li === 0 ? 1.0 : 0.3 + 0.12 * Math.sin(TAU * ts / 52 + 1.0);
            const amp = AMP * L.amp;
            for (let x = 0; x < W; x++) {
                const xn = x / W;
                const T1 = 1.7 * Math.sin(TAU * (L.f[2] * xn - L.s[0] * ts) + L.ph);     // bends the rows' phase
                sx[x] = Math.sin(T1); cx[x] = Math.cos(T1);
                const psi = TAU * (L.f[1] * xn - L.s[1] * ts) + L.ph * 0.7;
                sx2[x] = Math.sin(psi); cx2[x] = Math.cos(psi);
            }
            for (let y = 0; y < H; y++) {
                const yn = y / W;                                                    // isotropic: the same scale both ways
                const phi = TAU * (L.f[0] * yn + L.s[2] * ts) + L.ph;
                sy[y] = Math.sin(phi); cy[y] = Math.cos(phi);
                const T2 = 1.4 * Math.sin(TAU * (L.f[3] * yn + L.s[3] * ts));
                sy2[y] = Math.sin(T2); cy2[y] = Math.cos(T2);
            }
            const u0 = 0.13 + L.drift[0] * ts, v0 = 0.31 + L.drift[1] * ts;
            for (let y = 0; y < H; y++) {
                const vb = v0 + L.zoom * (y / W) , sY = sy[y], cY = cy[y], sY2 = sy2[y], cY2 = cy2[y];
                let o = y * W * 3;
                for (let x = 0; x < W; x++) {
                    const du = amp * (sY * cx[x] + cY * sx[x]);
                    const dv = amp * (sx2[x] * cY2 + cx2[x] * sY2);
                    const px = (u0 + L.zoom * (x / W) + du) * TS, py = (vb + dv) * TS;
                    const fx0 = Math.floor(px), fy0 = Math.floor(py);
                    const fx = px - fx0, fy = py - fy0;
                    const ix0 = fx0 & mask, ix1 = (fx0 + 1) & mask, iy0 = (fy0 & mask) * TS, iy1 = ((fy0 + 1) & mask) * TS;
                    const i00 = (iy0 + ix0) * 4, i10 = (iy0 + ix1) * 4, i01 = (iy1 + ix0) * 4, i11 = (iy1 + ix1) * 4;
                    const w00 = (1 - fx) * (1 - fy) * weight, w10 = fx * (1 - fy) * weight, w01 = (1 - fx) * fy * weight, w11 = fx * fy * weight;
                    acc[o] += tl[i00] * w00 + tl[i10] * w10 + tl[i01] * w01 + tl[i11] * w11;
                    acc[o + 1] += tl[i00 + 1] * w00 + tl[i10 + 1] * w10 + tl[i01 + 1] * w01 + tl[i11 + 1] * w11;
                    acc[o + 2] += tl[i00 + 2] * w00 + tl[i10 + 2] * w10 + tl[i01 + 2] * w01 + tl[i11 + 2] * w11;
                    o += 3;
                }
            }
        });
        // the hue: turned around grey by an angle that changes slowly across the picture and with time
        for (let x = 0; x < W; x++) { const a = TAU * (0.55 * x / W - 0.011 * ts); hx[x] = Math.sin(a); hxc[x] = Math.cos(a); hxs[x] = Math.sin(a * 0.5 + 1.3); }
        for (let y = 0; y < H; y++) hy[y] = TAU * (0.4 * y / W + 0.009 * ts);
        const k3 = 1 / Math.sqrt(3);
        for (let y = 0; y < H; y++) {
            const sa = Math.sin(hy[y]), ca = Math.cos(hy[y]);
            let o = y * W * 3, q = y * W * 4;
            for (let x = 0; x < W; x++) {
                const th = HUE * (hx[x] * ca + hxc[x] * sa);                         // sin(a + b), no sin() per pixel
                const c = 1 - th * th / 2, s = th * k3;
                const r = acc[o] * GAIN, g = acc[o + 1] * GAIN, b = acc[o + 2] * GAIN;
                const m = (r + g + b) / 3;
                out[q] = m + (r - m) * c + (b - g) * s;
                out[q + 1] = m + (g - m) * c + (r - b) * s;
                out[q + 2] = m + (b - m) * c + (g - r) * s;
                out[q + 3] = 255;
                o += 3; q += 4;
            }
        }
    }

    function tileFromCss() {
        const v = getComputedStyle(document.documentElement).getPropertyValue('--oil-img') || '';
        const m = /url\(\s*["']?(data:image\/[a-z]+;base64,[A-Za-z0-9+/=]+)["']?\s*\)/.exec(v);
        return m ? m[1] : '';
    }

    function size() {
        if (!canvas || !host) return;
        const r = host.getBoundingClientRect();
        w = Math.max(100, Math.min(340, Math.round(r.width / div)));
        h = Math.max(70, Math.round(w * r.height / Math.max(1, r.width)));
        canvas.width = w;
        canvas.height = h;
        image = ctx.createImageData(w, h);
    }

    function loop(now) {
        raf = 0;
        if (!running) return;
        if (reduce && reduce.skip && reduce.skip(now, 'l2')) { raf = requestAnimationFrame(loop); return; }   // Calm (Appearance > Animations)
        if (now - last >= gap) {                                  // 15 frames a second: slow oil needs no more
            last = now;
            const c0 = performance.now();
            frame(image.data, w, h, tile, t0 + now / 1000);
            ctx.putImageData(image, 0, 0);
            const cost = performance.now() - c0;
            ema = ema ? ema * 0.85 + cost * 0.15 : cost;
            if (ema > 14 && div < 9) {                            // a slow device (a phone): draw smaller, then less often
                div *= 1.25; ema = 7; size();
            } else if (ema > 22) gap = 140;
        }
        raf = requestAnimationFrame(loop);
    }

    function onVisible() {
        if (document.hidden) { if (raf) { cancelAnimationFrame(raf); raf = 0; } }
        else if (running && !raf) raf = requestAnimationFrame(loop);
    }

    function go() {
        if (!running || !tile) return;
        host = document.querySelector('.fx-oil');
        if (!host) return;
        canvas = document.createElement('canvas');
        canvas.setAttribute('aria-hidden', 'true');
        ctx = canvas.getContext('2d');
        if (!ctx) { canvas = null; return; }
        host.appendChild(canvas);
        host.classList.add('has-flow');
        size();
        if (window.ResizeObserver) { ro = new ResizeObserver(size); ro.observe(host); }
        else window.addEventListener('resize', size);
        document.addEventListener('visibilitychange', onVisible);
        raf = requestAnimationFrame(loop);
    }

    function start() {
        if (running || (reduce && reduce.matches)) return;
        running = true;
        t0 = Math.random() * 300;
        div = 3.6; ema = 0; gap = 66;
        if (tile) { go(); return; }
        if (loading) return;
        const url = tileFromCss();
        if (!url) { running = false; return; }
        loading = true;
        const img = new Image();
        img.onload = () => {
            loading = false;
            const c = document.createElement('canvas');
            c.width = c.height = TS;
            const cc = c.getContext('2d');
            cc.imageSmoothingQuality = 'high';
            cc.drawImage(img, 0, 0, TS, TS);
            tile = cc.getImageData(0, 0, TS, TS).data;
            go();
        };
        img.onerror = () => { loading = false; running = false; };
        img.src = url;
    }

    function stop() {
        running = false;
        if (raf) cancelAnimationFrame(raf);
        raf = 0;
        if (ro) { ro.disconnect(); ro = null; }
        window.removeEventListener('resize', size);
        document.removeEventListener('visibilitychange', onVisible);
        if (canvas) canvas.remove();
        if (host) host.classList.remove('has-flow');
        canvas = ctx = image = null;
    }

    function sync(theme) {
        if (theme === 'oilslick') start(); else stop();
    }
    if (reduce && reduce.addEventListener) {
        reduce.addEventListener('change', () => sync(document.documentElement.getAttribute('data-theme')));
    }
    return {sync, frame, TS};
})();
// ---- OIL-FLOW-END ---------------------------------------------------------------------------------------------------

// ---- LUX-GEMS-BEGIN: the Luxury theme's moving light (plan V7 C5) ----------------------------------------------------
// The Luxury background is a symmetrical cut (--lux-img in themes.css, made by tools/gen_facets.py). Two jobs here:
//  1. place it: the picture is bigger than a window and its centre is the middle of the cut; the centre is put under the
//     logo, so the logo is the centrepiece (this also runs when the system asks for reduced motion);
//  2. light it, like a diamond turned in the hand: a virtual tilt drifts around, and each facet flashes when the tilt
//     passes the way it faces, in its own colour that shifts through white as it shines. Now and then the whole stone
//     catches a broad glare. Only lit facets are drawn, on a transparent canvas above the picture; nothing animates for
//     other themes, hidden tabs or reduced motion.
const LuxGems = (() => {
    const PW = 2400, PH = 1600;               // the picture's own size (its viewBox); its centre is the middle of the cut
    const DW = 1600, DH = 1000;               // the central part of it that a normal window shows
    const SIGMA = 0.078;                      // how narrow a flash is, in tilt units
    let facets = null, host = null, canvas = null, ctx = null, raf = 0, last = 0, running = false, placed = false;
    let cw = 0, ch = 0, t0 = 0, ro = null, mo = null, lay = null, hostW = 1;
    const reduce = typeof MotionPref !== 'undefined' ? MotionPref : (window.matchMedia ? window.matchMedia('(prefers-reduced-motion: reduce)') : null);

    function parse(cssValue) {
        const m = /base64,([A-Za-z0-9+/=]+)/.exec(cssValue || '');
        if (!m) return [];
        let svg = '';
        try { svg = atob(m[1]); } catch (e) { return []; }
        const out = [];
        const re = /<polygon points="([^"]+)"[^>]*data-a="(-?[\d.]+)" data-b="(-?[\d.]+)" data-h="(\d+)"/g;
        let hit;
        while ((hit = re.exec(svg))) {
            const pts = hit[1].trim().split(/\s+/).map(p => p.split(',').map(Number));
            let cx = 0, cy = 0, ar = 0;
            for (let i = 0; i < pts.length; i++) {
                const [x1, y1] = pts[i], [x2, y2] = pts[(i + 1) % pts.length];
                cx += x1; cy += y1; ar += x1 * y2 - x2 * y1;
            }
            const r = Math.sin(out.length * 12.9898) * 43758.5453;
            const rnd = r - Math.floor(r);
            cx /= pts.length; cy /= pts.length;
            const th = rnd * Math.PI, ax = Math.cos(th), ay = Math.sin(th);      // the line the light band travels along
            let ext = 1;
            for (const [x, y] of pts) ext = Math.max(ext, Math.abs((x - cx) * ax + (y - cy) * ay));
            const xs = pts.map(p => p[0]), ys = pts.map(p => p[1]);
            out.push({pts, a: +hit[2], b: +hit[3], h: +hit[4], cx, cy, ax, ay, ext, area: Math.abs(ar) / 2, rnd,
                      x0: Math.min(...xs), x1: Math.max(...xs), y0: Math.min(...ys), y1: Math.max(...ys)});
        }
        return out;
    }

    // two slow, unrelated tilts, so flashes are scattered and never repeat in a short time
    function tilt1(t) { return [0.7 * Math.sin(0.31 * t) + 0.4 * Math.sin(0.83 * t + 1.3), 0.7 * Math.sin(0.23 * t + 2) + 0.4 * Math.sin(0.67 * t + 0.4)]; }
    function tilt2(t) { return [0.75 * Math.sin(0.19 * t + 4) + 0.35 * Math.sin(0.97 * t), 0.65 * Math.sin(0.27 * t + 1) + 0.4 * Math.sin(0.71 * t + 2.2)]; }
    function glare(t) { const u = ((t % 34) + 34) % 34 - 17; return Math.exp(-(u * u) / 1.8); }   // a broad glare every 34 s

    // how lit one facet is at time t: strength f (0..1), the signed offset s from its peak (colour shift), whiteness w
    function lit(fc, t, g) {
        let best = 0, s = 0;
        for (const [a, b] of [tilt1(t), tilt2(t)]) {
            const da = a - fc.a, db = b - fc.b;
            const f = Math.exp(-(da * da + db * db) / (2 * SIGMA * SIGMA));
            if (f > best) { best = f; s = da / SIGMA; }
        }
        const f = Math.min(1, best + g * 0.5 * fc.rnd * fc.rnd);
        return {f, s, w: Math.exp(-(s * s) / 0.35)};
    }

    function render(c, t, width, height, L) {
        c.clearRect(0, 0, width, height);
        const dflt = Math.max(width / DW, height / DH);
        const scale = L ? L.scale : dflt;
        const ox = L ? L.ox : width / 2 - (PW / 2) * dflt, oy = L ? L.oy : height / 2 - (PH / 2) * dflt;
        const g = glare(t);
        c.globalCompositeOperation = 'lighter';
        c.lineJoin = 'round';
        for (const fc of facets) {
            if (ox + fc.x1 * scale < 0 || ox + fc.x0 * scale > width || oy + fc.y1 * scale < 0 || oy + fc.y0 * scale > height) continue;   // off screen
            const {f, s} = lit(fc, t, g);
            if (f < 0.05) continue;
            c.beginPath();
            fc.pts.forEach(([x, y], i) => { const px = ox + x * scale, py = oy + y * scale; i ? c.lineTo(px, py) : c.moveTo(px, py); });
            c.closePath();
            // a band of light slides across the facet as the tilt passes: white core, a blue and an orange fringe
            const p = 0.5 + 0.5 * Math.max(-1, Math.min(1, s / 2.2));
            const mx = ox + fc.cx * scale, my = oy + fc.cy * scale, e = fc.ext * scale;
            const gr = c.createLinearGradient(mx - fc.ax * e, my - fc.ay * e, mx + fc.ax * e, my + fc.ay * e);
            const stop = (at, col) => gr.addColorStop(Math.max(0, Math.min(1, at)), col);
            const h1 = fc.h, h2 = (fc.h + 150) % 360;
            const bw = Math.min(0.34, 95 / fc.ext), big = Math.max(0.38, 1 - fc.area / 420000);   // a big facet: narrow, quieter sweep
            stop(0, 'rgba(255,255,255,0)');
            stop(p - bw, 'rgba(255,255,255,0)');
            stop(p - bw / 2, `hsla(${h1}, 100%, 62%, ${(f * 0.4 * big).toFixed(3)})`);
            stop(p, `rgba(255,255,255,${(f * 0.72 * big).toFixed(3)})`);
            stop(p + bw / 2, `hsla(${h2}, 100%, 62%, ${(f * 0.36 * big).toFixed(3)})`);
            stop(p + bw, 'rgba(255,255,255,0)');
            stop(1, 'rgba(255,255,255,0)');
            c.fillStyle = gr;
            c.fill();
            c.fillStyle = `rgba(255, 255, 255, ${(f * f * 0.06).toFixed(3)})`;   // the whole facet brightens a little at its peak
            c.fill();
            c.strokeStyle = `rgba(235, 242, 255, ${(f * 0.6).toFixed(3)})`;
            c.lineWidth = Math.max(1, 1.2 * scale);
            c.stroke();
            if (f > 0.7) {                                        // a four-point glint rides on the band of the brightest flashes
                const k = (2 * p - 1) * 0.55;
                const px = mx + fc.ax * e * k, py = my + fc.ay * e * k;
                const r = (9 + 26 * f) * Math.max(0.7, scale) * (0.55 + Math.min(1, fc.area / 30000));
                c.strokeStyle = `rgba(255, 255, 255, ${Math.min(1, (f - 0.7) * 3.2).toFixed(3)})`;
                c.lineWidth = 1.2;
                c.beginPath();
                c.moveTo(px - r, py); c.lineTo(px + r, py); c.moveTo(px, py - r); c.lineTo(px, py + r);
                c.stroke();
            }
        }
        if (g > 0.02) {                                           // the glare: one soft broad highlight over the stone
            const x = width * (0.42 + 0.12 * Math.sin(t * 0.2)), y = height * 0.38;
            const rad = Math.max(width, height) * 0.5;
            const grad = c.createRadialGradient(x, y, 0, x, y, rad);
            grad.addColorStop(0, `rgba(255, 252, 245, ${(g * 0.13).toFixed(3)})`);
            grad.addColorStop(1, 'rgba(255, 252, 245, 0)');
            c.fillStyle = grad;
            c.fillRect(0, 0, width, height);
        }
        c.globalCompositeOperation = 'source-over';
    }

    // put the picture's centre under the logo (or in the middle of the window when the chat is open)
    function place() {
        if (!host) return;
        // Everything here is in CSS pixels, because it is written back into the style. With Appearance > Zoom the
        // measured rectangles are already zoomed, so they are divided by it (else the picture shrinks twice).
        const r = host.getBoundingClientRect(), box = host.parentElement;
        const zoom = box && box.offsetWidth ? box.getBoundingClientRect().width / box.offsetWidth || 1 : 1;
        const W = host.offsetWidth, H = host.offsetHeight;
        if (W < 2 || H < 2) return;
        const scale = Math.max(W / DW, H / DH);
        let cx = W / 2, cy = H * 0.44;
        const logo = document.querySelector('.hero-logo');
        const stage = host.closest('.chat-stage');
        if (logo && (!stage || stage.classList.contains('is-empty'))) {
            const l = logo.getBoundingClientRect();
            if (l.width > 8) { cx = (l.left + l.width / 2 - r.left) / zoom; cy = (l.top + l.height / 2 - r.top) / zoom; }
        }
        // the picture is only so much bigger than the window: keep its edges outside it
        const mx = ((PW - W / scale) / 2) * scale, my = ((PH - H / scale) / 2) * scale;
        cx = Math.max(W / 2 - mx, Math.min(W / 2 + mx, cx));
        cy = Math.max(H / 2 - my, Math.min(H / 2 + my, cy));
        lay = {scale, ox: cx - (PW / 2) * scale, oy: cy - (PH / 2) * scale};
        hostW = W;
        host.style.backgroundSize = `${(PW * scale).toFixed(1)}px ${(PH * scale).toFixed(1)}px`;
        host.style.backgroundPosition = `${lay.ox.toFixed(1)}px ${lay.oy.toFixed(1)}px`;
        placed = true;
    }

    function resize() {
        place();
        if (!canvas || !host) return;
        const r = host.getBoundingClientRect();
        let dpr = Math.min(window.devicePixelRatio || 1, 1.5);
        if (r.width * r.height * dpr * dpr > 2.4e6) dpr = Math.sqrt(2.4e6 / Math.max(1, r.width * r.height));
        cw = Math.max(2, Math.round(r.width * dpr));
        ch = Math.max(2, Math.round(r.height * dpr));
        canvas.width = cw;
        canvas.height = ch;
    }

    function loop(now) {
        raf = 0;
        if (!running) return;
        if (reduce && reduce.skip && reduce.skip(now, 'l3')) { raf = requestAnimationFrame(loop); return; }   // Calm (Appearance > Animations)
        if (now - last >= 33) {                                   // about 30 frames a second is plenty for a glint
            last = now;
            const t = t0 + now / 1000;
            const k = cw / Math.max(1, hostW);                    // css pixels -> canvas pixels
            render(ctx, t, cw, ch, lay ? {scale: lay.scale * k, ox: lay.ox * k, oy: lay.oy * k} : null);
            const [a, b] = tilt1(t);                              // the whole picture leans a hair with the stone
            host.style.transform = `translate3d(${(a * 5).toFixed(1)}px, ${(b * 3).toFixed(1)}px, 0) scale(1.015)`;
        }
        raf = requestAnimationFrame(loop);
    }

    function onVisible() {
        if (document.hidden) { if (raf) { cancelAnimationFrame(raf); raf = 0; } }
        else if (running && !raf) raf = requestAnimationFrame(loop);
    }

    function startCanvas() {
        if (running || !host || (reduce && reduce.matches)) return;
        if (!facets) facets = parse(getComputedStyle(document.documentElement).getPropertyValue('--lux-img'));
        if (!facets.length) return;
        canvas = document.createElement('canvas');
        canvas.setAttribute('aria-hidden', 'true');
        ctx = canvas.getContext('2d');
        if (!ctx) { canvas = null; return; }
        host.appendChild(canvas);
        running = true;
        t0 = Math.random() * 200;
        resize();
        document.addEventListener('visibilitychange', onVisible);
        raf = requestAnimationFrame(loop);
    }

    function stopCanvas() {
        running = false;
        if (raf) cancelAnimationFrame(raf);
        raf = 0;
        document.removeEventListener('visibilitychange', onVisible);
        if (canvas) canvas.remove();
        if (host) host.style.transform = '';
        canvas = ctx = null;
    }

    function start() {
        host = document.querySelector('.fx-lux');
        if (!host) return;
        if (!ro) {
            if (window.ResizeObserver) { ro = new ResizeObserver(resize); ro.observe(host); }
            else window.addEventListener('resize', resize);
            const stage = host.closest('.chat-stage');
            if (stage && window.MutationObserver) {                // the logo moves when a chat opens or closes
                mo = new MutationObserver(place);
                mo.observe(stage, {attributes: true, attributeFilter: ['class']});
            }
            const logo = document.querySelector('.hero-logo');
            if (logo) logo.addEventListener('load', place);
        }
        place();
        startCanvas();
    }

    function stop() {
        stopCanvas();
        if (ro) { ro.disconnect(); ro = null; }
        if (mo) { mo.disconnect(); mo = null; }
        window.removeEventListener('resize', resize);
        if (host) { host.style.backgroundSize = ''; host.style.backgroundPosition = ''; }
        placed = false;
    }

    function sync(theme) {
        if (theme !== 'luxury') { stop(); return; }
        start();
        if (reduce && reduce.matches) stopCanvas();
    }
    if (reduce && reduce.addEventListener) {
        reduce.addEventListener('change', () => sync(document.documentElement.getAttribute('data-theme')));
    }
    return {sync, parse, render, lit, place, _setFacets(f) { facets = f; }, PW, PH, DW, DH};
})();
// ---- LUX-GEMS-END ---------------------------------------------------------------------------------------------------

function applyTheme(theme, persist = false) {
    theme = normalizeTheme(theme);
    document.documentElement.setAttribute('data-theme', theme);
    LuxGems.sync(theme);
    OilFlow.sync(theme);
    OilRings.sync(theme);
    SeasonFx.sync(theme);
    const bar = document.querySelector('meta[name="theme-color"]');
    if (bar) bar.setAttribute('content', THEMES.find(x => x.id === theme).bar);
    document.querySelectorAll('#themeTiles .theme-tile').forEach(t => t.setAttribute('aria-checked', String(t.dataset.theme === theme)));
    if (persist) {
        try { localStorage.setItem(THEME_KEY, theme); } catch (e) { /* private mode: still applies this session */ }
    }
}

// ---- Devices (V8 H): microphone, speaker, camera ----
// The choices live in THIS browser only (lucy.devices): the phone and the PC have different devices and different ids.
// Nothing starts by itself. The mic test and the camera run only while the Devices section is open on screen, show a visible
// sign, and stop when the section or Settings closes, the page is hidden or the device is unplugged. "Show her" sends ONE frame
// to /api/vision/glance, which holds it in memory for that request only: the frame is never stored (not here, not on the server).
const DEVICES_KEY = 'lucy.devices';
const Devices = (() => {
    let saved = {};
    const list = {mic: [], speaker: [], camera: []};
    let test = null, cam = null, glanceBusy = false;
    const $ = id => document.getElementById(id);
    const say = (id, text) => { const el = $(id); if (el) el.textContent = text || ''; };

    function load() {
        try { const o = JSON.parse(localStorage.getItem(DEVICES_KEY) || '{}'); saved = (o && typeof o === 'object') ? o : {}; } catch (e) { saved = {}; }
    }
    function persist() {
        try { localStorage.setItem(DEVICES_KEY, JSON.stringify(saved)); } catch (e) { /* private mode: this session only */ }
    }
    function choice(kind) {
        const c = saved[kind];
        return (c && typeof c.id === 'string' && c.id) ? {id: c.id, label: String(c.label || '')} : null;
    }
    const speakerSupported = () => typeof HTMLMediaElement !== 'undefined' && 'setSinkId' in HTMLMediaElement.prototype;

    function applySpeaker(target) {                     // an Audio element or an AudioContext; a missing device falls back to the default
        const c = choice('speaker');
        if (!c || !target || typeof target.setSinkId !== 'function') return Promise.resolve(false);
        return Promise.resolve().then(() => target.setSinkId(c.id)).then(() => true, () => false);
    }

    function blockedReason() {
        if (!window.isSecureContext) return micUnavailableReason();
        if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) return 'This browser cannot use the microphone or the camera.';
        return '';
    }

    function fill(selId, noteId, kind, word) {
        const sel = $(selId);
        if (!sel) return;
        sel.textContent = '';
        const def = document.createElement('option');
        def.value = '';
        def.textContent = `Default ${word}`;
        sel.appendChild(def);
        let n = 0;
        for (const d of list[kind]) {
            if (!d.deviceId || d.deviceId === 'default' || d.deviceId === 'communications') continue;
            n += 1;
            const o = document.createElement('option');
            o.value = d.deviceId;
            o.textContent = d.label || `${word.charAt(0).toUpperCase() + word.slice(1)} ${n}`;
            sel.appendChild(o);
        }
        const c = choice(kind);
        if (c && !list[kind].some(d => d.deviceId === c.id)) {
            sel.value = '';
            say(noteId, `Your saved ${word} (${c.label || 'unnamed'}) is not connected. Lucy uses the default one until it is back.`);
        } else {
            sel.value = c ? c.id : '';
            say(noteId, '');
        }
    }

    async function refresh() {
        const why = blockedReason();
        const blocked = $('devicesBlocked');
        if (blocked) { blocked.hidden = !why; blocked.textContent = why; }
        ['micTestBtn', 'cameraToggleBtn'].forEach(id => { const b = $(id); if (b) b.disabled = !!why; });
        const sg = $('speakerGroup');
        if (sg) sg.hidden = !speakerSupported();                  // not every browser can choose a speaker: then there is nothing to show
        let devs = [];
        try { if (navigator.mediaDevices && navigator.mediaDevices.enumerateDevices) devs = await navigator.mediaDevices.enumerateDevices(); } catch (e) { devs = []; }
        list.mic = devs.filter(d => d.kind === 'audioinput');
        list.speaker = devs.filter(d => d.kind === 'audiooutput');
        list.camera = devs.filter(d => d.kind === 'videoinput');
        fill('micDeviceSelect', 'micDeviceNote', 'mic', 'microphone');
        fill('speakerDeviceSelect', 'speakerDeviceNote', 'speaker', 'speaker');
        fill('cameraDeviceSelect', 'cameraDeviceNote', 'camera', 'camera');
        const noNames = devs.length > 0 && devs.every(d => !d.label);
        say('devicesNote', noNames ? 'Device names appear once the browser has allowed the microphone or camera (press Test microphone or Turn camera on once). ' +
                                      'These choices are kept in this browser only.'
                                    : 'These choices are kept in this browser only: your phone and your PC have different devices.');
    }

    function pick(kind, value) {
        if (!value) delete saved[kind];
        else {
            const d = list[kind].find(x => x.deviceId === value);
            saved[kind] = {id: value, label: d && d.label ? d.label : ''};
        }
        persist();
        if (kind === 'speaker') {
            if (typeof _audioCtx !== 'undefined' && _audioCtx) applySpeaker(_audioCtx);
            if (typeof _voiceAudios !== 'undefined') _voiceAudios.forEach(a => applySpeaker(a));
        }
        if (kind === 'camera' && cam) { stopCamera(); startCamera(); }
        if (kind === 'mic' && test) { stopTest(); toggleMicTest(); }
    }

    // ---- microphone test with a level meter ----
    function stopTest() {
        if (!test) return;
        clearTimeout(test.timer);
        if (test.raf) cancelAnimationFrame(test.raf);
        try { test.stream.getTracks().forEach(t => t.stop()); } catch (e) { /* already stopped */ }
        try { if (test.ctx) test.ctx.close(); } catch (e) { /* already closed */ }
        test = null;
        const m = $('micMeter'), bar = $('micMeterBar'), b = $('micTestBtn'), live = $('micLive');
        if (m) { m.hidden = true; m.setAttribute('aria-valuenow', '0'); }
        if (bar) bar.style.width = '0%';
        if (b) b.textContent = 'Test microphone';
        if (live) live.hidden = true;
    }
    async function toggleMicTest() {
        if (test) { stopTest(); return; }
        const why = blockedReason();
        if (why) { say('micDeviceNote', why); return; }
        let stream;
        try { stream = await openMicStream(); } catch (e) { say('micDeviceNote', micPermissionMessage(e)); return; }
        const Ctx = window.AudioContext || window.webkitAudioContext;
        let ctx = null, an = null;
        try { ctx = new Ctx(); const src = ctx.createMediaStreamSource(stream); an = ctx.createAnalyser(); an.fftSize = 1024; src.connect(an); } catch (e) { an = null; }
        test = {stream, ctx, raf: 0, timer: setTimeout(stopTest, 30000)};
        stream.getTracks().forEach(t => t.addEventListener('ended', stopTest));
        const m = $('micMeter'), bar = $('micMeterBar');
        if (m) m.hidden = false;
        $('micTestBtn').textContent = 'Stop test';
        $('micLive').hidden = false;
        const buf = an ? new Uint8Array(an.fftSize) : null;
        const tick = () => {
            if (!test) return;
            if (an) {
                an.getByteTimeDomainData(buf);
                let sum = 0;
                for (let i = 0; i < buf.length; i++) { const v = (buf[i] - 128) / 128; sum += v * v; }
                const level = Math.min(100, Math.round(Math.sqrt(sum / buf.length) * 300));
                if (bar) bar.style.width = level + '%';
                if (m) m.setAttribute('aria-valuenow', String(level));
            }
            test.raf = requestAnimationFrame(tick);
        };
        tick();
        refresh();                                              // the names are known now
    }

    // ---- speaker test ----
    function playSpeakerTest() {
        const rate = 8000, n = Math.round(rate * 0.5), data = new Uint8Array(44 + n * 2), dv = new DataView(data.buffer);
        const str = (o, t) => { for (let i = 0; i < t.length; i++) data[o + i] = t.charCodeAt(i); };
        str(0, 'RIFF'); dv.setUint32(4, 36 + n * 2, true); str(8, 'WAVEfmt '); dv.setUint32(16, 16, true); dv.setUint16(20, 1, true);
        dv.setUint16(22, 1, true); dv.setUint32(24, rate, true); dv.setUint32(28, rate * 2, true); dv.setUint16(32, 2, true); dv.setUint16(34, 16, true);
        str(36, 'data'); dv.setUint32(40, n * 2, true);
        for (let i = 0; i < n; i++) {                           // a soft 440 Hz tone with a short fade in and out
            const env = Math.min(1, i / 400, (n - i) / 400);
            dv.setInt16(44 + i * 2, Math.round(Math.sin(2 * Math.PI * 440 * i / rate) * 9000 * env), true);
        }
        const url = URL.createObjectURL(new Blob([data], {type: 'audio/wav'}));
        const a = new Audio(url);
        a.onended = () => URL.revokeObjectURL(url);
        applySpeaker(a).then(ok => {
            if (!ok && choice('speaker')) say('speakerDeviceNote', 'That speaker did not answer, so the default one played the sound.');
            return a.play();
        }).catch(() => say('speakerDeviceNote', 'The browser did not let the sound play.'));
    }

    // ---- camera ----
    function stopCamera() {
        if (!cam) return;
        try { cam.stream.getTracks().forEach(t => t.stop()); } catch (e) { /* already stopped */ }
        cam = null;
        const v = $('cameraPreview');
        if (v) { try { v.pause(); } catch (e) { /* ignore */ } v.srcObject = null; }
        const box = $('cameraBox'), ask = $('cameraAsk'), live = $('cameraLive'), b = $('cameraToggleBtn');
        if (box) box.hidden = true;
        if (ask) ask.hidden = true;
        if (live) live.hidden = true;
        if (b) b.textContent = 'Turn camera on';
    }
    async function startCamera() {
        const why = blockedReason();
        if (why) { say('cameraDeviceNote', why); return; }
        const want = choice('camera');
        let stream = null;
        const base = {width: {ideal: 1280}, height: {ideal: 720}};
        try {
            if (want) {
                try { stream = await navigator.mediaDevices.getUserMedia({video: Object.assign({deviceId: {exact: want.id}}, base)}); }
                catch (e) {
                    if (!(e && (e.name === 'OverconstrainedError' || e.name === 'NotFoundError'))) throw e;
                    say('cameraDeviceNote', `Your saved camera (${want.label || 'unnamed'}) is not connected, so the default camera is used.`);
                }
            }
            if (!stream) stream = await navigator.mediaDevices.getUserMedia({video: base});
        } catch (e) {
            const n = e && e.name;
            say('cameraDeviceNote', (n === 'NotAllowedError' || n === 'SecurityError') ? 'Camera permission was blocked. Allow it in your browser\u2019s site settings, then try again.'
                : n === 'NotReadableError' ? 'The camera is busy (another app may be using it).'
                : (n === 'NotFoundError' || n === 'OverconstrainedError') ? 'No camera was found.' : 'Could not start the camera.');
            return;
        }
        if (cam) stopCamera();
        cam = {stream};
        stream.getTracks().forEach(t => t.addEventListener('ended', stopCamera));
        const v = $('cameraPreview');
        v.srcObject = stream;
        try { await v.play(); } catch (e) { /* autoplay rules: the preview may start on the first tap */ }
        $('cameraBox').hidden = false;
        $('cameraAsk').hidden = false;
        $('cameraLive').hidden = false;
        $('cameraToggleBtn').textContent = 'Turn camera off';
        say('cameraReply', '');
        refresh();
    }
    function toggleCamera() { if (cam) { stopCamera(); return Promise.resolve(); } return startCamera(); }

    async function showHer() {
        const btn = $('cameraShowBtn'), v = $('cameraPreview');
        if (!cam || glanceBusy || !v) return;
        if (!v.videoWidth || !v.videoHeight) { say('cameraReply', 'The camera is not ready yet. Wait a second and try again.'); return; }
        const k = Math.min(1, 960 / Math.max(v.videoWidth, v.videoHeight));
        const canvas = document.createElement('canvas');
        canvas.width = Math.max(1, Math.round(v.videoWidth * k));
        canvas.height = Math.max(1, Math.round(v.videoHeight * k));
        const g = canvas.getContext('2d');
        if (!g) { say('cameraReply', 'This browser could not take the picture.'); return; }
        g.drawImage(v, 0, 0, canvas.width, canvas.height);
        let dataUrl = canvas.toDataURL('image/jpeg', 0.82);
        canvas.width = 0; canvas.height = 0;                     // the pixels are freed at once; this string is the only copy
        glanceBusy = true;
        if (btn) btn.disabled = true;
        say('cameraReply', 'Lucy is looking...');
        try {
            const r = await fetch('/api/vision/glance', {method: 'POST', headers: authHeaders({'Content-Type': 'application/json'}),
                                                          body: JSON.stringify({image: dataUrl, question: ($('cameraQuestion') || {}).value || ''})});
            dataUrl = null;                                      // sent: nothing keeps it
            let j = null;
            try { j = await r.json(); } catch (e) { j = null; }
            if (r.ok && j && typeof j.reply === 'string') say('cameraReply', j.reply + '\n(This picture was not saved.)');
            else say('cameraReply', (j && typeof j.detail === 'string' && j.detail) || `Lucy could not look at it (HTTP ${r.status}).`);
        } catch (e) {
            dataUrl = null;
            say('cameraReply', 'Lucy could not be reached.');
        } finally {
            glanceBusy = false;
            if (btn) btn.disabled = false;
        }
    }

    function stopAll() { stopTest(); stopCamera(); }
    load();
    if (navigator.mediaDevices && navigator.mediaDevices.addEventListener) navigator.mediaDevices.addEventListener('devicechange', () => { if ($('micDeviceSelect')) refresh(); });
    document.addEventListener('visibilitychange', () => { if (document.hidden) stopAll(); });
    window.addEventListener('pagehide', stopAll);
    return {refresh, pick, choice, applySpeaker, stopAll, toggleMicTest, playSpeakerTest, toggleCamera, showHer,
            isCameraOn: () => !!cam, isTesting: () => !!test};
})();
window.Devices = Devices;

// The mic start (and the mic test) open the microphone chosen in Settings > Devices; a missing one falls back to the default and says so.
async function openMicStream() {
    const base = {channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true};
    const want = Devices.choice('mic');
    if (want) {
        try { return await navigator.mediaDevices.getUserMedia({audio: Object.assign({deviceId: {exact: want.id}}, base)}); }
        catch (e) {
            if (!(e && (e.name === 'OverconstrainedError' || e.name === 'NotFoundError'))) throw e;
            if (typeof showMicToast === 'function') showMicToast(`Your chosen microphone (${want.label || 'saved'}) is not connected, so the default one is used.`, 'info');
        }
    }
    return navigator.mediaDevices.getUserMedia({audio: base});
}

function syncDevicesPanel() {                           // the camera and the mic test run only while the Devices section is on screen
    const sec = document.querySelector('.settings-section[data-section="devices"]');
    const overlay = document.getElementById('settingsOverlay');
    const general = document.getElementById('panel-general');
    const shown = !!(sec && sec.classList.contains('open') && general && general.classList.contains('active') &&
                     overlay && getComputedStyle(overlay).display !== 'none');
    if (!shown) Devices.stopAll();
}
// ---- end Devices (V8 H) ----

// ---- Theme hover preview (V8 N2): hover a tile for a quarter of a second (mouse only) and a small live copy of the page appears
// beside it, in that theme. One reusable iframe of the real page in preview mode (/?preview=<theme>: demo chat, no network,
// no mic, nothing saved; see the early script in chat.html), drawn at desktop size and scaled down. Esc or leaving closes it.
const ThemePreview = (() => {
    const VIEW_W = 1180, VIEW_H = 740, SCALE = 0.3;
    let pop = null, frame = null, timer = 0, loaded = false, shownFor = '';
    const canHover = () => !!(window.matchMedia && window.matchMedia('(hover: hover) and (pointer: fine)').matches);
    function build() {
        pop = document.createElement('div');
        pop.className = 'theme-preview';
        pop.setAttribute('aria-hidden', 'true');
        pop.hidden = true;
        frame = document.createElement('iframe');
        frame.className = 'theme-preview-frame';
        frame.tabIndex = -1;
        frame.title = 'Theme preview';
        frame.width = String(VIEW_W);
        frame.height = String(VIEW_H);
        frame.addEventListener('load', () => { loaded = true; pop.classList.add('ready'); if (shownFor) post(shownFor); });
        pop.appendChild(frame);
        document.body.appendChild(pop);
    }
    function post(theme) {
        try { frame.contentWindow.postMessage({type: 'lucy-preview-theme', theme}, location.origin); } catch (e) { /* frame not ready */ }
    }
    function place(tile) {
        const w = Math.round(VIEW_W * SCALE), h = Math.round(VIEW_H * SCALE), r = tile.getBoundingClientRect(), m = 12;
        let left = r.right + m;
        if (left + w > window.innerWidth - m) left = r.left - w - m;
        left = Math.max(m, Math.min(left, window.innerWidth - w - m));
        const top = Math.max(m, Math.min(r.top + r.height / 2 - h / 2, window.innerHeight - h - m));
        pop.style.left = left + 'px';
        pop.style.top = top + 'px';
    }
    function show(tile, theme) {
        if (!pop) build();
        shownFor = theme;
        place(tile);
        pop.hidden = false;
        if (!frame.getAttribute('src')) frame.src = '/?preview=' + encodeURIComponent(theme);
        else if (loaded) post(theme);
    }
    function hide() {
        clearTimeout(timer);
        timer = 0;
        shownFor = '';
        if (pop) pop.hidden = true;
    }
    function attach(tile, theme) {
        tile.addEventListener('pointerenter', ev => {
            if (ev.pointerType !== 'mouse' || !canHover()) return;
            clearTimeout(timer);
            timer = setTimeout(() => show(tile, theme), 250);
        });
        tile.addEventListener('pointerleave', hide);
        tile.addEventListener('pointerdown', hide);
        tile.addEventListener('blur', hide);
    }
    document.addEventListener('keydown', e => { if (e.key === 'Escape') hide(); });
    return {attach, hide, isOpen: () => !!pop && !pop.hidden};
})();

function renderThemeTiles() {
    const box = document.getElementById('themeTiles');
    if (!box) return;
    box.replaceChildren();
    const current = document.documentElement.getAttribute('data-theme') || 'circuit';
    for (const t of THEMES) {
        const b = document.createElement('button');
        b.type = 'button';
        b.className = 'theme-tile tt-' + t.id;
        b.dataset.theme = t.id;
        b.setAttribute('role', 'radio');
        b.setAttribute('aria-checked', String(t.id === current));
        const prev = document.createElement('span');
        prev.className = 'tt-preview';
        if (t.badge) {                                     // animated and seasonal tiles loop a small effect while Settings is open
            const fx = document.createElement('i');
            fx.className = 'tt-fx';
            prev.appendChild(fx);
            b.classList.add('tt-anim');
        }
        const name = document.createElement('span');
        name.className = 'tt-name';
        name.textContent = t.name;
        b.append(prev, name);
        if (t.badge) {
            const badge = document.createElement('span');
            badge.className = 'tt-badge';
            badge.textContent = t.badge;
            b.appendChild(badge);
        }
        b.addEventListener('click', () => { ThemePreview.hide(); chooseTheme(t.id); });
        ThemePreview.attach(b, t.id);
        box.appendChild(b);
    }
}

async function chooseTheme(theme) {
    applyTheme(theme, true);
    try {
        const r = await fetch('/api/ui/settings', {method: 'POST', headers: authHeaders({'Content-Type': 'application/json'}),
                                                   body: JSON.stringify({theme: normalizeTheme(theme)})});
        if (r.ok) flashSaved();
    } catch (e) { /* offline: this device keeps it until the next save */ }
}

async function loadThemeFromLucy() {
    try {
        const r = await fetch('/api/ui/settings', {headers: authHeaders(), cache: 'no-store'});
        if (!r.ok) return;
        const d = await r.json();
        if (d && d.theme) applyTheme(d.theme, true);
        if (d) { applyAppearance(d); _rememberAppearance(); }
    } catch (e) { /* not signed in yet / offline: the local copy stays */ }
}

function saveSetting(key, value) {
    if (key === 'theme') {
        chooseTheme(value);
        return;
    } else if (APPEARANCE[key]) {                     // V8 N2: font, font_size, zoom, density, chat_width, animations
        chooseAppearance(key, value);
        return;
    } else if (key === 'model' || key === 'temperature' || key === 'reasoning' || key === 'kv_cache' || key === 'flash_attn' || key === 'speedup' || key === 'mode') {
        saveLlmSetting(key, value);
        return;                       // flashSaved() is called once the server confirms
    } else {
        // Other fields (provider, voice, ...) are still placeholders
        console.log('Autosave (placeholder):', key, '=', value);
    }
    flashSaved();
}

// ---- Settings > Model (Lucy 12B / 4B, temperature, reasoning, KV cache) ----
let _llmPollTimer = null;

function _applyLlmStatus(st) {
    const sel = document.getElementById('modelSelect');
    if (sel) {
        sel.innerHTML = st.models.map(m =>
            `<option value="${escapeHtml(m.id)}">${escapeHtml(m.label)} (port ${escapeHtml(m.port)})</option>`).join('');
        sel.value = st.active;
    }
    const temp = document.getElementById('temperatureInput');
    if (temp && document.activeElement !== temp) temp.value = Number(st.temperature).toFixed(2);
    const presets = document.getElementById('temperaturePreset');
    if (presets) {
        presets.textContent = 'Preset: ' + st.models.map(m =>
            `${m.label.replace('Lucy ', '')} ${m.temperature_preset}`).join(' / ') +
            '. Choosing a model resets it to its preset.';
    }
    const r = document.getElementById('reasoningSelect');
    if (r) r.value = st.reasoning ? 'on' : 'off';
    const kv = document.getElementById('kvCacheSelect');
    if (kv) kv.value = st.kv_cache.startsWith('q4') ? 'q4' : 'q8';
    const sp = document.getElementById('speedupSelect');
    if (sp) sp.value = st.speedup ? 'on' : 'off';
    const lm = document.getElementById('lucyModeSelect');                      // V6 E
    if (lm && st.mode) lm.value = st.mode === 'proactive' ? 'proactive' : 'lazy';
    const fa = document.getElementById('flashAttnSelect');                     // V6 B3
    if (fa && st.flash_attn) fa.value = st.flash_attn === 'on' ? 'on' : 'off';
    const faNote = document.getElementById('flashAttnNote');
    if (faNote && st.flash_attn) {
        faNote.textContent = (st.flash_attn === 'off' && st.flash_attn_now === 'on')
            ? 'Fast did not fit in GPU memory: the active model runs in Compact mode. Choose Fast again to retry.'
            : 'Changing this reloads the active model. If Fast does not fit, Lucy loads it in Compact mode.';
    }

    const label = document.getElementById('llmStatus');
    if (label) {
        const active = st.models.find(m => m.id === st.active);
        label.className = 'llm-status';
        if (st.phase === 'loading' || st.phase === 'stopping') {
            label.textContent = st.message || 'Loading...';
            label.classList.add('loading');
        } else if (st.phase === 'error') {
            label.textContent = 'Error: ' + st.message;
            label.classList.add('error');
        } else if (st.phase === 'sleeping') {
            label.textContent = st.message || 'Unloaded (idle). It loads again when you send a message.';
            label.classList.add('loading');
        } else if (active && active.ready) {
            label.textContent = `${active.label} is loaded on port ${active.port}` +
                (st.fallback_note ? ` - ${st.fallback_note}` : '');
            label.classList.add('ready');
        } else {
            label.textContent = `${active ? active.label : 'Model'} is not running`;
            label.classList.add('error');
        }
    }
    // keep polling while a load is in progress
    clearTimeout(_llmPollTimer);
    if (st.phase === 'loading' || st.phase === 'stopping') {
        _llmPollTimer = setTimeout(loadLlmStatus, 1500);
    }
}

async function loadLlmStatus() {
    try {
        const res = await fetch(`/api/llm/status`);
        if (res.ok) _applyLlmStatus(await res.json());
    } catch (e) {
        console.error('Failed to load LLM status:', e);
    }
}

async function saveLlmSetting(key, value) {
    let v = value;
    if (key === 'temperature') v = parseFloat(value);
    if (key === 'reasoning') v = (value === 'on');
    try {
        const res = await fetch(`/api/llm/settings`, {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({[key]: v})
        });
        if (!res.ok) {
            const err = await res.json().catch(() => ({}));
            alert(err.detail || 'Could not save setting');
            loadLlmStatus();
            return;
        }
        _applyLlmStatus(await res.json());
        flashSaved();
    } catch (e) {
        console.error('Failed to save LLM setting:', e);
    }
}

function flashSaved() {
    const indicator = document.getElementById('settingsSavedIndicator');
    if (!indicator) return;
    indicator.classList.add('visible');
    clearTimeout(window._savedIndicatorTimer);
    window._savedIndicatorTimer = setTimeout(() => {
        indicator.classList.remove('visible');
    }, 1200);
}

function openSettings() {
    settingsOverlay.style.display = 'flex';
    document.documentElement.classList.add('settings-open');        // theme tiles loop only while this window is open
    loadLlmStatus();
    loadSkills();
    loadConnectors();
    loadMcp();
    loadSafety();
    // B4: Settings remembers its tab; reopening on Safety used to leave the tables as they were (or empty)
    const active = document.querySelector('.settings-tab-btn.active');
    if (active && active.dataset.tab === 'safety') { loadToolRules(); loadAuditLog(); }
}

function closeSettings() {
    settingsOverlay.style.display = 'none';
    document.documentElement.classList.remove('settings-open');
    ThemePreview.hide();
    Devices.stopAll();                                              // V8 H: closing Settings turns the camera and the mic test off
}

// ---- Settings Tabs ----
// V8 N1: 5 tabs (General, Core, Abilities, Safety, Overview), the first three with collapsible sections.
// An old tab name (model, persona, awareness, thoughts, tasks, skills, connectors, evolve) or a section name (phone...)
// still works: switchSettingsTab('thoughts') opens Core and its Thoughts section. Open / closed is kept per browser.
const SETTINGS_TABS = ['general', 'core', 'abilities', 'safety', 'overview'];
const SETTINGS_TAB_OF = {
    appearance: 'general', language: 'general', devices: 'general', phone: 'general', chats: 'general',
    model: 'core', persona: 'core', awareness: 'core', thoughts: 'core', tasks: 'core',
    skills: 'abilities', connectors: 'abilities', evolve: 'abilities',
};
const SECTION_LOADERS = {          // run when a section is opened (and when its tab is shown while it is open)
    devices: () => Devices.refresh(), phone: () => loadPhoneLink(), chats: () => loadAuthSessions(),
    model: () => loadLlmStatus(), persona: () => loadPersona(), awareness: () => loadAwareness(), thoughts: () => loadThoughts(),
    tasks: () => startTasksPolling(),
    skills: () => loadSkills(), connectors: () => { loadConnectors(); loadMcp(); }, evolve: () => loadEvolve(),
};
const SECTIONS_KEY = 'lucy.settings.sections';

function _sectionEl(name) { return document.querySelector(`.settings-section[data-section="${CSS.escape(name)}"]`); }

function _savedSections() {
    try { const o = JSON.parse(localStorage.getItem(SECTIONS_KEY) || '{}'); return o && typeof o === 'object' ? o : {}; } catch (e) { return {}; }
}

function _paintSection(sec, open) {
    const btn = sec.querySelector('.section-toggle'), body = sec.querySelector('.section-body');
    if (!btn || !body) return;
    btn.setAttribute('aria-expanded', String(open));
    body.hidden = !open;
    sec.classList.toggle('open', open);
}

function restoreSectionStates() {          // the markup opens the first section of each tab; a saved choice wins
    const saved = _savedSections();
    document.querySelectorAll('.settings-section').forEach(sec => {
        const name = sec.dataset.section;
        const open = (name in saved) ? !!saved[name] : sec.querySelector('.section-toggle').getAttribute('aria-expanded') === 'true';
        _paintSection(sec, open);
    });
}

function setSectionOpen(name, open) {
    const sec = _sectionEl(name);
    if (!sec) return;
    _paintSection(sec, open);
    const saved = _savedSections();
    saved[name] = open;
    try { localStorage.setItem(SECTIONS_KEY, JSON.stringify(saved)); } catch (e) { /* private mode: this session only */ }
    if (open && SECTION_LOADERS[name]) SECTION_LOADERS[name]();
    syncTasksPolling();
    syncDevicesPanel();
}

function toggleSection(name) {
    const sec = _sectionEl(name);
    if (sec) setSectionOpen(name, !sec.classList.contains('open'));
}

function syncTasksPolling() {              // the task list refreshes itself only while it can be seen
    const sec = _sectionEl('tasks');
    const coreShown = document.getElementById('panel-core') && document.getElementById('panel-core').classList.contains('active');
    if (sec && sec.classList.contains('open') && coreShown) startTasksPolling(); else stopTasksPolling();
}

function switchSettingsTab(name) {
    let tab = name, section = null;
    if (SETTINGS_TAB_OF[name]) { tab = SETTINGS_TAB_OF[name]; section = name; }
    if (!SETTINGS_TABS.includes(tab)) tab = 'general';
    document.querySelectorAll('.settings-tab-btn').forEach(btn => {
        btn.classList.toggle('active', btn.dataset.tab === tab);
    });
    document.querySelectorAll('.settings-panel').forEach(panel => {
        panel.classList.toggle('active', panel.id === `panel-${tab}`);
    });
    if (section) {
        const sec = _sectionEl(section);
        if (sec && !sec.classList.contains('open')) setSectionOpen(section, true);
        else if (SECTION_LOADERS[section]) SECTION_LOADERS[section]();
    }
    document.querySelectorAll(`#panel-${tab} .settings-section.open`).forEach(sec => {
        const n = sec.dataset.section;
        if (n !== section && SECTION_LOADERS[n]) SECTION_LOADERS[n]();
    });
    if (tab === 'safety') { loadToolRules(); loadAuditLog(); }
    if (tab === 'overview') deskLoadOverview();
    syncTasksPolling();
    syncDevicesPanel();
}
restoreSectionStates();

// ---- Skills (V5 B2: add, switch on/off, remove; stored in sessions.sqlite through /api/skills) ----
const skillsTableBody = document.getElementById('skillsTableBody');

async function loadSkills() {
    try {
        const resp = await fetch(`/api/skills`);
        const data = await resp.json();
        renderSkills(data.skills);
    } catch (e) {
        console.error('Failed to load skills:', e);
    }
}

function renderSkills(skills) {
    if (!skillsTableBody) return;
    if (!skills || skills.length === 0) {
        skillsTableBody.innerHTML = '<tr><td colspan="3" class="settings-table-empty">No skills yet</td></tr>';
        return;
    }
    skillsTableBody.innerHTML = skills.map(s => {
        const status = s.source || 'unknown';
        const statusClass = status === 'learned' ? 'status-learned' : 'status-imported';
        const on = s.enabled !== false;
        return `
            <tr data-name="${escapeHtml((s.name || '').toLowerCase())}" data-id="${Number(s.id) || 0}" class="${on ? '' : 'skill-off'}">
                <td title="${escapeHtml(s.trigger || '')}">${escapeHtml(s.name || '')}</td>
                <td><span class="skill-status ${statusClass}">${escapeHtml(status)}</span></td>
                <td class="skill-actions">
                    <label class="skill-switch" title="${on ? 'On: Lucy uses it' : 'Off: kept, but not used'}">
                        <input type="checkbox" class="skill-toggle" ${on ? 'checked' : ''} aria-label="Use ${escapeHtml(s.name || '')}">
                    </label>
                    <button class="skill-remove" title="Remove" aria-label="Remove ${escapeHtml(s.name || '')}">✕</button>
                </td>
            </tr>
        `;
    }).join('');
    skillsTableBody.querySelectorAll('tr[data-id]').forEach(row => {
        const id = row.dataset.id;
        row.querySelector('.skill-toggle').addEventListener('change', e => toggleSkill(id, e.target.checked));
        row.querySelector('.skill-remove').addEventListener('click', () => removeSkill(id, row.cells[0].textContent));
    });
    filterSkills();
}

function filterSkills() {
    const q = document.getElementById('skillSearchInput').value.trim().toLowerCase();
    skillsTableBody.querySelectorAll('tr[data-name]').forEach(row => {
        row.style.display = row.dataset.name.includes(q) ? '' : 'none';
    });
}

async function addSkill() {
    // in-page dialogs (the desktop app has no prompt()); the search box text is the suggested name
    const name = (await lucyPrompt('Skill name', {value: document.getElementById('skillSearchInput').value.trim()}) || '').trim();
    if (!name) return;
    const trigger = (await lucyPrompt('When should Lucy use it? (words that appear in such messages, comma separated)') || '').trim();
    if (!trigger) return;
    const instructions = (await lucyPrompt('What should she do? (the instructions)') || '').trim();
    if (!instructions) return;
    try {
        const r = await fetch('/api/skills', {method: 'POST', headers: {'Content-Type': 'application/json'},
                                              body: JSON.stringify({name, trigger, instructions})});
        if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || r.statusText);
        document.getElementById('skillSearchInput').value = '';
        await loadSkills();
    } catch (e) {
        alert('Could not add the skill: ' + (e.message || e));
    }
}

async function toggleSkill(id, enabled) {
    try {
        const r = await fetch(`/api/skills/${encodeURIComponent(id)}/enabled`, {method: 'POST',
            headers: {'Content-Type': 'application/json'}, body: JSON.stringify({enabled: !!enabled})});
        if (!r.ok) throw new Error(r.statusText);
    } catch (e) {
        alert('Could not change the skill: ' + (e.message || e));
    }
    await loadSkills();
}

async function removeSkill(id, name) {
    if (!confirm(`Remove the skill "${name || id}"?`)) return;
    try {
        const r = await fetch(`/api/skills/${encodeURIComponent(id)}`, {method: 'DELETE'});
        if (!r.ok) throw new Error(r.statusText);
    } catch (e) {
        alert('Could not remove the skill: ' + (e.message || e));
    }
    await loadSkills();
}

// ---- Connectors (placeholder — tokens/config come from backend later) ----
const connectorsTableBody = document.getElementById('connectorsTableBody');

async function loadConnectors() {
    try {
        const resp = await fetch(`/api/connectors`);
        const data = await resp.json();
        renderConnectors(data.connectors);
    } catch (e) {
        console.error('Failed to load connectors:', e);
        connectorsTableBody.innerHTML = '<tr><td colspan="2" class="settings-table-empty">Failed to load connectors</td></tr>';
    }
}

function renderConnectors(connectors) {
    if (!connectorsTableBody) return;
    if (!connectors || connectors.length === 0) {
        connectorsTableBody.innerHTML = '<tr><td colspan="2" class="settings-table-empty">No connectors configured yet</td></tr>';
        return;
    }
    connectorsTableBody.innerHTML = connectors.map(c => {
        const masked = c.masked_token || 'Not set';
        return `
            <tr data-name="${escapeHtml((c.name || '').toLowerCase())}">
                <td>${escapeHtml(c.name || '')}</td>
                <td class="settings-token">${escapeHtml(masked)}</td>
                <td class="settings-row-actions">
                    <button class="settings-row-btn" data-cid="${escapeHtml(c.id)}" data-op="edit">Edit</button>
                    <button class="settings-row-btn" data-cid="${escapeHtml(c.id)}" data-op="remove">Remove</button>
                </td>
            </tr>
        `;
    }).join('');
    connectorsTableBody.querySelectorAll('button[data-cid]').forEach(btn => {
        btn.addEventListener('click', () => (btn.dataset.op === 'edit' ? editConnector : removeConnector)(btn.dataset.cid));
    });
}

function filterConnectors() {
    const q = document.getElementById('connectorSearchInput').value.trim().toLowerCase();
    connectorsTableBody.querySelectorAll('tr[data-name]').forEach(row => {
        row.style.display = row.dataset.name.includes(q) ? '' : 'none';
    });
}

function addConnector() {
    const name = document.getElementById('connectorSearchInput').value.trim();
    if (!name) {
        alert('Please enter a connector name');
        return;
    }
    openTokenModal(name, null);
}

function openTokenModal(name, id) {
    const modal = document.getElementById('tokenModal');
    const modalTitle = document.getElementById('tokenModalName');
    const modalInput = document.getElementById('tokenModalInput');
    const modalId = document.getElementById('tokenModalId');
    const modalName = document.getElementById('tokenModalConnectorName');
    modalTitle.textContent = id ? `Edit "${name}"` : `Add "${name}"`;
    modalId.value = id || '';
    modalName.value = name;
    modalInput.value = '';
    modal.style.display = 'flex';
    modalInput.focus();
    modalInput.onkeyup = (e) => {
        if (e.key === 'Enter') saveToken();
    };
}

function closeTokenModal() {
    document.getElementById('tokenModal').style.display = 'none';
}

async function saveToken() {
    const id = document.getElementById('tokenModalId').value;
    const name = document.getElementById('tokenModalConnectorName').value;
    const token = document.getElementById('tokenModalInput').value.trim();
    const endpoint = id ? `/api/connectors/${id}` : `/api/connectors`;
    const method = id ? 'PATCH' : 'POST';
    try {
        await fetch(endpoint, {
            method: method,
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify(id ? {token} : {name, token})
        });
        closeTokenModal();
        loadConnectors();
    } catch (e) {
        console.error('Failed to save connector:', e);
    }
}

async function editConnector(id) {
    // Fetch the connector to get its name
    const resp = await fetch(`/api/connectors`);
    const data = await resp.json();
    const connector = data.connectors.find(c => c.id == id);
    if (connector) {
        openTokenModal(connector.name, id);
    }
}

async function removeConnector(id) {
    if (!confirm('Remove this connector?')) return;
    await fetch(`/api/connectors/${id}`, {method: 'DELETE'});
    loadConnectors();
}

// Browser/phone: after a restart, wait until the server has gone down and come back, then reload.
// V8 P1: inside the Android app (its WebView says "; wv)") a page that reloads while Lucy is off becomes a browser
// error. Go back to the app's own start screen instead, which has the "Turn on Lucy" button.
const inPhoneApp = () => /; wv\)/.test(navigator.userAgent) && location.hostname.endsWith('.ts.net');
function goToPhoneStart() { location.replace('http://tauri.localhost/?stopped=1'); }

async function reloadWhenServerBack() {
    const up = async () => { try { return (await fetch('/api/health', {cache: 'no-store'})).ok; } catch (_) { return false; } };
    const t0 = Date.now();
    let wentDown = false;
    while (Date.now() - t0 < 120000) {
        await new Promise(r => setTimeout(r, 1000));
        const ok = await up();
        if (!ok) wentDown = true;
        else if (wentDown || Date.now() - t0 > 8000) break;
    }
    if (inPhoneApp() && !await up()) return goToPhoneStart();
    window.location.reload();
}

async function restartServer() {
    if (!confirm('Restart Lucy Core server?')) return;
    statusHoldUntil = Date.now() + 60000;               // the poller says "Reconnecting..." until she is back
    statusHoldKind = 'restart';
    statusSawDown = false;
    try {
        const res = await fetch(`/api/server/restart`, {method: 'POST'});
        const data = await res.json().catch(() => ({}));
        if (!res.ok) { alert(data.detail || `Restart failed (HTTP ${res.status})`); return; }
        setStatus(data.status === 'restarting' || !data.status ? 'Restarting...' : data.status, 'var(--warn)');
        reloadWhenServerBack();
    } catch (e) {
        console.error('Restart failed:', e);
    }
}

async function stopServer() {
    if (!confirm('Stop Lucy Core server?')) return;
    statusHoldUntil = Date.now() + 3600000;             // stopped on purpose: keep saying so
    statusHoldKind = 'stop';
    try {
        // The server kills its own process, so the response may never arrive —
        // a dropped connection here is expected, not an error.
        try { await fetch(`/api/server/stop`, {method: 'POST'}); } catch (_) {}
        setStatus('Server stopped', 'var(--danger)');
        const stopBtn = document.getElementById('stopBtn');
        if (stopBtn) stopBtn.classList.add('stop');
        // no reload: there is no server to load the page from
        if (inPhoneApp()) setTimeout(goToPhoneStart, 1500);
    } catch (e) {
        console.error('Stop failed:', e);
    }
}

// ---- Logs ----
let _logsTimer = null;

function openLogsModal() {
    document.getElementById('logsModal').style.display = 'flex';
    fetchLogs();
    if (_logsTimer) clearInterval(_logsTimer);
    _logsTimer = setInterval(() => {
        const auto = document.getElementById('logsAutoRefresh');
        if (auto && auto.checked) fetchLogs();
    }, 3000);
}

function closeLogsModal() {
    document.getElementById('logsModal').style.display = 'none';
    if (_logsTimer) { clearInterval(_logsTimer); _logsTimer = null; }
}

async function fetchLogs() {
    const box = document.getElementById('logsContent');
    if (!box) return;
    try {
        const res = await fetch(`/api/logs?lines=300`);
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        const data = await res.json();
        const lines = data.logs || [];
        // Only auto-scroll if the user was already at the bottom
        const atBottom = box.scrollHeight - box.scrollTop - box.clientHeight < 40;
        box.textContent = lines.length ? lines.join('\n') : '(log is empty)';
        if (atBottom || box.dataset.first !== '1') {
            box.scrollTop = box.scrollHeight;
            box.dataset.first = '1';
        }
    } catch (e) {
        box.textContent = `Could not load logs: ${e.message}`;
    }
}

// ---- Voice (Stelnet Audio Server) ----
const voiceToggle = document.getElementById('voiceToggle');
const voiceToggleRow = document.getElementById('voiceToggleRow');
let voiceBusy = false;

async function toggleVoice(wantOn) {
    if (voiceBusy) return;
    voiceBusy = true;
    voiceToggle.disabled = true;
    voiceToggleRow.classList.add('voice-pending');
    try {
        const endpoint = wantOn ? '/api/voice/start' : '/api/voice/stop';
        const res = await fetch(`${endpoint}`, {method: 'POST'});
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        const data = await res.json().catch(() => ({}));
        if (data.error) throw new Error(data.error);
        const running = typeof data.running === 'boolean' ? data.running : wantOn;
        applyVoiceState(running);
    } catch (e) {
        console.error('Voice toggle failed:', e);
        applyVoiceState(!wantOn); // revert the switch on failure
        alert(`Failed to ${wantOn ? 'start' : 'stop'} the voice server.\n${e.message || ''}`);
    } finally {
        voiceBusy = false;
        voiceToggle.disabled = false;
        voiceToggleRow.classList.remove('voice-pending');
    }
}

function applyVoiceState(running) {
    voiceToggle.checked = running;
    voiceToggleRow.classList.toggle('voice-active', running);
}

async function loadVoiceStatus() {
    try {
        const res = await fetch(`/api/voice/status`);
        const data = await res.json();
        applyVoiceState(!!data.running);
    } catch (e) {
        console.error('Failed to load voice status:', e);
    }
}

function setStatus(text, color, hint) {
    const dot = document.getElementById('statusDot');
    const label = document.getElementById('statusText');
    if (color) {dot.style.background = color; dot.style.boxShadow = `0 0 8px ${color}`; label.style.color = color;}
    if (text) label.textContent = text;
    if (hint !== undefined) { label.title = hint; dot.title = hint; }
}

// The header's status line shows what is really going on (it said "Connected" forever before): the server and the
// chat model, polled from /api/llm/status. Restart / Stop hold their own text for a while (statusHoldUntil).
let statusHoldUntil = 0;
let statusHoldKind = '';                              // 'restart' | 'stop'
let statusSawDown = false;                            // the server went away during a restart (so it is back now)
let statusTimer = 0;
let statusFails = 0;
function statusFromLlm(d) {
    // -> [text, colour, hint] for one /api/llm/status answer (pure, tested in the browser test)
    const active = (d.models || []).find(m => m.id === d.active) || {};
    const label = active.label || d.active || 'Model';
    const msg = d.message || '';
    if (d.phase === 'loading') return [`Loading ${label}...`, 'var(--warn)', msg];
    if (d.phase === 'stopping') return ['Unloading...', 'var(--warn)', msg];
    if (d.phase === 'error') return ['Model error', 'var(--danger)', msg];
    if (d.phase === 'sleeping' || d.sleeping) return [`${label} unloaded`, 'var(--text-muted)',
        msg || 'It loads again when you send a message.'];
    if (active.ready) return [`${label} ready`, 'var(--ok)', msg || `Connected; ${label} is loaded`];
    return [`${label} offline`, 'var(--danger)', 'Connected to Lucy Core, but the model server does not answer'];
}
async function pollStatus() {
    clearTimeout(statusTimer);
    let next = 5000;
    try {
        const r = await fetch('/api/llm/status', {headers: authHeaders(), cache: 'no-store'});
        if (!r.ok) throw new Error('HTTP ' + r.status);
        const d = await r.json();
        statusFails = 0;
        if (statusHoldKind === 'restart' && statusSawDown) { statusHoldUntil = 0; statusHoldKind = ''; statusSawDown = false; }
        if (Date.now() >= statusHoldUntil) {
            const [text, colour, hint] = statusFromLlm(d);
            setStatus(text, colour, hint);
        }
        if (d.phase === 'loading' || d.phase === 'stopping') next = 1000;
    } catch (e) {
        statusFails++;
        // stopped from the PC while the phone app was open (about 10 s of silence, not a restart)
        if (statusFails >= 6 && !document.hidden && statusHoldKind !== 'restart' && inPhoneApp()) goToPhoneStart();
        if (Date.now() >= statusHoldUntil) {
            if (statusFails === 1) setStatus('Connecting...', 'var(--warn)', 'Waiting for Lucy Core');
            else setStatus('Disconnected', 'var(--danger)', 'Lucy Core does not answer');
        } else if (statusHoldKind === 'restart') {
            statusSawDown = true;
            setStatus('Reconnecting...', 'var(--warn)', 'Lucy Core is restarting');
        }                                             // 'stop': keep "Server stopped"
        next = 2000;
    }
    statusTimer = setTimeout(pollStatus, document.hidden ? Math.max(next, 15000) : next);
}
document.addEventListener('visibilitychange', () => { if (!document.hidden) pollStatus(); });

// ---- File viewer: cards for code/text files sent through the chat ----
// When Lucy sends a code or text file, it shows as a card (name, language, size, a short
// highlighted preview) with Copy / Download / Open. "Open" shows the whole file in a viewer.
// Code blocks in messages get the same highlighting and a Copy button.
const FILE_TYPES = {
    py: {lang: 'python', label: 'Python'}, pyw: {lang: 'python', label: 'Python'},
    js: {lang: 'javascript', label: 'JavaScript'}, mjs: {lang: 'javascript', label: 'JavaScript'},
    cjs: {lang: 'javascript', label: 'JavaScript'}, jsx: {lang: 'javascript', label: 'JSX'},
    ts: {lang: 'typescript', label: 'TypeScript'}, tsx: {lang: 'typescript', label: 'TSX'},
    json: {lang: 'json', label: 'JSON'}, jsonl: {lang: 'json', label: 'JSON Lines'},
    md: {lang: 'markdown', label: 'Markdown'}, markdown: {lang: 'markdown', label: 'Markdown'},
    txt: {lang: 'plaintext', label: 'Text'}, log: {lang: 'plaintext', label: 'Log'}, csv: {lang: 'plaintext', label: 'CSV'},
    html: {lang: 'xml', label: 'HTML'}, htm: {lang: 'xml', label: 'HTML'}, xml: {lang: 'xml', label: 'XML'},
    css: {lang: 'css', label: 'CSS'}, scss: {lang: 'scss', label: 'SCSS'}, less: {lang: 'less', label: 'Less'},
    yaml: {lang: 'yaml', label: 'YAML'}, yml: {lang: 'yaml', label: 'YAML'},
    toml: {lang: 'ini', label: 'TOML'}, ini: {lang: 'ini', label: 'INI'}, cfg: {lang: 'ini', label: 'Config'},
    conf: {lang: 'ini', label: 'Config'}, env: {lang: 'ini', label: 'Env'},
    sh: {lang: 'bash', label: 'Shell'}, bash: {lang: 'bash', label: 'Shell'}, zsh: {lang: 'bash', label: 'Shell'},
    bat: {lang: 'dos', label: 'Batch'}, cmd: {lang: 'dos', label: 'Batch'},
    ps1: {lang: 'powershell', label: 'PowerShell'}, psm1: {lang: 'powershell', label: 'PowerShell'},
    sql: {lang: 'sql', label: 'SQL'},
    c: {lang: 'c', label: 'C'}, h: {lang: 'c', label: 'C header'},
    cpp: {lang: 'cpp', label: 'C++'}, cc: {lang: 'cpp', label: 'C++'}, cxx: {lang: 'cpp', label: 'C++'}, hpp: {lang: 'cpp', label: 'C++'},
    cs: {lang: 'csharp', label: 'C#'}, java: {lang: 'java', label: 'Java'}, kt: {lang: 'kotlin', label: 'Kotlin'},
    go: {lang: 'go', label: 'Go'}, rs: {lang: 'rust', label: 'Rust'}, php: {lang: 'php', label: 'PHP'},
    rb: {lang: 'ruby', label: 'Ruby'}, lua: {lang: 'lua', label: 'Lua'}, swift: {lang: 'swift', label: 'Swift'},
    r: {lang: 'r', label: 'R'}, pl: {lang: 'perl', label: 'Perl'},
    diff: {lang: 'diff', label: 'Diff'}, patch: {lang: 'diff', label: 'Patch'},
};
const FILE_NAMES = {
    'dockerfile': {lang: 'plaintext', label: 'Dockerfile'},
    'makefile': {lang: 'makefile', label: 'Makefile'},
    '.gitignore': {lang: 'plaintext', label: 'Git ignore'},
    '.env': {lang: 'ini', label: 'Env'},
};
// language names people put after ``` in markdown -> highlight.js language
const CODE_FENCE_ALIASES = {
    py: 'python', python3: 'python', js: 'javascript', node: 'javascript', ts: 'typescript', sh: 'bash', zsh: 'bash',
    shell: 'bash', console: 'bash', bat: 'dos', batch: 'dos', cmd: 'dos', ps1: 'powershell', pwsh: 'powershell',
    html: 'xml', svg: 'xml', yml: 'yaml', toml: 'ini', md: 'markdown', cs: 'csharp', 'c++': 'cpp', rs: 'rust', rb: 'ruby',
    jsonc: 'json', text: 'plaintext', txt: 'plaintext',
};
const TEXT_PREVIEW_LIMIT = 512 * 1024;   // most bytes read from the server for one file
const HIGHLIGHT_LIMIT = 200000;          // characters; bigger files are shown without colours
const CARD_PREVIEW_LINES = 12;

function fileTypeInfo(name) {
    const base = String(name || '').split(/[\\/]/).pop().toLowerCase();
    if (FILE_NAMES[base]) return FILE_NAMES[base];
    const dot = base.lastIndexOf('.');
    return dot >= 0 ? (FILE_TYPES[base.slice(dot + 1)] || null) : null;
}

function isTextFile(name) { return !!fileTypeInfo(name); }

function fileBadge(name) {
    const base = String(name || '').split(/[\\/]/).pop();
    const dot = base.lastIndexOf('.');
    const ext = dot > 0 ? base.slice(dot + 1) : '';
    return (ext || (fileTypeInfo(name) || {label: 'TXT'}).label).slice(0, 4).toUpperCase();
}

// Coloured HTML for some code; plain escaped text if the highlighter is missing or the code is huge.
function highlightCode(code, lang) {
    try {
        if (typeof hljs !== 'undefined' && lang && code.length <= HIGHLIGHT_LIMIT && hljs.getLanguage(lang)) {
            return hljs.highlight(code, {language: lang, ignoreIllegals: true}).value;
        }
    } catch (e) { /* fall through to plain text */ }
    return escapeHtml(code);
}

async function copyText(text) {
    try {
        if (navigator.clipboard && navigator.clipboard.writeText) {
            await navigator.clipboard.writeText(text);
            return true;
        }
    } catch (e) { /* e.g. not a secure context: use the fallback below */ }
    try {
        const ta = document.createElement('textarea');
        ta.value = text;
        ta.setAttribute('readonly', '');
        ta.style.cssText = 'position:fixed;top:-1000px;opacity:0';
        document.body.appendChild(ta);
        ta.select();
        const ok = document.execCommand('copy');
        ta.remove();
        return ok;
    } catch (e) {
        return false;
    }
}

function flashButton(btn, text, ms = 1400) {
    const original = btn.dataset.label || btn.textContent;
    btn.dataset.label = original;
    btn.textContent = text;
    clearTimeout(btn._flash);
    btn._flash = setTimeout(() => { btn.textContent = original; }, ms);
}

// Read at most `limit` bytes of a text file from the server.
async function fetchTextFile(url, limit = TEXT_PREVIEW_LIMIT) {
    const resp = await fetch(url);
    if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
    const total = parseInt((resp.headers && resp.headers.get && resp.headers.get('Content-Length')) || '', 10) || null;
    const chunks = [];
    let received = 0;
    if (resp.body && resp.body.getReader) {
        const reader = resp.body.getReader();
        while (true) {
            const {done, value} = await reader.read();
            if (done) break;
            chunks.push(value);
            received += value.length;
            if (received > limit) { try { await reader.cancel(); } catch (e) {} break; }
        }
    } else {
        const buf = new Uint8Array(await resp.arrayBuffer());
        chunks.push(buf);
        received = buf.length;
    }
    const merged = new Uint8Array(Math.min(received, limit));
    let offset = 0;
    for (const c of chunks) {
        if (offset >= merged.length) break;
        const part = c.length > merged.length - offset ? c.subarray(0, merged.length - offset) : c;
        merged.set(part, offset);
        offset += part.length;
    }
    const truncated = received > limit || (total !== null && total > limit);
    const binary = merged.subarray(0, 8000).includes(0);
    let text = binary ? '' : new TextDecoder('utf-8').decode(merged);
    if (text.charCodeAt(0) === 0xFEFF) text = text.slice(1);
    return {text, bytes: total !== null ? total : received, truncated, binary};
}

function splitLines(text) {
    const lines = text.replace(/\r\n?/g, '\n').split('\n');
    if (lines.length > 1 && lines[lines.length - 1] === '') lines.pop();   // trailing newline is not a line
    return lines;
}

// Line-number gutter + highlighted code, side by side (no wrapping, so rows stay aligned).
function buildCodeView(lines, lang) {
    const view = document.createElement('div');
    view.className = 'code-view';
    const gutter = document.createElement('pre');
    gutter.className = 'code-gutter';
    gutter.setAttribute('aria-hidden', 'true');
    gutter.textContent = lines.map((_, i) => i + 1).join('\n');
    const pre = document.createElement('pre');
    pre.className = 'code-text';
    const code = document.createElement('code');
    code.className = 'hljs';
    code.innerHTML = highlightCode(lines.join('\n'), lang);
    pre.appendChild(code);
    view.appendChild(gutter);
    view.appendChild(pre);
    return view;
}

function fileMetaText(file) {
    const parts = [file.info.label];
    if (file.truncated) {
        parts.push(`first ${formatFileSize(TEXT_PREVIEW_LIMIT)} of ${formatFileSize(file.bytes)}`);
    } else {
        parts.push(`${file.lines.length} line${file.lines.length === 1 ? '' : 's'}`);
        parts.push(formatFileSize(file.bytes));
    }
    return parts.join(' \u00B7 ');
}

function makeFcButton(label, title, act) {
    const b = document.createElement('button');
    b.type = 'button';
    b.className = 'fc-btn';
    b.textContent = label;
    b.title = title;
    b.dataset.act = act;
    return b;
}

function renderFileCard(fileData) {
    const name = fileData.name || String(fileData.path || 'file').split(/[\\/]/).pop();
    const info = fileTypeInfo(name) || {lang: 'plaintext', label: 'Text'};

    const card = document.createElement('div');
    card.className = 'file-card';
    card.dataset.state = 'loading';

    const head = document.createElement('div');
    head.className = 'file-card-head';
    const badge = document.createElement('span');
    badge.className = 'file-card-icon';
    badge.textContent = fileBadge(name);
    const title = document.createElement('div');
    title.className = 'file-card-title';
    const nameEl = document.createElement('span');
    nameEl.className = 'file-card-name';
    nameEl.textContent = name;
    const metaEl = document.createElement('span');
    metaEl.className = 'file-card-meta';
    metaEl.textContent = `${info.label} \u00B7 loading\u2026`;
    title.appendChild(nameEl);
    title.appendChild(metaEl);

    const actions = document.createElement('div');
    actions.className = 'file-card-actions';
    const copyBtn = makeFcButton('Copy', 'Copy the whole file', 'copy');
    copyBtn.disabled = true;
    const dl = document.createElement('a');
    dl.className = 'fc-btn';
    dl.dataset.act = 'download';
    dl.textContent = 'Download';
    dl.title = 'Download the file';
    dl.href = fileData.url;
    dl.download = name;
    const openBtn = makeFcButton('Open', 'Open in the viewer', 'open');
    openBtn.disabled = true;
    actions.appendChild(copyBtn);
    actions.appendChild(dl);
    actions.appendChild(openBtn);

    head.appendChild(badge);
    head.appendChild(title);
    head.appendChild(actions);

    const body = document.createElement('div');
    body.className = 'file-card-body';
    body.innerHTML = '<div class="file-card-note">Loading preview\u2026</div>';
    card.appendChild(head);
    card.appendChild(body);

    let loaded = null;
    const openIt = () => { if (loaded) openFileViewer(loaded); };
    head.addEventListener('click', (e) => { if (!e.target.closest('.fc-btn')) openIt(); });
    body.addEventListener('click', openIt);
    openBtn.addEventListener('click', openIt);
    copyBtn.addEventListener('click', async () => {
        if (!loaded) return;
        flashButton(copyBtn, (await copyText(loaded.text)) ? 'Copied \u2713' : 'Copy failed');
    });

    fetchTextFile(fileData.url).then(res => {
        if (res.binary) {
            card.dataset.state = 'binary';
            metaEl.textContent = `${info.label} \u00B7 binary file`;
            body.innerHTML = '<div class="file-card-note">This looks like a binary file, so there is no preview. Use Download.</div>';
            return;
        }
        const lines = splitLines(res.text);
        loaded = {name, info, text: res.text, lines, truncated: res.truncated, bytes: res.bytes, url: fileData.url};
        metaEl.textContent = fileMetaText(loaded);
        body.innerHTML = '';
        if (res.text.length === 0) {
            body.innerHTML = '<div class="file-card-note">(empty file)</div>';
        } else {
            body.appendChild(buildCodeView(lines.slice(0, CARD_PREVIEW_LINES), info.lang));
            if (lines.length > CARD_PREVIEW_LINES || res.truncated) {
                const more = document.createElement('div');
                more.className = 'file-card-more';
                more.textContent = lines.length > CARD_PREVIEW_LINES
                    ? `Show all ${res.truncated ? 'of the loaded ' : ''}${lines.length} lines`
                    : 'Open to see more';
                body.appendChild(more);
            }
        }
        card.dataset.state = 'ready';
        copyBtn.disabled = res.truncated;   // a partial copy would be misleading
        if (res.truncated) copyBtn.title = 'File too large to copy here. Use Download.';
        openBtn.disabled = false;
    }).catch(err => {
        card.dataset.state = 'error';
        metaEl.textContent = `${info.label} \u00B7 preview unavailable`;
        body.innerHTML = '';
        const note = document.createElement('div');
        note.className = 'file-card-note';
        note.textContent = `Could not load the file (${err.message || 'error'}). You can still try Download.`;
        body.appendChild(note);
    });

    return card;
}

// ---- The preview modal (opened by tapping an image or a file in the chat) ----
// One modal in the same style as the Logs modal, with three modes:
//   image : zoom (buttons, wheel, pinch, double-tap), drag to pan, download
//   text  : line numbers + syntax colours for text and code files, copy, download
//   other : file details and a Download button (no preview exists for that kind of file)
let fileViewerEl = null;
let fvLastFocus = null;
const fvImg = {scale: 1, fit: 1, tx: 0, ty: 0, nw: 0, nh: 0, isFit: true,
               pointers: new Map(), pinch: null, downAt: null, moved: false, lastTap: 0, lastTapX: 0, lastTapY: 0};
const FV_MIN_FACTOR = 0.5;   // may zoom out to half of "fit"
const FV_MAX_SCALE = 16;     // 1600%

function ensureFileViewer() {
    if (fileViewerEl) return fileViewerEl;
    const overlay = document.createElement('div');
    overlay.className = 'fv-overlay';
    overlay.id = 'fileViewer';
    overlay.innerHTML =
        '<div class="token-modal fv-modal" role="dialog" aria-modal="true" aria-label="Preview">' +
            '<div class="token-modal-header fv-header">' +
                '<span class="file-card-icon fv-badge"></span>' +
                '<div class="fv-titlebox"><span class="token-modal-title fv-name"></span><span class="fv-meta"></span></div>' +
                '<button type="button" class="token-modal-close" data-act="close" aria-label="Close" title="Close (Esc)">\u00d7</button>' +
            '</div>' +
            '<div class="fv-body"></div>' +
            '<div class="token-modal-footer fv-footer">' +
                '<div class="fv-zoom" role="group" aria-label="Zoom">' +
                    '<button type="button" class="token-modal-btn fv-zoom-btn" data-act="zoom-out" title="Zoom out (-)" aria-label="Zoom out">\u2212</button>' +
                    '<button type="button" class="token-modal-btn fv-zoom-readout" data-act="zoom-toggle" title="Switch between fit and 100%">100%</button>' +
                    '<button type="button" class="token-modal-btn fv-zoom-btn" data-act="zoom-in" title="Zoom in (+)" aria-label="Zoom in">+</button>' +
                    '<button type="button" class="token-modal-btn" data-act="zoom-fit" title="Fit to window (0)">Fit</button>' +
                '</div>' +
                '<button type="button" class="token-modal-btn" data-act="copy" title="Copy the whole file">Copy</button>' +
                '<a class="token-modal-btn token-modal-save fv-download" data-act="download" title="Download">Download</a>' +
                '<button type="button" class="token-modal-btn" data-act="close">Close</button>' +
            '</div>' +
        '</div>';
    overlay.addEventListener('click', (e) => { if (e.target === overlay) closeFileViewer(); });
    overlay.querySelectorAll('[data-act="close"]').forEach(b => b.addEventListener('click', closeFileViewer));
    const stageCenter = () => { const s = fvStageSize(); return {x: s.w / 2, y: s.h / 2}; };
    overlay.querySelector('[data-act="zoom-in"]').addEventListener('click', () => { const c = stageCenter(); fvZoomAt(1.25, c.x, c.y); });
    overlay.querySelector('[data-act="zoom-out"]').addEventListener('click', () => { const c = stageCenter(); fvZoomAt(0.8, c.x, c.y); });
    overlay.querySelector('[data-act="zoom-fit"]').addEventListener('click', fvFit);
    overlay.querySelector('[data-act="zoom-toggle"]').addEventListener('click', () => { const c = stageCenter(); fvToggleZoom(c.x, c.y); });
    document.body.appendChild(overlay);
    fileViewerEl = overlay;
    return overlay;
}

function isFileViewerOpen() { return !!fileViewerEl && fileViewerEl.style.display === 'flex'; }
function fvMode() { return fileViewerEl ? fileViewerEl.dataset.mode : ''; }

// Common set-up for every mode: title, badge, meta line, Download link, empty body.
function prepFileViewer(mode, info) {
    const el = ensureFileViewer();
    el.dataset.mode = mode;
    el.querySelector('.fv-badge').textContent = info.badge || 'FILE';
    const nameEl = el.querySelector('.fv-name');
    nameEl.textContent = info.name;
    nameEl.title = info.name;
    el.querySelector('.fv-meta').textContent = info.meta || '';
    const dl = el.querySelector('[data-act="download"]');
    if (info.url) {
        dl.href = info.url;
        dl.download = info.name;
        dl.style.display = '';
    } else {
        dl.removeAttribute('href');
        dl.style.display = 'none';
    }
    el.querySelector('.fv-body').innerHTML = '';
    return el;
}

function showFileViewer() {
    const el = fileViewerEl;
    if (el.style.display !== 'flex') fvLastFocus = document.activeElement;
    el.style.display = 'flex';
    el.querySelector('.token-modal-close').focus();
}

function closeFileViewer() {
    if (!fileViewerEl) return;
    fileViewerEl.style.display = 'none';
    fileViewerEl.querySelector('.fv-body').innerHTML = '';   // free the DOM of big files and images
    fvImg.pointers.clear();
    fvImg.pinch = null;
    fvImg.nw = fvImg.nh = 0;
    if (fvLastFocus && fvLastFocus.focus && document.contains(fvLastFocus)) { try { fvLastFocus.focus(); } catch (e) {} }
    fvLastFocus = null;
}

// ---- text / code ----
function openFileViewer(file) {
    const el = prepFileViewer('text', {name: file.name, badge: fileBadge(file.name), meta: fileMetaText(file), url: file.url});
    // fresh Copy button each time, so a previous file's handler can't linger
    const oldCopy = el.querySelector('[data-act="copy"]');
    const copyBtn = oldCopy.cloneNode(true);
    oldCopy.replaceWith(copyBtn);
    copyBtn.textContent = 'Copy';
    copyBtn.disabled = file.truncated;
    copyBtn.title = file.truncated ? 'File too large to copy here. Use Download.' : 'Copy the whole file';
    copyBtn.addEventListener('click', async () => {
        flashButton(copyBtn, (await copyText(file.text)) ? 'Copied \u2713' : 'Copy failed');
    });
    const body = el.querySelector('.fv-body');
    body.appendChild(buildCodeView(file.lines, file.info.lang));
    if (file.truncated) {
        const note = document.createElement('div');
        note.className = 'file-card-note';
        note.textContent = `Only the first ${formatFileSize(TEXT_PREVIEW_LIMIT)} is shown. Use Download for the whole file.`;
        body.appendChild(note);
    }
    showFileViewer();
    body.scrollTop = 0;
}

// ---- files with no preview ----
function openGenericFileViewer(file) {
    const name = file.name || String(file.path || 'file').split(/[\\/]/).pop();
    const dot = name.lastIndexOf('.');
    const badge = (dot > 0 ? name.slice(dot + 1) : 'FILE').slice(0, 4).toUpperCase();
    const meta = [file.type && file.type !== 'application/octet-stream' ? file.type : '', file.size ? formatFileSize(file.size) : '']
        .filter(Boolean).join(' \u00B7 ');
    const el = prepFileViewer('other', {name, badge, meta, url: file.url});
    const box = document.createElement('div');
    box.className = 'fv-other';
    const big = document.createElement('span');
    big.className = 'file-card-icon';
    big.textContent = badge;
    const nm = document.createElement('div');
    nm.className = 'fv-other-name';
    nm.textContent = name;
    const note = document.createElement('div');
    note.className = 'fv-other-note';
    note.textContent = file.url
        ? 'There is no preview for this kind of file. Use Download to open it on your device.'
        : 'There is no preview for this kind of file, and its copy is not available to download from here.';
    box.append(big, nm, note);
    el.querySelector('.fv-body').appendChild(box);
    showFileViewer();
}

// ---- images ----
function fvImageName(info) {
    let name = (info.name || '').split(/[\\/]/).pop();
    if (/\.[A-Za-z0-9]{2,5}$/.test(name)) return name;
    let ext = '';
    const m = /^data:image\/([a-z0-9.+-]+)/i.exec(info.url || '');
    if (m) ext = m[1].replace('jpeg', 'jpg').replace('svg+xml', 'svg');
    else {
        const p = /\.([A-Za-z0-9]{2,5})(?:[?#]|$)/.exec(decodeURIComponent((info.url || '').split('?')[0]));
        if (p) ext = p[1].toLowerCase();
    }
    return (name || 'image') + (ext ? '.' + ext : '.png');
}

function fvStageSize() {
    const st = fileViewerEl && fileViewerEl.querySelector('.fv-stage');
    return st ? {w: st.clientWidth, h: st.clientHeight} : {w: 0, h: 0};
}

function fvApply() {
    const img = fileViewerEl && fileViewerEl.querySelector('.fv-img');
    if (!img || !fvImg.nw) return;
    img.style.transform = `translate(${fvImg.tx}px, ${fvImg.ty}px) scale(${fvImg.scale})`;
    fileViewerEl.querySelector('.fv-zoom-readout').textContent = Math.round(fvImg.scale * 100) + '%';
}

// keep the picture on screen: centred when smaller than the window, edge-bound when larger
function fvClamp() {
    const {w, h} = fvStageSize();
    const iw = fvImg.nw * fvImg.scale, ih = fvImg.nh * fvImg.scale;
    fvImg.tx = iw <= w ? (w - iw) / 2 : Math.min(0, Math.max(w - iw, fvImg.tx));
    fvImg.ty = ih <= h ? (h - ih) / 2 : Math.min(0, Math.max(h - ih, fvImg.ty));
}

function fvFit() {
    const {w, h} = fvStageSize();
    if (!fvImg.nw || !w || !h) return;
    fvImg.fit = Math.min(w / fvImg.nw, h / fvImg.nh, 1);
    fvImg.scale = fvImg.fit;
    fvImg.isFit = true;
    fvClamp();
    fvApply();
}

// Zoom by a factor, keeping the point (px, py) of the stage fixed under the cursor / fingers.
function fvZoomAt(factor, px, py) {
    if (!fvImg.nw) return;
    const s = fvImg.scale;
    const ns = Math.min(FV_MAX_SCALE, Math.max(fvImg.fit * FV_MIN_FACTOR, s * factor));
    if (ns === s) return;
    fvImg.tx = px - (px - fvImg.tx) * (ns / s);
    fvImg.ty = py - (py - fvImg.ty) * (ns / s);
    fvImg.scale = ns;
    fvImg.isFit = Math.abs(ns - fvImg.fit) < 0.001;
    fvClamp();
    fvApply();
}

// Fit <-> zoomed in (100%, or 2x fit when the picture is already shown at 100%)
function fvToggleZoom(px, py) {
    if (!fvImg.isFit) { fvFit(); return; }
    const target = fvImg.fit < 0.999 ? 1 : fvImg.fit * 2;
    fvZoomAt(target / fvImg.scale, px, py);
}

function fvBindStage(stage) {
    const rel = (e) => { const r = stage.getBoundingClientRect(); return {x: e.clientX - r.left, y: e.clientY - r.top}; };
    const pinchState = () => {
        const [a, b] = [...fvImg.pointers.values()];
        const r = stage.getBoundingClientRect();
        return {dist: Math.hypot(a.x - b.x, a.y - b.y) || 1, scale: fvImg.scale, tx: fvImg.tx, ty: fvImg.ty,
                cx: (a.x + b.x) / 2 - r.left, cy: (a.y + b.y) / 2 - r.top};
    };

    stage.addEventListener('wheel', (e) => {
        e.preventDefault();
        const p = rel(e);
        fvZoomAt(Math.exp(-e.deltaY * (e.ctrlKey ? 0.01 : 0.0015)), p.x, p.y);   // ctrl = trackpad pinch
    }, {passive: false});

    stage.addEventListener('pointerdown', (e) => {
        if (e.pointerType === 'mouse' && e.button !== 0) return;
        stage.setPointerCapture(e.pointerId);
        fvImg.pointers.set(e.pointerId, {x: e.clientX, y: e.clientY});
        if (fvImg.pointers.size === 1) { fvImg.downAt = {x: e.clientX, y: e.clientY}; fvImg.moved = false; }
        if (fvImg.pointers.size === 2) { fvImg.pinch = pinchState(); fvImg.moved = true; }
        stage.classList.add('dragging');
    });

    stage.addEventListener('pointermove', (e) => {
        const p = fvImg.pointers.get(e.pointerId);
        if (!p) return;
        if (fvImg.pointers.size === 2 && fvImg.pinch) {
            p.x = e.clientX; p.y = e.clientY;
            const [a, b] = [...fvImg.pointers.values()];
            const r = stage.getBoundingClientRect();
            const st = fvImg.pinch;
            const ns = Math.min(FV_MAX_SCALE, Math.max(fvImg.fit * FV_MIN_FACTOR, st.scale * (Math.hypot(a.x - b.x, a.y - b.y) / st.dist)));
            const cx = (a.x + b.x) / 2 - r.left, cy = (a.y + b.y) / 2 - r.top;
            fvImg.tx = cx - (st.cx - st.tx) * (ns / st.scale);
            fvImg.ty = cy - (st.cy - st.ty) * (ns / st.scale);
            fvImg.scale = ns;
            fvImg.isFit = Math.abs(ns - fvImg.fit) < 0.001;
            fvClamp(); fvApply();
            return;
        }
        fvImg.tx += e.clientX - p.x;
        fvImg.ty += e.clientY - p.y;
        p.x = e.clientX; p.y = e.clientY;
        if (fvImg.downAt && Math.hypot(e.clientX - fvImg.downAt.x, e.clientY - fvImg.downAt.y) > 6) fvImg.moved = true;
        fvClamp(); fvApply();
    });

    const release = (e) => {
        if (!fvImg.pointers.has(e.pointerId)) return;
        fvImg.pointers.delete(e.pointerId);
        if (fvImg.pointers.size < 2) fvImg.pinch = null;
        if (fvImg.pointers.size > 0) return;
        stage.classList.remove('dragging');
        if (e.type === 'pointerup' && !fvImg.moved) {            // a tap: two quick taps toggle the zoom
            const now = Date.now(), p = rel(e);
            if (now - fvImg.lastTap < 320 && Math.hypot(p.x - fvImg.lastTapX, p.y - fvImg.lastTapY) < 30) {
                fvImg.lastTap = 0;
                fvToggleZoom(p.x, p.y);
            } else {
                fvImg.lastTap = now; fvImg.lastTapX = p.x; fvImg.lastTapY = p.y;
            }
        }
    };
    stage.addEventListener('pointerup', release);
    stage.addEventListener('pointercancel', release);
}

function openImageViewer(info) {
    const url = info.url;
    if (!url) return;
    const name = fvImageName(info);
    const ext = (name.split('.').pop() || 'IMG').slice(0, 4).toUpperCase();
    const baseMeta = info.size ? formatFileSize(info.size) : '';
    const el = prepFileViewer('image', {name, badge: ext, meta: baseMeta || 'Loading\u2026', url});
    const body = el.querySelector('.fv-body');
    const stage = document.createElement('div');
    stage.className = 'fv-stage';
    const img = document.createElement('img');
    img.className = 'fv-img';
    img.alt = name;
    img.draggable = false;
    stage.appendChild(img);
    body.appendChild(stage);
    fvImg.pointers.clear(); fvImg.pinch = null; fvImg.nw = fvImg.nh = 0; fvImg.lastTap = 0;
    fvBindStage(stage);
    el.querySelector('.fv-zoom-readout').textContent = '\u2014';
    img.onload = () => {
        fvImg.nw = img.naturalWidth || 1;
        fvImg.nh = img.naturalHeight || 1;
        img.style.width = fvImg.nw + 'px';
        img.style.height = fvImg.nh + 'px';
        el.querySelector('.fv-meta').textContent = [`${fvImg.nw} \u00D7 ${fvImg.nh}`, baseMeta].filter(Boolean).join(' \u00B7 ');
        fvFit();
    };
    img.onerror = () => {
        body.innerHTML = '';
        const note = document.createElement('div');
        note.className = 'fv-other';
        note.innerHTML = '<div class="fv-other-note"></div>';
        note.firstChild.textContent = 'Could not load this image. You can still try Download.';
        body.appendChild(note);
        el.querySelector('.fv-meta').textContent = 'preview unavailable';
    };
    showFileViewer();       // show first, so the stage has a size when the image arrives
    img.src = url;
}

// Tapping any picture in the chat opens it in the viewer (stickers stay as they are).
chatContainer.addEventListener('click', (e) => {
    const img = e.target.closest ? e.target.closest('img') : null;
    if (!img || img.classList.contains('sticker-img') || !chatContainer.contains(img)) return;
    e.preventDefault();
    openImageViewer({url: img.currentSrc || img.src, name: img.getAttribute('alt') || ''});
});

document.addEventListener('keydown', (e) => {
    if (!isFileViewerOpen() || fvMode() !== 'image' || e.ctrlKey || e.metaKey || e.altKey) return;
    const {w, h} = fvStageSize();
    if (e.key === '+' || e.key === '=') { e.preventDefault(); fvZoomAt(1.25, w / 2, h / 2); }
    else if (e.key === '-' || e.key === '_') { e.preventDefault(); fvZoomAt(0.8, w / 2, h / 2); }
    else if (e.key === '0') { e.preventDefault(); fvFit(); }
    else if (e.key === '1') { e.preventDefault(); fvZoomAt(1 / fvImg.scale, w / 2, h / 2); }
});

window.addEventListener('resize', () => {
    if (!isFileViewerOpen() || fvMode() !== 'image' || !fvImg.nw) return;
    if (fvImg.isFit) fvFit(); else { fvClamp(); fvApply(); }
});

// ---- Fenced code blocks inside messages: highlighting + a Copy button ----
// ---- Code viewer (V8 N4): every code block in a reply gets Code / Preview tabs where a preview makes sense, Copy, Download and Expand ----
// HTML shows as a live page and SVG as a picture; everything else stays a code view, and every block can be downloaded. The page Lucy wrote
// NEVER runs inside Lucy's own page: HTML is posted to /api/preview and shown in an <iframe sandbox> (no same-origin, no popups, no top
// navigation) from a response that carries the same sandbox in its Content-Security-Policy. Nothing starts until you press Preview.
const CodeView = (() => {
    const EXT = {html: 'html', htm: 'html', xhtml: 'html', css: 'css', scss: 'scss', js: 'js', javascript: 'js', jsx: 'jsx', ts: 'ts', typescript: 'ts', tsx: 'tsx',
        json: 'json', jsonc: 'json', py: 'py', python: 'py', python3: 'py', md: 'md', markdown: 'md', txt: 'txt', text: 'txt', plaintext: 'txt', sh: 'sh', bash: 'sh',
        zsh: 'sh', shell: 'sh', ps1: 'ps1', powershell: 'ps1', pwsh: 'ps1', bat: 'bat', cmd: 'bat', batch: 'bat', dos: 'bat', c: 'c', h: 'h', cpp: 'cpp', 'c++': 'cpp',
        cs: 'cs', csharp: 'cs', java: 'java', kt: 'kt', kotlin: 'kt', rs: 'rs', rust: 'rs', go: 'go', php: 'php', rb: 'rb', ruby: 'rb', sql: 'sql', yaml: 'yaml',
        yml: 'yaml', toml: 'toml', ini: 'ini', xml: 'xml', svg: 'svg', csv: 'csv', lua: 'lua', swift: 'swift', r: 'r', vue: 'vue', diff: 'diff'};
    const MIME = {html: 'text/html', css: 'text/css', js: 'text/javascript', json: 'application/json', svg: 'image/svg+xml', md: 'text/markdown',
        xml: 'application/xml', csv: 'text/csv'};
    const SANDBOX = 'allow-scripts allow-forms allow-modals';          // deliberately NOT allow-same-origin, allow-popups or allow-top-navigation
    const URL_OK = /^\/preview\/[A-Za-z0-9_-]{16,64}$/;
    let current = null;                                                // the open large viewer, if any

    function detect(fence, text) {
        const f = String(fence || '').toLowerCase(), t = String(text || '').trim().slice(0, 400).toLowerCase();
        if (['html', 'htm', 'xhtml'].includes(f)) return 'html';
        if (f === 'svg') return 'svg';
        if (['', 'xml', 'text', 'plaintext', 'txt'].includes(f)) {
            if (t.startsWith('<!doctype html') || t.startsWith('<html')) return 'html';
            if (t.startsWith('<svg') || (t.startsWith('<?xml') && t.includes('<svg'))) return 'svg';
        }
        return 'code';
    }
    function slug(s) { return String(s || '').toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 40).replace(/-+$/g, ''); }
    function fileName(fence, text) {
        const kind = detect(fence, text);
        if (kind === 'html') {
            const m = String(text).match(/<title[^>]*>([^<]{1,120})<\/title>/i);
            return (slug(m && m[1]) || 'page') + '.html';
        }
        if (kind === 'svg') return 'image.svg';
        return 'code.' + (EXT[String(fence || '').toLowerCase()] || 'txt');
    }
    function download(text, fence) {
        const name = fileName(fence, text), ext = name.slice(name.lastIndexOf('.') + 1);
        const url = URL.createObjectURL(new Blob([text], {type: (MIME[ext] || 'text/plain') + ';charset=utf-8'}));
        const a = document.createElement('a');
        a.href = url;
        a.download = name;
        a.rel = 'noopener';
        a.style.display = 'none';
        document.body.appendChild(a);
        a.click();
        a.remove();
        setTimeout(() => URL.revokeObjectURL(url), 10000);
        return name;
    }
    async function previewUrl(html) {
        let r;
        try {
            r = await fetch('/api/preview', {method: 'POST', headers: authHeaders({'Content-Type': 'application/json'}), body: JSON.stringify({html})});
        } catch (e) { throw new Error('Lucy could not be reached, so there is no preview.'); }
        let j = null;
        try { j = await r.json(); } catch (e) { j = null; }
        if (!r.ok) throw new Error((j && typeof j.detail === 'string' && j.detail) || `The preview could not be prepared (HTTP ${r.status}).`);
        if (!j || typeof j.url !== 'string' || !URL_OK.test(j.url)) throw new Error('Lucy answered with an address that is not a preview, so it was not opened.');
        return j.url;
    }
    async function fillPreview(pane, text, kind) {
        pane.textContent = '';
        if (kind === 'svg') {
            const url = URL.createObjectURL(new Blob([text], {type: 'image/svg+xml'}));
            const img = document.createElement('img');                  // an <img> never runs scripts, even inside an SVG
            img.className = 'code-preview-img';
            img.alt = 'Preview of the SVG';
            img.onload = () => URL.revokeObjectURL(url);
            img.onerror = () => { pane.textContent = 'This SVG could not be drawn.'; };
            img.src = url;
            pane.appendChild(img);
            return;
        }
        pane.textContent = 'Preparing the preview...';
        let url;
        try { url = await previewUrl(text); } catch (e) { pane.textContent = e.message; return; }
        pane.textContent = '';
        const frame = document.createElement('iframe');
        frame.className = 'code-preview-frame';
        frame.setAttribute('sandbox', SANDBOX);                         // set before the address, so the page never starts unsandboxed
        frame.setAttribute('referrerpolicy', 'no-referrer');
        frame.setAttribute('allow', '');
        frame.title = 'Preview of the generated page';
        pane.appendChild(frame);
        frame.src = url;
        const note = document.createElement('div');
        note.className = 'code-preview-note';
        note.textContent = 'Runs in a sandbox: it can not reach Lucy or your files, and it can not send data out.';
        pane.appendChild(note);
    }
    function closeViewer() {
        if (!current) return;
        const {overlay, opener, onKey} = current;
        document.removeEventListener('keydown', onKey, true);
        overlay.remove();
        current = null;
        if (opener && opener.focus) opener.focus();
    }
    function open(text, fence, opener, view) {
        closeViewer();
        const kind = detect(fence, text), name = fileName(fence, text);
        const overlay = document.createElement('div');
        overlay.className = 'code-viewer-overlay';
        const dlg = document.createElement('div');
        dlg.className = 'code-viewer';
        dlg.setAttribute('role', 'dialog');
        dlg.setAttribute('aria-modal', 'true');
        dlg.setAttribute('aria-label', 'Code viewer: ' + name);
        const head = document.createElement('div');
        head.className = 'code-viewer-head';
        const title = document.createElement('span');
        title.className = 'code-viewer-title';
        title.textContent = name;
        title.title = name;
        head.appendChild(title);
        const body = document.createElement('div');
        body.className = 'code-viewer-body';
        const pre = document.createElement('pre');
        pre.className = 'code-viewer-code';
        const code = document.createElement('code');
        code.className = 'hljs';
        code.innerHTML = highlightCode(text, CODE_FENCE_ALIASES[String(fence || '').toLowerCase()] || String(fence || '').toLowerCase());
        pre.appendChild(code);
        const pane = document.createElement('div');
        pane.className = 'code-preview code-viewer-preview';
        pane.hidden = true;
        body.append(pre, pane);
        const tabCode = document.createElement('button'), tabPrev = document.createElement('button');
        const show = v => {
            const prev = v === 'preview' && kind !== 'code';
            pre.hidden = prev;
            pane.hidden = !prev;
            tabCode.setAttribute('aria-pressed', String(!prev));
            tabPrev.setAttribute('aria-pressed', String(prev));
            if (prev && !pane.dataset.ready) { pane.dataset.ready = '1'; fillPreview(pane, text, kind); }
        };
        if (kind !== 'code') {
            const tabs = document.createElement('div');
            tabs.className = 'code-tabs';
            tabs.setAttribute('role', 'group');
            tabs.setAttribute('aria-label', 'View');
            [[tabCode, 'Code', 'code'], [tabPrev, 'Preview', 'preview']].forEach(([b, label, v]) => {
                b.type = 'button'; b.className = 'fc-btn code-tab'; b.textContent = label; b.addEventListener('click', () => show(v)); tabs.appendChild(b);
            });
            head.appendChild(tabs);
        }
        const dl = document.createElement('button');
        dl.type = 'button'; dl.className = 'fc-btn'; dl.textContent = 'Download';
        dl.addEventListener('click', () => { download(text, fence); flashButton(dl, 'Saved \u2713'); });
        const x = document.createElement('button');
        x.type = 'button'; x.className = 'fc-btn code-viewer-close'; x.textContent = '\u00d7'; x.setAttribute('aria-label', 'Close the viewer'); x.title = 'Close (Esc)';
        x.addEventListener('click', closeViewer);
        head.append(dl, x);
        dlg.append(head, body);
        overlay.appendChild(dlg);
        overlay.addEventListener('mousedown', e => { if (e.target === overlay) closeViewer(); });
        const onKey = e => {
            if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); closeViewer(); return; }
            if (e.key !== 'Tab') return;
            const f = Array.from(dlg.querySelectorAll('button')).filter(b => !b.disabled && b.offsetParent !== null || b === x);
            if (!f.length) return;
            const first = f[0], last = f[f.length - 1];
            if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
            else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
            else if (!dlg.contains(document.activeElement)) { e.preventDefault(); first.focus(); }
        };
        document.addEventListener('keydown', onKey, true);
        document.body.appendChild(overlay);
        current = {overlay, opener, onKey};
        show(view === 'preview' && kind !== 'code' ? 'preview' : 'code');
        x.focus();
    }
    return {detect, fileName, download, fillPreview, open, close: closeViewer, isOpen: () => !!current};
})();

// V9 I: live drawing. She writes SVG in a ```canvas block and each complete shape is drawn as it arrives.
// Nothing of her text is ever parsed as HTML: the tags are read here and only the listed elements and attributes
// are built. The widget is kept on the bubble, so the re-renders while she writes move it instead of rebuilding it.
const LucyDrawing = (function () {
    const NS = 'http://www.w3.org/2000/svg';
    const SHAPES = new Set(['g', 'path', 'rect', 'circle', 'ellipse', 'line', 'polyline', 'polygon', 'text', 'tspan',
                            'defs', 'linearGradient', 'radialGradient', 'stop']);
    const ATTRS = new Set(['d', 'x', 'y', 'x1', 'y1', 'x2', 'y2', 'cx', 'cy', 'r', 'rx', 'ry', 'width', 'height',
        'points', 'fill', 'stroke', 'stroke-width', 'stroke-linecap', 'stroke-linejoin', 'stroke-dasharray', 'opacity',
        'fill-opacity', 'stroke-opacity', 'fill-rule', 'transform', 'offset', 'stop-color', 'stop-opacity', 'id',
        'gradientUnits', 'gradientTransform', 'font-size', 'font-family', 'font-weight', 'text-anchor', 'dx', 'dy']);
    const MAX_SHAPES = 800;
    const TOKEN = /<!--[\s\S]*?-->|<!--|<(\/?)([A-Za-z][\w-]*)((?:\s+[\w:-]+\s*=\s*(?:"[^"]*"|'[^']*'))*)\s*(\/?)>/g;
    let serial = 0;

    const plain = s => s.replace(/&(lt|gt|quot|apos|#39|amp);/g,
        (m, e) => ({lt: '<', gt: '>', quot: '"', apos: "'", '#39': "'", amp: '&'})[e]);

    function safeValue(name, value, prefix) {
        // backslashes could spell url( in CSS escapes; url() may only point inside this drawing
        if (value.includes('\\') || value.length > (name === 'd' || name === 'points' ? 20000 : 200)) return null;
        if (name === 'id') return /^[\w-]{1,40}$/.test(value) ? prefix + value : null;
        if (/url\s*\(/i.test(value)) {
            const m = value.match(/^url\(#([\w-]{1,40})\)$/);
            return m ? `url(#${prefix}${m[1]})` : null;
        }
        return value;
    }

    function create(live) {
        const node = document.createElement('div');
        node.className = 'lucy-drawing';
        const head = document.createElement('div');
        head.className = 'lucy-drawing-head';
        const info = document.createElement('span');
        info.className = 'lucy-drawing-info';
        const svg = document.createElementNS(NS, 'svg');
        const state = {node, svg, info, head, live, shapes: 0, at: 0, seen: '', stack: [], started: 0,
                       prefix: `ld${++serial}-`};
        const button = (label, act) => {
            const b = document.createElement('button');
            b.type = 'button';
            b.textContent = label;
            b.onclick = act;
            head.appendChild(b);
            return b;
        };
        head.appendChild(info);
        const fold = button('Hide', () => {
            fold.textContent = node.classList.toggle('folded') ? 'Show' : 'Hide';
        });
        button('Replay', () => {
            const all = [...svg.querySelectorAll('*')].filter(el => !el.closest('defs'));
            all.forEach((el, i) => appear(el, i * Math.min(80, 4000 / all.length)));
        });
        button('SVG', () => save(new Blob([source(state)], {type: 'image/svg+xml'}), 'drawing.svg'));
        button('PNG', () => png(state));
        svg.setAttribute('viewBox', '0 0 400 300');
        svg.setAttribute('role', 'img');
        svg.setAttribute('aria-label', 'Her drawing');
        node.append(head, svg);
        return state;
    }

    function appear(el, delay) {
        if (!el.animate || window.matchMedia('(prefers-reduced-motion: reduce)').matches) return;
        el.animate([{opacity: 0, offset: 0}], {duration: 350, delay, fill: 'backwards'});
    }

    function update(state, text) {
        if (!text.startsWith(state.seen)) {           // not a continuation: start again
            while (state.svg.firstChild) state.svg.firstChild.remove();
            Object.assign(state, {shapes: 0, at: 0, stack: []});
        }
        state.seen = text;
        const added = [];
        TOKEN.lastIndex = state.at;
        let m;
        while ((m = TOKEN.exec(text))) {
            if (m[0] === '<!--') break;               // a comment still being written
            const [, closing, name, rawAttrs, selfClosing] = m;
            state.at = TOKEN.lastIndex;
            if (!name) continue;
            const top = state.stack.length ? state.stack[state.stack.length - 1] : null;
            if (closing) {
                if (top && top.name === name) {
                    if (top.el && (name === 'text' || name === 'tspan') && !top.el.firstElementChild)
                        top.el.textContent = plain(text.slice(top.from, m.index)).trim().slice(0, 200);
                    state.stack.pop();
                }
                continue;
            }
            const attrs = {};
            for (const a of rawAttrs.matchAll(/([\w:-]+)\s*=\s*(?:"([^"]*)"|'([^']*)')/g))
                attrs[a[1]] = plain(a[2] ?? a[3]);
            let el = null;
            if (name === 'svg') {
                if (/^\s*-?[\d.]+(\s+|\s*,\s*)-?[\d.]+(\s+|\s*,\s*)[\d.]+(\s+|\s*,\s*)[\d.]+\s*$/.test(attrs.viewBox || ''))
                    state.svg.setAttribute('viewBox', attrs.viewBox);
                el = state.svg;
            } else if (SHAPES.has(name) && state.shapes < MAX_SHAPES && (!top || top.el)) {
                el = document.createElementNS(NS, name);
                for (const key of Object.keys(attrs)) {
                    if (!ATTRS.has(key)) continue;
                    const value = safeValue(key, attrs[key], state.prefix);
                    if (value !== null) el.setAttribute(key, value);
                }
                (top ? top.el : state.svg).appendChild(el);
                state.shapes++;
                if (!['g', 'defs', 'linearGradient', 'radialGradient', 'stop', 'tspan'].includes(name)) added.push(el);
            }
            // a tag that is not allowed keeps its place in the stack with no element: its children are dropped too
            if (!selfClosing) state.stack.push({name, el, from: state.at});
        }
        added.forEach((el, i) => appear(el, i * Math.min(60, 3000 / added.length)));
        if (added.length && !state.started) state.started = performance.now();
        const count = state.svg.querySelectorAll('path,rect,circle,ellipse,line,polyline,polygon,text').length;
        // how long she took, when you watched it being drawn: also how the two models compare
        if (added.length && state.live) state.took = (performance.now() - state.started) / 1000;
        state.info.textContent = `${count} shape${count === 1 ? '' : 's'}` +
            (state.took >= 1 ? ` in ${Math.round(state.took)} s` : '');
    }

    function source(state) {
        const copy = state.svg.cloneNode(true);
        const box = copy.getAttribute('viewBox').split(/[\s,]+/).map(Number);
        copy.setAttribute('xmlns', NS);
        copy.setAttribute('width', box[2]);
        copy.setAttribute('height', box[3]);
        return new XMLSerializer().serializeToString(copy);
    }

    function save(blob, name) {
        const url = URL.createObjectURL(blob);
        const a = document.createElement('a');
        a.href = url;
        a.download = name;
        document.body.appendChild(a);
        a.click();
        a.remove();
        setTimeout(() => URL.revokeObjectURL(url), 10000);
    }

    function png(state) {
        const img = new Image();
        img.onload = () => {
            const scale = Math.min(4096 / Math.max(img.width, img.height), Math.max(1, 1600 / img.width));
            const canvas = document.createElement('canvas');
            canvas.width = Math.round(img.width * scale);
            canvas.height = Math.round(img.height * scale);
            canvas.getContext('2d').drawImage(img, 0, 0, canvas.width, canvas.height);
            canvas.toBlob(blob => blob && save(blob, 'drawing.png'), 'image/png');
        };
        img.src = 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(source(state));
    }

    function upgrade(root, live) {
        const blocks = root.querySelectorAll('pre > code.language-canvas');
        if (!blocks.length) return;
        const kept = root._lucyDrawings || (root._lucyDrawings = []);
        blocks.forEach((code, i) => {
            const state = kept[i] || (kept[i] = create(!!live));
            update(state, code.textContent);
            code.parentElement.replaceWith(state.node);
        });
    }
    return {upgrade};
})();

function enhanceCodeBlocks(root) {
    if (!root || !root.querySelectorAll) return;
    LucyDrawing.upgrade(root);                    // V9 I: ```canvas blocks are pictures, not code
    root.querySelectorAll('pre > code').forEach(codeEl => {
        const pre = codeEl.parentElement;
        if (pre.closest('.code-block')) return;
        const m = (codeEl.className || '').match(/language-([\w+#.-]+)/);
        const fence = m ? m[1].toLowerCase() : '';
        const lang = CODE_FENCE_ALIASES[fence] || fence;
        const text = codeEl.textContent;
        const kind = CodeView.detect(fence, text);

        const block = document.createElement('div');
        block.className = 'code-block';
        const head = document.createElement('div');
        head.className = 'code-block-head';
        const label = document.createElement('span');
        label.className = 'code-block-lang';
        label.textContent = fence || 'code';
        head.appendChild(label);

        const pane = document.createElement('div');
        pane.className = 'code-preview';
        pane.hidden = true;
        const tabCode = document.createElement('button'), tabPrev = document.createElement('button');
        let view = 'code';
        const show = v => {
            view = (v === 'preview' && kind !== 'code') ? 'preview' : 'code';
            pre.hidden = view === 'preview';
            pane.hidden = view !== 'preview';
            tabCode.setAttribute('aria-pressed', String(view === 'code'));
            tabPrev.setAttribute('aria-pressed', String(view === 'preview'));
            if (view === 'preview' && !pane.dataset.ready) { pane.dataset.ready = '1'; CodeView.fillPreview(pane, text, kind); }
        };
        if (kind !== 'code') {                                   // a page or a picture: Code | Preview
            const tabs = document.createElement('div');
            tabs.className = 'code-tabs';
            tabs.setAttribute('role', 'group');
            tabs.setAttribute('aria-label', 'View');
            [[tabCode, 'Code', 'code'], [tabPrev, 'Preview', 'preview']].forEach(([b, name, v]) => {
                b.type = 'button';
                b.className = 'fc-btn code-tab';
                b.textContent = name;
                b.addEventListener('click', () => show(v));
                tabs.appendChild(b);
            });
            head.appendChild(tabs);
            tabCode.setAttribute('aria-pressed', 'true');
            tabPrev.setAttribute('aria-pressed', 'false');
        }

        const actions = document.createElement('div');
        actions.className = 'code-actions';
        const copy = document.createElement('button');
        copy.type = 'button';
        copy.className = 'fc-btn';
        copy.textContent = 'Copy';
        copy.title = 'Copy this code';
        copy.addEventListener('click', async () => {
            flashButton(copy, (await copyText(text)) ? 'Copied \u2713' : 'Copy failed');
        });
        const dl = document.createElement('button');
        dl.type = 'button';
        dl.className = 'fc-btn';
        dl.textContent = 'Download';
        dl.title = 'Save this code as a file';
        dl.addEventListener('click', () => { CodeView.download(text, fence); flashButton(dl, 'Saved \u2713'); });
        const big = document.createElement('button');
        big.type = 'button';
        big.className = 'fc-btn';
        big.textContent = 'Expand';
        big.title = 'Open a large viewer';
        big.addEventListener('click', () => CodeView.open(text, fence, big, view));
        actions.append(copy, dl, big);
        head.appendChild(actions);

        pre.parentNode.insertBefore(block, pre);
        block.appendChild(head);
        block.appendChild(pre);
        block.appendChild(pane);
        codeEl.innerHTML = highlightCode(text, lang);
        codeEl.classList.add('hljs');
    });
}

// Cards live in the message's file group (outside the markdown bubble), so they are not
// wiped when the bubble is re-rendered as more text streams in.
function getFileGroup(bubble) {
    const wrapper = bubble.parentElement;
    let group = wrapper.querySelector(':scope > .file-group');
    if (!group) {
        group = document.createElement('div');
        group.className = 'file-group';
        group.style.display = 'flex';
        group.style.flexWrap = 'wrap';
        group.style.gap = '8px';
        group.style.maxWidth = '75%';
        group.style.marginTop = '4px';
        wrapper.appendChild(group);
    }
    group.style.flexBasis = '100%';   // a card gets its own line under the text
    return group;
}

// ---- Emoji & sticker picker ----
const EMOJI_GROUPS = [
    {label: 'Smileys', items: '😀 😃 😄 😁 😆 😅 😂 🤣 🙂 😉 😊 😇 🥰 😍 🤩 😘 😋 😛 😜 🤪 🤔 🤨 😐 😑 😶 🙄 😏 😴 😌 😎 🤓 🥳 😭 😢 😤 😠 😡 🥺 😱 😳 🤯 🥵 🥶 😬 🤗 🫡 😮'.split(' ')},
    {label: 'Gestures', items: '👍 👎 👏 🙌 🙏 🤝 👋 ✌️ 🤞 👌 🤙 💪 👀 🫶 🤌 ☝️ 👆 👇 👈 👉'.split(' ')},
    {label: 'Hearts & symbols', items: '❤️ 🧡 💛 💚 💙 💜 🖤 🤍 💔 💖 💯 ✨ ⭐ 🔥 💥 💤 💢 ✅ ❌ ❓ ❗ ⚡'.split(' ')},
    {label: 'Fun', items: '🎉 🎊 🎁 🎮 🎧 🎵 ☕ 🍕 🍔 🍜 🍰 🍺 🌸 🌙 ☀️ 🌈 🐶 🐱 🚀 💡 📌 🔧 💻 📱'.split(' ')},
];

const pickerBtn = document.getElementById('pickerBtn');
const pickerPop = document.getElementById('pickerPop');
const pickerEmoji = document.getElementById('pickerEmoji');
const pickerStickers = document.getElementById('pickerStickers');
let pickerTab = 'emoji';
let stickerNames = null;     // null until the list has been loaded once
let stickerBusy = false;

function pickerIsOpen() { return !pickerPop.hidden; }

function openPicker() {
    pickerPop.hidden = false;
    pickerBtn.classList.add('active');
    pickerBtn.setAttribute('aria-expanded', 'true');
    if (pickerTab === 'stickers') loadStickers();
}

function closePicker() {
    pickerPop.hidden = true;
    pickerBtn.classList.remove('active');
    pickerBtn.setAttribute('aria-expanded', 'false');
}

function setPickerTab(tab) {
    pickerTab = tab;
    pickerPop.querySelectorAll('.picker-tab').forEach(t => {
        const on = t.dataset.tab === tab;
        t.classList.toggle('active', on);
        t.setAttribute('aria-selected', on ? 'true' : 'false');
    });
    pickerEmoji.hidden = tab !== 'emoji';
    pickerStickers.hidden = tab !== 'stickers';
    if (tab === 'stickers') loadStickers();   // re-read the folder so new files show up
}

// ---- Emoji: click inserts at the cursor (the picker stays open for several) ----
function renderEmojiGrid() {
    pickerEmoji.innerHTML = '';
    EMOJI_GROUPS.forEach(group => {
        const heading = document.createElement('div');
        heading.className = 'picker-group';
        heading.textContent = group.label;
        pickerEmoji.appendChild(heading);
        const grid = document.createElement('div');
        grid.className = 'emoji-grid';
        group.items.forEach(ch => {
            const b = document.createElement('button');
            b.type = 'button';
            b.className = 'emoji-cell';
            b.textContent = ch;
            b.addEventListener('click', () => insertEmoji(ch));
            grid.appendChild(b);
        });
        pickerEmoji.appendChild(grid);
    });
}

function insertEmoji(ch) {
    const el = messageInput;
    const start = el.selectionStart != null ? el.selectionStart : el.value.length;
    const end = el.selectionEnd != null ? el.selectionEnd : start;
    el.value = el.value.slice(0, start) + ch + el.value.slice(end);
    const pos = start + ch.length;
    el.setSelectionRange(pos, pos);
    el.focus();
    el.dispatchEvent(new Event('input'));   // updates the Send/Queue/Stop button
}

// ---- Stickers: only the PNGs in assets/stickers/User, a click sends one immediately ----
async function loadStickers() {
    if (stickerNames === null) pickerStickers.innerHTML = '<div class="picker-empty">Loading…</div>';
    try {
        const resp = await fetch('/api/stickers', {headers: authHeaders()});
        if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
        const data = await resp.json();
        stickerNames = (data.stickers || []).map(s => s.name);
    } catch (e) {
        if (stickerNames === null) {
            pickerStickers.innerHTML = '<div class="picker-empty">Could not load stickers.<small>Is the /api/stickers route added to api.py?</small></div>';
        }
        return;
    }
    renderStickerGrid();
}

function renderStickerGrid() {
    pickerStickers.innerHTML = '';
    if (!stickerNames || stickerNames.length === 0) {
        pickerStickers.innerHTML = '<div class="picker-empty">No stickers found.<small>Put PNG files in assets/stickers/User</small></div>';
        return;
    }
    const grid = document.createElement('div');
    grid.className = 'sticker-grid';
    stickerNames.forEach(name => {
        const b = document.createElement('button');
        b.type = 'button';
        b.className = 'sticker-cell';
        b.title = name;
        const img = document.createElement('img');
        img.src = stickerUrl(name);
        img.alt = name;
        img.loading = 'lazy';
        img.draggable = false;
        b.appendChild(img);
        b.addEventListener('click', () => sendSticker(name));
        grid.appendChild(b);
    });
    pickerStickers.appendChild(grid);
}

async function sendSticker(name) {
    if (stickerBusy) return;
    stickerBusy = true;
    try {
        const resp = await fetch(stickerUrl(name));
        if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
        const blob = await resp.blob();
        const file = new File([blob], `sticker_${name}`, {type: 'image/png'});
        closePicker();
        const token = `[sticker: ${name}]`;
        if (isStreaming) {
            enqueueMessage(token, [file]);          // Lucy is still replying: send it right after
        } else {
            // not awaited to the end: sendMessage resolves only when the whole reply is done
            const sending = sendMessage({message: token, files: [file], sessionId: currentSessionId});
            await Promise.race([sending, new Promise(r => setTimeout(r, 300))]);
        }
    } catch (e) {
        console.error('Failed to send sticker:', e);
        alert('Could not send the sticker.');
    } finally {
        stickerBusy = false;
    }
}

pickerBtn.addEventListener('click', () => { pickerIsOpen() ? closePicker() : openPicker(); });
pickerPop.querySelectorAll('.picker-tab').forEach(t => t.addEventListener('click', () => setPickerTab(t.dataset.tab)));
// keep the text cursor in the message box while clicking inside the picker
pickerPop.addEventListener('mousedown', (e) => e.preventDefault());
document.addEventListener('mousedown', (e) => {
    if (pickerIsOpen() && !pickerPop.contains(e.target) && !pickerBtn.contains(e.target)) closePicker();
});
renderEmojiGrid();

applyTheme(getSavedTheme());
LogoFx.init();
renderThemeTiles();
loadThemeFromLucy();

// ---- Init ----
const greetingTime = document.getElementById('greetingTime');
if (greetingTime) {
    greetingTime.textContent = formatTime(localNow()) || '';
}
// V9 P: a clicked Windows notification opens its chat (the desktop app calls this, or passes ?chat= to a new window)
window.lucyOpenChat = async (id) => {
    await loadSessions();
    if (sessions[id]) switchSession(id);
};
const wantedChat = new URLSearchParams(location.search).get('chat');
if (wantedChat) {
    history.replaceState(null, '', location.pathname);
    window.lucyOpenChat(wantedChat);
} else {
    loadSessions();
}
loadVoiceStatus();
pollStatus();                                         // the header status line (server + chat model)
bindAutosave();

// Enter sends (or queues while a reply is running); Shift+Enter inserts a new line.
// Ignored while an IME (Japanese/Chinese/Korean input) is composing, where Enter confirms the text.
messageInput.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && !e.shiftKey && !e.isComposing && e.keyCode !== 229) {
        e.preventDefault();
        sendMessage();
    }
});

// The message box is a textarea that grows with its content (up to its CSS max-height, then scrolls).
function autosizeInput() {
    messageInput.style.height = 'auto';
    const borders = messageInput.offsetHeight - messageInput.clientHeight;
    messageInput.style.height = (messageInput.scrollHeight + borders) + 'px';
}
messageInput.addEventListener('input', () => {
    autosizeInput();
    updateSendButton();
});

// On narrow phones there is only room for a short placeholder (a textarea would clip the long one mid-word).
const narrowScreen = window.matchMedia('(max-width: 480px)');
function updatePlaceholder() {
    messageInput.placeholder = narrowScreen.matches ? 'Message...' : 'Type a message...';
}
updatePlaceholder();
narrowScreen.addEventListener('change', updatePlaceholder);

document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') {
        if (isFileViewerOpen()) {
            closeFileViewer();
        } else if (pickerIsOpen()) {
            closePicker();
        } else if (settingsOverlay.style.display === 'flex') {
            closeSettings();
        } else if (isStreaming) {
            stopGeneration();
        }
    }
});


// ---- Neon UI helpers: empty-state hero, quick actions, session menu, Recent Sessions fold ----
function closeSessionMenus() {
    document.querySelectorAll('.history-item.menu-open').forEach(i => i.classList.remove('menu-open'));
}

function toggleSessionMenu(ev) {
    ev.stopPropagation();
    const item = ev.currentTarget.closest('.history-item');
    const wasOpen = item.classList.contains('menu-open');
    closeSessionMenus();
    if (!wasOpen) item.classList.add('menu-open');
}

document.addEventListener('click', closeSessionMenus);
document.addEventListener('keydown', (e) => { if (e.key === 'Escape') closeSessionMenus(); });

(function neonUi() {
    // The hero (logo + quick actions) shows whenever the open session has no messages.
    const stage = document.getElementById('chatStage');
    if (stage) {
        const syncEmpty = () => stage.classList.toggle(
            'is-empty', !chatContainer.querySelector('.message-row, .thinking-indicator'));
        new MutationObserver(syncEmpty).observe(chatContainer, {childList: true});
        syncEmpty();
    }

    // Quick actions only start a message: they fill the box and focus it, nothing is sent.
    document.querySelectorAll('.quick-chip').forEach(btn => {
        btn.addEventListener('click', () => {
            messageInput.value = btn.dataset.prompt || '';
            messageInput.dispatchEvent(new Event('input'));
            messageInput.focus();
            messageInput.setSelectionRange(messageInput.value.length, messageInput.value.length);
        });
    });

    // Recent Sessions folds the list away.
    const recentToggle = document.getElementById('recentToggle');
    if (recentToggle) {
        recentToggle.addEventListener('click', () => {
            const open = recentToggle.getAttribute('aria-expanded') !== 'true';
            recentToggle.setAttribute('aria-expanded', String(open));
            if (!chatSearchActive()) chatHistoryEl.hidden = !open;
        });
    }
    initChatSearch();
})();

// ---- V4: Lucy Avatar modal -----------------------------------------------------------------------------------
// The Video button opens it: lucy_avatar starts (Lucy's server), voice mode switches on, the model shows in an
// iframe at /avatar/ and her mouth follows her voice. Closing it (X, Esc, outside) stops the avatar AND voice mode.
var _avatarOpen = false, _avatarReadyTimer = 0;   // var: read by early code (no TDZ)
function avatarIsOpen() { return _avatarOpen; }

function setAvatarStatus(text, isError) {
    const el = document.getElementById('avatarStatus');
    if (!el) return;
    el.textContent = text || '';
    el.classList.toggle('error', !!isError);
}

// V6 D0: when each step of opening Video happened (epoch ms); sent to Lucy with the renderer's own marks once she is
// on screen (runtime/logs/avatar_timeline.jsonl, `.\\lucy.ps1 avatar timeline`).
let _avatarMarks = {};
function avatarMark(name) { if (!(name in _avatarMarks)) _avatarMarks[name] = Date.now(); }

async function openAvatar() {
    if (_avatarOpen) return;
    _avatarOpen = true;
    avatarChatLoad().then(followAvatar);
    _avatarMarks = {};
    avatarMark('click');
    // V6 D1: her default look, fetched while the avatar starts, is handed to the renderer before her first frame
    const lookP = fetch('/api/avatar/look-preload', {headers: authHeaders()})
        .then(r => (r.ok ? r.json() : null)).catch(() => null);
    const modal = document.getElementById('avatarModal');
    const btn = document.getElementById('modeVideo');
    modal.style.display = 'flex';
    if (btn) btn.setAttribute('aria-pressed', 'true');
    if (_avatarMobile()) _setPanel('avatarChat', false);      // V5 C: on a phone the avatar first fills the screen
    setAvatarStatus('Starting Lucy Avatar...');
    try { _getAudioContext(); } catch (e) { /* no Web Audio: no lip sync, she still shows */ }
    const voiceOn = (voiceToggle && voiceToggle.checked) ? Promise.resolve() : toggleVoice(true);
    let res;
    try {
        const r = await fetch('/api/avatar/start', {method: 'POST', headers: authHeaders()});
        res = await r.json().catch(() => ({}));
        if (!r.ok) throw new Error(res.detail || r.statusText);
    } catch (e) {
        res = {running: false, error: e.message};
    }
    if (!_avatarOpen) return;                                 // closed while starting
    if (!res.running) {
        setAvatarStatus(res.error || 'Lucy Avatar did not start.', true);
        return;
    }
    avatarMark('bridge_up');
    setAvatarStatus('Loading her model...');
    const look = await Promise.race([lookP, new Promise(r => setTimeout(() => r(null), 2000))]);
    const hasLook = !!(look && look.name);
    const frame = document.getElementById('avatarFrame');
    frame.addEventListener('load', () => {
        const api = frame.contentWindow && frame.contentWindow.lucyAvatar;
        if (hasLook && api && typeof api.preload === 'function') { api.preload(look); avatarMark('look_sent'); }
    }, {once: true});
    frame.src = avatarPageUrl(hasLook);
    avatarMark('page_set');
    clearInterval(_avatarReadyTimer);
    _avatarReadyTimer = setInterval(() => {
        const f = document.getElementById('avatarFrame');
        const api = f && f.contentWindow && f.contentWindow.lucyAvatar;
        if (api && api.ready && api.ready()) {
            avatarMark('ready');
            setAvatarStatus(''); clearInterval(_avatarReadyTimer); avatarHookFrame(); loadAvatarIdle(); loadAvatarModels();
            // the renderer already wears the look (preload): only store it, no visible change (an older renderer
            // build does not report it: then the look goes on the normal way)
            const worn = typeof api.status === 'function' ? (api.status() || {}).look : null;
            avatarWearDefault(hasLook && worn === look.name).then(avatarRestorePanels);
            avatarSendTimeline(api);
        }
    }, 400);
    if (!_mouthRaf) _mouthRaf = requestAnimationFrame(_mouthLoop);
    await voiceOn;
}

// ---- V4 phase 2: her face follows the reply ---------------------------------------------------------------
// Tags in the reply arrive as {avatar_act} events right before the audio of the words they belong to. They wait
// here until that audio is scheduled, then fire at the moment it starts playing. Without audio (voice off, TTS
// down) they fire after a short wait anyway.
var _pendingActs = [], _actFallback = 0, _avatarThinking = false;
function sendAvatarAct(act) {
    if (!avatarIsOpen() || !act) return;
    fetch('/api/avatar/act', {method: 'POST', headers: authHeaders({'Content-Type': 'application/json'}),
                              body: JSON.stringify(act)}).catch(() => {});
}

function queueAvatarAct(act) {
    if (!avatarIsOpen()) return;
    _pendingActs.push(act);
    clearTimeout(_actFallback);
    _actFallback = setTimeout(() => avatarAudioAt(0), 2500);
}

function avatarAudioAt(delayMs) {
    if (_avatarThinking && avatarIsOpen()) {                 // her first words: the thinking face ends
        _avatarThinking = false;
        if (!_pendingActs.length) setTimeout(() => sendAvatarAct({emotion: 'neutral', seconds: 0}), delayMs);
    }
    if (!_pendingActs.length) return;
    clearTimeout(_actFallback);
    const acts = _pendingActs;
    _pendingActs = [];
    setTimeout(() => acts.forEach(sendAvatarAct), delayMs);
}

function avatarOnSending(sending) {
    if (!avatarIsOpen()) return;
    if (sending) {
        _avatarThinking = true;
        sendAvatarAct({emotion: 'thinking', seconds: 20, intensity: 0.7});
    } else {
        // The text is done, but her last words may still be on their way (audio is fetched and queued after the
        // text). Pending face actions keep waiting for that audio (or the fallback timer); the thinking face ends
        // with her first sound, or here if no sound comes at all.
        setTimeout(() => {
            if (_avatarThinking && !_pcmSources.length) { _avatarThinking = false; sendAvatarAct({emotion: 'neutral', seconds: 0}); }
        }, 2500);
    }
}

// Little reactions of her own: patting her head, poking her body, looking at you while you talk to her.
const _HEAD_REACT = [{emotion: 'shy', seconds: 3}, {emotion: 'happy', seconds: 3, gesture: 'tilt'}, {emotion: 'love', seconds: 3}];
const _BODY_REACT = [{emotion: 'surprised', seconds: 2}, {emotion: 'pout', seconds: 3}, {emotion: 'playful', seconds: 3, gesture: 'bounce'}];
var _reactN = 0;
function avatarClicked(info) {
    const list = info && info.region === 'head' ? _HEAD_REACT : _BODY_REACT;
    sendAvatarAct(list[_reactN++ % list.length]);
}

// Her idle options (bottom of the modal): read from the avatar when she is ready, written on change.
async function loadAvatarIdle() {
    try {
        const r = await fetch('/api/avatar/idle', {headers: authHeaders()});
        const d = await r.json();
        const idle = d.idle || d;
        document.querySelectorAll('#avatarOptions input[data-idle]').forEach(cb => {
            if (typeof idle[cb.dataset.idle] === 'boolean') cb.checked = idle[cb.dataset.idle];
        });
    } catch (e) { /* keep the defaults shown */ }
}

document.querySelectorAll('#avatarOptions input[data-idle]').forEach(cb => {
    cb.addEventListener('change', () => {
        fetch('/api/avatar/idle', {method: 'POST', headers: authHeaders({'Content-Type': 'application/json'}),
                                   body: JSON.stringify({[cb.dataset.idle]: cb.checked})}).catch(() => {});
    });
});

function avatarHookFrame() {
    const f = document.getElementById('avatarFrame');
    const api = f && f.contentWindow && f.contentWindow.lucyAvatar;
    if (api) api.onClick = avatarClicked;
}

// ---- the Avatar window's chat (V8 G1) ---------------------------------------------------------------------------
// One saved session, private to this window: the server never lists or searches it. Reopening continues it. Replies
// speak, move her face, and can still ask for approval like any chat.
var _avatarChatSid = 'avatar-main', _avatarChatBusy = false, _avatarChatAbort = null;

async function avatarChatLoad() {
    try {
        const resp = await fetch(`/api/sessions/${_avatarChatSid}`, {headers: authHeaders()});
        if (!resp.ok) return;
        const messages = (await resp.json()).messages || [];
        if (!avatarIsOpen() || _avatarChatBusy) return;
        avatarChatReset();
        for (const m of messages.slice(-60)) {
            if (m.role === 'user') avatarChatLine('user', m.content);
            else if (m.role === 'assistant' && (m.content || '').trim()) avatarBubbleText(avatarChatLine('lucy', ''), m.content);
        }
        const log = document.getElementById('avatarChatLog');
        log.scrollTop = log.scrollHeight;
    } catch (e) { console.warn('Could not load the avatar chat:', e); }
}

function avatarChatLine(role, text) {
    const log = document.getElementById('avatarChatLog');
    const div = document.createElement('div');
    div.className = 'avatar-msg ' + role;
    div.textContent = text || '';
    log.appendChild(div);
    log.scrollTop = log.scrollHeight;
    return div;
}

// V5 C: her mini-chat replies render markdown like the main chat (sanitized), without MEDIA lines or a sticker she
// typed out as text ("[sticker:happy]": stickers are off while her face is on screen; the server turns them into a face)
function avatarBubbleText(bubble, text) {
    const clean = String(text || '').replace(/^MEDIA:\S+.*$/gm, '').replace(/\[\s*sticker\s*[:=][^\]\n]{0,30}\]/gi, '').trim();
    if (!clean) { bubble.textContent = '...'; return; }
    try { bubble.innerHTML = renderMarkdown(clean); } catch (e) { bubble.textContent = clean; }
}

function avatarChatReset() {
    const log = document.getElementById('avatarChatLog');
    if (log) log.querySelectorAll('.avatar-msg, .approval-card').forEach(e => e.remove());
    const input = document.getElementById('avatarChatInput');
    if (input) input.value = '';
}

function avatarPlayMedia(path) {
    const name = String(path).split(/[\\/]/).pop();
    const url = `/api/file/${encodeURIComponent(pathToRelative(path))}`;
    if (/\.pcm$/i.test(name)) playPcmChunk(url, 24000, 1);
    else if (/\.wav$/i.test(name)) {
        const a = new Audio(url);
        if (window.Devices) window.Devices.applySpeaker(a);
        _voiceAudios.add(a);
        a.onended = () => _voiceAudios.delete(a);
        a.play().catch(() => {});
    }
}

async function avatarChatSend(spoken) {
    const input = document.getElementById('avatarChatInput');
    const said = typeof spoken === 'string';                  // from the round button: a typed draft stays in the box
    const text = ((said ? spoken : input.value) || '').trim();
    if (!text || _avatarChatBusy || !avatarIsOpen()) return;
    if (!said) input.value = '';
    avatarChatLine('user', text);
    const bubble = avatarChatLine('lucy', '...');
    _avatarChatBusy = true;
    document.getElementById('avatarChatSend').disabled = true;
    avatarOnSending(true);
    let shown = '';
    try {
        const fd = new FormData();
        fd.append('message', text);
        fd.append('session_id', _avatarChatSid);
        fd.append('stream', 'true');
        fd.append('voice_mode', (voiceToggle && voiceToggle.checked) ? 'true' : 'false');
        fd.append('voice_playback', 'browser');
        fd.append('avatar_open', 'true');
        _avatarChatAbort = new AbortController();
        const resp = await fetch('/api/chat', {method: 'POST', headers: authHeaders(), body: fd, signal: _avatarChatAbort.signal});
        if (!resp.ok || !resp.body) throw new Error('HTTP ' + resp.status);
        shown = await avatarReadReply(resp, bubble);
        if (!shown.trim() && !bubble.classList.contains('error')) bubble.textContent = '(no reply)';
    } catch (e) {
        if (e.name !== 'AbortError') { bubble.classList.add('error'); bubble.textContent = 'Error: ' + e.message; }
    } finally {
        avatarChatIdle();
    }
}

function avatarChatIdle() {
    _avatarChatBusy = false;
    _avatarChatAbort = null;
    const btn = document.getElementById('avatarChatSend');
    if (btn) btn.disabled = false;
    avatarOnSending(false);
}

// V9 N: her reply in the avatar chat, asked from another device or before this window was opened
async function followAvatar() {
    if (!avatarIsOpen() || _avatarChatBusy) return;
    const ctl = new AbortController();
    try {
        const resp = await fetch(`/api/live/${_avatarChatSid}`, {headers: authHeaders(), signal: ctl.signal});
        if (!(resp.headers.get('content-type') || '').includes('text/event-stream') || _avatarChatBusy) { ctl.abort(); return; }
        await avatarChatLoad();                                   // the message she is answering
        if (_avatarChatBusy || !avatarIsOpen()) { ctl.abort(); return; }
        _avatarChatBusy = true;
        _avatarChatAbort = ctl;
        document.getElementById('avatarChatSend').disabled = true;
        avatarOnSending(true);
        await avatarReadReply(resp, avatarChatLine('lucy', '...'));
        avatarChatIdle();
    } catch (e) {
        if (_avatarChatAbort === ctl) avatarChatIdle();
    }
}

async function avatarReadReply(resp, bubble) {
    let shown = '';
    const reader = resp.body.getReader();
    const dec = new TextDecoder();
    let buf = '';
    for (;;) {
        const {value, done} = await reader.read();
        if (done) break;
        buf += dec.decode(value, {stream: true});
        let cut;
        while ((cut = buf.indexOf('\n\n')) >= 0) {
            const block = buf.slice(0, cut);
            buf = buf.slice(cut + 2);
            for (const line of block.split('\n')) {
                if (!line.startsWith('data: ')) continue;
                const payload = line.slice(6);
                if (payload === '[DONE]' || payload.startsWith('[METRICS]')) continue;
                let data;
                try { data = JSON.parse(payload); } catch (e) { continue; }
                if (typeof data.content === 'string') {
                    pcmNoteText();                           // V6 C3: she is still writing
                    shown += data.content;
                    avatarBubbleText(bubble, shown);       // V5 C: markdown, no written-out sticker tags
                } else if (data.avatar_act) {
                    queueAvatarAct(data.avatar_act);
                } else if (data.pcm) {
                    playPcmBase64(data.pcm, 24000, data.piece || 0);   // V5 A2 / B0
                } else if (data.media) {
                    avatarPlayMedia(data.media);
                } else if (data.approval_request) {
                    document.getElementById('avatarChatLog').appendChild(renderApprovalCard(data.approval_request, _avatarChatSid));
                } else if (data.approval_resolved) {
                    markApprovalResolved(data.approval_resolved.id, data.approval_resolved.decision);
                } else if (data.error) {
                    bubble.classList.add('error');
                    bubble.textContent = 'Error: ' + data.error;
                }
                const log = document.getElementById('avatarChatLog');
                log.scrollTop = log.scrollHeight;
            }
        }
    }
    return shown;
}

(function initAvatarChat() {
    const input = document.getElementById('avatarChatInput');
    if (!input) return;
    input.addEventListener('keydown', (e) => {
        if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) { e.preventDefault(); avatarChatSend(); }
    });
    const frame = document.getElementById('avatarFrame');
    if (frame) frame.addEventListener('load', avatarPaintFrame);
})();

// The avatar page is transparent; paint it the Settings window's blue (and the page's colour scheme, so the
// browser does not lay an opaque white canvas behind it).
function avatarPaintFrame() {
    const f = document.getElementById('avatarFrame');
    let doc = null;
    try { doc = f && f.contentDocument; } catch (e) { return; }
    if (!doc || !doc.documentElement) return;
    const ref = document.querySelector('.settings-modal') || document.body;
    const bg = getComputedStyle(ref).backgroundColor;
    const scheme = getComputedStyle(document.documentElement).colorScheme || 'normal';
    doc.documentElement.style.colorScheme = scheme;
    doc.documentElement.style.background = bg;
    if (doc.body) doc.body.style.background = bg;
}


// V5 C: the model is on screen now: wear the look the loaded chat model is set to ("Lucy 4B wears" / "Lucy 12B wears").
// (At start the server tried too, but the model was not loaded yet, so there was nothing to put it on.)
async function avatarWearDefault(quiet) {
    const opts = {method: 'POST', headers: authHeaders()};
    if (quiet) {                                              // V6 D1: she wears it already: store it, no fade
        opts.headers = authHeaders({'Content-Type': 'application/json'});
        opts.body = JSON.stringify({quiet: true});
    }
    try { await fetch('/api/avatar/looks/wear-default', opts); } catch (e) { /* try next time */ }
}

function avatarSendTimeline(api) {
    // V6 D0: the page's steps + the renderer's (if it is new enough to have them), shown here and kept by Lucy
    const marks = Object.assign({}, _avatarMarks, typeof api.timeline === 'function' ? (api.timeline() || {}) : {});
    const t0 = marks.click || 0;
    console.log('[avatar] opened in ' + ((marks.ready || t0) - t0) + ' ms: ' +
        Object.entries(marks).sort((a, b) => a[1] - b[1]).map(([k, v]) => k + ' ' + (v - t0)).join(', '));
    fetch('/api/avatar/timeline', {method: 'POST', headers: authHeaders({'Content-Type': 'application/json'}),
                                   body: JSON.stringify({marks})}).catch(() => {});
}

// V5 C: pick another Live2D model (any folder under lucy_avatar\models); shown only when there is more than one
async function loadAvatarModels() {
    const sel = document.getElementById('avatarModelPick');
    if (!sel) return;
    try {
        const d = await (await fetch('/api/avatar/models', {headers: authHeaders()})).json();
        sel.replaceChildren();
        for (const m of d.models || []) {
            const o = document.createElement('option');
            o.value = m.path; o.textContent = m.name; if (m.loaded) o.selected = true;
            sel.appendChild(o);
        }
        document.getElementById('avatarModelCard').hidden = (d.models || []).length < 2;
    } catch (e) { document.getElementById('avatarModelCard').hidden = true; }
}

async function pickAvatarModel(path) {
    try {
        const r = await fetch('/api/avatar/model', {method: 'POST', headers: authHeaders({'Content-Type': 'application/json'}),
                                                    body: JSON.stringify({path})});
        if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || r.statusText);
        if (lookIsOpen()) await loadLookEditor();              // the new model has its own options
    } catch (e) { alert('Could not load that model: ' + (e.message || e)); }
}

// ---- V5 C: Lucy's look (the customiser) -----------------------------------------------------------------
// The avatar window: Customize (left panel) | the avatar | Chat (right panel). Both panels collapse to a rail like the
// main window's sidebar; on a phone an open panel slides over the avatar. Options come from /api/avatar/look/options;
// every change is shown live (a preview the bridge does not keep); "Save as..." makes it a named look and she wears it.
let lk = null;                        // {opts, values, base, defaults, ranges, groups, section, history, looks, touched}
let lkPreviewTimer = null;
const LOOK_TABS_EXTRA = ['Looks', 'Avatar'];
const AVATAR_PANEL_PREF = 'lucy.avatarPanels';

function lookIsOpen() { const p = document.getElementById('avatarLook'); return !!p && !p.classList.contains('collapsed'); }
function _avatarMobile() { return window.matchMedia('(max-width: 768px)').matches; }
// V6 A1: phones get the lighter 2048 px textures (made by Lucy; the renderer falls back to the full ones).
function avatarPageUrl(withLook) {
    const q = [];
    if (_avatarMobile()) q.push('tex=2048');
    if (withLook) q.push('look=1');                  // V6 D1: the renderer waits for her look before showing her
    return '/avatar/' + (q.length ? '?' + q.join('&') : '');
}

function _setPanel(id, open) {
    const panel = document.getElementById(id);
    if (!panel) return;
    panel.classList.toggle('collapsed', !open);
    const btn = panel.querySelector('.side-toggle');
    if (btn) btn.setAttribute('aria-expanded', String(open));
    if (_avatarMobile()) {
        if (open) {                                   // one drawer at a time on a phone
            for (const other of ['avatarLook', 'avatarChat']) {
                if (other === id || !document.getElementById(other)) continue;
                if (other === 'avatarLook') closeLookEditor(); else _setPanel(other, false);
            }
        }
        const anyOpen = ['avatarLook', 'avatarChat'].some(x => { const e = document.getElementById(x); return e && !e.classList.contains('collapsed'); });
        document.getElementById('avatarBackdrop').classList.toggle('active', anyOpen);
    } else {
        try {
            const pref = JSON.parse(localStorage.getItem(AVATAR_PANEL_PREF) || '{}');
            pref[id] = open;
            localStorage.setItem(AVATAR_PANEL_PREF, JSON.stringify(pref));
        } catch (e) { /* no storage: fine */ }
    }
}

function avatarRestorePanels() {
    // desktop: as you left them (default: Chat open, Customize closed); phone: both closed, the avatar fills the screen
    let pref = {};
    try { pref = JSON.parse(localStorage.getItem(AVATAR_PANEL_PREF) || '{}'); } catch (e) { pref = {}; }
    const mobile = _avatarMobile();
    _setPanel('avatarChat', !mobile && pref.avatarChat !== false);
    if (!mobile && pref.avatarLook) { if (!lookIsOpen()) toggleLookEditor(); } else closeLookEditor(true);
}

function toggleAvatarChat() {
    const p = document.getElementById('avatarChat');
    _setPanel('avatarChat', p.classList.contains('collapsed'));
}

function closeAvatarDrawers() {
    if (lookIsOpen()) closeLookEditor();
    _setPanel('avatarChat', false);
}

function avatarResetView() {
    const f = document.getElementById('avatarFrame');
    try { f.contentWindow.lucyAvatar.resetView(); } catch (e) { /* older renderer: rebuild lucy_avatar */ }
}

async function toggleLookEditor() {
    if (lookIsOpen()) return closeLookEditor();
    _setPanel('avatarLook', true);
    if (!lk) await loadLookEditor();
}

async function closeLookEditor(force) {
    const panel = document.getElementById('avatarLook');
    if (!panel) return;
    if (!lookIsOpen()) { if (force) lk = null; return; }
    if (!force && lk && lookEdits().length && !confirm('Close Customize? Changes that are not saved as a look are dropped.')) return;
    clearTimeout(lkPreviewTimer);
    if (lk && lookEdits().length) {
        fetch('/api/avatar/look/preview/clear', {method: 'POST', headers: authHeaders()})
            .then(() => fetch('/api/avatar/looks/rewear', {method: 'POST', headers: authHeaders()})).catch(() => {});
    }
    _setPanel('avatarLook', false);
    lk = null;
}

async function loadLookEditor() {
    const body = document.getElementById('lookBody');
    body.hidden = false;
    body.innerHTML = '<div class="look-hint">Loading her options...</div>';
    try {
        const r = await fetch('/api/avatar/look/options', {headers: authHeaders()});
        const opts = await r.json();
        if (!r.ok) throw new Error(opts.detail || r.statusText);
        const st = {opts, values: {}, base: {}, defaults: {}, ranges: {}, groups: {}, section: '', history: [], touched: {},
                    tints: JSON.parse(JSON.stringify(opts.tints || {})), baseTints: JSON.parse(JSON.stringify(opts.tints || {}))};
        for (const sec of opts.sections) for (const g of sec.groups) {
            st.groups[g.name] = [];
            for (const c of g.controls) {
                if (c.kind === 'tint') continue;                 // clothing colours live in st.tints, not parameters
                // a combo row / shared slider (round 5) stands for several real parameters: register those
                const ps = c.kind === 'colour' || c.kind === 'combo' || c.ids ? Object.values(c.params) : [c];
                for (const p of ps) {
                    st.base[p.id] = p.value; st.values[p.id] = p.value; st.defaults[p.id] = p.default;
                    st.ranges[p.id] = {min: p.min, max: p.max};
                    st.groups[g.name].push(p.id);
                }
            }
        }
        st.section = (opts.sections[0] || {}).name || 'Looks';
        lk = st;
        lookMigrateTints();
        renderLookTabs();
        renderLookSection();
        await loadLookList();
    } catch (e) {
        body.innerHTML = `<div class="look-hint">Could not load her options: ${escapeHtml(e.message || String(e))}</div>`;
    }
}

function lookEdits() {
    if (!lk) return [];
    const out = Object.keys(lk.values).filter(id => Math.abs(lk.values[id] - lk.base[id]) > 1e-4);
    const labels = new Set(Object.keys(lk.tints || {}).concat(Object.keys(lk.baseTints || {})));
    for (const l of labels) {
        const a = (lk.tints || {})[l], b = (lk.baseTints || {})[l];
        if (JSON.stringify(a ? a.rgb : null) !== JSON.stringify(b ? b.rgb : null)) out.push('tint:' + l);
    }
    return out;
}

// V5 C: clothing colours (a multiply colour on a named clothing piece: white turns into the colour, black stays black)
function _rgbToHex(rgb) {
    return '#' + rgb.map(v => Math.round(Math.max(0, Math.min(1, v)) * 255).toString(16).padStart(2, '0')).join('');
}
function _hexToRgb(hex) {
    const m = /^#?([0-9a-f]{6})$/i.exec(hex || '');
    if (!m) return null;
    const n = parseInt(m[1], 16);
    return [((n >> 16) & 255) / 255, ((n >> 8) & 255) / 255, (n & 255) / 255].map(v => Math.round(v * 10000) / 10000);
}
const lkTintTimers = {};
function lookSetTint(key, target, rgb, noHistory) {
    // target = {meshes: [...]} (an item row, exact) or {parts: [...]} (a round 2 colour)
    if (!lk) return;
    if (!noHistory) lk.history.push({__tint: {[key]: lk.tints[key] ? JSON.parse(JSON.stringify(lk.tints[key])) : null}});
    if (rgb) lk.tints[key] = Object.assign({}, target, {rgb}); else delete lk.tints[key];
    updateLookWearing();
    clearTimeout(lkTintTimers[key]);
    lkTintTimers[key] = setTimeout(() => {
        fetch('/api/avatar/look/tint', {method: 'POST', headers: authHeaders({'Content-Type': 'application/json'}),
                                        body: JSON.stringify(Object.assign({}, target, {rgb: rgb || null}))}).catch(() => {});
    }, 80);
}

function _tintTarget(key) {
    if (lk.tints[key]) return lk.tints[key].meshes ? {meshes: lk.tints[key].meshes} : {parts: lk.tints[key].parts};
    for (const sec of lk.opts.sections) for (const g of sec.groups) for (const c of g.controls)
        if (c.kind === 'picker' && c.id === key && c.meshes) return {meshes: c.meshes};
    return {meshes: []};
}

function updateLookWearing() {
    const el = document.getElementById('lookWearing');
    if (!el) return;
    const cur = lk && lk.looks && lk.looks.current;
    const unsaved = lookEdits().length > 0;
    el.textContent = (cur ? `Wearing: ${cur}` : 'Wearing: the base model') + (unsaved ? ' · unsaved changes' : '');
    el.classList.toggle('unsaved', unsaved);
}

function renderLookTabs() {
    const tabs = document.getElementById('lookTabs');
    tabs.replaceChildren();
    const names = lk.opts.sections.map(s => s.name).concat(LOOK_TABS_EXTRA);
    for (const name of names) {
        const b = document.createElement('button');
        b.type = 'button';
        b.className = 'look-tab' + (LOOK_TABS_EXTRA.includes(name) ? ' special' : '');
        b.setAttribute('role', 'tab');
        b.setAttribute('aria-selected', String(name === lk.section));
        b.textContent = name;
        b.addEventListener('click', () => { lk.section = name; renderLookTabs(); renderLookSection(); });
        tabs.appendChild(b);
    }
}

function _lookStep(id) { const r = lk.ranges[id]; return r.max - r.min > 2 ? 0.01 * (r.max - r.min) : 0.01; }

function renderLookSection() {
    const body = document.getElementById('lookBody');
    const extra = LOOK_TABS_EXTRA.includes(lk.section);
    document.getElementById('lookPaneLooks').hidden = lk.section !== 'Looks';
    document.getElementById('lookPaneAvatar').hidden = lk.section !== 'Avatar';
    document.getElementById('lookTools').hidden = extra;
    body.hidden = extra;
    updateLookWearing();
    if (extra) return;
    body.replaceChildren();
    const sec = lk.opts.sections.find(s => s.name === lk.section);
    if (!sec) { body.innerHTML = '<div class="look-hint">This model has no look options.</div>'; return; }
    const wr = lk.opts.wardrobe || {};
    if (wr.scan && !wr.ready) {                             // no item pictures yet (or only the older round 3 ones)
        const ban = document.createElement('div');
        ban.className = 'look-banner';
        const p = document.createElement('span');
        p.textContent = wr.done ? 'The item pictures need to be made again (better cards: one per look, every item).'
                                : 'Item pictures are not made yet for this model (cards and colours need them).';
        const go = document.createElement('button');
        go.type = 'button';
        go.className = 'look-btn primary';
        go.id = 'lookMakePictures';
        go.textContent = 'Make item pictures';
        go.addEventListener('click', lookMakePictures);
        ban.append(p, go);
        body.appendChild(ban);
    }
    sec.groups.forEach((g, gi) => {
        const det = document.createElement('details');
        det.className = 'look-group';
        if (gi < 2) det.open = true;
        const sum = document.createElement('summary');
        const t = document.createElement('span');
        t.textContent = g.name;
        const reset = document.createElement('button');
        reset.type = 'button';
        reset.className = 'look-btn';
        reset.textContent = 'Reset';
        reset.title = `Back to the base model for ${g.name}`;
        reset.addEventListener('click', e => { e.preventDefault(); lookResetGroup(g.name); });
        sum.append(t, reset);
        det.appendChild(sum);
        // round 3: each picker is an item row (cards + its colour); colour sets are rows with a colour button;
        // switches and sliders go under "Adjust"
        const adjust = [];
        for (const c of g.controls) {
            if (c.options && c.options.length >= 2) det.appendChild(lookItemRow(c));   // it swaps items: cards
            else if (c.kind === 'colour') det.appendChild(lookColourRow(c));
            else if (c.kind === 'tint') continue;                     // round 2 list: replaced by the item rows
            else adjust.push(c);                                      // bends / resizes, "Hide ...", or not scanned yet
        }
        if (adjust.length) {
            const more = document.createElement('details');
            more.className = 'look-adjust';
            const ms = document.createElement('summary');
            ms.textContent = `Adjust (${adjust.length})`;
            more.appendChild(ms);
            for (const c of adjust) more.appendChild(lookControl(c));
            det.appendChild(more);
        }
        body.appendChild(det);
    });
}

// ---- item rows (MMO-style cards) ----------------------------------------------------------------------------------
// Round 4: the cards come from the model scan (renderer wardrobeRow): one card per DIFFERENT look at the artist's real
// variant points, "None" first. (Round 3 made a card per whole number: blends and repeats.)
function _comboOption(c) {
    // the card whose values match what she wears (a combo: one of A / B / C on, or none)
    for (const o of c.options) {
        if (Object.entries(o.set || {}).every(([id, v]) => Math.abs((lk.values[id] ?? 0) - v) < 0.05)) return o;
    }
    return null;
}

function _nearestOption(c) {
    let best = null, d = Infinity;
    for (const o of c.options || []) { const x = Math.abs(o.value - lk.values[c.id]); if (x < d) { d = x; best = o; } }
    return best;
}

function lookTintButton(key, target, label) {
    // the colour icon in an item row's header: a colour picker (+ x to take the colour off)
    const wrap = document.createElement('span');
    wrap.className = 'look-tint-wrap' + (lk.tints[key] ? ' tinted' : '');
    const pick = document.createElement('input');
    pick.type = 'color';
    pick.className = 'look-tint';
    pick.dataset.tint = key;
    pick.title = `Colour of ${label}`;
    pick.setAttribute('aria-label', `Colour of ${label}`);
    pick.value = lk.tints[key] ? _rgbToHex(lk.tints[key].rgb) : '#ffffff';
    const clear = document.createElement('button');
    clear.type = 'button';
    clear.className = 'look-tint-clear';
    clear.textContent = '×';
    clear.title = `No colour on ${label}`;
    clear.setAttribute('aria-label', `Remove the colour from ${label}`);
    pick.addEventListener('focus', () => { pick.dataset.before = JSON.stringify(lk.tints[key] || null); });
    pick.addEventListener('input', () => { lookSetTint(key, target, _hexToRgb(pick.value), true); wrap.classList.add('tinted'); });
    pick.addEventListener('change', () => {
        lk.history.push({__tint: {[key]: pick.dataset.before ? JSON.parse(pick.dataset.before) : null}});
        pick.dataset.before = JSON.stringify(lk.tints[key] || null);
    });
    clear.addEventListener('click', () => { lookSetTint(key, target, null); pick.value = '#ffffff'; wrap.classList.remove('tinted'); });
    wrap.append(pick, clear);
    return wrap;
}

function lookItemRow(c) {
    const row = document.createElement('div');
    row.className = 'look-item-row';
    row.dataset.param = c.id;
    const head = document.createElement('div');
    head.className = 'look-row-head';
    const name = document.createElement('span');
    name.className = 'look-row-name';
    name.textContent = c.item || c.name;
    head.appendChild(name);
    if (c.meshes && c.meshes.length) head.appendChild(lookTintButton(c.id, {meshes: c.meshes}, c.item || c.name));
    row.appendChild(head);
    const cards = document.createElement('div');
    cards.className = 'look-cards';
    cards.setAttribute('role', 'radiogroup');
    cards.setAttribute('aria-label', c.item || c.name);
    const mark = () => {
        const cur = c.kind === 'combo' ? _comboOption(c) : _nearestOption(c);
        cards.querySelectorAll('.look-card-btn').forEach(b => b.setAttribute('aria-checked', String(!!cur && b.dataset.value === String(cur.value))));
    };
    let n = 0;
    for (const o of c.options) {
        const b = document.createElement('button');
        b.type = 'button';
        b.className = 'look-card-btn';
        b.setAttribute('role', 'radio');
        b.dataset.id = c.id;
        b.dataset.value = String(o.value);
        const label = o.empty ? 'None' : (c.kind === 'combo' ? String(o.value) : String(++n));
        if (!o.empty && o.picture) {
            const img = document.createElement('img');
            img.src = o.picture;
            img.alt = `${c.item || c.name} ${label}`;
            img.loading = 'lazy';
            b.appendChild(img);
        } else {
            const txt = document.createElement('span');
            txt.textContent = label;
            b.appendChild(txt);
        }
        b.title = `${c.item || c.name}: ${o.empty ? 'none' : label}`;
        b.addEventListener('click', () => { lookSet(o.set ? Object.assign({}, o.set) : {[c.id]: o.value}); mark(); });
        cards.appendChild(b);
    }
    mark();
    row.appendChild(cards);
    return row;
}

function lookColourRow(c) {
    // a real colour set (Hue / Saturation / Brightness): a swatch button that opens its three sliders
    const row = document.createElement('div');
    row.className = 'look-item-row';
    const head = document.createElement('div');
    head.className = 'look-row-head';
    const name = document.createElement('span');
    name.className = 'look-row-name';
    name.textContent = c.name;
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'look-swatch-btn';
    btn.setAttribute('aria-expanded', 'false');
    btn.setAttribute('aria-label', `Change ${c.name}`);
    head.append(name, btn);
    row.appendChild(head);
    const panel = lookControl(c);                                       // the three sliders (+ its own swatch)
    panel.classList.add('look-colour-panel');
    panel.hidden = true;
    const paint = () => {
        const f = k => { const id = c.ids[k], r = lk.ranges[id]; return (lk.values[id] - r.min) / (r.max - r.min || 1); };
        btn.style.background = `hsl(${Math.round(f('hue') * 360)}, ${Math.round(f('saturation') * 100)}%, ${Math.round(25 + f('brightness') * 50)}%)`;
    };
    panel.addEventListener('input', paint);
    btn.addEventListener('click', () => { panel.hidden = !panel.hidden; btn.setAttribute('aria-expanded', String(!panel.hidden)); });
    paint();
    row.appendChild(panel);
    return row;
}

async function lookMakePictures() {
    // the avatar renderer makes each picker's item pictures and finds its exact colour target, one row at a time
    if (!lk) return;
    const frame = document.getElementById('avatarFrame');
    let api = null;
    try { api = frame.contentWindow.lucyAvatar; } catch (e) { api = null; }
    if (!api || typeof api.wardrobeRow !== 'function') {
        alert('The avatar renderer is too old for item pictures: run  .\\lucy.ps1 avatar build  and open the avatar again.');
        return;
    }
    const pickers = [];                                  // every setting worth scanning (round 4); combos: their members
    for (const sec of lk.opts.sections) for (const g of sec.groups) for (const c of g.controls) {
        if (c.scan === true) pickers.push({id: c.id});
        else if (Array.isArray(c.scan)) for (const id of c.scan) pickers.push({id});
    }
    const base = Object.assign({}, lk.defaults);          // round 5: scan on the model's own default outfit
    const cover = document.getElementById('avatarStageCover');
    const label = document.getElementById('avatarStageCoverText');
    cover.hidden = false;
    let done = 0, failed = 0;
    try {
        // the whole model in view (a zoomed / moved view could leave items outside the picture)
        try { if (typeof api.resetView === 'function') api.resetView(); } catch (e) { /* older renderer */ }
        await new Promise(r => setTimeout(r, 250));
        for (const c of pickers) {
            label.textContent = `Making item pictures... ${done + 1} / ${pickers.length}`;
            await new Promise(r => setTimeout(r, 0));                    // let the page show the progress
            let res = api.wardrobeRow({param: c.id, size: 96, skipParts: lk.opts.skin_parts || [], base});
            if (res && res.ok && res.swaps === false) {        // hidden in the default outfit? try on her own outfit
                const again = api.wardrobeRow({param: c.id, size: 96, skipParts: lk.opts.skin_parts || []});
                if (again && again.ok && again.swaps) res = again;
            }
            // a setting the renderer could not scan is still recorded (as "does not swap"): no endless banner
            const row = res && res.ok ? {param: c.id, swaps: res.swaps !== false, meshes: res.meshes || [], options: res.options || [], debug: res.debug || null}
                                      : {param: c.id, swaps: false, meshes: [], options: []};
            if (!(res && res.ok)) failed++;
            try { await _lookPost('/api/avatar/wardrobe/row', row); } catch (e) { if (res && res.ok) failed++; }
            done++;
        }
    } finally {
        cover.hidden = true;
    }
    if (failed) alert(`${failed} of ${pickers.length} items could not get pictures (they still work as numbered cards).`);
    await loadLookEditorKeepTab();
}

function lookMigrateTints() {
    // round 2 colours (by part) move onto the item rows (by exact meshes); Save keeps them that way
    if (!lk) return;
    let api = null;
    try { api = document.getElementById('avatarFrame').contentWindow.lucyAvatar; } catch (e) { api = null; }
    if (!api || typeof api.partMeshIds !== 'function') return;
    const pickers = [];
    for (const sec of lk.opts.sections) for (const g of sec.groups) for (const c of g.controls)
        if (c.kind === 'picker' && c.meshes && c.meshes.length) pickers.push(c);
    for (const [key, t] of Object.entries(lk.tints)) {
        if (!t.parts) continue;
        const ids = new Set(api.partMeshIds(t.parts));
        let best = null, bestHits = 0;
        for (const c of pickers) {
            const hits = c.meshes.filter(m => ids.has(m)).length;
            if (hits > bestHits) { best = c; bestHits = hits; }
        }
        if (best && !lk.tints[best.id]) {
            lk.tints[best.id] = {meshes: best.meshes, rgb: t.rgb};
            delete lk.tints[key];
        }
    }
}

function lookControl(c) {
    const row = document.createElement('div');
    row.className = 'look-ctl';
    row.dataset.kind = c.kind;
    const label = document.createElement('span');
    label.textContent = c.name;
    row.appendChild(label);
    if (c.kind === 'switch') {
        const cb = document.createElement('input');
        cb.type = 'checkbox';
        cb.checked = lk.values[c.id] > (c.min + c.max) / 2;
        cb.setAttribute('aria-label', c.name);
        cb.dataset.id = c.id;
        cb.addEventListener('change', () => lookSet({[c.id]: cb.checked ? c.max : c.min}));
        row.appendChild(cb);
    } else if (c.kind === 'picker') {
        const wrap = document.createElement('span');
        wrap.className = 'look-pick';
        const n = Math.round(c.max - c.min) + 1;
        const show = document.createElement('span');
        const update = () => { show.textContent = `${Math.round(lk.values[c.id] - c.min) + 1} / ${n}`; };
        const prev = document.createElement('button');
        prev.type = 'button'; prev.textContent = '‹'; prev.setAttribute('aria-label', `Previous ${c.name}`);
        const next = document.createElement('button');
        next.type = 'button'; next.textContent = '›'; next.setAttribute('aria-label', `Next ${c.name}`);
        const step = d => {
            let v = Math.round(lk.values[c.id]) + d;
            if (v > c.max) v = c.min; if (v < c.min) v = c.max;
            lookSet({[c.id]: v}); update();
        };
        prev.addEventListener('click', () => step(-1));
        next.addEventListener('click', () => step(1));
        next.dataset.id = c.id;
        update();
        wrap.append(prev, show, next);
        row.appendChild(wrap);
    } else if (c.kind === 'colour') {
        const sw = document.createElement('span');
        sw.className = 'look-swatch';
        row.appendChild(sw);
        const paint = () => {
            const f = k => { const id = c.ids[k], r = lk.ranges[id]; return (lk.values[id] - r.min) / (r.max - r.min || 1); };
            sw.style.background = `hsl(${Math.round(f('hue') * 360)}, ${Math.round(f('saturation') * 100)}%, ${Math.round(25 + f('brightness') * 50)}%)`;
        };
        for (const k of ['hue', 'saturation', 'brightness']) {
            const id = c.ids[k];
            const sub = document.createElement('span');
            sub.className = 'look-sub';
            sub.textContent = k[0].toUpperCase() + k.slice(1);
            const r = document.createElement('input');
            r.type = 'range'; r.min = lk.ranges[id].min; r.max = lk.ranges[id].max; r.step = _lookStep(id);
            r.value = lk.values[id];
            r.dataset.id = id;
            r.setAttribute('aria-label', `${c.name}: ${k}`);
            r.addEventListener('input', () => { lookSet({[id]: parseFloat(r.value)}, true); paint(); });
            r.addEventListener('change', () => lookCommit());
            row.append(sub, r);
        }
        paint();
    } else if (c.ids) {                                    // round 5: one slider for several (e.g. every Demon horn's size)
        const r = document.createElement('input');
        r.type = 'range'; r.min = c.min; r.max = c.max; r.step = _lookStep(c.ids[0]); r.value = lk.values[c.ids[0]];
        r.dataset.id = c.id;
        r.setAttribute('aria-label', c.name);
        r.addEventListener('input', () => { const v = parseFloat(r.value), ch = {}; for (const id of c.ids) ch[id] = v; lookSet(ch, true); });
        r.addEventListener('change', () => lookCommit());
        row.appendChild(r);
    } else {
        const r = document.createElement('input');
        r.type = 'range'; r.min = c.min; r.max = c.max; r.step = _lookStep(c.id); r.value = lk.values[c.id];
        r.dataset.id = c.id;
        r.setAttribute('aria-label', c.name);
        r.addEventListener('input', () => lookSet({[c.id]: parseFloat(r.value)}, true));
        r.addEventListener('change', () => lookCommit());
        row.appendChild(r);
    }
    return row;
}

let lkDrag = null;                    // a slider being dragged: one undo step for the whole drag
function lookSet(changes, dragging) {
    if (!lk) return;
    if (dragging) {
        if (!lkDrag) lkDrag = {};
        for (const id of Object.keys(changes)) if (!(id in lkDrag)) lkDrag[id] = lk.values[id];
    } else {
        const old = {};
        for (const id of Object.keys(changes)) old[id] = lk.values[id];
        lk.history.push(old);
    }
    Object.assign(lk.values, changes);
    lk.touched = lk.touched || {};
    for (const id of Object.keys(changes)) lk.touched[id] = 1;
    updateLookWearing();
    lookSchedulePreview();
}

function lookCommit() {
    if (lk && lkDrag) { lk.history.push(lkDrag); lkDrag = null; }
}

function lookSchedulePreview() {
    clearTimeout(lkPreviewTimer);
    lkPreviewTimer = setTimeout(lookSendPreview, 120);
}

async function lookSendPreview() {
    if (!lk) return;
    const values = {};                                          // every setting moved in this editor session, as it is now
    for (const id of Object.keys(lk.touched || {})) values[id] = lk.values[id];
    if (!Object.keys(values).length) return;
    try {
        await fetch('/api/avatar/look/preview', {method: 'POST', headers: authHeaders({'Content-Type': 'application/json'}),
                                                 body: JSON.stringify({values})});
    } catch (e) { /* the next change tries again */ }
}

function lookUndo() {
    if (!lk || !lk.history.length) return;
    const back = lk.history.pop();
    if (back.__tint) {
        for (const [key, t] of Object.entries(back.__tint)) {
            const target = t ? (t.meshes ? {meshes: t.meshes} : {parts: t.parts}) : _tintTarget(key);
            lookSetTint(key, target, t ? t.rgb : null, true);
        }
        renderLookSection();
        return;
    }
    Object.assign(lk.values, back);
    lk.touched = lk.touched || {};
    for (const id of Object.keys(back)) lk.touched[id] = 1;
    renderLookSection();
    lookSchedulePreview();
}

function lookResetGroup(name) {
    if (!lk) return;
    const sec = lk.opts.sections.find(s => s.name === lk.section);
    const grp = sec && sec.groups.find(x => x.name === name);
    for (const c of (grp ? grp.controls : [])) if (c.kind === 'picker' && lk.tints[c.id]) lookSetTint(c.id, _tintTarget(c.id), null);
    const ch = {};
    for (const id of lk.groups[name] || []) ch[id] = lk.defaults[id];
    lookSet(ch);
    renderLookSection();
}

function lookResetAll() {
    if (!lk) return;
    for (const key of Object.keys(lk.tints || {})) lookSetTint(key, _tintTarget(key), null);
    lookSet(Object.assign({}, lk.defaults));
    renderLookSection();
}

function lookSurprise() {
    // a random look for the open section, within sensible ranges (switches mostly off, sliders near the middle)
    if (!lk) return;
    const sec = lk.opts.sections.find(s => s.name === lk.section);
    if (!sec) return;
    const ch = {};
    const mid = (r, lo, hi) => r.min + (r.max - r.min) * (lo + Math.random() * (hi - lo));
    for (const g of sec.groups) for (const c of g.controls) {
        if (c.kind === 'tint') continue;                   // surprise picks shapes; colours stay yours
        if (c.options && c.options.length >= 2) {
            const o = c.options[Math.floor(Math.random() * c.options.length)];
            if (o.set) Object.assign(ch, o.set); else ch[c.id] = o.value;
            continue;
        }
        if (c.kind === 'switch') ch[c.id] = Math.random() < 0.2 ? c.max : c.min;
        else if (c.kind === 'picker') ch[c.id] = c.min + Math.floor(Math.random() * (Math.round(c.max - c.min) + 1));
        else if (c.kind === 'colour') {
            ch[c.ids.hue] = mid(lk.ranges[c.ids.hue], 0, 1);
            ch[c.ids.saturation] = mid(lk.ranges[c.ids.saturation], 0.3, 0.8);
            ch[c.ids.brightness] = mid(lk.ranges[c.ids.brightness], 0.35, 0.7);
        } else ch[c.id] = mid(lk.ranges[c.id], 0.3, 0.7);
    }
    lookSet(ch);
    renderLookSection();
}

async function loadLookList() {
    const r = await fetch('/api/avatar/looks', {headers: authHeaders()});
    const d = await r.json();
    if (lk) lk.looks = d;
    const list = document.getElementById('lookList');
    list.replaceChildren();
    if (!d.looks.length) {
        const p = document.createElement('p');
        p.className = 'look-empty';
        p.textContent = 'No saved looks yet: change something, then "Save as..." below.';
        list.appendChild(p);
    }
    for (const l of d.looks) {
        const row = document.createElement('div');
        row.className = 'look-item' + (d.current === l.name ? ' wearing' : '');
        row.dataset.look = l.name;
        const name = document.createElement('span');
        name.className = 'look-item-name';
        name.textContent = l.name;
        row.appendChild(name);
        if (d.current === l.name) {
            const badge = document.createElement('span');
            badge.className = 'look-badge';
            badge.textContent = 'wearing';
            row.appendChild(badge);
        } else {
            const wear = document.createElement('button');
            wear.type = 'button'; wear.className = 'look-btn look-wear'; wear.textContent = 'Wear';
            wear.addEventListener('click', () => lookWear(l.name));
            row.appendChild(wear);
        }
        const menu = document.createElement('details');                  // the rarely used actions, out of the way
        menu.className = 'look-menu';
        const sum = document.createElement('summary');
        sum.textContent = '⋯';
        sum.setAttribute('aria-label', `More for ${l.name}`);
        const items = document.createElement('div');
        items.className = 'look-menu-items';
        for (const [label, fn, cls] of [['Rename', lookRename], ['Duplicate', lookDuplicate], ['Export', lookExport],
                                        ['Delete', lookDelete, 'danger']]) {
            const b = document.createElement('button');
            b.type = 'button'; b.textContent = label; if (cls) b.className = cls;
            b.addEventListener('click', () => { menu.open = false; fn(l.name); });
            items.appendChild(b);
        }
        menu.append(sum, items);
        row.appendChild(menu);
        list.appendChild(row);
    }
    const box = document.getElementById('lookDefaults');
    box.replaceChildren();
    for (const m of d.chat_models || []) {
        const lab = document.createElement('label');
        const span = document.createElement('span');
        span.textContent = m.label;
        const s2 = document.createElement('select');
        s2.setAttribute('aria-label', `The look ${m.label} starts in`);
        s2.dataset.model = m.id;
        for (const name of [''].concat(d.looks.map(x => x.name))) {
            const o = document.createElement('option'); o.value = name; o.textContent = name || '(the base model)'; s2.appendChild(o);
        }
        s2.value = (d.defaults || {})[m.id] || '';
        s2.addEventListener('change', async () => {
            try {
                await _lookPost('/api/avatar/looks/default', {chat_model: m.id, name: s2.value || null});
                if (m.id === d.active_chat_model) await loadLookEditorKeepTab();   // she may have changed into it
            } catch (e) { alert('Could not set it: ' + e.message); }
        });
        lab.append(span, s2);
        box.appendChild(lab);
    }
    updateLookWearing();
}

async function loadLookEditorKeepTab() {
    const tab = lk ? lk.section : null;
    await loadLookEditor();
    if (lk && tab) { lk.section = tab; renderLookTabs(); renderLookSection(); }
}

async function _lookPost(url, body, method = 'POST') {
    const r = await fetch(url, {method, headers: authHeaders({'Content-Type': 'application/json'}), body: body ? JSON.stringify(body) : undefined});
    const d = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(d.detail || r.statusText);
    return d;
}

async function lookSaveAs() {
    if (!lk) return;
    const cur = lk.looks && lk.looks.current;
    const name = ((await lucyPrompt('Name this look', {value: cur || ''})) || '').trim();
    if (!name) return;
    try {
        await _lookPost('/api/avatar/looks', {name, values: Object.assign({}, lk.values), tints: lk.tints});
        await fetch('/api/avatar/look/preview/clear', {method: 'POST', headers: authHeaders()}).catch(() => {});
        lk.base = Object.assign({}, lk.values);           // saved and worn: nothing unsaved any more
        lk.baseTints = JSON.parse(JSON.stringify(lk.tints));
        lk.history = []; lk.touched = {};
        await loadLookList();
    } catch (e) { alert('Could not save the look: ' + e.message); }
}

async function lookWear(name) {
    if (!name) return;
    if (lk && lookEdits().length && !confirm('Wear the saved look? Unsaved changes are dropped.')) return;
    try {
        await _lookPost(`/api/avatar/looks/${encodeURIComponent(name)}/apply`);
        await loadLookEditorKeepTab();
    } catch (e) { alert('Could not wear it: ' + e.message); }
}

async function lookRename(name) {
    const to = ((await lucyPrompt('New name', {value: name})) || '').trim();
    if (!to || to === name) return;
    try { await _lookPost(`/api/avatar/looks/${encodeURIComponent(name)}/rename`, {to}); await loadLookList(); }
    catch (e) { alert('Could not rename it: ' + e.message); }
}

async function lookDuplicate(name) {
    const to = ((await lucyPrompt('Name of the copy', {value: name + ' 2'})) || '').trim();
    if (!to) return;
    try { await _lookPost(`/api/avatar/looks/${encodeURIComponent(name)}/duplicate`, {to}); await loadLookList(); }
    catch (e) { alert('Could not copy it: ' + e.message); }
}

async function lookDelete(name) {
    if (!confirm(`Delete the look "${name}"?`)) return;
    try { await _lookPost(`/api/avatar/looks/${encodeURIComponent(name)}`, null, 'DELETE'); await loadLookList(); }
    catch (e) { alert('Could not delete it: ' + e.message); }
}

function lookExport(name) {
    const a = document.createElement('a');
    a.href = `/api/avatar/looks/${encodeURIComponent(name)}/export`;
    a.download = `lucy-look-${name}.json`;
    document.body.appendChild(a); a.click(); a.remove();
}

async function lookImport(ev) {
    const f = ev && ev.target && ev.target.files && ev.target.files[0];
    if (!f) return;
    try {
        const look = JSON.parse(await f.text());
        await _lookPost('/api/avatar/looks/import', {look});
        await loadLookList();
    } catch (e) { alert('Could not import that file: ' + (e.message || e)); }
    ev.target.value = '';
}

async function closeAvatar() {
    if (!_avatarOpen) return;
    closeLookEditor(true);                                    // V5 C: an unsaved preview goes with the window
    _avatarOpen = false;
    if (_avatarChatAbort) { try { _avatarChatAbort.abort(); } catch (e) { /* done already */ } }
    if (mic.toAvatar) stopMic(true);                          // V8 G2: closing the window releases the microphone
    avatarChatReset();
    clearInterval(_avatarReadyTimer);
    clearTimeout(_actFallback);
    _pendingActs = [];
    _avatarThinking = false;
    if (_mouthRaf) { cancelAnimationFrame(_mouthRaf); _mouthRaf = 0; }
    document.getElementById('avatarModal').style.display = 'none';
    const btn = document.getElementById('modeVideo');
    if (btn) btn.setAttribute('aria-pressed', 'false');
    document.getElementById('avatarFrame').src = 'about:blank';
    setAvatarStatus('');
    hushSpeech();                                              // she stops talking with the modal
    fetch('/api/avatar/stop', {method: 'POST', headers: authHeaders()}).catch(() => {});
    if (voiceToggle && voiceToggle.checked) await toggleVoice(false);
}

document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape' && _avatarOpen) { e.preventDefault(); closeAvatar(); }
});

// ---- C3: search every chat (sidebar box) and jump to a message --------------------------------------------
// Typing in the box replaces the Recent list with matching messages (exact words, full-text index on the server);
// clicking one opens that chat at that message. Empty box or Escape brings the Recent list back.
// (looked up on use: initChatSearch() runs from the start-up block above, before these lines are reached)
var chatSearchSeq = 0, chatSearchTimer = null;
function chatSearchBox() { return document.getElementById('chatSearch'); }
function chatSearchOut() { return document.getElementById('chatSearchResults'); }

function chatSearchActive() {
    return !!(chatSearchBox() && chatSearchBox().value.trim().length >= 2);
}

function snippetNode(text) {
    // the server marks hits as [[word]]; built from text nodes, never innerHTML
    const div = document.createElement('div');
    div.className = 'search-snippet';
    String(text || '').split(/(\[\[.*?\]\])/).forEach(part => {
        if (part.startsWith('[[') && part.endsWith(']]')) {
            const m = document.createElement('mark');
            m.textContent = part.slice(2, -2);
            div.appendChild(m);
        } else if (part) {
            div.appendChild(document.createTextNode(part));
        }
    });
    return div;
}

function showChatSearch(on) {
    if (!chatSearchOut()) return;
    chatSearchOut().hidden = !on;
    const recentOpen = !recentToggleCollapsed();
    chatHistoryEl.hidden = on || !recentOpen;
}

function recentToggleCollapsed() {
    const t = document.getElementById('recentToggle');
    return !!(t && t.getAttribute('aria-expanded') === 'false');
}

async function runChatSearch() {
    const q = chatSearchBox().value.trim();
    if (q.length < 2) { showChatSearch(false); chatSearchOut().replaceChildren(); return; }
    const mySeq = ++chatSearchSeq;
    let data;
    try {
        const resp = await fetch('/api/search/chats?' + new URLSearchParams({q, limit: 30}), {headers: authHeaders()});
        data = resp.ok ? await resp.json() : {results: []};
    } catch (e) {
        data = {results: [], error: true};
    }
    if (mySeq !== chatSearchSeq) return;                  // a newer search is on its way
    chatSearchOut().replaceChildren();
    showChatSearch(true);
    const results = data.results || [];
    if (!results.length) {
        const empty = document.createElement('div');
        empty.className = 'search-empty';
        empty.textContent = data.error ? 'Search failed.' : 'No chat contains that.';
        chatSearchOut().appendChild(empty);
        return;
    }
    results.forEach(r => {
        const item = document.createElement('div');
        item.className = 'history-item search-hit';
        item.tabIndex = 0;
        item.setAttribute('role', 'button');
        const body = document.createElement('div');
        body.className = 'history-body';
        const title = document.createElement('div');
        title.className = 'history-title';
        title.textContent = r.title || 'Session';
        const meta = document.createElement('div');
        meta.className = 'history-meta';
        const time = document.createElement('span');
        time.className = 'history-time';
        time.textContent = `${formatTimestamp(r.date) || ''} · ${r.role === 'user' ? 'you' : 'Lucy'}`;
        meta.appendChild(time);
        body.append(title, snippetNode(r.snippet), meta);
        item.appendChild(body);
        const go = () => openChatAt(r.session_id, r.mid);
        item.addEventListener('click', go);
        item.addEventListener('keydown', e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); go(); } });
        chatSearchOut().appendChild(item);
    });
}

function initChatSearch() {
    if (!chatSearchBox() || !chatSearchOut()) return;
    chatSearchBox().addEventListener('input', () => {
        clearTimeout(chatSearchTimer);
        chatSearchTimer = setTimeout(runChatSearch, 300);
    });
    chatSearchBox().addEventListener('keydown', e => {
        if (e.key === 'Escape') { chatSearchBox().value = ''; runChatSearch(); }
        if (e.key === 'Enter') { e.preventDefault(); clearTimeout(chatSearchTimer); runChatSearch(); }
    });
}

// Open a chat and bring one message into view (search results, the Memory page's "open" links: /?open=ID&msg=N).
async function openChatAt(sessionId, messageId) {
    if (!sessionId) return;
    await switchSession(sessionId, true);
    if (!messageId) return;
    const row = chatContainer.querySelector(`.message-row[data-mid="${CSS.escape(String(messageId))}"]`);
    if (!row) return;
    row.scrollIntoView({block: 'center'});
    row.classList.remove('jump-target');
    void row.offsetWidth;                                 // restart the highlight animation
    row.classList.add('jump-target');
}

// ---- Voice input (mic button) ----
// Tap the mic and talk. Tap again (or just stop talking) and the recording is turned into text by Lucy's
// language model (POST /api/stt, see stt.py). The text is sent as your message.
//   tap while listening = stop and send      Esc while listening = cancel
const MIC_AUTO_SEND = true;      // true: the transcript is sent right away. false: it only fills the message box so you can check it first.
const MIC_SILENCE_MS = 0;        // stop by itself after this much quiet once you have spoken (0 = only stop when you tap)
const MIC_MAX_MS = 30000;        // hard limit for one voice message (audio encoders in LLMs usually handle about 30 s per clip)
const MIC_RATE = 16000;          // what the speech model wants: 16 kHz mono

const micButton = document.getElementById('micButton');
const mic = {state: 'idle', stream: null, pcm: [], rate: 48000, ctx: null, analyser: null, tap: null, mute: null, raf: 0,
             startedAt: 0, heardSpeech: false, lastVoiceAt: 0, cancelled: false, placeholder: '', toAvatar: false, hold: false};
const micInput = () => mic.toAvatar ? document.getElementById('avatarChatInput') : messageInput;

// ---- little pop-up message above the input ----
let micToastTimer = 0;
function showMicToast(text, kind) {
    let el = document.getElementById('micToast');
    if (!el) {
        el = document.createElement('div');
        el.id = 'micToast';
        el.className = 'mic-toast';
        el.setAttribute('role', 'status');
    }
    // V8 G2: the avatar window covers the chat, so its mic messages show inside it
    const home = (mic.toAvatar && avatarIsOpen() && (mic.hold ? document.querySelector('.avatar-body') : document.getElementById('avatarChat'))) || document.getElementById('chatStage') || document.body;
    if (el.parentNode !== home) home.appendChild(el);
    el.textContent = text;
    el.dataset.kind = kind || 'info';
    el.classList.add('show');
    clearTimeout(micToastTimer);
    micToastTimer = setTimeout(() => el.classList.remove('show'), kind === 'error' ? 9000 : 4000);
}

function micUnavailableReason() {
    if (!window.isSecureContext) {
        const secureHint = 'Your browser only allows the microphone on secure pages (https:// or localhost), and this page is on ' +
                           location.origin + '. ';
        if (lucyLinkAddress) return secureHint + 'Open Lucy at ' + lucyLinkAddress + ' instead: it is the same Lucy, over https.';
        return secureHint + 'Open Lucy over HTTPS (on the PC: Settings > General > Phone link), or use http://localhost:' +
               (location.port || '80') + ' on the PC.';
    }
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) return 'This browser cannot use the microphone.';
    if (!(window.AudioContext || window.webkitAudioContext) || typeof OfflineAudioContext === 'undefined') return 'This browser cannot record audio.';
    return '';
}

function micPermissionMessage(err) {
    const name = err && err.name;
    if (name === 'NotAllowedError' || name === 'SecurityError') return 'Microphone permission was blocked. Allow it in your browser\u2019s site settings, then tap the mic again.';
    if (name === 'NotFoundError' || name === 'OverconstrainedError') return 'No microphone was found.';
    if (name === 'NotReadableError') return 'The microphone is busy (another app may be using it).';
    return 'Could not start the microphone.';
}

function setMicUi(state) {
    mic.state = state;
    micButton.classList.toggle('recording', state === 'recording');
    micButton.classList.toggle('busy', state === 'transcribing');
    micButton.setAttribute('aria-pressed', String(state === 'recording'));
    micButton.disabled = state === 'transcribing';
    const held = document.getElementById('avatarHold');
    if (held) {
        held.classList.toggle('recording', mic.hold && state === 'recording');
        held.classList.toggle('busy', mic.hold && state === 'transcribing');
    }
    const av = document.getElementById('avatarMic');
    if (av) {
        av.classList.toggle('recording', mic.toAvatar && state === 'recording');
        av.classList.toggle('busy', mic.toAvatar && state === 'transcribing');
        av.setAttribute('aria-pressed', String(mic.toAvatar && state === 'recording'));
        av.disabled = state === 'transcribing';
    }
    document.getElementById('chatForm').classList.toggle('is-listening', !mic.toAvatar && state === 'recording');
    if (state === 'recording') {
        micButton.title = 'Tap to stop and send';
        micButton.setAttribute('aria-label', 'Stop recording and send');
    } else if (state === 'transcribing') {
        micButton.title = 'Transcribing\u2026';
        micInput().placeholder = 'Transcribing\u2026';
    } else {
        micButton.title = 'Voice message (tap to talk)';
        micButton.setAttribute('aria-label', 'Voice message');
        micInput().placeholder = mic.placeholder || micInput().placeholder;
        micButton.style.removeProperty('--lvl');
    }
}

function releaseMicHardware() {
    cancelAnimationFrame(mic.raf);
    try { if (mic.tap) { mic.tap.onaudioprocess = null; if (mic.tap.port) mic.tap.port.onmessage = null; mic.tap.disconnect(); } } catch (_) {}
    try { if (mic.mute) mic.mute.disconnect(); } catch (_) {}
    mic.tap = mic.mute = null;
    if (mic.stream) mic.stream.getTracks().forEach(t => t.stop());   // turns off the browser's "recording" indicator
    mic.stream = null;
    if (mic.ctx) { mic.ctx.close().catch(() => {}); mic.ctx = null; }
    mic.analyser = null;
}

// Raw microphone samples, collected straight from the audio graph (no compressed recording, so nothing has to be decoded later).
// The mic tap AudioWorklet lives in ui/vendor/lucy-pcm-tap.js (served by GET /vendor/...).

async function attachPcmTap(ctx, source) {
    const mute = ctx.createGain();            // the tap must be connected somewhere to run; silent, so no feedback
    mute.gain.value = 0;
    mute.connect(ctx.destination);
    if (ctx.audioWorklet && typeof AudioWorkletNode !== 'undefined') {
        try {
            await ctx.audioWorklet.addModule('/vendor/lucy-pcm-tap.js');      // a file, not a blob: (CSP)
            const node = new AudioWorkletNode(ctx, 'lucy-pcm-tap', {numberOfInputs: 1, numberOfOutputs: 1, channelCount: 1, channelCountMode: 'explicit'});
            node.port.onmessage = (e) => { if (mic.state === 'recording') mic.pcm.push(e.data); };
            source.connect(node);
            node.connect(mute);
            return {tap: node, mute};
        } catch (e) { console.warn('AudioWorklet unavailable, falling back:', e); }
    }
    const proc = ctx.createScriptProcessor(4096, 1, 1);       // older browsers
    proc.onaudioprocess = (e) => { if (mic.state === 'recording') mic.pcm.push(new Float32Array(e.inputBuffer.getChannelData(0))); };
    source.connect(proc);
    proc.connect(mute);
    return {tap: proc, mute};
}

async function startMic(toAvatar, hold) {
    if (mic.state !== 'idle') return;
    mic.toAvatar = toAvatar === true;
    mic.hold = hold === true;
    hushSpeech();                                     // E1: talking over Lucy stops her voice
    if (avatarIsOpen()) sendAvatarAct({look: 'user'});   // V4: she looks at you while you talk
    const why = micUnavailableReason();
    if (why) { showMicToast(why, 'error'); return; }

    let stream;
    try {
        stream = await openMicStream();                                     // V8 H: the microphone chosen in Settings > Devices
    } catch (e) {
        showMicToast(micPermissionMessage(e), 'error');
        return;
    }
    mic.stream = stream;
    mic.pcm = [];
    mic.cancelled = false;
    mic.heardSpeech = false;
    mic.placeholder = micInput().placeholder;

    try {
        const AC = window.AudioContext || window.webkitAudioContext;
        mic.ctx = new AC();
        if (mic.ctx.state === 'suspended') await mic.ctx.resume();
        mic.rate = mic.ctx.sampleRate;
        const source = mic.ctx.createMediaStreamSource(stream);
        mic.analyser = mic.ctx.createAnalyser();            // level meter: the glow on the button, and "you stopped talking"
        mic.analyser.fftSize = 1024;
        source.connect(mic.analyser);
        const t = await attachPcmTap(mic.ctx, source);
        mic.tap = t.tap;
        mic.mute = t.mute;
    } catch (e) {
        console.error('Could not start recording:', e);
        releaseMicHardware();
        showMicToast('This browser could not start recording.', 'error');
        return;
    }

    mic.startedAt = performance.now();
    mic.lastVoiceAt = mic.startedAt;
    setMicUi('recording');
    mic.raf = requestAnimationFrame(micTick);
}

function micTick() {
    if (mic.state !== 'recording') return;
    const now = performance.now();
    if (mic.analyser) {
        const buf = new Uint8Array(mic.analyser.fftSize);
        mic.analyser.getByteTimeDomainData(buf);
        let sum = 0;
        for (let i = 0; i < buf.length; i++) { const v = (buf[i] - 128) / 128; sum += v * v; }
        const rms = Math.sqrt(sum / buf.length);
        micButton.style.setProperty('--lvl', Math.min(1, rms * 6).toFixed(3));
        if (rms > 0.02) { mic.heardSpeech = true; mic.lastVoiceAt = now; }
        else if (MIC_SILENCE_MS && !mic.hold && mic.heardSpeech && now - mic.lastVoiceAt > MIC_SILENCE_MS) { stopMic(false); return; }
    }
    const secs = Math.floor((now - mic.startedAt) / 1000);
    micInput().placeholder = `Listening\u2026 ${Math.floor(secs / 60)}:${String(secs % 60).padStart(2, '0')}  \u00B7  tap the mic to send  \u00B7  Esc to cancel`;
    if (now - mic.startedAt > MIC_MAX_MS) { stopMic(false); return; }
    mic.raf = requestAnimationFrame(micTick);
}

function stopMic(cancel) {
    if (mic.state !== 'recording') return;
    if (avatarIsOpen()) sendAvatarAct({look: 'cursor'});
    mic.cancelled = !!cancel;
    const heldMs = performance.now() - mic.startedAt;
    const chunks = mic.pcm, rate = mic.rate;
    mic.pcm = [];
    releaseMicHardware();           // stops collecting and frees the microphone
    onMicStopped(chunks, rate, heldMs);
}

async function onMicStopped(chunks, rate, heldMs) {
    if (mic.cancelled || !chunks.length || heldMs < 400) {
        setMicUi('idle');
        if (!mic.cancelled && heldMs < 400) showMicToast('Hold on a little longer: tap the mic, speak, then tap it again.');
        return;
    }
    setMicUi('transcribing');
    try {
        const wav = await pcmToWav16k(chunks, rate);
        if (!wav) { showMicToast('That was too short to understand. Try again.'); return; }
        const form = new FormData();
        form.append('file', wav, 'voice.wav');
        const res = await fetch('/api/stt', {method: 'POST', headers: authHeaders(), body: form});
        if (!res.ok) {
            let detail = `Transcription failed (HTTP ${res.status}).`;
            try { const j = await res.json(); if (j && j.detail) detail = String(j.detail); } catch (_) {}
            showMicToast(detail, 'error');
            return;
        }
        const text = ((await res.json()).text || '').trim();
        if (!text) { showMicToast('I did not catch anything. Try again a little closer to the mic.'); return; }
        if (mic.toAvatar && !avatarIsOpen()) return;          // the window closed while this was being written down
        if (mic.hold) { avatarChatSend(text); return; }       // the round button: sent straight away
        const box = micInput();
        const existing = box.value.trim();
        box.value = existing ? existing + ' ' + text : text;
        box.dispatchEvent(new Event('input'));
        if (!MIC_AUTO_SEND) box.focus(); else if (mic.toAvatar) avatarChatSend(); else onSendClick();
    } catch (e) {
        console.error('Voice input failed:', e);
        showMicToast('Voice input failed: ' + (e && e.message ? e.message : 'unknown error'), 'error');
    } finally {
        setMicUi('idle');
    }
}

// Collected samples (at the microphone's own rate, usually 44.1 or 48 kHz) -> 16 kHz mono 16-bit WAV.
async function pcmToWav16k(chunks, rate) {
    let total = 0;
    for (const c of chunks) total += c.length;
    const all = new Float32Array(total);
    for (let i = 0, o = 0; i < chunks.length; o += chunks[i].length, i++) all.set(chunks[i], o);
    const outLen = Math.round(total * MIC_RATE / rate);
    if (outLen < MIC_RATE * 0.3) return null;
    if (rate === MIC_RATE) return encodeWav(all, MIC_RATE);
    try {
        const off = new OfflineAudioContext(1, outLen, MIC_RATE);       // the browser's own resampler
        const buf = off.createBuffer(1, total, rate);
        buf.copyToChannel(all, 0);
        const src = off.createBufferSource();
        src.buffer = buf;
        src.connect(off.destination);
        src.start();
        return encodeWav((await off.startRendering()).getChannelData(0), MIC_RATE);
    } catch (e) {
        console.warn('Browser resampler failed, using the simple one:', e);
        const ratio = rate / MIC_RATE, out = new Float32Array(outLen);
        for (let i = 0; i < outLen; i++) {                              // average the samples that fall into each output sample
            const a = Math.floor(i * ratio), b = Math.min(total, Math.max(a + 1, Math.floor((i + 1) * ratio)));
            let s = 0;
            for (let j = a; j < b; j++) s += all[j];
            out[i] = s / (b - a);
        }
        return encodeWav(out, MIC_RATE);
    }
}

function encodeWav(samples, rate) {
    const buf = new ArrayBuffer(44 + samples.length * 2);
    const v = new DataView(buf);
    const tag = (o, s) => { for (let i = 0; i < s.length; i++) v.setUint8(o + i, s.charCodeAt(i)); };
    tag(0, 'RIFF'); v.setUint32(4, 36 + samples.length * 2, true); tag(8, 'WAVE');
    tag(12, 'fmt '); v.setUint32(16, 16, true); v.setUint16(20, 1, true); v.setUint16(22, 1, true);
    v.setUint32(24, rate, true); v.setUint32(28, rate * 2, true); v.setUint16(32, 2, true); v.setUint16(34, 16, true);
    tag(36, 'data'); v.setUint32(40, samples.length * 2, true);
    for (let i = 0, o = 44; i < samples.length; i++, o += 2) {
        const s = Math.max(-1, Math.min(1, samples[i]));
        v.setInt16(o, s < 0 ? s * 0x8000 : s * 0x7FFF, true);
    }
    return new Blob([buf], {type: 'audio/wav'});
}

micButton.addEventListener('click', () => {
    if (mic.state === 'idle') startMic();
    else if (mic.state === 'recording') stopMic(false);
});
function avatarMicToggle() {
    if (mic.state === 'idle') startMic(true);
    else if (mic.state === 'recording') stopMic(false);
}
// Phone: the round button in the avatar window. Press, speak, press again: it is sent.
async function avatarTalk() {
    if (mic.state === 'recording') return stopMic(false);
    if (mic.state !== 'idle' || _avatarTalkStarting) return;
    if (_avatarChatBusy) { mic.toAvatar = mic.hold = true; return showMicToast('She is still answering. Try again in a moment.'); }
    _avatarTalkStarting = true;
    try { await startMic(true, true); } finally { _avatarTalkStarting = false; }
    if (mic.state === 'recording') showMicToast('Listening\u2026 press again to send.');
}
var _avatarTalkStarting = false;
document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape' && mic.state === 'recording') { e.preventDefault(); stopMic(true); }
});


// =====================================================================================================
// Library: everything that was shared in your chats (your uploads, files and images Lucy delivered).
// The server keeps one cached copy of each in Lucy_Core/cache (see src/lucy/server/library.py), so this
// works after a refresh or restart. Stickers are deliberately not in here: they live in assets/stickers.
// =====================================================================================================
const LIB_TABS = [
    {id: 'all', label: 'All', cats: []},
    {id: 'images', label: 'Images', cats: ['Images']},
    {id: 'code', label: 'Code', cats: ['Code']},
    {id: 'documents', label: 'Documents', cats: ['Documents']},
    {id: 'media', label: 'Audio & video', cats: ['Audio', 'Video']},
    {id: 'other', label: 'Other', cats: ['Archives', 'Other']},
];
const LIB_PAGE = 60;
const lib = {open: false, tab: 'all', items: [], total: 0, counts: {}, loading: false, seq: 0, error: '', io: null, searchTimer: 0};

function libraryFileUrl(sha) {
    return `/api/library/file/${sha}`;
}

function libraryEl(id) { return document.getElementById(id); }

function openLibrary() {
    lib.open = true;
    document.querySelector('.main-chat').classList.add('library-open');
    document.body.classList.add('library-open');
    const btn = libraryEl('libraryBtn');
    btn.classList.add('active');
    btn.setAttribute('aria-pressed', 'true');
    // "This session" only makes sense when a session exists (the start page has none yet)
    const scope = libraryEl('libScope');
    scope.disabled = !currentSessionId;
    if (!currentSessionId) scope.checked = false;
    libraryEl('libScopeRow').classList.toggle('disabled', !currentSessionId);
    if (mobileQuery.matches) closeMobileSidebar();
    loadLibrary(true);
}

function closeLibrary() {
    if (!lib.open) return;
    lib.open = false;
    document.querySelector('.main-chat').classList.remove('library-open');
    document.body.classList.remove('library-open');
    const btn = libraryEl('libraryBtn');
    btn.classList.remove('active');
    btn.setAttribute('aria-pressed', 'false');
    if (lib.io) { lib.io.disconnect(); lib.io = null; }
}

async function loadLibrary(reset = true) {
    if (reset) lib.items = [];
    const seq = ++lib.seq;
    lib.loading = true;
    lib.error = '';
    const tab = LIB_TABS.find(t => t.id === lib.tab) || LIB_TABS[0];
    const p = new URLSearchParams({limit: LIB_PAGE, offset: lib.items.length});
    if (tab.cats.length) p.set('category', tab.cats.join(','));
    const origin = libraryEl('libOrigin').value;
    if (origin) p.set('origin', origin);
    const q = libraryEl('libSearch').value.trim();
    if (q) p.set('q', q);
    if (window.deskLibPinned) p.set('pinned', '1');
    if (libraryEl('libScope').checked && currentSessionId) p.set('session_id', currentSessionId);
    try {
        const resp = await fetch('/api/library?' + p.toString(), {headers: authHeaders()});
        if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
        const data = await resp.json();
        if (seq !== lib.seq) return;                   // a newer request replaced this one
        lib.items = lib.items.concat(data.items || []);
        lib.total = data.total || 0;
        lib.counts = data.counts || {};
    } catch (e) {
        if (seq !== lib.seq) return;
        lib.error = e.message || 'Could not load the library.';
    } finally {
        if (seq === lib.seq) { lib.loading = false; renderLibrary(); }
    }
}

function libTabCount(tab) {
    if (!tab.cats.length) return lib.counts._all || 0;
    return tab.cats.reduce((n, c) => n + (lib.counts[c] || 0), 0);
}

function renderLibrary() {
    // tabs (with counts)
    const tabsEl = libraryEl('libTabs');
    tabsEl.innerHTML = '';
    LIB_TABS.forEach(t => {
        const b = document.createElement('button');
        b.type = 'button';
        b.className = 'lib-tab' + (t.id === lib.tab ? ' active' : '');
        b.setAttribute('role', 'tab');
        b.setAttribute('aria-selected', t.id === lib.tab ? 'true' : 'false');
        const n = libTabCount(t);
        b.innerHTML = `<span>${escapeHtml(t.label)}</span><span class="n">${n}</span>`;
        b.addEventListener('click', () => { lib.tab = t.id; loadLibrary(true); });
        tabsEl.appendChild(b);
    });
    libraryEl('libSub').textContent = lib.counts._all ? `${lib.counts._all} item${lib.counts._all === 1 ? '' : 's'}` : '';

    // grid
    if (lib.io) { lib.io.disconnect(); lib.io = null; }
    const grid = libraryEl('libGrid');
    grid.innerHTML = '';
    lib.items.forEach(item => grid.appendChild(libCard(item)));

    const empty = libraryEl('libEmpty');
    const filtered = !!(libraryEl('libSearch').value.trim() || libraryEl('libOrigin').value || libraryEl('libScope').checked || lib.tab !== 'all');
    empty.classList.toggle('show', !lib.items.length && !lib.loading);
    if (lib.error) {
        empty.innerHTML = '<strong>Could not load the library</strong>';
        empty.appendChild(document.createTextNode(lib.error));
    } else if (!lib.items.length) {
        empty.innerHTML = filtered
            ? '<strong>Nothing matches</strong>Try another filter or search.'
            : '<strong>Your library is empty</strong>Images and files you send, and code or files Lucy creates, show up here.<br>Stickers are not saved here (they already live in assets/stickers).';
    }
    libraryEl('libMore').classList.toggle('show', lib.items.length < lib.total);
}

function libSvg(path) {
    return `<svg class="ico" viewBox="0 0 24 24" aria-hidden="true">${path}</svg>`;
}

function libCard(item) {
    const card = document.createElement('div');
    card.className = 'lib-card';
    card.tabIndex = 0;
    card.setAttribute('role', 'button');
    card.title = item.name;

    const fileUrl = `${item.url}`;
    const thumb = document.createElement('div');
    thumb.className = 'lib-thumb';
    if (item.kind === 'images' && item.thumb_url) {
        const img = document.createElement('img');
        img.loading = 'lazy';
        img.decoding = 'async';
        img.alt = item.name;
        img.src = `${item.thumb_url}`;
        img.onerror = () => { img.onerror = null; img.src = fileUrl; };
        thumb.appendChild(img);
    } else {
        const badge = document.createElement('span');
        badge.className = 'lib-badge';
        badge.textContent = fileBadge(item.name);
        thumb.appendChild(badge);
        if (isTextFile(item.name) && item.size < 50 * 1024 * 1024) {
            thumb.classList.add('has-snippet');
            thumb._loadSnippet = () => {               // first lines of the file, loaded only when the card scrolls into view
                fetchTextFile(fileUrl, 3000).then(res => {
                    if (res.binary || !res.text) return;
                    const pre = document.createElement('pre');
                    pre.className = 'lib-snippet';
                    pre.textContent = splitLines(res.text).slice(0, 9).join('\n');
                    thumb.insertBefore(pre, thumb.firstChild);
                }).catch(() => {});
            };
            if ('IntersectionObserver' in window) {
                if (!lib.io) {
                    lib.io = new IntersectionObserver(entries => entries.forEach(en => {
                        if (en.isIntersecting) { lib.io.unobserve(en.target); en.target._loadSnippet && en.target._loadSnippet(); }
                    }), {root: libraryEl('libBody'), rootMargin: '200px'});
                }
                lib.io.observe(thumb);
            } else {
                thumb._loadSnippet();
            }
        }
    }
    card.appendChild(thumb);

    const info = document.createElement('div');
    info.className = 'lib-info';
    const nameEl = document.createElement('div');
    nameEl.className = 'lib-name';
    nameEl.textContent = item.name;
    const meta = document.createElement('div');
    meta.className = 'lib-meta';
    const typeLabel = (fileTypeInfo(item.name) || {}).label || item.category;
    meta.textContent = [typeLabel, item.size ? formatFileSize(item.size) : '', formatTimestamp(item.created_at)].filter(Boolean).join(' \u00B7 ');
    info.append(nameEl, meta);
    card.appendChild(info);

    const foot = document.createElement('div');
    foot.className = 'lib-foot';
    const origin = document.createElement('span');
    origin.className = 'lib-origin' + (item.origin === 'assistant' ? ' lucy' : '');
    origin.textContent = item.origin === 'assistant' ? 'Lucy' : 'You';
    const sess = document.createElement('button');
    sess.type = 'button';
    sess.className = 'lib-session';
    sess.textContent = item.session_title;
    sess.title = 'Open the session this came from';
    sess.addEventListener('click', (e) => { e.stopPropagation(); switchSession(item.session_id); });
    const dl = document.createElement('a');
    dl.className = 'lib-act';
    dl.title = 'Download';
    dl.href = `${item.url}?download=1`;
    dl.download = item.name;
    dl.innerHTML = libSvg('<path d="M12 4v11M7 11l5 5 5-5M5 20h14"/>');
    dl.addEventListener('click', (e) => e.stopPropagation());
    const del = document.createElement('button');
    del.type = 'button';
    del.className = 'lib-act danger';
    del.title = 'Remove from the library';
    del.innerHTML = libSvg('<path d="M4 7h16M10 11v6M14 11v6M6 7l1 13h10l1-13M9 7V4h6v3"/>');
    del.addEventListener('click', (e) => { e.stopPropagation(); deleteLibraryItem(item); });
    foot.append(origin, sess, dl, del);
    card.appendChild(foot);

    const open = () => openLibraryItem(item);
    card.addEventListener('click', open);
    card.addEventListener('keydown', (e) => { if (e.target === card && (e.key === 'Enter' || e.key === ' ')) { e.preventDefault(); open(); } });
    return card;
}

// Same viewers as in the chat: zoomable images, line-numbered code, plain details for everything else.
async function openLibraryItem(item) {
    const url = libraryFileUrl(item.sha);
    const file = {name: item.name, type: item.type, size: item.size, url};
    if (item.kind === 'images') { openImageViewer(file); return; }
    if (isTextFile(item.name)) {
        try {
            const res = await fetchTextFile(url);
            if (!res.binary) {
                openFileViewer({name: item.name, info: fileTypeInfo(item.name) || {lang: 'plaintext', label: 'Text'},
                                text: res.text, lines: splitLines(res.text), truncated: res.truncated, bytes: res.bytes, url});
                return;
            }
        } catch (e) { /* fall through to the details view, which still offers Download */ }
    }
    openGenericFileViewer(file);
}

async function deleteLibraryItem(item) {
    if (!confirm(`Remove "${item.name}" from the library?\nIt disappears from the chats that used it too.`)) return;
    try {
        const resp = await fetch(`/api/library/${item.sha}`, {method: 'DELETE', headers: authHeaders()});
        if (!resp.ok && resp.status !== 404) throw new Error(`HTTP ${resp.status}`);
        loadLibrary(true);
    } catch (e) {
        alert('Could not remove it: ' + (e.message || e));
    }
}

libraryEl('libSearch').addEventListener('input', () => {
    clearTimeout(lib.searchTimer);
    lib.searchTimer = setTimeout(() => loadLibrary(true), 250);
});
libraryEl('libOrigin').addEventListener('change', () => loadLibrary(true));
libraryEl('libScope').addEventListener('change', () => loadLibrary(true));
libraryEl('libMore').addEventListener('click', () => loadLibrary(false));
// capture phase: runs BEFORE the viewer's own Escape handler, so Escape closes only the viewer when one is open
document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape' && lib.open && !isFileViewerOpen()) closeLibrary();
}, true);

// A proactive message ("Open" on Lucy's toast): the page used to reload to show it, but a reload now lands on the
// start page, so open the session the message was written into instead.
window.addEventListener('lucy:proactive-open', async (e) => {
    const sid = e.detail && e.detail.session_id;
    if (!sid) return;
    e.preventDefault();
    await loadSessions();
    switchSession(sid, true);
});

// ---- Safety layer (P1): approval cards + Settings > Safety ----
const APPROVAL_DONE = {approve: 'Approved', always: 'Approved (always this chat)', deny: 'Denied', timeout: 'Timed out (denied)'};

function renderApprovalCard(req, sid) {
    const card = document.createElement('div');
    card.className = 'approval-card';
    card.dataset.approvalId = req.id;
    const title = document.createElement('div');
    title.className = 'approval-title';
    title.textContent = 'Lucy wants to: ' + (req.summary || req.tool);
    card.appendChild(title);
    if (req.reason) {
        const why = document.createElement('div');
        why.className = 'approval-reason';
        why.textContent = 'Why it asks: ' + req.reason;
        card.appendChild(why);
    }
    if (req.details) {
        const pre = document.createElement('pre');
        pre.className = 'approval-details' + (req.details_kind === 'diff' ? ' diff' : '');
        if (req.details_kind === 'diff') {
            req.details.split('\n').forEach(line => {
                const span = document.createElement('span');
                span.textContent = line + '\n';
                if (line.startsWith('+') && !line.startsWith('+++')) span.className = 'add';
                else if (line.startsWith('-') && !line.startsWith('---')) span.className = 'del';
                pre.appendChild(span);
            });
        } else {
            pre.textContent = req.details;
        }
        card.appendChild(pre);
    }
    const row = document.createElement('div');
    row.className = 'approval-actions';
    const btn = (label, decision, cls) => {
        const b = document.createElement('button');
        b.type = 'button';
        b.className = 'approval-btn ' + cls;
        b.textContent = label;
        b.onclick = () => answerApproval(req.id, decision, sid, card);
        row.appendChild(b);
    };
    btn('Approve', 'approve', 'ok');
    btn('Deny', 'deny', 'no');
    if (req.can_always) btn('Always allow in this chat', 'always', 'always');
    card.appendChild(row);
    return card;
}

async function answerApproval(id, decision, sid, card) {
    card.querySelectorAll('button').forEach(b => b.disabled = true);
    try {
        const resp = await fetchWithPin(`/api/safety/approvals/${encodeURIComponent(id)}`, {
            method: 'POST', headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({decision, session_id: sid})
        });
        if (resp.status === 403 || resp.status === 429) {           // PIN cancelled or wrong: let the user try again
            card.querySelectorAll('button').forEach(b => b.disabled = false);
            return;
        }
        if (resp.status === 404) { markApprovalResolved(id, 'gone'); return; }   // already answered or expired
        if (!resp.ok) throw new Error(await resp.text());
        markApprovalResolved(id, decision);
    } catch (e) {
        // Keep the card usable: the request is still waiting on the server (marking it "gone" left the turn stuck).
        card.querySelectorAll('button').forEach(b => b.disabled = false);
        let note = card.querySelector('.approval-error');
        if (!note) { note = document.createElement('div'); note.className = 'approval-error'; card.appendChild(note); }
        note.textContent = `Could not send your answer (${e.message || e}). Try again.`;
    }
}

function markApprovalResolved(id, decision) {
    document.querySelectorAll(`.approval-card[data-approval-id="${CSS.escape(id)}"]`).forEach(card => {
        card.querySelectorAll('button').forEach(b => b.disabled = true);
        const row = card.querySelector('.approval-actions');
        if (row) row.textContent = APPROVAL_DONE[decision] || 'No longer pending';
        card.classList.add('resolved', decision === 'approve' || decision === 'always' ? 'yes' : 'no');
        toolGroupAdd(card);                              // V6 UI: answered = folded away, like Claude
    });
}

// V6 UI: one folded group per reply, "Ran 3 commands, shared 1 file >": the answered approval cards and the names of
// the files she shared. Cards still waiting for your OK stay open; shared pictures still show below the group.
function toolGroupFor(container, before) {
    let g = container.querySelector(':scope > details.tool-group');
    if (!g) {
        g = document.createElement('details');
        g.className = 'tool-group';
        const sum = document.createElement('summary');
        sum.className = 'tool-group-summary';
        const body = document.createElement('div');
        body.className = 'tool-group-body';
        g.append(sum, body);
        container.insertBefore(g, before || null);
    }
    return g;
}
function toolGroupSummary(g) {
    const cards = g.querySelectorAll('.approval-card');
    const ran = g.querySelectorAll('.approval-card.yes').length;
    const no = cards.length - ran;
    const files = g.querySelectorAll('.tool-group-file').length;
    const steps = g.querySelectorAll('.tool-step').length;       // one per tool call
    const parts = [];
    if (steps) parts.push(`${steps} step${steps === 1 ? '' : 's'}`);
    if (ran) parts.push(`Ran ${ran} command${ran === 1 ? '' : 's'}`);
    if (no) parts.push(`${no} not run`);
    if (files) parts.push(`${parts.length ? 'shared' : 'Shared'} ${files} file${files === 1 ? '' : 's'}`);
    g.querySelector('.tool-group-summary').textContent = parts.join(', ') || 'Activity';
}
function toolGroupAdd(card) {
    const container = card.parentElement;
    if (!container || card.closest('details.tool-group')) {
        const g = card.closest('details.tool-group');
        if (g) toolGroupSummary(g);
        return;
    }
    const g = toolGroupFor(container, card);
    g.querySelector('.tool-group-body').appendChild(card);
    toolGroupSummary(g);
}
// The steps of one reply: one numbered line per tool call. textContent only: the arguments are data.
function toolGroupSteps(container, items) {
    const g = toolGroupFor(container, container.querySelector(':scope > details.tool-group') ? null : container.firstChild);
    const body = g.querySelector('.tool-group-body');
    for (const item of items) for (const tool of item.tools || []) {
        const line = document.createElement('div');
        line.className = 'tool-step';
        line.textContent = `${body.querySelectorAll('.tool-step').length + 1}. ${tool}`;
        body.appendChild(line);
    }
    toolGroupSummary(g);
}
function toolGroupNoteFile(container, name) {
    if (!container || !name) return;
    const first = container.querySelector(':scope > .approval-card, :scope > .file-preview, :scope > *');
    const g = toolGroupFor(container, container.querySelector(':scope > details.tool-group') ? null : first);
    const line = document.createElement('div');
    line.className = 'tool-group-file';
    line.textContent = 'Shared ' + name;
    g.querySelector('.tool-group-body').appendChild(line);
    toolGroupSummary(g);
}

// "Save to memory?" prompt, sent by the server as the SSE event {memory_prompt: {fact, session}}.
// Built with textContent only; Yes saves with POST /api/memory/save (API key in the header).
function renderMemoryPrompt(prompt) {
    const fact = String((prompt && prompt.fact) || '');
    const box = document.createElement('div');
    box.className = 'memory-prompt';
    const label = document.createElement('span');
    label.className = 'memory-prompt-label';
    label.textContent = 'Save to memory?';
    const factEl = document.createElement('span');
    factEl.className = 'memory-prompt-fact';
    factEl.textContent = fact;
    const yes = document.createElement('button');
    yes.type = 'button';
    yes.className = 'memory-prompt-btn yes';
    yes.textContent = 'Yes';
    const no = document.createElement('button');
    no.type = 'button';
    no.className = 'memory-prompt-btn';
    no.textContent = 'No';
    yes.addEventListener('click', async () => {
        yes.disabled = no.disabled = true;
        try {
            const resp = await fetch('/api/memory/save', {
                method: 'POST',
                headers: authHeaders({'Content-Type': 'application/json'}),
                body: JSON.stringify({fact, session: (prompt && prompt.session) || null}),
            });
            const data = await resp.json().catch(() => ({}));
            if (!resp.ok || data.status !== 'saved') {
                throw new Error(data.detail || data.error || `HTTP ${resp.status}`);
            }
            box.textContent = 'Saved to memory.';
            box.classList.add('done');
        } catch (e) {
            label.textContent = `Could not save (${e.message}). Try again?`;
            yes.disabled = no.disabled = false;
        }
    });
    no.addEventListener('click', () => box.remove());
    box.append(label, factEl, yes, no);
    return box;
}

async function loadSafety() {
    const sel = document.getElementById('safetyModeSelect');
    if (!sel) return;
    try {
        const resp = await fetch(`/api/safety/status`);
        const st = await resp.json();
        sel.innerHTML = st.modes.map(m => `<option value="${escapeHtml(m.id)}">${escapeHtml(m.label)}</option>`).join('');
        sel.value = st.mode;
        document.getElementById('safetyPauseToggle').checked = !!st.paused;
        const info = document.getElementById('safetyStatus');
        const bits = [];
        if (st.halted) bits.push('⚠ ' + st.halted);
        if (st.paused) bits.push('Agent is PAUSED: no tool runs anywhere.');
        (st.config_problems || []).forEach(p => bits.push('Config: ' + p));
        if (st.drives) {
            const order = {full: 0, storage: 1, ask: 2, off: 3};
            const ds = Object.keys(st.drives).filter(k => k !== 'other')
                .sort((a, b) => a.localeCompare(b))
                .map(k => k + ' ' + st.drives[k]);
            if (st.drives.other) ds.push('new drives ' + st.drives.other);
            bits.push('Drives: ' + ds.join(', ') + '  (full = free, storage = deleting asks, ask = every change asks)');
        }
        if ((st.write_folders || []).length) bits.push('Also writes without asking in: ' + st.write_folders.join(', '));
        info.textContent = bits.join('\n');
        loadSealState();
        loadSafetyBackups();
        loadBrokerStatus();
    } catch (e) {
        console.error('Failed to load safety status:', e);
    }
}

// Settings > Safety: accept changes YOU made to the safety files (same as seal.bat). Shown only when something differs from the lock.
async function loadSealState() {
    const group = document.getElementById('sealGroup');
    if (!group) return;
    try {
        const r = await fetch(`/api/safety/seal`);
        const s = await r.json();
        const files = s.pending || [];
        group.style.display = files.length ? '' : 'none';
        document.getElementById('sealFiles').textContent = files.join('\n');
    } catch (e) { group.style.display = 'none'; }
}

async function sealSafetyChanges() {
    const files = document.getElementById('sealFiles').textContent;
    const typed = await lucyPrompt('These safety files differ from the lock:\n\n' + files +
        '\n\nDid YOU make these changes and want to keep them? Type SEAL to accept.', {okLabel: 'Seal'});
    if (typed === null) return;
    if (typed.trim() !== 'SEAL') { alert('Not sealed.'); return; }
    const resp = await fetchWithPin(`/api/safety/seal`, {
        method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({confirm: 'SEAL'})
    });
    if (!resp.ok) { alert('Could not seal: ' + await resp.text()); return; }
    const s = await resp.json();
    flashSaved();
    if (s.needs_restart) alert('Sealed. Restart Lucy Core so the changed safety code is the code that runs.');
    loadSafety();
}

async function loadBrokerStatus() {
    const el = document.getElementById('brokerStatus');
    if (!el) return;
    try {
        const r = await fetch(`/api/safety/broker`);
        const b = await r.json();
        el.textContent = b.running ? 'Admin helper: running (starts on demand for admin actions, exits when idle).'
                                   : 'Admin helper: not running. It starts with a Windows UAC prompt the first time Lucy needs admin.';
    } catch (e) { el.textContent = ''; }
}

async function setSafetyMode(mode) {
    const resp = await fetchWithPin(`/api/safety/mode`, {
        method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({mode})
    });
    if (!resp.ok) alert('Could not change the mode: ' + await resp.text());
    else flashSaved();
    loadSafety();
}

async function setSafetyPaused(paused) {
    await fetchWithPin(`/api/safety/pause`, {
        method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({paused, kill_jobs: true})
    });
    flashSaved();
    loadSafety();
}

// ---- MCP servers (P4): the list under Settings > Connectors ----
async function loadMcp() {
    const body = document.getElementById('mcpServersBody');
    if (!body) return;
    try {
        const resp = await fetch(`/api/mcp/status`);
        const st = await resp.json();
        document.getElementById('mcpStatus').textContent = (st.problems || []).map(p => 'Config: ' + p).join('\n');
        const servers = st.servers || [];
        if (!servers.length) {
            body.innerHTML = '<tr><td colspan="3" class="settings-table-empty">No MCP servers in .core/mcp.json</td></tr>';
            return;
        }
        body.innerHTML = '';
        servers.forEach(s => {
            const tr = document.createElement('tr');
            const name = document.createElement('td');
            name.textContent = s.tools ? `${s.name} (${s.tools} tools)` : s.name;
            name.title = `${s.transport}, tools ask as: ${s.tier}`;
            const state = document.createElement('td');
            if (s.error) { state.textContent = '\u26A0 ' + s.error.slice(0, 80); state.title = s.error; }
            else if (!s.enabled) state.textContent = 'off';
            else if (s.running) state.textContent = 'running';
            else state.textContent = s.tools ? 'ready (starts when used)' : 'not listed yet';
            const act = document.createElement('td');
            act.className = 'settings-row-actions';
            const toggle = document.createElement('button');
            toggle.className = 'settings-row-btn';
            toggle.textContent = s.enabled ? 'Turn off' : 'Turn on';
            toggle.onclick = async () => { await mcpPost(s.key, 'enabled', {enabled: !s.enabled}); flashSaved(); setTimeout(loadMcp, 1500); };
            act.appendChild(toggle);
            if (s.enabled) {
                const refresh = document.createElement('button');
                refresh.className = 'settings-row-btn';
                refresh.textContent = 'Refresh';
                refresh.onclick = async () => { refresh.textContent = '...'; await mcpPost(s.key, 'refresh', {}); loadMcp(); };
                act.appendChild(refresh);
            }
            tr.append(name, state, act);
            body.appendChild(tr);
        });
    } catch (e) {
        console.error('Failed to load MCP servers:', e);
    }
}

async function mcpPost(key, action, payload) {
    const resp = await fetch(`/api/mcp/${encodeURIComponent(key)}/${action}`, {
        method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(payload)
    });
    if (!resp.ok) {
        let msg = await resp.text();
        try { msg = JSON.parse(msg).detail || msg; } catch (e) {}
        alert(`MCP ${key}: ${msg}`);
    }
}

async function loadSafetyBackups() {
    const body = document.getElementById('safetyBackupsBody');
    if (!body) return;
    const resp = await fetch(`/api/safety/backups?limit=30`);
    const data = await resp.json();
    const items = data.backups || [];
    if (!items.length) {
        body.innerHTML = '<tr><td colspan="3" class="settings-table-empty">No file changes yet</td></tr>';
        return;
    }
    body.innerHTML = '';
    items.forEach(b => {
        const tr = document.createElement('tr');
        const what = document.createElement('td');
        what.textContent = `${b.ts}  ${b.kind === 'created' ? 'created' : 'changed'}  ${b.path}`;
        what.title = `${b.tool} (${b.id})`;
        const tool = document.createElement('td');
        tool.textContent = b.tool;
        const act = document.createElement('td');
        const btn = document.createElement('button');
        btn.className = 'settings-action-btn';
        btn.textContent = 'Restore';
        btn.onclick = async () => {
            if (!confirm(`Put ${b.path} back the way it was before this change?`)) return;
            const r = await fetchWithPin(`/api/safety/backups/${encodeURIComponent(b.id)}/restore`, {method: 'POST'});
            const res = await r.json();
            alert(res.message || (res.ok ? 'Restored' : 'Failed'));
            loadSafetyBackups();
        };
        act.appendChild(btn);
        tr.append(what, tool, act);
        body.appendChild(tr);
    });
}

// ---- Persona (P6): Lucy's SELF notes, change log with Revert, daily note ----
async function loadPersona() {
    const status = document.getElementById('personaStatus');
    if (!status) return;
    try {
        const st = await (await fetch(`/api/persona`)).json();
        const r = st.reflection || {};
        const bits = [`SELF: ${st.chars}/${st.chars_max} characters.`];
        const e = st.edits_today || {};
        bits.push(`Edits today: chat ${e.agent || 0}/${(st.daily_limits || {}).agent}, reflection ${e.reflection || 0}/${(st.daily_limits || {}).reflection}.`);
        if (r.last_run) bits.push(`Last reflection: ${new Date(r.last_run * 1000).toLocaleString()} (${r.last_reason}, ${r.last_status}).`);
        else bits.push(r.enabled ? 'No reflection yet: it runs once a day, when you have been away 20 minutes and a model is loaded.' : 'Automatic reflection is off (LUCY_REFLECT=0).');
        if (st.flagged_memories) bits.push(`${st.flagged_memories} memories may contradict another one (see the daily note).`);
        (st.problems || []).forEach(p => bits.push('Note: ' + p));
        status.textContent = bits.join('\n');
        const self = (st.sections || []).filter(s => s.items.length)
            .map(s => s.title + ':\n' + s.items.map(i => '  - ' + i).join('\n')).join('\n');
        document.getElementById('personaSelf').textContent = self || 'SELF is empty so far.';
        loadDream();
        loadPersonaChanges();
        loadPersonaNote();
    } catch (e) {
        console.error('Failed to load persona:', e);
    }
}

// V9 K: what she suggests learning. Nothing changes until you answer; one at a time.
async function loadDream(problem) {
    let data = {};
    try {
        const r = await fetch(`/api/persona/dream`);
        if (r.ok) data = await r.json();
    } catch (e) { return; }
    const item = data.next, n = data.pending || 0;
    let pill = document.getElementById('dreamPill');
    if (!pill) {
        pill = document.createElement('button');
        pill.id = 'dreamPill';
        pill.type = 'button';
        pill.className = 'dream-pill';
        pill.onclick = () => { openSettings(); switchSettingsTab('persona'); };
        document.body.appendChild(pill);
    }
    pill.hidden = !n;
    pill.textContent = `${n} suggestion${n === 1 ? '' : 's'} from her`;
    const card = document.getElementById('dreamCard');
    if (!card) return;
    card.hidden = false;
    card.textContent = '';
    const line = (cls, text) => {
        const el = document.createElement('div');
        el.className = cls;
        el.textContent = text;
        card.appendChild(el);
        return el;
    };
    if (!item) {
        line('dream-why', 'No suggestions waiting. Once a day, after 20 quiet minutes, she looks for things to learn.');
        return;
    }
    line('dream-count', `She suggests (1 of ${n})`);
    line('dream-title', item.title);
    if (item.data && item.data.details) line('dream-details', item.data.details);
    line('dream-why', 'Why: ' + item.why);
    if (problem) line('dream-problem', problem);
    const buttons = line('settings-toolbar', '');
    for (const [label, decision] of [['Approve', 'approve'], ['Decline', 'decline']]) {
        const b = document.createElement('button');
        b.type = 'button';
        b.className = 'settings-action-btn';
        b.textContent = label;
        b.onclick = async () => {
            buttons.querySelectorAll('button').forEach(x => { x.disabled = true; });
            const r = await fetch(`/api/persona/dream/${item.id}`, {
                method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({decision})});
            const d = r.ok ? {} : await r.json().catch(() => ({}));
            if (r.status === 409) loadDream(d.detail || 'Could not do that.');
            else loadPersona();
        };
        buttons.appendChild(b);
    }
}
loadDream();
document.addEventListener('visibilitychange', () => { if (document.visibilityState === 'visible') loadDream(); });

async function loadPersonaChanges() {
    const body = document.getElementById('personaChangesBody');
    if (!body) return;
    const data = await (await fetch(`/api/persona/changelog?limit=30`)).json();
    const items = (data.entries || []).filter(e => e.op !== 'revert');
    if (!items.length) {
        body.innerHTML = '<tr><td colspan="3" class="settings-table-empty">No changes yet</td></tr>';
        return;
    }
    body.innerHTML = '';
    items.forEach(en => {
        const tr = document.createElement('tr');
        const what = document.createElement('td');
        what.textContent = `#${en.id} ${en.ts}  ${en.op} [${en.section}]  ${(en.diff || '').replace(/\n/g, '  ')}`;
        what.title = en.reason || '';
        if (en.reverted) what.style.opacity = '0.5';
        const by = document.createElement('td');
        by.textContent = en.actor;
        const act = document.createElement('td');
        if (en.revertible) {
            const btn = document.createElement('button');
            btn.className = 'settings-action-btn';
            btn.textContent = 'Revert';
            btn.onclick = async () => {
                const r = await fetch(`/api/persona/revert`, {
                    method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({id: en.id})});
                if (!r.ok) { const d = await r.json().catch(() => ({})); alert(d.detail || 'Could not revert'); }
                loadPersona();
            };
            act.appendChild(btn);
        } else if (en.reverted) {
            act.textContent = 'reverted';
        }
        tr.append(what, by, act);
        body.appendChild(tr);
    });
}

async function loadPersonaNote() {
    const el = document.getElementById('personaNote');
    if (!el) return;
    const data = await (await fetch(`/api/persona/notes?days=1`)).json();
    const n = (data.notes || [])[0];
    el.textContent = n ? n.text : 'No daily note yet.';
}

async function runReflectionNow() {
    const btn = document.getElementById('personaReflectBtn');
    btn.disabled = true;
    const old = btn.textContent;
    btn.textContent = 'Reflecting...';
    try {
        const r = await fetch(`/api/persona/reflect`, {method: 'POST'});
        const d = await r.json();
        if (!r.ok) alert(d.detail || 'Could not reflect');
        else if (d.status === 'model_unavailable') alert('The model is not running. Start it in Settings > Model first.');
    } catch (e) {
        alert('Reflection failed: ' + e);
    }
    btn.disabled = false;
    btn.textContent = old;
    loadPersona();
}

// ---- Evolve (P7): Lane B proposals (Approve / Reject / diff), applied releases (Rollback), Lucy's own tools ----
async function evolvePost(url, body) {
    const r = await fetch(`${url}`, {method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify(body || {})});
    const d = await r.json().catch(() => ({}));
    if (!r.ok) alert(d.detail || 'That did not work');
    return r.ok ? d : null;
}

function evolveBtn(label, onclick) {
    const b = document.createElement('button');
    b.className = 'settings-action-btn';
    b.textContent = label;
    b.onclick = onclick;
    return b;
}

function evolveRows(bodyId, items, empty, render) {
    const body = document.getElementById(bodyId);
    if (!body) return;
    if (!items.length) { body.innerHTML = `<tr><td colspan="3" class="settings-table-empty">${empty}</td></tr>`; return; }
    body.innerHTML = '';
    items.forEach(it => {
        const tr = document.createElement('tr');
        const [what, status, act] = [document.createElement('td'), document.createElement('td'), document.createElement('td')];
        render(it, what, status, act);
        tr.append(what, status, act);
        body.appendChild(tr);
    });
}

async function loadEvolve() {
    let st;
    try { st = await (await fetch(`/api/selfdev/status`)).json(); }
    catch (e) { console.error('Failed to load Evolve:', e); return; }
    const props = (st.proposals || []).filter(p => !['discarded', 'rejected'].includes(p.status)).slice(0, 15);
    evolveRows('evolveProposalsBody', props, 'None', (p, what, status, act) => {
        what.textContent = `${p.id}  ${p.title}`;
        what.title = p.reason || '';
        status.textContent = p.status + (p.failure ? ` (${p.failure})` : '');
        act.appendChild(evolveBtn('Diff', () => showEvolveDiff(p.id)));
        if (p.status === 'ready') {
            act.appendChild(evolveBtn('Approve', async () => {
                if (!confirm(`Apply "${p.title}" to Lucy Core? Lucy must be restarted afterwards. You can roll it back.`)) return;
                if (await evolvePost(`/api/selfdev/proposals/${p.id}/approve`)) alert('Applied. Restart Lucy Core to use it.');
                loadEvolve();
            }));
            act.appendChild(evolveBtn('Reject', async () => { await evolvePost(`/api/selfdev/proposals/${p.id}/reject`); loadEvolve(); }));
        }
    });
    evolveRows('evolveReleasesBody', (st.releases || []).slice(0, 10), 'None', (m, what, status, act) => {
        what.textContent = `${m.id}  ${m.title || ''}`;
        status.textContent = m.status;
        if (m.status === 'applied') act.appendChild(evolveBtn('Roll back', async () => {
            if (!confirm(`Put back the files from before "${m.title}"? Restart Lucy afterwards.`)) return;
            if (await evolvePost('/api/selfdev/rollback', {id: m.id})) alert('Rolled back. Restart Lucy Core.');
            loadEvolve();
        }));
    });
    const tiers = ['read', 'write', 'exec', 'system', 'network'];
    evolveRows('evolveToolsBody', st.tools || [], 'None yet', (t, what, status, act) => {
        what.textContent = `${t.name} v${t.version} [${t.enabled ? t.status : 'off'}] ${t.description}  (used ${t.uses_total}x, ${t.fails_total} failures)`;
        what.title = (t.reason ? 'Why: ' + t.reason : '') + (t.disabled_reason ? '\nOff: ' + t.disabled_reason : '') + `\nNeeds: ${(t.needs || []).join(', ') || 'nothing'}`;
        const sel = document.createElement('select');
        tiers.slice(tiers.indexOf(t.tier_floor)).forEach(x => { const o = document.createElement('option'); o.value = o.textContent = x; sel.appendChild(o); });
        sel.value = t.tier;
        sel.title = 'read / write = runs without asking (in the default mode); exec and up = asks first';
        sel.onchange = async () => { await evolvePost(`/api/selfdev/tools/${t.name}/tier`, {tier: sel.value}); loadEvolve(); };
        status.appendChild(sel);
        act.appendChild(evolveBtn(t.enabled ? 'Switch off' : 'Switch on', async () => {
            await evolvePost(`/api/selfdev/tools/${t.name}/${t.enabled ? 'disable' : 'enable'}`); loadEvolve();
        }));
        if (t.version > 1) act.appendChild(evolveBtn('Previous version', async () => { await evolvePost(`/api/selfdev/tools/${t.name}/revert`); loadEvolve(); }));
    });
    const ideas = st.ideas || {};
    const el = document.getElementById('evolveIdeas');
    if (el) el.textContent = !ideas.ran ? 'No trace review yet (it runs weekly).'
        : `Trace review ${ideas.window} (${ideas.events} events):\n` + ((ideas.ideas || []).map(i => `${i.n}. [${i.kind}] ${i.title}\n   ${i.suggestion}`).join('\n') || 'Nothing stood out.')
          + '\nTo work on one, ask Lucy in the chat, e.g. "work on improvement idea 1".';
}

async function showEvolveDiff(id) {
    const el = document.getElementById('evolveDiff');
    const r = await fetch(`/api/selfdev/proposals/${id}`);
    const p = await r.json();
    const c = p.checks || {};
    el.textContent = `${p.id} ${p.title}\nWhy: ${p.reason}\nTests: ${c.tests_ok === undefined ? '-' : (c.tests_ok ? 'passed' : 'FAILED')}  `
        + `Trial run: ${c.canary_ok === undefined ? '-' : (c.canary_ok ? 'passed' : 'FAILED')}\n${(p.events || []).join('\n')}\n\n${p.diff || '(no diff yet)'}`;
}

async function runTraceReview() {
    const btn = document.getElementById('evolveMineBtn');
    btn.disabled = true;
    await evolvePost('/api/selfdev/mine');
    btn.disabled = false;
    loadEvolve();
}

// ---- Tasks (P8): the job queue. Approve / Deny / Always for a parked step, OK-to-start, Run now, Continue, Cancel ----
let tasksTimer = null;
function startTasksPolling() { loadTasks(); stopTasksPolling(); tasksTimer = setInterval(loadTasks, 5000); }
function stopTasksPolling() { if (tasksTimer) { clearInterval(tasksTimer); tasksTimer = null; } }

async function tasksCall(method, url, body) {
    const r = await fetch(`${url}`, {method, headers: {'Content-Type': 'application/json'},
        body: body === undefined ? undefined : JSON.stringify(body)});
    const d = await r.json().catch(() => ({}));
    if (!r.ok) alert(d.detail || 'That did not work');
    return r.ok ? d : null;
}

async function loadTasks() {
    let d;
    try { d = await (await fetch(`/api/jobs`)).json(); }
    catch (e) { console.error('Failed to load tasks:', e); return; }
    const st = d.status || {};
    const today = st.today || {}, caps = st.caps || {};
    const stEl = document.getElementById('tasksStatus');
    if (stEl) stEl.textContent = `${st.enabled ? 'On' : 'OFF (jobs.enabled in proactive.yaml)'} - ${st.active || 0} active, ${st.parked || 0} waiting for you. `
        + `Today: ${today.runs || 0}/${caps.runs || '-'} runs, ${today.tool_calls || 0}/${caps.tool_calls || '-'} tool calls.`;
    const body = document.getElementById('tasksBody');
    if (!body) return;
    const jobs = (d.jobs || []).filter(j => !j.system).concat((d.jobs || []).filter(j => j.system));
    if (!jobs.length) { body.innerHTML = '<tr><td colspan="3" class="settings-table-empty">No tasks</td></tr>'; return; }
    body.innerHTML = '';
    jobs.forEach(j => {
        const tr = document.createElement('tr');
        const [what, status, act] = [document.createElement('td'), document.createElement('td'), document.createElement('td')];
        const t = document.createElement('strong');
        t.textContent = `#${j.id} ${j.title}`;
        what.appendChild(t);
        const meta = [j.system ? 'upkeep' : (j.access === 'full' ? 'full tools' : 'read-only'), j.repeat, j.due_in ? `next in ${j.due_in}` : ''].filter(Boolean).join(' - ');
        const sub = document.createElement('div');
        sub.className = 'llm-status';
        sub.textContent = (j.goal && !j.system ? j.goal.slice(0, 140) + ' | ' : '') + meta;
        what.appendChild(sub);
        if (j.parked) {
            const p = document.createElement('pre');
            p.className = 'llm-status safety-status';
            p.textContent = `Waiting for your OK: ${j.parked.summary}\n${j.parked.reason || ''}\n${j.parked.details || ''}`.slice(0, 1500);
            what.appendChild(p);
        } else if (j.progress && j.progress.length && !j.system) {
            const p = document.createElement('div');
            p.className = 'llm-status';
            p.textContent = j.progress.map(x => x.text).slice(-2).join(' / ');
            what.appendChild(p);
        }
        if (j.last_result && !j.system && j.status !== 'running') {
            const r = document.createElement('div');
            r.className = 'llm-status';
            r.textContent = 'Last result: ' + j.last_result.slice(0, 200);
            what.appendChild(r);
        }
        const u = j.usage || {}, b = j.budget || {};
        status.textContent = j.status_label + (j.running || j.status === 'parked' || j.status === 'stopped'
            ? ` (${u.tool_calls || 0}/${b.tool_calls || '-'} calls, ${Math.floor((u.seconds || 0) / 60)}/${Math.floor((b.seconds || 0) / 60)} min)` : '')
            + (j.last_error && j.status !== 'done' ? ` - ${j.last_error.slice(0, 80)}` : '');
        const go = (label, fn) => act.appendChild(evolveBtn(label, async () => { await fn(); loadTasks(); }));
        if (j.status === 'parked' && j.parked) {
            go('Approve', () => tasksCall('POST', `/api/jobs/${j.id}/decision`, {decision: 'approve', approval_id: j.parked.id}));
            go('Deny', () => tasksCall('POST', `/api/jobs/${j.id}/decision`, {decision: 'deny', approval_id: j.parked.id}));
            if (j.parked.can_always) go('Always for this task', () => tasksCall('POST', `/api/jobs/${j.id}/decision`, {decision: 'always', approval_id: j.parked.id}));
        }
        if (j.status === 'waiting_ok') go('OK to start', () => tasksCall('POST', `/api/jobs/${j.id}/ok`));
        if (j.status === 'scheduled') go('Run now', () => tasksCall('POST', `/api/jobs/${j.id}/run`));
        if (j.status === 'stopped') go('Continue', () => tasksCall('POST', `/api/jobs/${j.id}/extend`, {}));
        if (['done', 'failed', 'cancelled'].includes(j.status)) go('Remove', () => tasksCall('DELETE', `/api/jobs/${j.id}`));
        else go('Cancel', () => tasksCall('POST', `/api/jobs/${j.id}/cancel`));
        tr.append(what, status, act);
        body.appendChild(tr);
    });
}

async function addTask() {
    const goal = document.getElementById('taskGoal').value.trim();
    if (!goal) return;
    const d = await tasksCall('POST', '/api/jobs', {goal, when: document.getElementById('taskWhen').value.trim() || null,
        repeat: document.getElementById('taskRepeat').value || null, access: document.getElementById('taskFull').checked ? 'full' : 'read'});
    if (d) { document.getElementById('taskGoal').value = ''; document.getElementById('taskWhen').value = ''; loadTasks(); }
}

// =====================================================================================================================
// P9 - desktop-style features (projects, edit/regenerate/branch, / commands and @files, usage meter, plan mode, rewind,
// Library pins/cap/side pane, settings overview, export, quick entry). Backend: /api/projects, /api/desk/*, /api/library.
// =====================================================================================================================
const PLAN_APPROVE_TEXT = 'Plan approved. Carry it out now, step by step, and tell me when it is done.';
const desk = {projects: [], sessionProject: {}, active: null, commands: null, plan: false, opts: {}, skipPre: false,
              lastText: '', llm: null, popKind: '', popItems: [], popIdx: 0, fileTimer: 0};

async function deskApi(method, url, body) {
    const o = {method, headers: authHeaders(body && !(body instanceof FormData) ? {'Content-Type': 'application/json'} : {})};
    if (body) o.body = body instanceof FormData ? body : JSON.stringify(body);
    const r = await fetch(url, o);
    if (!r.ok) {
        let d = '';
        try { d = (await r.json()).detail; } catch (e) { /* no body */ }
        throw new Error(d || ('HTTP ' + r.status));
    }
    return r.json();
}
function deskEl(tag, cls, text) {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text !== undefined) e.textContent = text;
    return e;
}
function deskOverlay(title, onClose) {
    const ov = deskEl('div', 'settings-overlay');
    ov.style.display = 'flex';
    const modal = deskEl('div', 'settings-modal desk-modal');
    const head = deskEl('div', 'settings-header');
    const h = deskEl('h3', '', title);
    const x = deskEl('button', 'close-x-btn', '\u00D7');
    const close = () => { ov.remove(); if (onClose) onClose(); };
    x.onclick = close;
    ov.addEventListener('click', (e) => { if (e.target === ov) close(); });
    head.append(h, x);
    const body = deskEl('div', 'desk-modal-body');
    modal.append(head, body);
    ov.appendChild(modal);
    document.body.appendChild(ov);
    return {body, close};
}
function deskField(label, el) {
    const g = deskEl('div', 'setting-group');
    g.append(deskEl('label', '', label), el);
    return g;
}

// ---------------------------------------------------------------- 1. projects
async function deskLoadProjects() {
    try {
        const d = await deskApi('GET', '/api/projects');
        desk.projects = d.projects || [];
        desk.sessionProject = d.sessions || {};
        if (desk.active && !desk.projects.some(p => p.id === desk.active)) desk.active = null;
    } catch (e) { console.error('projects:', e); }
    deskRenderProjects();
    renderHistory();
    deskUpdateChip();
}
function deskShowSession(id) {
    return !desk.active || desk.sessionProject[id] === desk.active;
}
function deskRenderProjects() {
    const list = document.getElementById('deskProjectList');
    if (!list) return;
    list.innerHTML = '';
    const add = (id, name, count) => {
        const row = deskEl('div', 'desk-proj' + (desk.active === id ? ' active' : ''));
        row.tabIndex = 0;
        const n = deskEl('span', 'desk-proj-name', name);
        const c = deskEl('span', 'desk-proj-count', count === null ? '' : String(count));
        row.append(n, c);
        if (id) {
            const edit = deskEl('button', 'desk-mini-btn', '\u270E');
            edit.title = 'Edit project';
            edit.onclick = (e) => { e.stopPropagation(); deskProjectModal(id); };
            row.appendChild(edit);
        }
        row.onclick = () => { desk.active = id; deskRenderProjects(); renderHistory(); };
        list.appendChild(row);
    };
    add(null, 'All chats', null);
    desk.projects.forEach(p => add(p.id, p.name, p.chats));
}
function deskUpdateChip() {
    const chip = document.getElementById('deskProjectChip');
    if (!chip) return;
    const pid = currentSessionId ? desk.sessionProject[currentSessionId] : null;
    const p = desk.projects.find(x => x.id === pid);
    chip.hidden = !p;
    chip.textContent = p ? '\uD83D\uDCC1 ' + p.name : '';
}
async function deskOnSession(sid) {
    const s = sessions[sid] || {};
    const fresh = !(s.message_count || 0) && !(s.messages || []).length;
    if (desk.active && fresh && !desk.sessionProject[sid]) {
        try {
            await deskApi('POST', '/api/projects/assign', {session_id: sid, project_id: desk.active});
            desk.sessionProject[sid] = desk.active;
            renderHistory();
            deskUpdateChip();
        } catch (e) { console.error('assign:', e); }
    }
}
async function deskProjectModal(pid) {
    let p = {name: '', folder: '', instructions: '', files: [], notes: []};
    if (pid) { try { p = await deskApi('GET', '/api/projects/' + pid); } catch (e) { alert(e.message); return; } }
    const {body, close} = deskOverlay(pid ? 'Project' : 'New project');
    const name = deskEl('input'); name.type = 'text'; name.value = p.name; name.placeholder = 'Project name';
    const folder = deskEl('input'); folder.type = 'text'; folder.value = p.folder || ''; folder.placeholder = 'C:/path/to/folder (optional)';
    const instr = deskEl('textarea', 'desk-textarea'); instr.rows = 5; instr.value = p.instructions || '';
    instr.placeholder = 'Standing instructions Lucy follows in every chat of this project';
    body.append(deskField('Name', name), deskField('Folder (Lucy works here by default)', folder), deskField('Instructions', instr));
    const save = deskEl('button', 'settings-row-btn', pid ? 'Save' : 'Create project');
    save.onclick = async () => {
        try {
            const payload = {name: name.value, folder: folder.value, instructions: instr.value};
            const res = pid ? await deskApi('PATCH', '/api/projects/' + pid, payload) : await deskApi('POST', '/api/projects', payload);
            close(); await deskLoadProjects();
            if (!pid) { desk.active = res.id; deskRenderProjects(); renderHistory(); }
        } catch (e) { alert(e.message); }
    };
    body.appendChild(save);
    if (pid) {
        const files = deskEl('div', 'desk-list');
        const fresh = async () => { close(); deskProjectModal(pid); };
        (p.files || []).forEach(f => {
            const r = deskEl('div', 'desk-list-row');
            r.append(deskEl('span', '', f.name + (f.missing ? ' (missing)' : '')));
            const rm = deskEl('button', 'settings-row-btn', 'Remove');
            rm.onclick = async () => { await deskApi('DELETE', `/api/projects/${pid}/files/${f.sha}`); fresh(); };
            r.appendChild(rm); files.appendChild(r);
        });
        const up = deskEl('input'); up.type = 'file';
        up.onchange = async () => {
            if (!up.files[0]) return;
            const fd = new FormData(); fd.append('file', up.files[0]);
            try { await deskApi('POST', `/api/projects/${pid}/files`, fd); fresh(); } catch (e) { alert(e.message); }
        };
        body.append(deskEl('h4', 'desk-sub', 'Files'), files, up);
        const notes = deskEl('div', 'desk-list');
        if (!(p.notes || []).length) notes.appendChild(deskEl('div', 'desk-hint', 'Nothing yet. When Lucy remembers something in this project it shows up here.'));
        (p.notes || []).forEach(n => {
            const r = deskEl('div', 'desk-list-row');
            r.append(deskEl('span', '', n.text));
            const rm = deskEl('button', 'settings-row-btn', 'Forget');
            rm.onclick = async () => { await deskApi('DELETE', `/api/projects/${pid}/notes/${n.id}`); fresh(); };
            r.appendChild(rm); notes.appendChild(r);
        });
        body.append(deskEl('h4', 'desk-sub', 'Project notes (its own memory)'), notes);
        if (p.folder) body.append(deskEl('h4', 'desk-sub', 'Changes not committed yet (git)'), deskChangesBox(pid, close));
        const del = deskEl('button', 'settings-row-btn danger', 'Delete project (chats are kept)');
        del.onclick = async () => {
            if (!confirm('Delete this project? Its chats stay, without a project.')) return;
            await deskApi('DELETE', '/api/projects/' + pid); close(); deskLoadProjects();
        };
        body.appendChild(del);
    }
}
// D2: the project's uncommitted git changes, and a button that sends them to Lucy for a review in a new chat.
function deskChangesBox(pid, closeModal) {
    const box = deskEl('div', 'desk-list desk-changes');
    box.appendChild(deskEl('div', 'desk-hint', 'Checking git...'));
    deskApi('GET', `/api/projects/${pid}/changes`).then(ch => {
        box.replaceChildren();
        if (!ch.repo) { box.appendChild(deskEl('div', 'desk-hint', ch.error || 'Not a git repository.')); return; }
        if (ch.clean) { box.appendChild(deskEl('div', 'desk-hint', `Branch ${ch.branch}: nothing to commit.`)); return; }
        box.appendChild(deskEl('div', 'desk-hint', `Branch ${ch.branch}: ${ch.files.length} changed, ${ch.untracked.length} new`));
        ch.files.concat(ch.untracked.map(u => ({status: 'new', path: u}))).slice(0, 40).forEach(f => {
            const r = deskEl('div', 'desk-list-row');
            r.append(deskEl('span', 'desk-change-status', f.status), deskEl('span', '', f.path));
            box.appendChild(r);
        });
        const review = deskEl('button', 'settings-row-btn', 'Ask Lucy to review these changes');
        review.onclick = () => {
            if (!ch.review_message) return;
            closeModal();
            desk.active = pid;
            deskRenderProjects();
            newSession();
            setTimeout(() => deskSend(ch.review_message), 50);
        };
        box.appendChild(review);
    }).catch(e => { box.replaceChildren(deskEl('div', 'desk-hint', 'Could not read the changes: ' + e.message)); });
    return box;
}
function deskPickProject(sid) {
    const {body, close} = deskOverlay('Move chat to a project');
    const mk = (id, label) => {
        const b = deskEl('button', 'settings-row-btn desk-pick', label);
        b.onclick = async () => {
            try { await deskApi('POST', '/api/projects/assign', {session_id: sid, project_id: id}); } catch (e) { alert(e.message); }
            close(); deskLoadProjects();
        };
        body.appendChild(b);
    };
    mk(null, 'No project');
    desk.projects.forEach(p => mk(p.id, p.name));
}
function deskDecorateSession(item, sid) {
    const menu = item.querySelector('.session-menu');
    if (!menu) return;
    const mk = (label, fn) => {
        const b = deskEl('button', 'session-menu-item', label);
        b.type = 'button'; b.setAttribute('role', 'menuitem');
        b.onclick = (e) => { e.stopPropagation(); closeSessionMenus(); fn(); };
        menu.insertBefore(b, menu.firstChild);
    };
    mk('Move to project\u2026', () => deskPickProject(sid));
    mk('Export as JSON', () => deskExport('json', sid));
    mk('Export as Markdown', () => deskExport('md', sid));
}

// ---------------------------------------------------------------- 2. edit / regenerate / branch (+ 11 export)
function deskExport(fmt, sid) {
    sid = sid || currentSessionId;
    if (!sid) { alert('Open a chat first.'); return; }
    const a = document.createElement('a');
    a.href = `/api/desk/sessions/${encodeURIComponent(sid)}/export?format=${fmt}`;
    a.download = '';
    document.body.appendChild(a); a.click(); a.remove();
}
function deskSend(text, opts) {
    if (isStreaming) { alert('Wait for the reply to finish (or press Stop) first.'); return; }
    messageInput.value = text;
    autosizeInput();
    desk.opts = opts || {};
    desk.skipPre = true;
    sendMessage();
}
function deskTagRow(bubble, msg) {
    const row = bubble && bubble.closest ? bubble.closest('.message-row') : null;
    if (!row) return;
    if (msg.id) row.dataset.mid = msg.id;
    if (msg.role === 'user') row.dataset.raw = msg.content || '';
    deskRefreshActions();
}
function deskRefreshActions() {
    const rows = [...chatContainer.querySelectorAll('.message-row')];
    const lastAssistant = [...rows].reverse().find(r => r.classList.contains('assistant-message') && r.dataset.mid);
    rows.forEach(row => {
        let bar = row.querySelector(':scope > .msg-actions');
        if (bar) bar.remove();
        if (!row.dataset.mid || !currentSessionId) return;
        bar = deskEl('div', 'msg-actions');
        const btn = (label, title, fn) => { const b = deskEl('button', 'msg-act', label); b.type = 'button'; b.title = title; b.onclick = fn; bar.appendChild(b); };
        const isUser = row.classList.contains('user-message');
        btn('Copy', 'Copy the text', () => copyText((row.querySelector('.message-bubble') || row).innerText));
        if (isUser) btn('Edit', 'Edit this message and answer it again', () => deskEdit(row));
        else {
            if (row === lastAssistant) btn('Regenerate', 'Answer the last message again', () => deskRegenerate());
            btn('Branch', 'Continue from here in a new chat', () => deskBranch(row.dataset.mid));
        }
        row.appendChild(bar);
    });
}
function deskEdit(row) {
    const bubble = row.querySelector('.message-bubble');
    if (!bubble || row.dataset.editing) return;
    row.dataset.editing = '1';
    const old = bubble.innerHTML;
    const ta = deskEl('textarea', 'desk-textarea'); ta.value = row.dataset.raw || bubble.innerText; ta.rows = 3;
    const save = deskEl('button', 'settings-row-btn', 'Save & resend');
    const cancel = deskEl('button', 'settings-row-btn', 'Cancel');
    const bar = deskEl('div', 'desk-edit-bar'); bar.append(save, cancel);
    bubble.innerHTML = ''; bubble.append(ta, bar);
    cancel.onclick = () => { bubble.innerHTML = old; delete row.dataset.editing; };
    save.onclick = async () => {
        const text = ta.value.trim();
        if (!text) return;
        try {
            const res = await deskApi('POST', `/api/desk/sessions/${encodeURIComponent(currentSessionId)}/edit`, {message_id: Number(row.dataset.mid)});
            await switchSession(currentSessionId, true);
            deskSend(text, {reuse: res.attachments});
        } catch (e) { alert(e.message); cancel.onclick(); }
    };
    ta.focus();
}
async function deskRegenerate() {
    if (!currentSessionId) return;
    if (isStreaming) { alert('Wait for the reply to finish (or press Stop) first.'); return; }
    try {
        const res = await deskApi('POST', `/api/desk/sessions/${encodeURIComponent(currentSessionId)}/regenerate`);
        await switchSession(currentSessionId, true);
        deskSend(res.text, {reuse: res.attachments});
    } catch (e) { alert(e.message); }
}
async function deskBranch(mid) {
    if (!currentSessionId) return;
    try {
        if (!mid) {
            const rows = [...chatContainer.querySelectorAll('.message-row[data-mid]')];
            if (!rows.length) { alert('Nothing to branch from yet.'); return; }
            mid = rows[rows.length - 1].dataset.mid;
        }
        const res = await deskApi('POST', `/api/desk/sessions/${encodeURIComponent(currentSessionId)}/branch`, {message_id: Number(mid)});
        await loadSessions(); await deskLoadProjects();
        switchSession(res.session_id, true);
    } catch (e) { alert(e.message); }
}
function deskTurn(bubble, t) {
    const row = bubble.closest('.message-row');
    let prev = row ? row.previousElementSibling : null;
    while (prev && !prev.classList.contains('message-row')) prev = prev.previousElementSibling;
    if (prev) { prev.dataset.mid = t.user_id; prev.dataset.raw = desk.lastText; if (t.checkpoint) prev.dataset.cp = t.checkpoint; }
}
function deskTurnDone(bubble, t) {
    const row = bubble.closest('.message-row');
    if (row) row.dataset.mid = t.assistant_id;
    deskRefreshActions();
}

// ---------------------------------------------------------------- 3. slash commands + @files
function deskTakeOpts() {
    const o = Object.assign({}, desk.opts);
    if (desk.plan && !o.mode) o.mode = 'plan';
    if (o.mode === 'plan') deskSetPlan(false);
    desk.opts = {};
    desk.lastText = messageInput.value.trim();
    return o;
}
function deskClearInput() { messageInput.value = ''; autosizeInput(); updateSendButton(); }
function deskPreSend() {
    if (desk.skipPre) { desk.skipPre = false; return false; }
    deskHidePop();
    if (isStreaming || !desk.commands) return false;
    const m = messageInput.value.trim().match(/^\/([A-Za-z]+)(?:[ \t]+([\s\S]*))?$/);
    if (!m) return false;
    const cmd = desk.commands.find(c => c.name === m[1].toLowerCase());
    if (!cmd) return false;
    const args = (m[2] || '').trim();
    const need = () => { messageInput.placeholder = `/${cmd.name} ${cmd.args}`; messageInput.value = `/${cmd.name} `; messageInput.focus(); return true; };
    switch (cmd.action) {
        case 'plan':
            if (!args) { deskClearInput(); deskSetPlan(true); return true; }
            messageInput.value = args; desk.opts = {mode: 'plan'}; return false;
        case 'research':
            if (!args) return need();
            messageInput.value = 'Research: ' + args; desk.opts = {mode: 'research'}; return false;
        case 'text':
            if (!args) return need();
            messageInput.value = cmd.template.replace('{args}', args); return false;
        case 'regenerate': deskClearInput(); deskRegenerate(); return true;
        case 'branch': deskClearInput(); deskBranch(); return true;
        case 'export': deskClearInput(); deskExport(args.toLowerCase() === 'json' ? 'json' : 'md'); return true;
        case 'new': deskClearInput(); newSession(); return true;
        case 'rewind': deskClearInput(); deskRewindOpen(); return true;
        case 'help': {
            deskClearInput();
            addMessage('**Commands**\n\n' + desk.commands.map(c => `- \`/${c.name}${c.args ? ' ' + c.args : ''}\` \u2014 ${c.help}`).join('\n') +
                       '\n\nType `@` to point at a file in your project or Lucy folder.', false, [], null);
            return true;
        }
    }
    return false;
}
function deskHidePop() { const p = document.getElementById('deskPop'); if (p) p.hidden = true; desk.popKind = ''; desk.popItems = []; }
function deskShowPop(kind, items) {
    const pop = document.getElementById('deskPop');
    if (!pop || !items.length) { deskHidePop(); return; }
    desk.popKind = kind; desk.popItems = items; desk.popIdx = 0;
    pop.innerHTML = '';
    items.forEach((it, i) => {
        const b = deskEl('button', 'desk-pop-item' + (i === 0 ? ' sel' : ''));
        b.type = 'button';
        b.append(deskEl('span', 'desk-pop-main', kind === 'cmd' ? '/' + it.name + (it.args ? ' ' + it.args : '') : (it.dir ? '\uD83D\uDCC1 ' : '') + it.rel),
                 deskEl('span', 'desk-pop-help', kind === 'cmd' ? it.help : (it.size != null ? formatFileSize(it.size) : '')));
        b.onmousedown = (e) => { e.preventDefault(); deskPick(i); };
        pop.appendChild(b);
    });
    pop.hidden = false;
}
function deskMovePop(d) {
    const kids = [...document.querySelectorAll('#deskPop .desk-pop-item')];
    if (!kids.length) return;
    kids[desk.popIdx].classList.remove('sel');
    desk.popIdx = (desk.popIdx + d + kids.length) % kids.length;
    kids[desk.popIdx].classList.add('sel');
    kids[desk.popIdx].scrollIntoView({block: 'nearest'});
}
function deskPick(i) {
    const it = desk.popItems[i];
    if (!it) return;
    if (desk.popKind === 'cmd') {
        deskHidePop();
        if (it.args) { messageInput.value = '/' + it.name + ' '; messageInput.focus(); autosizeInput(); updateSendButton(); }
        else { messageInput.value = '/' + it.name; sendMessage(); }
    } else {
        const pos = messageInput.selectionStart, v = messageInput.value;
        const before = v.slice(0, pos).replace(/@"?[^\s"]*$/, '');
        const ref = /\s/.test(it.rel) ? `@"${it.rel}" ` : `@${it.rel}${it.dir ? '/' : ''} `;
        messageInput.value = before + ref + v.slice(pos);
        const np = (before + ref).length;
        messageInput.setSelectionRange(np, np);
        deskHidePop(); autosizeInput(); updateSendButton(); messageInput.focus();
    }
}
function deskPopInput() {
    const v = messageInput.value, pos = messageInput.selectionStart || 0, before = v.slice(0, pos);
    const sm = v.match(/^\/([A-Za-z]*)$/);
    if (sm && desk.commands) { deskShowPop('cmd', desk.commands.filter(c => c.name.startsWith(sm[1].toLowerCase()))); return; }
    const fm = before.match(/(?:^|\s)@"?([^\s"]*)$/);
    if (fm) {
        clearTimeout(desk.fileTimer);
        desk.fileTimer = setTimeout(async () => {
            try {
                const q = new URLSearchParams({q: fm[1], limit: 10});
                if (currentSessionId) q.set('session_id', currentSessionId);
                const d = await deskApi('GET', '/api/desk/files?' + q.toString());
                deskShowPop('file', d.files || []);
            } catch (e) { deskHidePop(); }
        }, 150);
        return;
    }
    deskHidePop();
}

// ---------------------------------------------------------------- 4. usage meter + model / thinking, 5. plan mode
// V6 UI: the 4B is the dark Lucy, the 12B the light one; the button in the input bar switches between them and the
// sidebar logo follows the loaded model (the welcome screen keeps the logo with both).
function modelLogo(id) {
    const s = String(id || '').toLowerCase();
    return s.includes('12b') ? '/assets/logo/lucy_light_logo.png?v=20261214'
        : s.includes('4b') ? '/assets/logo/lucy_dark_logo.png?v=20261214' : '/assets/logo/lucy_logo.png?v=20261214';
}
function nextModel(st) {
    const ids = (st && st.models || []).map(m => m.id);
    if (ids.length < 2) return null;
    return ids[(ids.indexOf(st.active) + 1) % ids.length];
}
function logoKind(src) {                          // which picture: its hexagon sits differently in each (see chat.css)
    return String(src).includes('lucy_light_logo') ? 'light' : String(src).includes('lucy_dark_logo') ? 'dark' : 'main';
}
function applyModelLogos(st) {
    if (!st) return;
    const logo = modelLogo(st.active);
    const brand = document.querySelector('.sidebar .brand-logo, .brand-logo');
    if (brand && brand.getAttribute('src') !== logo) brand.setAttribute('src', logo);
    if (brand && brand.parentElement && brand.parentElement.dataset.logo !== logoKind(logo)) {
        brand.parentElement.dataset.logo = logoKind(logo);
        LogoFx.apply(brand.parentElement, logoKind(logo));            // the animated frame is drawn for each picture's own hexagon
    }
    const btn = document.getElementById('modelBtn');
    const img = document.getElementById('modelBtnImg');
    if (!btn || !img) return;
    if (img.getAttribute('src') !== logo) img.setAttribute('src', logo);
    img.dataset.logo = logoKind(logo);
    const label = id => ((st.models || []).find(m => m.id === id) || {}).label || id;
    const nxt = nextModel(st);
    const busy = st.phase === 'loading' || st.phase === 'switching';
    btn.disabled = !nxt || busy;
    btn.classList.toggle('busy', busy);
    btn.dataset.model = st.active || '';
    btn.title = busy ? 'Loading ' + label(st.active) + '...'
        : label(st.active) + (nxt ? ' (click to switch to ' + label(nxt) + ')' : '');
    btn.setAttribute('aria-label', btn.title);
}
function toggleModel() {
    const nxt = nextModel(desk.llm);
    if (!nxt) return;
    const btn = document.getElementById('modelBtn');
    if (btn) { btn.disabled = true; btn.classList.add('busy'); }
    saveLlmSetting('model', nxt);
}

function deskApplyLlm(st) {
    desk.llm = st;
    applyModelLogos(st);
    const sel = document.getElementById('deskModel');
    if (sel) { sel.innerHTML = st.models.map(m => `<option value="${escapeHtml(m.id)}">${escapeHtml(m.label)}</option>`).join(''); sel.value = st.active; }
    const t = document.getElementById('deskThink');
    if (t) t.classList.toggle('on', !!st.reasoning);
}
async function deskRefreshMeter() {
    const box = document.getElementById('deskMeter');
    if (!box) return;
    if (!currentSessionId) { box.hidden = true; return; }
    try {
        deskShowMeter(await deskApi('GET', '/api/desk/usage?session_id=' + encodeURIComponent(currentSessionId)));
    } catch (e) { box.hidden = true; }
}
// Also called for every live "context" event while a reply is running.
function deskShowMeter(u) {
    const box = document.getElementById('deskMeter');
    if (!box) return;
    const h = n => n >= 1000 ? (n / 1000).toFixed(1) + 'k' : String(n);
    box.hidden = false;
    box.className = 'desk-meter ' + u.level;
    document.getElementById('deskMeterFill').setAttribute('stroke-dasharray', u.pct + ' 100');
    if (u.tps) box.dataset.tps = Number(u.tps).toFixed(1);       // llama.cpp's own writing speed, latest reply
    const speed = box.dataset.tps ? ` \u00b7 ${box.dataset.tps} tok/s` : '';
    document.getElementById('deskMeterText').textContent = `${h(u.tokens)} / ${h(u.limit)}${speed}`;
    box.title = `About ${u.pct}% of the model's memory for this chat is used. Start a new chat or branch when it is nearly full.`;
}
function deskSetPlan(on) {
    desk.plan = !!on;
    const b = document.getElementById('deskPlan');
    if (b) b.classList.toggle('on', desk.plan);
    messageInput.placeholder = desk.plan ? 'Describe the task: Lucy will show a plan first...' : 'Type your message...';
}
function deskAfterTurn(bubble, opts, fullResponse) {
    if (opts && opts.mode === 'plan' && (fullResponse || '').trim()) {
        const card = deskEl('div', 'plan-card');
        card.append(deskEl('div', 'plan-card-title', 'Plan ready \u2014 nothing has been changed yet.'));
        const ok = deskEl('button', 'approval-btn ok', 'Approve & run');
        const edit = deskEl('button', 'approval-btn', 'Change it\u2026');
        ok.onclick = () => { card.remove(); deskSend(PLAN_APPROVE_TEXT); };
        edit.onclick = () => { card.remove(); messageInput.placeholder = 'What should change in the plan?'; messageInput.focus(); desk.plan = false; };
        card.append(ok, edit);
        getFileGroup(bubble).appendChild(card);
        scrollToBottom();
    }
    deskRefreshActions();
    deskRefreshMeter();
}

// ---------------------------------------------------------------- 6. rewind
async function deskRewindOpen() {
    if (!currentSessionId) { alert('Open a chat first.'); return; }
    let cps = [];
    try { cps = (await deskApi('GET', `/api/desk/sessions/${encodeURIComponent(currentSessionId)}/checkpoints`)).checkpoints; }
    catch (e) { alert(e.message); return; }
    const {body, close} = deskOverlay('Rewind');
    body.appendChild(deskEl('div', 'desk-hint', 'Go back to just before one of your messages. Files Lucy changed with her file tools are put back too. Changes made by shell commands cannot be undone.'));
    if (!cps.length) body.appendChild(deskEl('div', 'desk-hint', 'No rewind points in this chat yet.'));
    cps.forEach(cp => {
        const r = deskEl('div', 'desk-list-row desk-rewind-row');
        const info = deskEl('div', 'desk-rewind-info');
        info.append(deskEl('div', 'desk-rewind-text', cp.preview || '(message)'),
                    deskEl('div', 'desk-hint', `${formatTimestamp(cp.created_at) || ''} \u00B7 ${cp.files.length} file(s) changed`));
        const go = async (files, conv) => {
            const what = (files && conv) ? 'the chat and the files' : (files ? 'the files only' : 'the chat only');
            if (!confirm(`Rewind ${what} to before this message?`)) return;
            try {
                const res = await deskApi('POST', `/api/desk/sessions/${encodeURIComponent(currentSessionId)}/rewind`, {checkpoint_id: cp.id, files, conversation: conv});
                close();
                if (conv) { await switchSession(currentSessionId, true); messageInput.value = res.text || ''; autosizeInput(); updateSendButton(); }
                if (res.restored.length || res.failed.length) alert(`Restored ${res.restored.length} file(s).` + (res.failed.length ? '\nCould not restore:\n' + res.failed.join('\n') : ''));
                deskRefreshMeter();
            } catch (e) { alert(e.message); }
        };
        const both = deskEl('button', 'settings-row-btn', 'Rewind both'); both.onclick = () => go(true, true);
        const fo = deskEl('button', 'settings-row-btn', 'Files only'); fo.onclick = () => go(true, false);
        fo.disabled = !cp.files.length;
        const co = deskEl('button', 'settings-row-btn', 'Chat only'); co.onclick = () => go(false, true);
        r.append(info, both, fo, co);
        body.appendChild(r);
    });
}

// ---------------------------------------------------------------- 9. Library pins / cap / cleanup / side pane
function deskDecorateCard(card, item) {
    const foot = card.querySelector('.lib-foot');
    if (!foot) return;
    if (item.pinned) card.classList.add('pinned');
    const pin = deskEl('button', 'lib-act' + (item.pinned ? ' on' : ''), item.pinned ? '\u2605' : '\u2606');
    pin.type = 'button'; pin.title = item.pinned ? 'Unpin (it can be cleaned up again)' : 'Pin (never cleaned up)';
    pin.onclick = async (e) => { e.stopPropagation(); try { await deskApi('POST', `/api/library/${item.sha}/pin`, {pinned: !item.pinned}); } catch (er) { alert(er.message); } loadLibrary(true); deskLibStats(); };
    const side = deskEl('button', 'lib-act', '\u25E7');
    side.type = 'button'; side.title = 'Open beside the chat';
    side.onclick = (e) => { e.stopPropagation(); deskOpenSide(item); };
    foot.insertBefore(side, foot.querySelector('a.lib-act'));
    foot.insertBefore(pin, side);
}
async function deskLibStats() {
    const el = document.getElementById('deskLibInfo');
    if (!el) return;
    try {
        const s = await deskApi('GET', '/api/library/stats');
        const cap = s.cap_bytes ? formatFileSize(s.cap_bytes) : 'no cap';
        el.textContent = `Using ${formatFileSize(s.bytes)} of ${cap} \u00B7 ${s.pinned} pinned`;
    } catch (e) { el.textContent = ''; }
}
function deskLibBar() {
    if (document.getElementById('deskLibBar')) return;
    const bar = deskEl('div', 'desk-libbar'); bar.id = 'deskLibBar';
    const info = deskEl('span', 'desk-hint'); info.id = 'deskLibInfo';
    const lab = deskEl('label', 'lib-scope'); const cb = deskEl('input'); cb.type = 'checkbox';
    cb.onchange = () => { window.deskLibPinned = cb.checked; loadLibrary(true); };
    lab.append(cb, deskEl('span', '', 'Pinned only'));
    const cap = deskEl('button', 'settings-row-btn', 'Size cap\u2026');
    cap.onclick = async () => {
        const v = await lucyPrompt('Maximum cache size in MB (0 = no limit). Oldest unpinned files are removed when it is full:', {value: '2048'});
        if (v === null) return;
        try { const r = await deskApi('POST', '/api/library/cap', {cap_mb: Number(v)}); if (r.removed) alert(`Removed ${r.removed} old file(s).`); } catch (e) { alert(e.message); }
        loadLibrary(true); deskLibStats();
    };
    const clean = deskEl('button', 'settings-row-btn', 'Clean up\u2026');
    clean.onclick = async () => {
        const v = await lucyPrompt('Remove unpinned files not used for how many days? (0 = all unpinned files)', {value: '30'});
        if (v === null) return;
        try {
            const days = Math.max(0, Number(v) || 0);
            const pv = await deskApi('GET', '/api/library/cleanup/preview?older_than_days=' + days);
            if (!pv.files) { alert('Nothing to clean up.'); return; }
            if (!confirm(`Remove ${pv.files} file(s), ${formatFileSize(pv.bytes)}? Chats will show them as removed. Pinned files stay.`)) return;
            await deskApi('POST', '/api/library/cleanup', {older_than_days: days});
        } catch (e) { alert(e.message); }
        loadLibrary(true); deskLibStats();
    };
    bar.append(info, lab, cap, clean);
    const tabs = document.getElementById('libTabs');
    tabs.parentNode.insertBefore(bar, tabs.nextSibling);
}
async function deskOpenSide(item) {
    closeLibrary();
    const pane = document.getElementById('sidePane'), body = document.getElementById('sidePaneBody');
    document.getElementById('sidePaneName').textContent = item.name;
    const url = libraryFileUrl(item.sha);
    document.getElementById('sidePaneDl').href = url.replace('/file/', '/file/') + '&download=1';
    body.innerHTML = '';
    if (item.kind === 'images') { const i = deskEl('img', 'side-img'); i.src = url; body.appendChild(i); }
    else if (/\.pdf$/i.test(item.name)) { const f = deskEl('iframe', 'side-frame'); f.src = url; body.appendChild(f); }
    else if (isTextFile(item.name)) {
        try { const r = await fetchTextFile(url); const pre = deskEl('pre', 'side-text'); pre.textContent = r.binary ? '(binary file)' : r.text; body.appendChild(pre); }
        catch (e) { body.appendChild(deskEl('div', 'desk-hint', 'Could not load the file.')); }
    } else body.appendChild(deskEl('div', 'desk-hint', 'No preview for this file type. Use Download.'));
    pane.hidden = false;
    document.querySelector('.main-chat').classList.add('has-side');
}
function deskCloseSide() {
    document.getElementById('sidePane').hidden = true;
    document.querySelector('.main-chat').classList.remove('has-side');
}

// ---------------------------------------------------------------- 10. settings overview
async function deskLoadOverview() {
    const box = document.getElementById('overviewBody');
    if (!box) return;
    box.textContent = 'Loading...';
    let o;
    try { o = await deskApi('GET', '/api/desk/overview'); } catch (e) { box.textContent = 'Could not load: ' + e.message; return; }
    box.innerHTML = '';
    const card = (title, lines, tab) => {
        const c = deskEl('div', 'ov-card');
        const h = deskEl('div', 'ov-head'); h.append(deskEl('strong', '', title));
        if (tab) { const b = deskEl('button', 'settings-row-btn', 'Open'); b.onclick = () => switchSettingsTab(tab); h.appendChild(b); }
        c.appendChild(h);
        (lines.length ? lines : ['Nothing here yet.']).forEach(l => c.appendChild(deskEl('div', 'desk-hint', l)));
        box.appendChild(c);
    };
    const p = o.permission || {};
    card('Permissions', [`Mode: ${p.label || p.mode || '?'}`, p.paused ? 'Agent is PAUSED' : 'Agent is running'], 'safety');
    card('Connectors', (o.connectors || []).map(s => `${s.name}: ${s.error ? 'error' : !s.enabled ? 'off' : s.running ? 'running' : 'ready'}${s.tools ? ` (${s.tools} tools)` : ''}`), 'connectors');
    const t = o.tasks || {};
    card('Tasks', [t.enabled === false ? 'Background tasks are off' : `${t.active || 0} active, ${t.parked || 0} waiting for your approval, ${t.waiting_ok || 0} waiting for OK`], 'tasks');
    const l = o.library || {};
    card('Library', [`${l.files || 0} files, ${formatFileSize(l.bytes || 0)}${l.cap_bytes ? ' of ' + formatFileSize(l.cap_bytes) : ''}, ${l.pinned || 0} pinned`]);
    card('Projects', [`${o.projects || 0} project(s)`]);
}

// ---------------------------------------------------------------- wiring
(function deskInit() {
    const _apply = _applyLlmStatus;
    _applyLlmStatus = function (st) { _apply(st); try { deskApplyLlm(st); } catch (e) { /* bar not present */ } };
    const _card = libCard;
    libCard = function (item) { const c = _card(item); try { deskDecorateCard(c, item); } catch (e) { /* keep the plain card */ } return c; };
    const _openLib = openLibrary;
    openLibrary = function () { _openLib(); deskLibBar(); deskLibStats(); };
    window.deskOnSwitch = function () { deskUpdateChip(); deskRefreshActions(); deskRefreshMeter(); };

    const on = (id, fn) => { const e = document.getElementById(id); if (e) e.addEventListener('click', fn); };
    on('deskNewProject', () => deskProjectModal(null));
    on('deskPlan', () => deskSetPlan(!desk.plan));
    on('deskRewind', () => deskRewindOpen());
    on('deskThink', () => {
        if (!desk.llm) return;
        if (confirm('Changing Thinking reloads the model (takes a moment). Continue?')) saveLlmSetting('reasoning', desk.llm.reasoning ? 'off' : 'on');
    });
    const sel = document.getElementById('deskModel');
    if (sel) sel.addEventListener('change', () => saveLlmSetting('model', sel.value));
    on('sidePaneClose', deskCloseSide);

    messageInput.addEventListener('input', deskPopInput);
    messageInput.addEventListener('blur', () => setTimeout(deskHidePop, 150));
    messageInput.addEventListener('keydown', (e) => {                    // capture: runs before the Enter-to-send handler
        const pop = document.getElementById('deskPop');
        if (!pop || pop.hidden) return;
        if (e.key === 'ArrowDown') { e.preventDefault(); deskMovePop(1); }
        else if (e.key === 'ArrowUp') { e.preventDefault(); deskMovePop(-1); }
        else if (e.key === 'Enter' || e.key === 'Tab') { e.preventDefault(); e.stopImmediatePropagation(); deskPick(desk.popIdx); }
        else if (e.key === 'Escape') { e.preventDefault(); deskHidePop(); }
    }, true);

    deskApi('GET', '/api/desk/commands').then(d => { desk.commands = d.commands; }).catch(() => {});
    deskLoadProjects();
    loadLlmStatus();
    deskRefreshMeter();

    const params = new URLSearchParams(location.search);
    const q = params.get('q');                                          // quick entry (Ctrl+Alt+Space) opens /?q=text
    const openId = params.get('open');                                  // C3: /?open=<session>&msg=<message id>
    if (openId && !q) {
        const msgId = params.get('msg');
        history.replaceState(null, '', location.pathname);
        setTimeout(() => openChatAt(openId, msgId), 300);
    }
    if (q) {
        history.replaceState(null, '', location.pathname);
        setTimeout(() => { newSession(); messageInput.value = q; autosizeInput(); updateSendButton(); sendMessage(); }, 500);
    }
})();

// --- Signed-in devices (plan item F4) --------------------------------------------------------------------
function _shortAgent(ua) {
    const s = String(ua || '');
    const os = /Android/.test(s) ? 'Android' : /iPhone|iPad/.test(s) ? 'iOS' : /Windows/.test(s) ? 'Windows'
        : /Mac OS/.test(s) ? 'macOS' : /Linux/.test(s) ? 'Linux' : '';
    const app = /Edg\//.test(s) ? 'Edge' : /Firefox\//.test(s) ? 'Firefox'
        : /Chrome\//.test(s) ? 'Chrome' : /Safari\//.test(s) ? 'Safari' : (s ? 'Browser' : 'Unknown');
    return os ? `${app} on ${os}` : app;
}

async function loadAuthSessions() {
    const box = document.getElementById('authSessionsList');
    if (!box) return;
    try {
        const resp = await fetch('/api/auth/sessions');
        if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
        const {sessions} = await resp.json();
        box.textContent = '';
        if (!sessions.length) { box.textContent = 'No signed-in devices.'; return; }
        for (const s of sessions) {
            const row = document.createElement('div');
            row.className = 'auth-session-row' + (s.current ? ' current' : '');
            const info = document.createElement('span');
            const seen = new Date(s.last_seen * 1000).toLocaleString();
            info.textContent = `${_shortAgent(s.user_agent)} · ${s.ip || '?'} · last used ${seen}` +
                (s.current ? ' · this device' : '');
            row.appendChild(info);
            if (!s.current) {
                const btn = document.createElement('button');
                btn.type = 'button';
                btn.className = 'settings-row-btn';
                btn.textContent = 'Sign out';
                btn.addEventListener('click', async () => {
                    btn.disabled = true;
                    await fetch(`/api/auth/sessions/${encodeURIComponent(s.id)}`, {method: 'DELETE'});
                    loadAuthSessions();
                });
                row.appendChild(btn);
            }
            box.appendChild(row);
        }
    } catch (e) {
        box.textContent = `Could not load the list (${e.message}).`;
    }
}

async function signOutOtherSessions() {
    if (!confirm('Sign out every other device? They will need the API key to sign in again.')) return;
    await fetch('/api/auth/sessions/revoke-others', {method: 'POST'});
    loadAuthSessions();
}

// --- UI actions (plan item F1) --------------------------------------------------------------------------
// chat.html has no inline on*="" attributes (the CSP forbids them). Controls carry data-click / data-change /
// data-input / data-submit = an action name from UI_ACTIONS, optionally data-arg (a fixed string) or data-pass
// (checked | value | event). Each element gets its own listener, so stopPropagation works like it did inline.
// ---- V6 E: "Lucy is noticing" (awareness) -------------------------------------------------------------------------
// The header chip shows that she notices (and what, on hover); one click pauses it for an hour or resumes it.
const AW_STATE_WORDS = {flow: 'in flow', steady: 'steady', winding_down: 'winding down', pausing: 'a short pause',
                        away: 'away', gaming: 'gaming', idle: 'idle'};
let _aw = null;
async function loadAwareness() {
    try {
        const r = await fetch('/api/proactive/awareness', {headers: authHeaders()});
        if (!r.ok) throw new Error(r.statusText);
        _aw = await r.json();
    } catch (e) { _aw = null; }
    const chip = document.getElementById('noticeChip');
    if (chip) {
        chip.hidden = !(_aw && _aw.enabled);
        const paused = !!(_aw && _aw.paused_until);
        chip.classList.toggle('paused', paused);
        chip.classList.toggle('watching', !!(_aw && _aw.screen === 'watch') && !paused);     // V6 H
        const txt = document.getElementById('noticeChipText');
        if (txt) txt.textContent = paused ? 'Paused' : 'Noticing';
        const now = (_aw && _aw.now) || {};
        const side = (_aw && _aw.side && _aw.side.app) ? ', ' + _aw.side.app + ' on the side' : '';
        const watching = _aw && _aw.screen === 'watch' ? ' Watching the screen.' : '';
        chip.title = paused ? 'Noticing is paused until ' + new Date(_aw.paused_until * 1000).toLocaleTimeString() + ' (click to resume)'
            : 'Lucy notices what you are doing' + (now.category ? ': ' + now.category + (now.state ? ', ' + (AW_STATE_WORDS[now.state] || now.state) : '') : '') + side + '.' + watching + ' (click to pause for an hour)';
    }
    if (!_aw) return;
    const en = document.getElementById('awEnabled'); if (en) en.checked = !!_aw.enabled;
    const ti = document.getElementById('awTitles'); if (ti) ti.checked = !!_aw.titles;
    const sc = document.getElementById('awScreen'); if (sc && document.activeElement !== sc) sc.value = _aw.screen === 'watch' ? 'watch' : 'ask';
    const pv = document.getElementById('awPrivate');
    if (pv && document.activeElement !== pv) pv.value = (_aw.private || []).join('\n');
    const pd = document.getElementById('awPrivateDefault');
    if (pd) pd.textContent = 'Always private: ' + (_aw.private_default || []).join(', ');
    const pb = document.getElementById('awPauseBtn'); if (pb) pb.textContent = _aw.paused_until ? 'Resume noticing' : 'Pause for 1 hour';
    const nw = document.getElementById('awNow');
    if (nw) {
        const now = _aw.now || {};
        nw.textContent = !_aw.enabled ? 'Noticing is off.' : _aw.paused_until ? 'Paused.'
            : 'Right now: ' + (now.app || 'nothing yet') + (now.category ? ' (' + now.category + ')' : '') + (now.state ? ', ' + (AW_STATE_WORDS[now.state] || now.state) : '');
    }
}

async function saveAwareness() {
    const body = {enabled: !!document.getElementById('awEnabled').checked, titles: !!document.getElementById('awTitles').checked,
                  screen: (document.getElementById('awScreen') || {}).value === 'watch' ? 'watch' : 'ask',
                  private: document.getElementById('awPrivate').value.split('\n').map(x => x.trim()).filter(Boolean)};
    try {
        await fetch('/api/proactive/awareness', {method: 'POST', headers: authHeaders({'Content-Type': 'application/json'}), body: JSON.stringify(body)});
    } catch (e) { /* shown as it was on the next load */ }
    loadAwareness();
}

async function toggleNoticing() {
    const minutes = _aw && _aw.paused_until ? 0 : 60;
    try {
        await fetch('/api/proactive/awareness/pause', {method: 'POST', headers: authHeaders({'Content-Type': 'application/json'}), body: JSON.stringify({minutes})});
    } catch (e) { /* the next load shows the real state */ }
    loadAwareness();
}

async function forgetNoticed() {
    if (!confirm('Forget everything Lucy noticed so far (the activity timeline)?')) return;
    try { await fetch('/api/proactive/awareness/forget', {method: 'POST', headers: authHeaders()}); } catch (e) { /* ignore */ }
    loadAwareness();
}
setTimeout(loadAwareness, 1500);
setInterval(loadAwareness, 30000);

// ---- V7 C3: realtime sync between screens (desktop app, PC browser, phone). Only ids travel; the page fetches what
// changed. V9 N: a reply that is running is shown live on every screen (followTurn). Drafts and the
// attached files are never synced. One EventSource per tab; the browser reconnects by itself (Last-Event-ID).
const liveSync = {es: null, timer: null, listTimer: null, state: ''};

function setLiveState(state) {
    liveSync.state = state;
    const dot = document.getElementById('liveDot');
    if (!dot) return;
    dot.className = 'live-dot ' + state;
    const txt = {live: 'in sync with your other screens', reconnecting: 'reconnecting...', offline: 'offline'}[state] || state;
    dot.title = 'Sync: ' + txt;
    dot.setAttribute('aria-label', 'Sync: ' + txt);
}

function syncSessionList() {
    clearTimeout(liveSync.listTimer);
    liveSync.listTimer = setTimeout(() => { loadSessions(); }, 250);      // a burst of events -> one reload
}

async function syncOpenSession(sid) {
    if (stopPending) await stopPending;                   // so the stopped reply is not drawn a second time
    if (sid !== currentSessionId || (isStreaming && streamingSid === sid)) return;   // our own turn: already shown
    try {
        const r = await fetch(`/api/sessions/${encodeURIComponent(sid)}`, {headers: authHeaders(), cache: 'no-cache'});
        if (!r.ok || sid !== currentSessionId) return;
        const data = await r.json();
        const shown = [...chatContainer.querySelectorAll('.message-row[data-mid]')].map(e => Number(e.dataset.mid));
        const last = shown.length ? Math.max(...shown) : 0;
        const nearBottom = chatContainer.scrollHeight - chatContainer.scrollTop - chatContainer.clientHeight < 160;
        const fresh = (data.messages || []).filter(m => Number(m.id) > last);
        if (!fresh.length) return;
        if (sessions[sid]) sessions[sid].messages = data.messages || [];
        fresh.forEach(renderStoredMessage);
        if (nearBottom) scrollToBottom();
    } catch (e) { /* the next event or the resync tries again */ }
}

function onSyncEvent(ev) {
    let d;
    try { d = JSON.parse(ev.data); } catch (e) { return; }
    if (d.type === 'resync') {
        syncSessionList();
        if (currentSessionId) { syncOpenSession(currentSessionId); followTurn(currentSessionId); }
        return;
    }
    if (d.type === 'suggestion') { loadDream(); return; }        // V9 H: a skill draft is ready
    if (d.type === 'turn_started') {
        if (d.session === _avatarChatSid) followAvatar(); else followTurn(d.session);
        return;
    }
    if (['session_created', 'session_changed', 'session_deleted', 'turn_finished'].includes(d.type)) syncSessionList();
    if (d.type === 'session_deleted' && d.session === currentSessionId && !(isStreaming && streamingSid === d.session)) {
        chatContainer.textContent = '';
        const note = document.createElement('div');
        note.className = 'compact-divider sync-note';
        note.textContent = 'This chat was deleted on another screen.';
        chatContainer.appendChild(note);
        currentSessionId = null;
        return;
    }
    if ((d.type === 'message_added' || d.type === 'turn_finished') && d.session) syncOpenSession(d.session);
}

function startLiveSync() {
    if (typeof EventSource === 'undefined') return;
    if (liveSync.es) liveSync.es.close();
    setLiveState('reconnecting');
    const es = new EventSource('/api/events');
    liveSync.es = es;
    es.onopen = () => setLiveState('live');
    es.onmessage = onSyncEvent;
    es.onerror = () => setLiveState(navigator.onLine === false ? 'offline' : 'reconnecting');
}

// a phone that slept, a PC that resumed, the network coming back: catch up once
document.addEventListener('visibilitychange', () => {
    if (document.visibilityState !== 'visible') return;
    if (!liveSync.es || liveSync.es.readyState === 2) startLiveSync();
    syncSessionList();
    if (currentSessionId) { syncOpenSession(currentSessionId); followTurn(currentSessionId); }
});
window.addEventListener('online', () => { startLiveSync(); syncSessionList(); });
window.addEventListener('offline', () => setLiveState('offline'));
startLiveSync();

// ---- V7 D4: Settings > Thoughts (her private side-thoughts; hidden unless opened). Text only through textContent.
async function loadThoughts() {
    const body = document.getElementById('thoughtsBody');
    if (!body) return;
    try {
        const r = await fetch('/api/thoughts');
        const d = await r.json();
        document.getElementById('thoughtsPaused').checked = !!d.paused;
        const lv = d.level || {};
        const md = d.mood || {};
        document.getElementById('moodOn').checked = md.enabled !== false;
        const g = md.latest;
        document.getElementById('moodNow').textContent = md.enabled === false ? 'Mood guess is off.'
            : (g && g.mood && g.mood !== 'neutral' ? `Her current guess: ${g.mood} (${Math.round((g.confidence || 0) * 100)}%: ${(g.why || []).join(', ')})` : 'Her current guess: nothing clear yet.');
        document.getElementById('thoughtsLevel').textContent = lv.level === 'high'
            ? `PC under heavy load (${(lv.why || []).join(', ')}): no new thoughts, short answers.`
            : (lv.level === 'low' ? 'PC nearly idle: everything on.' : '');
        body.textContent = '';
        const items = d.items || [];
        if (!items.length) {
            const tr = document.createElement('tr');
            const td = document.createElement('td');
            td.colSpan = 5;
            td.textContent = 'No thoughts yet.';
            tr.appendChild(td);
            body.appendChild(tr);
            return;
        }
        for (const t of items) {
            const tr = document.createElement('tr');
            const when = new Date((t.created || 0) * 1000);
            for (const v of [when.toLocaleString([], {month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit'}),
                             t.kind, t.text, String(t.uses || 0)]) {
                const td = document.createElement('td');
                td.textContent = v;
                tr.appendChild(td);
            }
            const td = document.createElement('td');
            const b = document.createElement('button');
            b.className = 'settings-action-btn';
            b.textContent = 'Forget';
            b.addEventListener('click', async () => {
                await fetch(`/api/thoughts/${encodeURIComponent(t.id)}`, {method: 'DELETE'});
                loadThoughts();
            });
            td.appendChild(b);
            tr.appendChild(td);
            body.appendChild(tr);
        }
    } catch (e) { console.error('Failed to load thoughts:', e); }
}

async function setMoodOn(on) {
    await fetch('/api/thoughts/mood', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({enabled: !!on})});
    loadThoughts();
}

async function resetMood() {
    await fetch('/api/thoughts/mood', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({reset: true})});
    loadThoughts();
}

async function clearThoughts() {
    await fetch('/api/thoughts', {method: 'DELETE'});
    loadThoughts();
}

async function setThoughtsPaused(paused) {
    await fetch('/api/thoughts/pause', {method: 'POST', headers: {'Content-Type': 'application/json'},
                                         body: JSON.stringify({paused: !!paused})});
    loadThoughts();
}

// ---- Phone link (V8 B): Tailscale Serve gives the phone an https address, so its mic works ----
// Only textContent and DOM nodes here (never HTML strings); the QR is drawn as SVG from the vendored qrcode-generator.
// The address carries no key and no login: the phone signs in to Lucy as usual.
let lucyLinkAddress = '';          // the https address while Serve is on; micUnavailableReason() shows it
let phoneLinkBusy = false;

function _loadQrScript() {
    if (typeof window.qrcode === 'function') return Promise.resolve();
    return new Promise((resolve, reject) => {
        const s = document.createElement('script');
        s.src = '/vendor/qrcode.js';
        s.onload = () => resolve();
        s.onerror = () => reject(new Error('qrcode.js did not load'));
        document.head.appendChild(s);
    });
}

function _drawQr(box, text) {
    box.textContent = '';
    if (typeof window.qrcode !== 'function') return false;
    let qr;
    try { qr = window.qrcode(0, 'M'); qr.addData(text); qr.make(); } catch (_) { return false; }
    const n = qr.getModuleCount(), quiet = 4, size = n + quiet * 2, NS = 'http://www.w3.org/2000/svg';
    const svg = document.createElementNS(NS, 'svg');
    svg.setAttribute('viewBox', `0 0 ${size} ${size}`);
    svg.setAttribute('shape-rendering', 'crispEdges');
    const bg = document.createElementNS(NS, 'rect');
    bg.setAttribute('width', String(size)); bg.setAttribute('height', String(size)); bg.setAttribute('fill', '#fff');
    const dots = document.createElementNS(NS, 'path');
    let d = '';
    for (let r = 0; r < n; r++) for (let c = 0; c < n; c++) if (qr.isDark(r, c)) d += `M${c + quiet} ${r + quiet}h1v1h-1z`;
    dots.setAttribute('d', d); dots.setAttribute('fill', '#000');
    svg.append(bg, dots);
    box.appendChild(svg);
    return true;
}

function _onOff(v) { return v === true ? 'on' : (v === false ? 'off' : '?'); }

function renderPhoneLink(st) {
    const stateEl = document.getElementById('phoneLinkState');
    const nextEl = document.getElementById('phoneLinkNext');
    const addrBox = document.getElementById('phoneLinkAddress');
    const urlEl = document.getElementById('phoneLinkUrl');
    const qrBox = document.getElementById('phoneLinkQr');
    const switchOnBtn = document.getElementById('phoneServeOn');
    const switchOffBtn = document.getElementById('phoneServeOff');
    if (!stateEl || !nextEl || !addrBox || !urlEl || !qrBox || !switchOnBtn || !switchOffBtn) return;
    if (!st.installed) {
        stateEl.textContent = 'Tailscale: not found on this PC';
    } else {
        const ts = st.running ? 'running' : (st.signed_in === false ? 'signed out' : 'not running');
        stateEl.textContent = `Tailscale: ${ts} \u00b7 MagicDNS: ${_onOff(st.magicdns)} \u00b7 ` +
            `HTTPS certificates: ${_onOff(st.https_certs)} \u00b7 Serve for Lucy: ${_onOff(st.serve_on)}`;
    }
    stateEl.classList.toggle('ready', !!st.serve_ours && !st.funnel_on);
    nextEl.textContent = st.next_step || '';
    lucyLinkAddress = st.serve_ours && st.address ? st.address : '';
    if (lucyLinkAddress) {
        urlEl.textContent = lucyLinkAddress;
        addrBox.hidden = false;
        _loadQrScript().then(() => { if (!_drawQr(qrBox, lucyLinkAddress)) qrBox.textContent = ''; }).catch(() => { qrBox.textContent = ''; });
    } else {
        addrBox.hidden = true;
        urlEl.textContent = '';
        qrBox.textContent = '';
    }
    switchOnBtn.disabled = phoneLinkBusy || !st.can_serve_on;
    switchOffBtn.disabled = phoneLinkBusy || !st.can_serve_off;
}

async function loadPhoneLink() {
    const stateEl = document.getElementById('phoneLinkState');
    if (!stateEl) return;
    stateEl.textContent = 'Checking Tailscale...';
    try {
        const resp = await fetch('/api/link');
        if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
        renderPhoneLink(await resp.json());
    } catch (e) {
        stateEl.textContent = 'Could not read the phone link state.';
        const nextEl = document.getElementById('phoneLinkNext');
        if (nextEl) nextEl.textContent = '';
    }
}

async function setPhoneServe(which) {
    if (phoneLinkBusy) return;
    const enabled = which === 'on';
    const nextEl = document.getElementById('phoneLinkNext');
    phoneLinkBusy = true;
    document.getElementById('phoneServeOn').disabled = true;
    document.getElementById('phoneServeOff').disabled = true;
    if (nextEl) nextEl.textContent = enabled ? 'Switching Serve on...' : 'Switching Serve off...';
    try {
        const resp = await fetch('/api/link/serve', {method: 'POST', headers: {'Content-Type': 'application/json'},
                                                     body: JSON.stringify({enabled})});
        if (!resp.ok) {
            let msg = `Could not change Serve (HTTP ${resp.status}).`;
            try { const j = await resp.json(); if (j && j.detail && j.detail.message) msg = j.detail.message; else if (j && typeof j.detail === 'string') msg = j.detail; } catch (_) {}
            phoneLinkBusy = false;
            await loadPhoneLink();
            if (nextEl) nextEl.textContent = msg;       // after the reload, so the reason stays visible
            return;
        }
    } catch (_) {
        phoneLinkBusy = false;
        await loadPhoneLink();
        if (nextEl) nextEl.textContent = 'Lucy could not be reached while changing Serve. Press Refresh.';
        return;
    }
    phoneLinkBusy = false;
    await loadPhoneLink();
}

// On an http page the mic cannot work; learn the https address once so the mic message can name it.
if (!window.isSecureContext) {
    fetch('/api/link').then(r => (r.ok ? r.json() : null)).then(st => {
        if (st && st.serve_ours && st.address) lucyLinkAddress = st.address;
    }).catch(() => {});
}

const UI_ACTIONS = {
    openSettings, closeSettings, closeTokenModal, closeLogsModal, filterSkills, filterConnectors,
    switchSettingsTab, stopServer, sealSafetyChanges, saveToken, runTraceReview, runReflectionNow,
    restartServer, openLogsModal, openLibrary, onSendClick, newSession, loadTasks,
    loadEvolve, fetchLogs, closeLibrary, addTask, addSkill, addConnector,
    toggleVoice, setSafetyPaused, setSafetyMode, handleFileSelect,
    loadAuthSessions, signOutOtherSessions,
    importChatFile, renderToolRules, queueAuditLoad, loadAuditLog, exportAuditLog,
    openAvatar, closeAvatar, avatarChatSend, avatarMicToggle, avatarTalk,
    pickAvatarModel, toggleLookEditor, toggleAvatarChat, closeAvatarDrawers, avatarResetView, lookUndo, lookSurprise,
    lookResetAll, lookSaveAs, lookImport, lookMakePictures,
    toggleNoticing, saveAwareness, forgetNoticed,                      // V6 E
    toggleModel,                                                       // V6 UI
    loadThoughts, clearThoughts, setThoughtsPaused,                    // V7 D4
    setMoodOn, resetMood,                                              // V7 F2
    loadPhoneLink, setPhoneServe,                                      // V8 B
    toggleSection,                                                     // V8 N1
    pickMicDevice: v => Devices.pick('mic', v), pickSpeakerDevice: v => Devices.pick('speaker', v), pickCameraDevice: v => Devices.pick('camera', v),   // V8 H
    toggleMicTest: () => Devices.toggleMicTest(), playSpeakerTest: () => Devices.playSpeakerTest(),
    toggleCamera: () => Devices.toggleCamera(), showHerFrame: () => Devices.showHer(),
};

function runUiAction(name, el, ev) {
    if (name === 'stopPropagation') { ev.stopPropagation(); return; }
    if (name === 'prevent') { ev.preventDefault(); return; }
    if (name === 'clickElement') { const t = document.getElementById(el.dataset.arg); if (t) t.click(); return; }
    const fn = UI_ACTIONS[name];
    if (typeof fn !== 'function') { console.warn('Unknown UI action:', name); return; }
    const pass = el.dataset.pass;
    if (pass === 'checked') return fn(el.checked);
    if (pass === 'value') return fn(el.value);
    if (pass === 'event') return fn(ev);
    return el.dataset.arg !== undefined ? fn(el.dataset.arg) : fn();
}

function bindUiActions(root = document) {
    for (const type of ['click', 'change', 'input', 'submit']) {
        root.querySelectorAll(`[data-${type}]`).forEach(el => {
            const flag = 'bound' + type;
            if (el.dataset[flag]) return;
            el.dataset[flag] = '1';
            el.addEventListener(type, ev => runUiAction(el.dataset[type], el, ev));
        });
    }
}
bindUiActions();

// ---- Preview mode (V8 N2): the page inside the theme hover preview (/?preview=<theme>, framed by Settings only) ----
// The early script in chat.html already cut the network, mic and storage in this frame. Here: show a small demo chat and
// follow the tile the mouse is on (a message from the parent window, same origin only).
if (window.__LUCY_PREVIEW__) {
    const showDemo = () => {
        if (!chatContainer || chatContainer.querySelector('.message-row')) return;
        addMessage('Hi Lucy, what is on my list for today?', true);
        addMessage('Here is what I found:\n\n- **Dentist** at 15:30\n- Call the bank before 17:00\n- Pick up the parcel\n\n```python\nprint("all done")\n```', false);
        addMessage('Thanks, that is perfect.', true);
    };
    setTimeout(showDemo, 300);
    setTimeout(showDemo, 1200);
    window.addEventListener('message', ev => {
        if (ev.origin !== location.origin || ev.source !== window.parent) return;
        const d = ev.data;
        if (d && d.type === 'lucy-preview-theme' && THEMES.some(t => t.id === d.theme)) applyTheme(d.theme, false);
    });
}
