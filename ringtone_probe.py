#!/usr/bin/env python3
"""
ringtone_probe.py - test whether a contacts server keeps iPhone ringtones.

iPhone stores a contact's custom ringtone inside the vCard as a hidden line:
    X-ACTIVITY-ALERT:type=call\\,snd=system:Bulletin
This script reads and writes that line over CardDAV, on Google or iCloud.

Commands
  find NAME                    show matching contacts + any ringtone lines
  find NAME --full             same, but print the whole vCard
  set  NAME --tone VALUE       write a ringtone line to ONE contact, re-read it
  set  NAME --copy-from REF    copy the ringtone line from contact REF
  set  ... --yes               skip the y/N prompt (non-interactive use)

Examples
  python ringtone_probe.py google find "Ringtone Test"
  python ringtone_probe.py google set "Ringtone Test B" --copy-from "Ringtone Test A"
  python ringtone_probe.py icloud set "Ringtone Test B" --tone system:Bulletin

Setup
  pip install requests google-auth-oauthlib
  Google: put client_secret.json (OAuth "Desktop app" client, CardDAV API
          enabled) next to this script; set GOOGLE_EMAIL or you'll be asked.
  iCloud: Apple ID e-mail + an app-specific password (account.apple.com ->
          Sign-In and Security). Set ICLOUD_USER / ICLOUD_APP_PASSWORD or
          you'll be asked.

`set` makes a backup of the original vCard in ./backups before writing.
"""
import argparse
import re
import sys
import time

from carddav import (
    HERE,
    PutConflict,
    alert_lines,
    card_name,
    google_client,
    icloud_client,
    is_call_alert,
    make_alert_line,
    set_call_alert,
    split_logical,
    unfold,
)

SHOW_RE = re.compile(r"^(?:[A-Za-z0-9-]+\.)?(FN|TEL|X-ACTIVITY-ALERT)[;:]", re.I)


def show_card(text, full):
    for g in split_logical(text):
        line = unfold(g)
        if not full and not SHOW_RE.match(line):
            continue
        if len(line) > 200:
            line = line[:120] + f" ... [{len(line)} chars]"
        print("    " + line)


# ------------------------------------------------------------------ commands
def matches(cards, name):
    name = name.lower()
    hits = [c for c in cards if name in card_name(c["text"]).lower()]
    exact = [c for c in hits if card_name(c["text"]).lower() == name]
    return hits, exact


def cmd_find(dav, args):
    cards = list(dav.cards())
    hits, _ = matches(cards, args.name)
    print(f"{len(cards)} contacts on server, {len(hits)} match '{args.name}'.\n")
    for c in hits:
        alerts = alert_lines(c["text"])
        print(f"* {card_name(c['text'])}")
        print(f"  ringtone line: {'YES' if alerts else 'none'}")
        show_card(c["text"], args.full)
        print()


def pick_one(cards, name):
    hits, exact = matches(cards, name)
    if len(exact) == 1:
        return exact[0]
    if len(hits) == 1:
        return hits[0]
    raise SystemExit(f"'{name}' matches {len(hits)} contacts; use a more exact name.")


def cmd_set(dav, args):
    cards = list(dav.cards())
    target = pick_one(cards, args.name)
    if args.copy_from:
        ref = pick_one(cards, args.copy_from)
        calls = [l for l in alert_lines(ref["text"]) if is_call_alert(l)]
        if not calls:
            raise SystemExit(f"'{card_name(ref['text'])}' has no ringtone line on the server to copy.")
        new_line = calls[0]
    elif args.tone:
        new_line = make_alert_line(args.tone)
    else:
        raise SystemExit("Give --tone or --copy-from.")

    name = card_name(target["text"])
    print(f"Contact : {name}\nNew line: {new_line}")
    if not args.yes and input("Write this to the server? [y/N] ").strip().lower() != "y":
        return
    backups = HERE / "backups"
    backups.mkdir(exist_ok=True)
    safe = re.sub(r"[^\w.-]+", "_", name)
    backup = backups / f"{args.provider}-{safe}-{time.strftime('%Y%m%d-%H%M%S')}.vcf"
    backup.write_text(target["text"], encoding="utf-8")
    print(f"Backup  : {backup}")

    try:
        dav.put(target["href"], set_call_alert(target["text"], new_line), target["etag"])
    except PutConflict as e:
        raise SystemExit(f"Write skipped: contact changed on the server since it was read ({e}).")
    stored = dav.get(target["href"])
    kept = [l for l in alert_lines(stored) if is_call_alert(l)]
    if kept:
        print(f"\nKEPT    : server stored it -> {kept[0]}")
        print("Now check the contact's Ringtone on your iPhone (give it a minute to sync).")
    else:
        print("\nDROPPED : the server accepted the write but removed the ringtone line.")


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("provider", choices=["google", "icloud"])
    sub = p.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("find")
    f.add_argument("name")
    f.add_argument("--full", action="store_true")
    s = sub.add_parser("set")
    s.add_argument("name")
    s.add_argument("--tone")
    s.add_argument("--copy-from")
    s.add_argument("--yes", action="store_true",
                   help="skip the confirmation prompt (only after approval in chat)")
    args = p.parse_args()

    dav = google_client() if args.provider == "google" else icloud_client()
    {"find": cmd_find, "set": cmd_set}[args.cmd](dav, args)


if __name__ == "__main__":
    sys.exit(main())
