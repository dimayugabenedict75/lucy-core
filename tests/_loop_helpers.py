"""Shared helpers for the tests that run the real AgentLoop against a scripted fake llama-server (no GPU, no model).

Import from here instead of from another test module:  Brain, start_server, run, tool, CALL, ANS, tool_msgs, S, TOOLS, and
`drive` (one turn with the REAL safety layer; answers approval cards through `answer(card)`)."""
import asyncio, http.server, json, pathlib, sys, threading, types

ROOT = pathlib.Path(__file__).resolve().parents[1]
# Under pytest, tests/conftest.py has already imported `lucy` (from the test mirror). Only when this file is used on its
# own are light stand-in packages made; re-pointing an imported `lucy` mixed two copies of the code in one run.
if "lucy" not in sys.modules:
    sys.path.insert(0, str(ROOT / "src"))
    sys.modules["lucy"] = types.ModuleType("lucy"); sys.modules["lucy"].__path__ = [str(ROOT / "src/lucy")]
if "lucy.server" not in sys.modules:
    sys.modules["lucy.server"] = types.ModuleType("lucy.server")
    sys.modules["lucy.server"].__path__ = [str(pathlib.Path(sys.modules["lucy"].__path__[0]) / "server")]
from lucy.server.agent_loop import AgentLoop, LoopConfig  # noqa: E402
from lucy.tools import registry as R  # noqa: E402

if R.default.get("run_shell_command") is None:
    R.default.discover()                                      # real tiers for the tool names used by `drive`

def tool(name, props, required):
    return {"type": "function", "function": {"name": name, "description": name,
            "parameters": {"type": "object", "properties": props, "required": required}}}

S, I = {"type": "string"}, {"type": "integer"}

TOOLS = [tool("web_search", {"query": S, "limit": I}, ["query"]),
         tool("read_local_file", {"file_path": S}, ["file_path"]),
         tool("edit_local_file", {"file_path": S, "old_string": S, "new_string": S}, ["file_path", "old_string", "new_string"])]

class Fake(http.server.BaseHTTPRequestHandler):
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        srv = self.server; srv.requests.append(body)
        if body.get("stream") is False:                 # the harness's grammar-constrained "make the tool call" request
            if srv.script and "forced" in srv.script[0]:
                out = json.dumps({"choices": [{"message": {"content": json.dumps(srv.script.pop(0)["forced"])}}]}).encode()
                self.send_response(200); self.send_header("Content-Type", "application/json"); self.end_headers(); self.wfile.write(out); return
            self.send_response(400); self.end_headers(); self.wfile.write(b"constrained output not scripted"); return   # -> harness falls back
        step = srv.script.pop(0) if srv.script else {"content": ["(script exhausted)"], "finish": "stop"}
        if "status" in step:
            self.send_response(step["status"]); self.end_headers(); self.wfile.write(step.get("body", "").encode()); return
        self.send_response(200); self.send_header("Content-Type", "text/event-stream"); self.end_headers()
        w = lambda d, f=None: self.wfile.write(b"data: " + json.dumps({"choices": [{"delta": d, "finish_reason": f}]}).encode() + b"\n\n")
        if step.get("drop"): return
        for piece in step.get("reasoning", []): w({"reasoning_content": piece})   # hidden reasoning (thinking models)
        for piece in step.get("content", []): w({"content": piece})
        for i, tc in enumerate(step.get("tool_calls", [])):
            w({"tool_calls": [{"index": i, "id": tc.get("id", f"c{i}"), "function": {"name": tc["name"], "arguments": tc["arguments"] if isinstance(tc["arguments"], str) else json.dumps(tc["arguments"])}}]})
        w({}, step.get("finish", "tool_calls" if step.get("tool_calls") else "stop"))
        if step.get("timings"):                         # llama.cpp sends speed / cache numbers in a final chunk
            self.wfile.write(b"data: " + json.dumps({"choices": [], "timings": step["timings"]}).encode() + b"\n\n")
        self.wfile.write(b"data: [DONE]\n\n")
    def log_message(self, *a): pass

