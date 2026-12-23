# The MoE model in the 12B slot (plan V8 bonus phase)

Your MoE ("Epsilon" is its designated name, "Lucy" its given name) replaces the 12B in Lucy's big slot. The slot keeps its id `lucy-12b`
and port 47821, so the light logo, the quick model switch, the big tool set, the avatar look and the evals keep working; only the label changes
(it shows as **Lucy MoE** everywhere). A third model would need a third logo and a popup selector, so the MoE takes the 12B's place instead.

## Put it in, take it out (a PowerShell window in the Lucy_Core folder)
```
.\lucy.ps1 moe status            what is in the big slot, the files found, the flags, what Lucy measured
.\lucy.ps1 moe on --dry-run      show the entry it would write, change nothing
.\lucy.ps1 moe on                use models\LLM\Lucy-MOE  (add  --folder D:\...  for another place)
.\lucy.ps1 moe off               put the 12B back exactly as it was
```
Restart Lucy Core after `on` or `off`. It writes only the big slot's entry in `runtime\data\llm_models.json` (every other key, such as your
`context_length`, stays) and keeps the undo data inside that file and in `llm_models.json.before-moe`. `moe on` ignores files named `mmproj` (the
vision part, which it uses) and `dspark` / `draft` (not loaded; if `dspark` is a speed-up helper, that is a job for the engine-speed phase).

## What it writes, and where each flag of your `.bat` went
| your .bat | in Lucy |
|---|---|
| `--n-cpu-moe 9` (the .bat) / **4** (the default of `moe_setup.py` since your edit), `--no-mmproj-offload`, `-t 8 -tb 16`, `-b 2048 -ub 512` | the entry's `extra_args` (change N with `moe on --n-cpu-moe 6`; `--allow-mmproj-offload`, `--extra-arg=...` exist too) |
| `-ngl 99`, `--jinja`, `--parallel 1`, `--host`, `--port` | Lucy adds them (port 47821) |
| `-c 65536` | **Settings is global: `context_length` in `llm_models.json`** (one value for both models; yours is 32800 for the compaction tests). Put it back when you want, see below |
| `-fa on -ctk q8_0 -ctv q4_0` | Settings > Core > Model: **Reading speed** (Fast = flash attention off, Compact = on) and **KV cache** (Q8 or Q4, the same type for K and V; the .bat used q8 for K and q4 for V) |
| reasoning | Settings > Core > Model > **Reasoning**. Lucy's default is `--reasoning off --reasoning-budget 0` / `--reasoning on --reasoning-budget -1`; **for the MoE the entry replaces the OFF flags** (see Reasoning OFF below) |
| temperature | Settings > Core > Model > **Temperature** (the entry starts at 0.7, the 12B preset) |
| `vram_mib` (new) | a first guess of the GPU memory (12500 MiB with `--n-cpu-moe 4`; about 9500 with 9 at 64k in your .bat). The loader used to take the file size (10.6 GB) as what the model needs and would load the 4B instead when CieloVox was up. After the first good load Lucy replaces the guess with the measured number (kept per context, cache type and `--n-cpu-moe`) |

Settings you already had on the 12B (Temperature 0.7, Reasoning Off, Reading speed Fast, KV cache Q8, Voice Disabled) are left as they are.

## First start
1. `.\lucy.ps1 moe on`, restart Lucy Core, choose the model in Settings > Core > Model (or press the model button in the input bar).
2. **Reading speed Fast** keeps the cache in f16 with flash attention off, which uses more GPU memory. If it does not fit, Lucy loads the MoE in Compact mode by
   herself and says so. For a MoE with its experts in RAM, Compact may be the better choice anyway: try both and keep the faster one (your .bat ran Compact: 23 tokens/s at ~9 GB).
3. `.\lucy.ps1 moe status` shows "Lucy measured: ... MiB" once it has loaded.
4. Tuning: raising `--n-cpu-moe` by 1 moves one more layer's experts to RAM (less GPU memory, slower). Change it with `moe on --n-cpu-moe N`, restart, look at `moe status`.

