#!/usr/bin/env python3
"""
set_group_ringtones.py - give every contact in a Google Contacts group the
group's ringtone, in bulk (contacts stay in Google; no migration needed).

Your groups, their priority, and their reference contacts are configured in
groups_config.py (gitignored - see groups_config.example.py and README
"Configure your own groups"). A contact in more than one group gets the
top-priority group's tone.

Each group's ringtone is copied from its reference contact
("zz Ringtone <Group>"), never guessed. Group membership comes from the
People API (Google's CardDAV exposes no CATEGORIES/labels at all - verified
empirically). Contacts are matched between the People API and CardDAV by
normalized phone number / e-mail, since the two APIs' IDs are unrelated
(also verified empirically).

Usage
  python set_group_ringtones.py                   dry-run, all groups (default)
  python set_group_ringtones.py --apply           write for real, all groups
  python set_group_ringtones.py --group <Name>    limit to one group
  python set_group_ringtones.py --apply --group <Name> --limit 2
                                                   pilot run on 1-2 contacts

Reports: dry-run always writes reports/dry-run-<timestamp>.csv (gitignored,
has names - for your review only). Console output is counts only, no names.
"""
import argparse
import json
import re
import sys
import time
from pathlib import Path

import carddav as cd

HERE = cd.HERE

try:
    from groups_config import GROUPS_CONFIG
except ImportError:
    raise SystemExit(
        "Missing groups_config.py. Copy groups_config.example.py to "
        "groups_config.py and edit it for your own groups (see README, "
        "'Configure your own groups'). Kept out of git on purpose: your "
        "real group names and priorities belong only on your own machine."
    )

EXCLUDE_NAME_PREFIXES = ("zz ringtone", "ringtone test")

TONE_HISTORY_FILE = HERE / "group_tones.json"

TEL_RE = re.compile(r"^(?:[A-Za-z0-9-]+\.)?TEL[;:]", re.I)
EMAIL_RE = re.compile(r"^(?:[A-Za-z0-9-]+\.)?EMAIL[;:]", re.I)


# ---------------------------------------------------------------- identities
def normalize_phone(value):
    digits = re.sub(r"\D", "", value)
    return digits


def normalize_email(value):
    return value.strip().lower()


def extract_identity_keys(vcard_text):
    """Return a set of normalized phone/e-mail keys for a vCard (multiple
    variants per phone, to absorb country-code/leading-zero differences)."""
    keys = set()
    for g in cd.split_logical(vcard_text):
        line = cd.unfold(g)
        if TEL_RE.match(line) and ":" in line:
            value = line.split(":", 1)[1]
            digits = normalize_phone(value)
            if len(digits) >= 6:
                keys.add(f"tel:{digits}")
                keys.add(f"tel:{digits[-9:]}")
        elif EMAIL_RE.match(line) and ":" in line:
            value = line.split(":", 1)[1]
            email = normalize_email(value)
            if email:
                keys.add(f"mail:{email}")
    return keys


def is_excluded(name):
    low = name.strip().lower()
    return any(low.startswith(p) for p in EXCLUDE_NAME_PREFIXES)


# -------------------------------------------------------------- People side
def resolve_group_resource_name(matcher, all_groups):
    if "resourceName" in matcher:
        for g in all_groups:
            if g["resourceName"] == matcher["resourceName"]:
                return g["resourceName"]
        raise SystemExit(f"Group resourceName {matcher['resourceName']!r} not found. "
                          "Did a system group get renamed?")
    name = matcher["name"].strip().lower()
    hits = [g for g in all_groups
            if (g.get("formattedName") or g.get("name") or "").strip().lower() == name]
    if not hits:
        raise SystemExit(f"No Google Contacts label named {matcher['name']!r} found.")
    if len(hits) > 1:
        raise SystemExit(f"Label {matcher['name']!r} matches more than one group; ambiguous.")
    return hits[0]["resourceName"]


def fetch_group_members(people, resource_name):
    detail = people.contactGroups().get(resourceName=resource_name, maxMembers=10000).execute()
    return detail.get("memberResourceNames", [])


