# Where Lucy keeps secrets (G5)

The Google sign-in, the Google OAuth client secret and connector tokens (GitHub, Hugging Face, ...) are stored
**encrypted for your Windows account** in `runtime\secrets\` (Windows DPAPI). Only your Windows account on this PC can
read them: a shared zip, a backup or another user cannot. Code: `src/lucy/secret_store.py`.

- **Moving in:** happens by itself on first use (an old `runtime\google_token.json`, a downloaded
  `google_client_secret.json`, plain tokens in the connectors table). Or now: `python -m lucy.secret_store migrate`.
  A plain file is deleted only after the encrypted copy reads back the same.
- **Check:** `python -m lucy.secret_store status`, or `python -m lucy.doctor` ("Secrets").
- **New Google client secret** (for example after rotating it, plan item H1): download the JSON, save it as
  `google_client_secret.json` in the Lucy_Core folder, run `google_auth.bat`. The new file replaces the stored one.
- **Sign out of Google:** delete `runtime\secrets\google_token.bin`.
- **New PC or reset Windows profile:** the encrypted files cannot be read there. Run `google_auth.bat` again and
  re-enter connector tokens in Settings > Connectors.
- Not in backups (they would be useless on another account anyway). `DEV_API_KEY` stays a Windows environment
  variable (the launchers need it).
- Limits: Lucy's tools run as you, so DPAPI protects against leaks, not against Lucy herself; her file tools are
  denied `runtime\secrets` in `.core\permissions.yaml`.
