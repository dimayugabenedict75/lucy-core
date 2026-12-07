# Lucy's ports

All in one place: `src/lucy/ports.py` (change a number there, or set the variable). Since 2026-12-01 Lucy uses her own
block, away from the 80xx ports other programs like to take.

| Port | Variable | What | Was |
|---|---|---|---|
| 47820 | `LUCY_PORT` | Lucy Core: web UI and API (the phone opens `http://<pc-tailscale-ip>:47820`) | 8090 |
| 47821 | `LUCY_PORT_12B` | Lucy 12B (llama.cpp) | 8080 |
| 47822 | `LUCY_PORT_4B` | Lucy 4B (llama.cpp) | 8081 |
| 47823 | `LUCY_PORT_STELLA` | Stella embeddings | 8092 |
| 47824 | `LUCY_PORT_AUDIO` | lucy_audio (voice) | 8091 |
| 47825 | `LUCY_PORT_AVATAR` | lucy_avatar (plan V4) | new |
| 47826 | `LUCY_PORT_ASR` | speech-to-text llama-server (optional, `LUCY_STT_ENGINE=asr`, plan V5 A6) | new |
| 47827-47829 | | free for future plugins | |

Only 47820 is reachable from other devices; the rest listen on 127.0.0.1. Saved model settings that still name an old
port (runtime/data/llm_models.json, embed.json) are moved to the new port when Lucy reads them. lucy_audio gets its
port from Lucy (`--port`), so its server.json can stay as it is. Windows' reserved port ranges were checked
(`netsh interface ipv4 show excludedportrange protocol=tcp`: only 5357).

The standalone Live2D widget: use 47830 (its VTube Studio port 8001 can stay).
