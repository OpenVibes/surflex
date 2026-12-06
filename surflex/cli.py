"""`surflex serve` runs the server. The other commands are for whoever runs the box:
resetting a password when nobody can sign in, listing accounts, and scanning from a shell."""

from __future__ import annotations

import argparse
import getpass
import logging
import sys

from .config import Settings


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="surflex", description="Surflex media server")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sv = sub.add_parser("serve", help="run the server")
    sv.add_argument("--host", default="0.0.0.0")
    sv.add_argument("--port", type=int, default=8830)
    rp = sub.add_parser("reset-password", help="set a new password for an account (signs it out everywhere)")
    rp.add_argument("--email", required=True)
    rl = sub.add_parser("reset-link", help="print a one-time password reset link for an account")
    rl.add_argument("--email", required=True)
    sub.add_parser("users", help="list accounts")
    sub.add_parser("scan", help="scan every library once and exit")
    a = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    s = Settings.from_env()

    if a.cmd == "serve":
        import uvicorn
        from .app import create_app
        uvicorn.run(create_app(s), host=a.host, port=a.port, proxy_headers=False, log_level="info",
                    timeout_keep_alive=30)
        return 0

    from .auth import Auth
    from .db import DB
    s.ensure_dirs()
    db = DB(s.data / "surflex.db")
    auth = Auth(db, s.registration, s.session_days)
    if a.cmd == "users":
        for u in auth.users():
            print(f"{u['email']:<36} {u['role']:<7} {'off' if u['disabled'] else 'on':<4} {u['name']}")
        return 0
    if a.cmd in ("reset-password", "reset-link"):
        u = auth.find_user(a.email)
        if not u:
            print("No account with that email.", file=sys.stderr)
            return 1
        if a.cmd == "reset-link":
            raw, _ = auth.create_link("reset", u["id"], user_id=u["id"])
            print(f"Open <server address>/#/reset/{raw} within 48 hours to set a new password.")
            return 0
        pw = getpass.getpass("New password: ")
        if pw != getpass.getpass("Again: "):
            print("The passwords don't match.", file=sys.stderr)
            return 1
        auth.set_password(u["id"], pw)
        auth.sign_out_everywhere(u["id"])
        auth.log(u["id"], "password reset from the command line")
        print("Done. That account is signed out everywhere.")
        return 0
    if a.cmd == "scan":
        from .app import create_app
        app = create_app(s.__class__(**{**s.__dict__, "workers": False}))
        for lib in db.q("SELECT * FROM libraries"):
            print(lib["name"], app.state.scanner.scan(lib))
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