def fetch_member_identities(people, resource_names):
    """resourceName -> set of normalized phone/e-mail keys, via batched People API gets."""
    identities = {}
    resource_names = list(dict.fromkeys(resource_names))  # dedup, keep order
    for i in range(0, len(resource_names), 200):
        chunk = resource_names[i:i + 200]
        resp = people.people().getBatchGet(
            resourceNames=chunk, personFields="phoneNumbers,emailAddresses").execute()
        for result in resp.get("responses", []):
            person = result.get("person") or {}
            rn = person.get("resourceName") or result.get("requestedResourceName")
            if not rn:
                continue
            keys = set()
            for p in person.get("phoneNumbers", []):
                value = p.get("value", "")
                digits = normalize_phone(value)
                if len(digits) >= 6:
                    keys.add(f"tel:{digits}")
                    keys.add(f"tel:{digits[-9:]}")
            for e in person.get("emailAddresses", []):
                value = e.get("value", "")
                email = normalize_email(value)
                if email:
                    keys.add(f"mail:{email}")
            identities[rn] = keys
    return identities


def build_key_to_groups(people, resolved_groups):
    """resolved_groups: list of (name, priority, resourceName). Returns
    key -> set(group names), and group name -> member count (for the report)."""
    all_member_rns = []
    members_by_group = {}
    for name, _prio, resource_name, _ref in resolved_groups:
        members = fetch_group_members(people, resource_name)
        members_by_group[name] = members
        all_member_rns.extend(members)

    identities = fetch_member_identities(people, all_member_rns)

    key_to_groups = {}
    for name, _prio, _resource_name, _ref in resolved_groups:
        for rn in members_by_group[name]:
            for key in identities.get(rn, ()):
                key_to_groups.setdefault(key, set()).add(name)
    return key_to_groups, {name: len(members_by_group[name]) for name, *_ in resolved_groups}


# --------------------------------------------------------------- tone history
def load_tone_history():
    if TONE_HISTORY_FILE.exists():
        return json.loads(TONE_HISTORY_FILE.read_text(encoding="utf-8"))
    return {}


