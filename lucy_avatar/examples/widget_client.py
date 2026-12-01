"""Tiny stdlib-only client for Live2D Bridge (for example from Lucy's TTS step).

    from widget_client import Widget
    w = Widget()                      # Widget(token="...") if api_token is set
    w.emotion("happy", duration_ms=3000)
    w.gesture("nod")
    w.speak_wav(open("reply.wav", "rb").read())
"""
import json
import urllib.request


class Widget:
    def __init__(self, base="http://127.0.0.1:8092", token=""):
        self.base = base.rstrip("/")
        self.token = token

    def _req(self, method, path, body=None, content_type="application/json", query=""):
        data = None
        if body is not None:
            data = body if isinstance(body, (bytes, bytearray)) else json.dumps(body).encode()
        req = urllib.request.Request(self.base + path + query, data=data, method=method)
        if data is not None:
            req.add_header("Content-Type", content_type)
        if self.token:
            req.add_header("X-API-Key", self.token)
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read() or b"{}")

    def status(self):
        return self._req("GET", "/api/status")

    def emotion(self, name, intensity=1.0, duration_ms=0, fade_ms=300):
        return self._req("POST", "/api/emotion", {"name": name, "intensity": intensity,
                                                  "duration_ms": duration_ms, "fade_ms": fade_ms})

    def gesture(self, name, intensity=1.0):
        return self._req("POST", "/api/gesture", {"name": name, "intensity": intensity})

    def expression(self, name, action="toggle"):
        return self._req("POST", f"/api/expressions/{urllib.request.quote(name)}/{action}")

    def look(self, x=0.0, y=0.0, mode="point"):
        return self._req("POST", "/api/look", {"mode": mode, "x": x, "y": y})

    def speak_wav(self, wav_bytes, volume=1.0):
        """Plays audio in the widget and lip-syncs it. Returns {"id", "duration"}."""
        return self._req("POST", "/api/lipsync/audio", wav_bytes, "audio/wav", f"?volume={volume}")

    def inputs(self, values, duration_ms=0, mode="set"):
        return self._req("POST", "/api/inputs", {"values": values, "duration_ms": duration_ms, "mode": mode})


if __name__ == "__main__":
    w = Widget()
    print(w.status())
    print(w.emotion("happy", duration_ms=2500))
    print(w.gesture("nod"))
