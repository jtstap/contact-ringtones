# contact-ringtones

**Set a ringtone per contact *group*, in bulk, on an iPhone — instead of
opening every single contact and doing it by hand.**

If you've ever wanted "everyone in my ICE/Family group gets this ringtone,
everyone in Friends gets that one" and discovered that iOS flatly does not
offer this — no group-ringtone setting, no Shortcuts action, nothing in the
Contacts API — you're not alone; this has been asked for since the earliest
iPhones. This repo is a working workaround, built in the open, for people
with this exact problem.

## The problem, and why there's no "normal" fix

- iOS Contacts has no "set ringtone for this group" option — ringtone is a
  per-contact field, set one at a time, in Edit → Ringtone.
- Shortcuts has no "set ringtone" action.
- Apple's public Contacts framework (and CNContact) doesn't expose the
  ringtone field at all — apps, including Shortcuts, simply can't read or
  write it through supported means.
- So the only way in is through the *data layer* underneath Contacts: the
  vCards your contacts are actually stored as, wherever they sync from.

## How it actually works, underneath iOS

Every contact on your iPhone is a **vCard** (the standard contact file
format), and iOS secretly stores the custom ringtone as a non-standard
property in that vCard:

```
X-ACTIVITY-ALERT:type=call\,snd=system\:Breaking\,vib=Alert
```

- `type=call` is the **ringtone** (a `type=text` line is the *text tone* —
  leave those alone).
- `snd=` is the tone identifier. For a **built-in** tone this is predictable
  (`system:<Name>`, e.g. `system:Breaking`); for a **custom** `.m4r` tone
  added via GarageBand or the Apple Devices app, it's an opaque ID that is
  *not* the tone's display name — don't guess it, copy it from a contact
  whose tone you set by hand (this project does exactly that, via
  "reference contacts").
- `vib=` is the vibration pattern; this project never touches it.

This line normally never leaves your phone through any UI — but if your
contacts sync over **CardDAV** (the open, standard contact-sync protocol:
Apple's own iCloud uses it, and so do Google, Fastmail, Nextcloud/ownCloud,
SOGo, Radicale, and most self-hosted or privacy-focused contact servers),
it's just another line in the vCard your phone uploads and downloads. Read
it, change it, write it back with the right HTTP headers, and the iPhone
picks up the new ringtone the next time it syncs — no jailbreak, no private
API, no app installed on the phone.

That's the whole trick. Everything else in this repo is the plumbing to do
that safely and in bulk: find the right contacts, back up before touching
anything, avoid clobbering a change made elsewhere, and know which of your
groups a contact belongs to.

## What's generic here, and what's Google-specific

This matters if your contacts **aren't** in Google — read this before
assuming you need to rewrite everything.

**Generic (works against any standard CardDAV server):**
- `carddav.py` — the CardDAV client: discovery (`PROPFIND` for
  `current-user-principal` → `addressbook-home-set` → the addressbook
  itself), listing/reading cards (`REPORT` multiget), and safe writes (`PUT`
  with `If-Match` on the ETag, so a card changed elsewhere is never silently
  overwritten).
- `ringtone_probe.py` — reads/writes the `X-ACTIVITY-ALERT` line on one
  contact at a time. Already works against **both** Google and iCloud with
  no code changes, just different credentials — see `google_client()` vs
  `icloud_client()` in `carddav.py` for the two patterns (OAuth vs. Basic
  Auth + app-specific password). A third provider typically only needs a
  third `_client()` function following the iCloud pattern: a base URL plus
  HTTP Basic Auth (username + app-specific/API password), if your provider
  supports that — CardDAV discovery handles the rest.
- `set_group_ringtones.py`'s core logic — backups, dry-run/apply, tone
  history, the 4-way classification (set/update/unchanged/skip) — is also
  provider-agnostic.

