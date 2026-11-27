# GitHub + Hugging Face tools for Lucy

Unzip this over your Lucy Core folder (same paths), then:

1. `pip install huggingface_hub`   (only needed for the Hugging Face tool)
2. Restart Lucy.
3. Settings > Connectors: two rows, **github** and **huggingface**, now exist. Click **Edit** on each and paste the token.
   Tokens are read fresh on every tool call: when one expires, paste the new one the same way, no restart.
4. Ask Lucy: "check my github token" / "check my hugging face token" (runs `whoami`, shows login and scopes).

No re-seal needed: no constitution-locked file was changed.

## Tools
| tool | what | asks first? |
|---|---|---|
| `github` | repos, files (each write = a commit), branches, PRs (+merge), issues, comments, releases, search, workflow runs, read-only API | no |
| `git_remote` | clone / fetch / pull / push / remotes / commit identity (token via env, scoped to github.com + huggingface.co) | no |
| `hf` | search, info, read, download, create repo, upload file/folder, delete files, branches, tags, long ops in background | no |
| `hub_admin` | delete repo/branch/tag/release, force-push, public/private, raw POST/PUT/PATCH/DELETE | **yes, every call** (approval card) |

To remove the confirmation on `hub_admin`: add `hub_admin: auto` under `tools:` in `.core/permissions.yaml`, then run seal.bat.

## Token needs
- GitHub classic token: `repo`, plus `delete_repo` (repo deletion), `workflow` (workflow files), `gist` if wanted.
  Fine-grained token: Contents, Pull requests, Issues, Administration (read/write) on the repos you want.
- Hugging Face: a **write** token (or fine-grained with write on the repos). Gated models need the licence accepted once.

## Changed / new files
New: `src/lucy/tools/{_creds,github_tool,git_remote,hf_tool,hub_admin}.py`, `tests/test_hub_tools.py`
Changed: `src/lucy/tools/routing.py` (tool families), `src/lucy/server/api.py` (seeds the two connector rows; Add Connector now updates an existing row),
`config.yaml` (dead `github_token` placeholder removed), `requirements.txt`, the GitHub Clone / Hugging Face Download skills (4 files).
Tokens in `config.yaml` (`github_token`, `huggingface_token`) and env vars `GITHUB_TOKEN` / `HF_TOKEN` still work as fallbacks; Settings > Connectors wins.

## Moving Lucy_Core to another drive (e.g. D:\Lucy\Lucy_Core)
Patched so nothing is tied to C:\Users\dimay\Lucy\Lucy_Core any more:
`src/lucy/tools/google_drive.py` (client secret is read from `<Lucy_Core>/google_client_secret.json`) and
`src/lucy/server/llm_manager.py` (default model paths are `<Lucy_Core>/models/LLM/...`).
The seal (`constitution.lock`) uses relative paths, so no re-seal is needed. Checklist:
1. Close Lucy, move the whole folder (include `models/`, `lucy_audio/`, `runtime/`, `google_client_secret.json`).
2. Delete `.venv`, then `python -m venv .venv` and `.venv\Scripts\pip install -r requirements.txt` (venvs are not relocatable).
3. Re-point anything OUTSIDE the folder: start-llm.bat, shortcuts, scheduled tasks, autostart entries.
4. If your live `runtime/data/llm_models.json` exists, it overrides the defaults: check its paths.
5. Optional: D: is a `full` drive in permissions.yaml, so `runtime/` (databases, saved tokens) would change without asking.
   Add `{LUCY_ROOT}/runtime` to `ask_paths:` and run seal.bat to keep asking.
(`config.yaml` still lists old C: paths for persona/audio, but nothing reads that file.)