def save_tone_history(history):
    TONE_HISTORY_FILE.write_text(json.dumps(history, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def effective_history(history, group_name, current_tone_norm):
    hist = list(history.get(group_name, []))
    if current_tone_norm and current_tone_norm not in hist:
        hist.append(current_tone_norm)
    return hist


# -------------------------------------------------------------------- classify
def classify(contact_tone_norm, matched_group, desired_tone_norm, all_group_tones_norm):
    if matched_group is None:
        return "untouched", None
    if contact_tone_norm is None:
        return "set", matched_group
    if contact_tone_norm == desired_tone_norm:
        return "unchanged", matched_group
    if contact_tone_norm in all_group_tones_norm:
        return "update", matched_group
    return "skip", matched_group


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--apply", action="store_true", help="write for real (default: dry-run)")
    p.add_argument("--group", help="limit to one group (by display name)")
    p.add_argument("--limit", type=int, help="apply to at most N contacts (pilot runs)")
    args = p.parse_args()

    dav, creds = cd.google_client(return_creds=True)
    from googleapiclient.discovery import build
    people = build("people", "v1", credentials=creds)

    selected = GROUPS_CONFIG
    if args.group:
        selected = [g for g in GROUPS_CONFIG if g[0].lower() == args.group.lower()]
        if not selected:
            raise SystemExit(f"Unknown group {args.group!r}. Known: {[g[0] for g in GROUPS_CONFIG]}")

    all_groups_api = people.contactGroups().list(pageSize=200).execute().get("contactGroups", [])
    resolved = []
    for name, prio, matcher, ref_name in selected:
        resource_name = resolve_group_resource_name(matcher, all_groups_api)
        resolved.append((name, prio, resource_name, ref_name))

    print("Resolved groups: " + ", ".join(f"{n} (priority {p})" for n, p, *_ in resolved))

    cards = list(dav.cards())

    # reference tones (always read for ALL groups, so "all_group_tones_norm"
    # below is complete even when --group limits what we touch this run)
    all_resolved_for_history = []
    for name, prio, matcher, ref_name in GROUPS_CONFIG:
        resource_name = resolve_group_resource_name(matcher, all_groups_api)
        all_resolved_for_history.append((name, prio, resource_name, ref_name))

    ref_tone_norm = {}
    ref_tone_line = {}
    for name, _prio, _rn, ref_name in all_resolved_for_history:
        hits = [c for c in cards if cd.card_name(c["text"]).strip().lower() == ref_name.lower()]
        if len(hits) != 1:
            raise SystemExit(f"Expected exactly 1 reference contact {ref_name!r}, found {len(hits)}.")
        calls = [l for l in cd.alert_lines(hits[0]["text"]) if cd.is_call_alert(l)]
        if not calls:
            raise SystemExit(f"Reference contact {ref_name!r} has no ringtone set yet.")
        ref_tone_line[name] = calls[0]
        ref_tone_norm[name] = cd.alert_tone_value(calls[0])

    history = load_tone_history()
    all_group_tones_norm = set()
    effective_history_by_group = {}
    for name, *_ in all_resolved_for_history:
        eff = effective_history(history, name, ref_tone_norm[name])
        effective_history_by_group[name] = eff
        all_group_tones_norm.update(eff)

    key_to_groups, member_counts = build_key_to_groups(people, resolved)
    print("Group member counts (from People API): " + ", ".join(f"{n}={c}" for n, c in member_counts.items()))

    priority_by_name = {n: p for n, p, *_ in resolved}

    rows = []
    counts = {name: {"set": 0, "update": 0, "unchanged": 0, "skip": 0} for name, *_ in resolved}
    untouched = 0
    for c in cards:
        name = cd.card_name(c["text"])
        if is_excluded(name):
            continue
        keys = extract_identity_keys(c["text"])
        matched = set()
        for k in keys:
            matched |= key_to_groups.get(k, set())
        matched &= set(priority_by_name)  # only groups selected this run
        if not matched:
            untouched += 1
            continue
        best_group = min(matched, key=lambda g: priority_by_name[g])

        calls = [l for l in cd.alert_lines(c["text"]) if cd.is_call_alert(l)]
        contact_tone_norm = cd.alert_tone_value(calls[0]) if calls else None

        action, group = classify(contact_tone_norm, best_group, ref_tone_norm[best_group], all_group_tones_norm)
        counts[group][action] += 1
        rows.append({
            "name": name, "href": c["href"], "etag": c["etag"],
            "group": group, "action": action,
            "old_tone": contact_tone_norm, "new_tone": ref_tone_norm[group],
        })

    print(f"\nNot in any selected group (untouched): {untouched}")
    for name, *_ in resolved:
        c = counts[name]
        print(f"  {name}: set={c['set']} update={c['update']} unchanged={c['unchanged']} skip={c['skip']}")

    reports_dir = HERE / "reports"
    reports_dir.mkdir(exist_ok=True)
    report_path = reports_dir / f"dry-run-{time.strftime('%Y%m%d-%H%M%S')}.csv"
    import csv
    with open(report_path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["name", "group", "action", "old_tone", "new_tone", "href", "etag"])
        w.writeheader()
        for row in rows:
            w.writerow(row)
    print(f"\nFull per-contact report (has names): {report_path}")

    if not args.apply:
        print("\nDry-run only. Re-run with --apply to write for real.")
        return

    to_write = [r for r in rows if r["action"] in ("set", "update")]
    if args.limit is not None:
        to_write = to_write[:args.limit]
    print(f"\nApplying to {len(to_write)} contact(s)...")

    backups_dir = HERE / "backups"
    backups_dir.mkdir(exist_ok=True)
    applied = 0
    skipped_conflict = 0
    for i, row in enumerate(to_write):
        card = next(c for c in cards if c["href"] == row["href"])
        safe = re.sub(r"[^\w.-]+", "_", row["name"])
        backup = backups_dir / f"google-{safe}-{time.strftime('%Y%m%d-%H%M%S')}.vcf"
        backup.write_text(card["text"], encoding="utf-8")
        new_line = ref_tone_line[row["group"]]
        try:
            dav.put(card["href"], cd.set_call_alert(card["text"], new_line), card["etag"])
            applied += 1
        except cd.PutConflict:
            skipped_conflict += 1
            print(f"  SKIP (changed on server since read): {row['name']}")
        except ValueError as e:
            skipped_conflict += 1
            print(f"  SKIP ({e}): {row['name']}")
        if (i + 1) % 50 == 0:
            time.sleep(1)

    print(f"\nApplied: {applied}  Skipped (conflict): {skipped_conflict}")

    if args.group is None and args.limit is None:
        # full run across all groups: persist tone history
        for name, *_ in all_resolved_for_history:
            history[name] = effective_history_by_group[name]
        save_tone_history(history)
        print(f"Updated {TONE_HISTORY_FILE.name}.")
    else:
        print(f"Partial run (--group/--limit used): {TONE_HISTORY_FILE.name} left unchanged. "
              "Run a full --apply (no --group, no --limit) to record tone history.")


if __name__ == "__main__":
    sys.exit(main())