**Google-specific (the one piece you'd need to replace):**
- *How group membership is found.* Google's CardDAV does **not** expose
  contact labels/groups at all — this was verified empirically (scanned all
  of one real account's contacts: 0 had a `CATEGORIES` line). So this
  project additionally calls Google's **People API** just to answer "which
  group is this contact in?" That's the only non-standard, Google-only
  piece — it's isolated to `GROUPS_CONFIG` and the `fetch_group_*`/
  `build_key_to_groups` functions in `set_group_ringtones.py`.
- *How contacts are matched between the two APIs.* Since Google's People
  API and its own CardDAV use completely unrelated contact IDs (also
  verified empirically — checked directly, not assumed), contacts are
  matched by normalized phone number / e-mail instead. This is a
  Google-API-pairing quirk, not something every provider needs.

### Using this with Outlook, iCloud directly, Nextcloud, Fastmail, etc.

1. **Check whether your provider's CardDAV already tells you the group.**
   Point `ringtone_probe.py` at your account (write an `_client()` function
   for it, à la `icloud_client()`) and run `find "SomeLabeledContact" --full`.
   Look for a `CATEGORIES:` line. **iCloud, Nextcloud/ownCloud, SOGo,
   Radicale, and Fastmail all typically expose group membership this way**
   — if yours does too, you don't need any extra API at all: just parse
   `CATEGORIES` instead of calling Google's People API, and the rest of
   `set_group_ringtones.py` barely changes.
2. **If it doesn't** (or your provider has no open CardDAV access at all —
   this is common for Outlook.com/Microsoft 365 consumer accounts, which
   mainly expose contacts through Microsoft Graph/EWS, not CardDAV), you'll
   need whatever API or export your provider does offer for group
   membership, and to adapt the matching step accordingly. If your Outlook
   contacts are *also* synced into iCloud or a Google account on the same
   iPhone (very common), the simplest path may just be to point this
   project at that synced copy instead.
3. Either way, the ringtone read/write/backup/dry-run core doesn't change.

## Current status

Built and tested end-to-end against a real **Google Contacts** account —
contacts stay in Google, no migration needed. A full iCloud-native bulk path
(for people whose contacts live in iCloud) was designed but not built; the
single-contact probe (`ringtone_probe.py`) does already work against iCloud
today.

This is a personal project, shared as-is and extended as I use it. Issues,
forks, and adaptations for other providers are welcome.

## Requirements

- Python 3.10+ and `pip`.
- Contacts in a Google account, with the groups you want ringtones for
  already set up as **Labels** in Google Contacts (contacts.google.com →
  sidebar). A group can be one of Google's built-in categories (Family,
  Friends, Coworkers, Starred) or a label you create yourself.
- A free Google Cloud project with the **Google Contacts CardDAV API** and
  **People API** enabled, and an OAuth "Desktop app" client.
- An iPhone with those contacts synced, to set each group's reference
  ringtone by hand and to check the result.

## Setup

1. Clone or download this repo, then in the project folder:
   ```powershell
   py -m venv .venv
   .\.venv\Scripts\Activate.ps1
   pip install -r requirements.txt
   ```
   (`py` is the Windows Python launcher; use `python3`/`venv` the usual way on
   macOS/Linux — nothing else here is Windows-specific.)

2. **Google Cloud Console** (console.cloud.google.com):
   - Create a project.
   - APIs & Services → Library → enable **Google Contacts CardDAV API** and
     **People API**.
   - APIs & Services → OAuth consent screen → External, Testing mode, add
     your own Google address as a test user.
   - Credentials → Create Credentials → OAuth client ID → **Desktop app** →
     download the JSON → save it as `client_secret.json` in this folder.

3. Copy `.env.example` → `.env` and fill in `GOOGLE_EMAIL` (and the iCloud
   fields too, if you also want to use `ringtone_probe.py` against iCloud).
   `.env` and `client_secret.json` are both gitignored — never commit them.

4. For each group you want a ringtone for, create one throwaway **reference
   contact** in that Google account, named `zz Ringtone <Group>` (e.g.
   `zz Ringtone Family`), and give it a **built-in** ringtone by hand on the
   iPhone (Contacts → Edit → Ringtone). The script copies whichever ringtone
   that contact has — it never guesses an identifier.

## Configure your own groups

Copy `groups_config.example.py` to `groups_config.py` and edit it for your
own groups. This file is **gitignored on purpose** — your real group names
never end up committed or in git history, even if this repo stays private:

```python
GROUPS_CONFIG = [
    # display name, priority (1 = wins), how to find the Google label, reference contact
    ("Family",  1, {"resourceName": "contactGroups/family"}, "zz Ringtone Family"),
    ("VIP",     2, {"name": "vip"},                           "zz Ringtone VIP"),
    ("Friends", 3, {"resourceName": "contactGroups/friends"}, "zz Ringtone Friends"),
]
```
`set_group_ringtones.py` refuses to run without `groups_config.py` present.

- Use `{"resourceName": "contactGroups/<slug>"}` for one of Google's built-in
  groups — the fixed internal slugs are `family`, `friends`, `starred`,
  `coworkers` (their *display* name can be anything, in any language — e.g.
  "Family" shows as "Gezin" in a Dutch-language account, but the slug stays
  the same).