class Brain:
    label = "Lucy 12B"; model = "m"
    def __init__(self, port): self.base_url = f"http://127.0.0.1:{port}/v1"; self.up = True; self.ensured = 0; self._err = None
    def extras(self): return {}
    def loading(self): return False
    def error(self): return self._err
    async def ready(self): return self.up
    async def ensure(self): self.ensured += 1

def start_server():
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Fake); srv.requests, srv.script = [], []
    threading.Thread(target=srv.serve_forever, daemon=True).start(); return srv

def run(script, execute=None, messages=None, cfg=None, tools=TOOLS, brain=None):
    srv = start_server(); srv.script = list(script)
    brain = brain or Brain(srv.server_address[1])
    calls = []
    async def default_exec(name, args): calls.append((name, args)); return f"result of {name}"
    async def wrapped(name, args):
        calls.append((name, args)); return await (execute or default_exec_noappend)(name, args)
    async def default_exec_noappend(name, args): return f"result of {name}"
    loop = AgentLoop(brain=brain, tools=tools, execute=wrapped, activity_for=lambda n, a: f"{n}:x",
                     count_tokens=lambda t: max(1, len(t) // 4), temperature=0.5, cfg=cfg or LoopConfig())
    msgs = messages if messages is not None else [{"role": "user", "content": "hi"}]
    async def go():
        return [e async for e in loop.run(msgs)]
    events = asyncio.run(go()); srv.shutdown()
    text = "".join(e.data for e in events if e.kind == "content")
    return types.SimpleNamespace(events=events, text=text, requests=srv.requests, calls=calls, msgs=msgs,
                                 errors=[e.data for e in events if e.kind == "error"],
                                 metrics=[e.data for e in events if e.kind == "metrics"][-1] if any(e.kind == "metrics" for e in events) else None,
                                 activities=[e.data for e in events if e.kind == "activity"])

CALL = lambda n="web_search", a=None, **kw: {"tool_calls": [{"name": n, "arguments": a if a is not None else {"query": "q"}, **kw}]}

ANS = lambda t="Final answer.": {"content": [t], "finish": "stop"}

tool_msgs = lambda r, i=-1: [m for m in r.requests[i]["messages"] if m["role"] == "tool"]


SAFETY_TOOLS = [tool("run_shell_command", {"command": S}, ["command"]), tool("web_extract", {"urls": {"type": "array"}}, ["urls"]),
         tool("read_local_file", {"file_path": S}, ["file_path"])]

def drive(env, script, answer=None, execute=None, session="s1", gate="normal", stop_on_card=False):
    """Run one turn. `answer(card) -> decision|None` is called for each approval card (None = leave it pending)."""
    srv = start_server(); srv.script = list(script)
    ran, events = [], []

    async def default_exec(name, args):
        ran.append((name, args)); return f"result of {name}"
    if gate == "normal":
        g = env.layer.gate_for(session)
    else:                                                     # background task: nobody to ask
        g = lambda name, args, _emit: env.layer.gate(name, args, None, None)
    loop = AgentLoop(brain=Brain(srv.server_address[1]), tools=SAFETY_TOOLS, execute=execute or default_exec,
                     activity_for=lambda n, a: n, count_tokens=lambda t: max(1, len(t) // 4), temperature=0.5,
                     cfg=LoopConfig(), gate=g, session_id=session)

    async def go():
        agen = loop.run([{"role": "user", "content": "do it"}])
        async for ev in agen:
            events.append(ev)
            if ev.kind == "approval_request":
                if stop_on_card:
                    await agen.aclose()                       # the user pressed Stop while the card was showing
                    return
                d = answer(ev.data) if answer else None
                if d:
                    assert env.layer.broker.resolve(ev.data["id"], d, session)
    asyncio.run(go()); srv.shutdown()
    tool_msgs = [m for m in srv.requests[-1]["messages"] if m["role"] == "tool"] if srv.requests else []
    cards = [e.data for e in events if e.kind == "approval_request"]
    text = "".join(e.data for e in events if e.kind == "content")
    return ran, cards, tool_msgs, text, events
