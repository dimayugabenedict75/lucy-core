"""One-time Google sign-in for Lucy.   python -m lucy.google_setup [--status] [--no-browser]

Run it through google_auth.bat (it also installs the Google libraries into the right Python first).
It opens the browser, you approve, the token is saved to runtime/google_token.json and a Drive call proves it works.
"""
from __future__ import annotations

import sys


def main(argv=None) -> int:
    from lucy.tools import _google_auth as ga
    args = list(sys.argv[1:] if argv is None else argv)
    try:
        ga.need_libs()
        if "--status" not in args:
            print("Signing in to Google ...")
            ga.authorize(open_browser="--no-browser" not in args)
        who = ga.whoami()
    except Exception as e:                                           # noqa: BLE001 - CLI: print the sentence, exit 1
        print(ga.explain(e))
        return 1
    print(f"OK - Lucy is connected to Google as: {who}")
    print("Sign-in saved encrypted for your Windows account (runtime/secrets). "
          "To sign out: python -m lucy.secret_store status, then delete runtime/secrets/google_token.bin")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