- Use `{"name": "<your label>"}` (case-insensitive) for a label you created
  yourself.
- **Priority**: the lowest number wins when one contact is in more than one
  group.

## Usage

**Dry run** (the default — read-only, writes nothing):
```powershell
python set_group_ringtones.py
```
Prints per-group counts (`set` / `update` / `unchanged` / `skip`) to the
console, and writes a detailed CSV to `reports/` (gitignored — it has contact
names, for your own review, never committed).

**Pilot run** on a couple of contacts first:
```powershell
python set_group_ringtones.py --apply --group Family --limit 2
```

**Full run**, once the pilot and a dry-run review both look right:
```powershell
python set_group_ringtones.py --apply
```

**Re-run any time** — contacts that already have the right tone are left
alone (`unchanged`), so it's always safe to run again, e.g. after adding
someone new to a group, or after a separate contact-deduplication pass (since
matching is by phone/e-mail, not contact ID, a dedupe/merge elsewhere doesn't
break anything — just rerun afterward to catch anything the merge reset).

**Lower-level tool** (`ringtone_probe.py`) for inspecting or changing one
contact directly, on Google or iCloud:
```powershell
python ringtone_probe.py google find "Some Name" --full
python ringtone_probe.py google set "Some Name" --tone system:Bulletin
python ringtone_probe.py google set "Some Name" --copy-from "Some Other Contact"
```

## Safety

- **Dry-run by default** — nothing is written unless you pass `--apply`.
- **Every write is backed up first**, to `backups/` (gitignored), and uses
  the contact's current `ETag` with `If-Match`, so a contact edited elsewhere
  in the meantime is skipped and reported, never silently overwritten.
- **Never deletes** contacts or groups, on Google or anywhere else.
- A contact that already has a ringtone which **isn't** one of the managed
  group tones is left alone and reported (`skip`) — you presumably set that
  one by hand on purpose.
- Changing a group's sound later: re-assign its reference contact to a
  different built-in tone by hand, then rerun `--apply` for real (no
  `--group`/`--limit`) — this also records the change in `group_tones.json`,
  so existing members of that group get updated instead of silently skipped
  on the next run.

## How matching works

Google's CardDAV and People API use completely unrelated contact IDs (this
was checked directly, not assumed), so contacts are matched between the two
by **normalized phone number / e-mail**, not by ID. This is best-effort:
review the dry-run CSV before applying, especially the first time. Two side
effects worth knowing:
- A real person with **multiple old/duplicate contact entries** sharing the
  same phone or e-mail gets the ringtone set on *all* of them — intentional,
  so an incoming call rings right regardless of which duplicate iOS matches.
- Your own "me" contact, if it shares a phone/e-mail with one of your groups,
  gets the group's ringtone too (harmless — you never call yourself).

## FAQ

**Will this survive an iOS update?** `X-ACTIVITY-ALERT` is undocumented and
could change or disappear in a future iOS release — it's been stable for
years, but there's no guarantee. If the ringtone stops syncing after an
update, that's Apple, not this script.

**Does this need a jailbreak, an app on my phone, or a private API?** No —
it only reads and writes ordinary vCard data through the same standard
CardDAV sync your contacts already use.

**Will this work on Android?** No — the ringtone field itself
(`X-ACTIVITY-ALERT`) is an iOS/Apple convention; Android contacts and
ringtones work completely differently.

**What if my provider isn't Google or iCloud?** See "Using this with
Outlook, iCloud directly, Nextcloud, Fastmail, etc." above.

## Files

- `carddav.py` — shared CardDAV/vCard read-write helpers (provider-agnostic).
- `ringtone_probe.py` — single-contact inspect/set tool, Google or iCloud.
- `set_group_ringtones.py` — the bulk script (Google-specific group lookup,
  generic everything else — see above).
- `groups_config.example.py` — template for `groups_config.py`, which you
  create yourself (gitignored — your real group names never get committed).
- `test_set_group_ringtones.py` — offline unit tests (`python -m unittest
  test_set_group_ringtones -v`), no network or credentials needed.
- `.env.example` — copy to `.env` and fill in yourself; never commit `.env`.
- `group_tones.json` — created automatically on first `--apply`; gitignored,
  since its keys are your real group names.

## License

MIT — see `LICENSE`. Use it, fork it, adapt it to your own contacts
provider. A mention or link back to this repo is appreciated if it helped
you, but it isn't required.
