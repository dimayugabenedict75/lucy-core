# Code sandbox (plan V3 item A2)

Lucy's code tools start real programs on your PC. The sandbox puts limits around them so a buggy or tricked piece of
code can't run away with your machine. It is built in steps.

## Step 1 (done): Job Objects - `src/lucy/winbox.py`

A Job Object is a box Windows keeps closed: a program started in it, and everything that program starts, stays in it.

| Tool | Box kind | What the box does |
|------|----------|-------------------|
| `run_shell_command`, git | `shell` | Stop / timeout kill the whole tree (no orphans). No memory or process caps, and apps it opens stay open ("start notepad"), so a game Lucy launches is never capped. |
| `python` | `python` | 4 GB memory cap; can't start ANY program (Windows refuses, on top of the audit hook); log off / shut down / display and system settings blocked; everything dies with it. |
| `run_tests` | `tests` | 8 GB cap, 128 processes, same UI blocks; whatever a test run leaves behind (a server, a stuck child) is killed when it ends. |
| Lucy's self-written tools | `tools` | 2 GB, can't start programs (unless the tool needs "programs"), low integrity (see step 2), leftovers killed. |
| Self-development test suite (Lane B) | `laneb` | 8 GB, 128 processes, UI blocks, leftovers killed. |

Settings: `.core/sandbox.yaml` (comments explain each line). It is read once at start, so restart Lucy after a change.
It is **sealed** (since step 2): Lucy can read it but never change it; after you edit it, run `seal.bat`.
`LUCY_SANDBOX=off` in the launcher's environment switches the whole thing off (for troubleshooting).

Check it: `.\lucy.ps1 doctor` has a **Code sandbox** line. PASS means Windows really put a test program in a box,
counted it and stopped it. FAIL means programs would run without the box (Lucy still works, the old `taskkill /T`
stop is used): paste the line to Claude.

Good to know:
- If Windows refuses to put a program in a box, Lucy logs a warning and runs it anyway (fail open), and doctor says so.
- A venv's `python.exe` is a small launcher that starts the real Python as a child, so the python box allows 1 + 1.
- When the python tool hits its memory cap, Lucy is told so and asked to work on smaller pieces.

What step 1 does NOT do: block file writes outside the project, or block the network. For Python code the audit hook
still limits writes to your allowed folders and blocks calls to Lucy's own API; shell commands still go through
approval.

## Step 2 (done): Windows refuses writes outside the sandbox folder

Kinds with `integrity: low` (python tool, self-written tools) start with a **low-integrity token**. Think of it as a
"guest pass": Windows lets the program read your files but refuses every write except in
`%USERPROFILE%\AppData\LocalLow\Lucy\sandbox` (Windows marks LocalLow as "low" itself; TEMP points there).
The token is lowered before the program runs its first instruction. If lowering fails, the program is NOT run
(fail closed) and Lucy says why.

- The python tool can no longer write to `folders.write` (empty by default anyway); use the file tools for that.
- A self-written tool that needs "files" or "system" runs at medium (its tier already asks you).
- `run_tests`, the shell and Lane B stay at medium: they write build output into your project or Lucy's copy. You can
  try `integrity: low` for `laneb` in sandbox.yaml; report what breaks.
- Doctor's "Code sandbox" line now also proves a low program can write in the scratch folder and is refused in your
  normal temp folder.

## Later, optional: network off and "strict mode"

- A low-integrity program can still use the network. Blocking the network per program needs an AppContainer (Windows' app sandbox) - more work, Python needs read
  access granted to its folders. Proposed only if you want network-off for code runs.
- Windows Sandbox (`.wsb`, Windows Pro/Enterprise only): a throw-away mini-PC for self-development checks. Strongest,
  ~15 s start. Opt-in "strict mode".
- A separate standard Windows account for Lucy (old plan Y7): strongest day-to-day, but setup work; not planned now.
