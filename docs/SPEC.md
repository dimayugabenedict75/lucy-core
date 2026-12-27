# n-gram speed-up (plan V8 I)

Off unless `runtime\data\spec.txt` contains `ngram-mod`. It is read when a model loads, so reload after changing it.

1. Load a model, then `.\.venv\Scripts\python.exe tools\spec_bench.py` (off).
2. `Set-Content runtime\data\spec.txt ngram-mod`, restart Lucy, load the same model, run the bench again.
3. To turn it off: `Remove-Item runtime\data\spec.txt`, restart Lucy.