## Context (the question that started this)
`context_length` is one number for both models and is read at start; the code default is 100000 and your file overrides it to 32800 on purpose. To go back: remove the
`"context_length"` line from `runtime\data\llm_models.json` (or set it to the number you want) and restart. Mind the GPU memory: the .bat budget (about 9 GB at 64k) is with Compact + a
quantized cache. A different context for each model would need a loader change (an Opus job).

## Not covered here
- Speed and memory numbers: the flags were never run on your machine by Claude; the 23 tokens/s and 9 GB are yours.
- `.\lucy.ps1 llama bench --model 12b` benchmarks the big slot with the model's entry and may not use every flag above; measure the MoE with the real app.
- Speech: the MoE is not used for hearing you (the dedicated speech engines in `docs/VOICE.md` are); the 12B's own voice-input problem is a separate item.
- Evals: the `12b` label in eval files now means "whatever is in the big slot".

## Reasoning OFF gives no answer (what happened on the first start) and `moe probe`
Symptom: with Reasoning OFF the chat stays on "Reading..." and nothing comes; with Reasoning ON it answers after minutes of thinking. Three different causes look the same:
1. **The forced budget loops.** Lucy's default OFF flags include `--reasoning-budget 0`: the server closes every thought at once. A model that insists on starting a thought opens the next one at once and never
   answers: the pattern `<|channel>thought<channel|>` repeated, exactly what the 12B returned in the speech test. Fix: launch with `--reasoning off` only (`moe on --off-mode flag-only`).
2. **The template wants a per-request switch** (`chat_template_kwargs: {"enable_thinking": false}`): `moe on --off-mode template`. This is now the default of `moe on` (it includes the flag-only change).
3. **It is only slow to read.** The first word waits for Lucy's whole prompt (persona, tools, history) to be read; with experts in RAM the server read at about 334 tokens/s in your screenshot, so 10,000 tokens is about 30 s and 30,000 about 90 s. Not a flag problem.
`.\lucy.ps1 moe probe` (the MoE must be loaded: say hello first) sends four small requests to the running server on port 47821, the question as Lucy sends it, with the template switch off, with it on (for information), and a reading-speed test,
recognises each pattern and prints a verdict and the exact command to run. It changes nothing and sends no tools or files. After changing the mode, restart Lucy Core, say hello and probe again.
`moe on --on-budget 512` caps the thinking when Reasoning is ON, so ON does not mean minutes.
How the entry carries this: `reasoning_off_args`, `reasoning_on_args` (launch flags that replace the default pair) and `reasoning_off_request`, `reasoning_on_request` (fields added to every request while that setting is active, also the speech and "Show her" requests).
The exact launch line is the first line of each start in `runtime\logs\llama_lucy-12b.log`.

## Your first run: why 13.5 GB and 20 tokens/s
With `--n-cpu-moe 4` (your sweep default) the MoE keeps more experts on the GPU than your `.bat` (9): that is the larger memory use. The Lucy launch differs from the `.bat` in these ways:
| | your .bat | Lucy |
|---|---|---|
| context | 65536 | `context_length` (yours: 32800) |
| cache types | K q8_0, V q4_0 | both the Settings KV type (Q8 = q8_0 / q8_0) |
| flash attention | on | Settings > Reading speed (Compact = on) |
| `--parallel`, `--jinja`, `-ngl` | none, yes, 99 | 1, yes, 999 |
| reasoning | none (the model decides) | the flags above |
| each request | the model's own | adds `cache_prompt` (reuse the unchanged start of the prompt) and, for this entry, the Reasoning fields |
Lucy's number (20.5 tokens/s with experts of only 4 layers on the CPU, against 23 with 9 in your .bat) is surprising: fewer experts on the CPU should not be slower, and I could not find the reason in the flags (the cache types, the context and `--parallel` do not slow generation that much; a busy CPU might). Measure with `moe probe` (it prints generation and reading speed) and change one thing at a time.
