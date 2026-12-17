"""Give an account a new password when its owner cannot sign in.

Run it on the server, for example from Laravel Cloud's Commands tab:

    python -m app.reset_password you@example.com

It prints a new random password once and signs the account out everywhere.
Sign in with it, then keep it in a password manager.
"""
from __future__ import annotations

import sys
from secrets import token_urlsafe

from .auth import reset_password


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print("Usage: python -m app.reset_password EMAIL", file=sys.stderr)
        return 2
    password = token_urlsafe(18)
    if not reset_password(argv[0], password):
        print(f"No account with the email {argv[0].strip().lower()}.", file=sys.stderr)
        return 1
    print(f"New password for {argv[0].strip().lower()}: {password}")
    print("Every existing sign-in for this account has been signed out.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
