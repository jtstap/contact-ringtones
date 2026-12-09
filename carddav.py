"""
carddav.py - shared CardDAV + vCard helpers for ringtone_probe.py and
set_group_ringtones.py. Not a script itself.
"""
import getpass
import os
import re
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.parse import urljoin
from xml.sax.saxutils import escape

HERE = Path(__file__).resolve().parent


def load_dotenv(path=HERE / ".env"):
    """Minimal .env loader (KEY=VALUE lines) so no extra package is needed."""
    if not path.exists():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


load_dotenv()

DAV = "{DAV:}"
CARD = "{urn:ietf:params:xml:ns:carddav}"
ALERT_RE = re.compile(r"^(?:[A-Za-z0-9-]+\.)?X-ACTIVITY-ALERT[;:]", re.I)

# contacts.readonly is needed to read group (label) membership via the People
# API; CardDAV on Google does not expose it (confirmed empirically: 0/953
# contacts had a CATEGORIES line). Writes still go through CardDAV only.
GOOGLE_SCOPES = [
    "https://www.googleapis.com/auth/carddav",
    "https://www.googleapis.com/auth/contacts.readonly",
]


# ---------------------------------------------------------------- vCard text
def split_logical(text):
    """Group physical lines into logical vCard lines (keeps folding intact)."""
    groups = []
    for line in re.split(r"\r\n|\n|\r", text):
        if line[:1] in (" ", "\t") and groups:
            groups[-1].append(line)
        elif line:
            groups.append([line])
    return groups


def unfold(group):
    return group[0] + "".join(part[1:] for part in group[1:])


def join_logical(groups):
    return "\r\n".join(line for g in groups for line in g) + "\r\n"


def card_name(text):
    for g in split_logical(text):
        line = unfold(g)
        if re.match(r"^(?:[A-Za-z0-9-]+\.)?FN[;:]", line, re.I):
            return line.split(":", 1)[1].replace("\\,", ",").strip()
    return "(no name)"


def alert_lines(text):
    return [unfold(g) for g in split_logical(text) if ALERT_RE.match(g[0])]


def is_call_alert(line):
    value = line.split(":", 1)[1] if ":" in line else ""
    return "type=call" in value.lower()


def normalize_tone_value(value):
    """Make a snd= value comparable across providers/quoting styles.

    Strips an optional ,vib=... suffix, surrounding quotes, unescapes \\: and
    \\,, and lowercases. Two lines that ring the same tone normalize equal
    even if one has a different vib= or quoting.
    """
    value = value.split("\\,vib=")[0].split(",vib=")[0]
    value = value.strip()
    if value.startswith('"') and value.endswith('"'):
        value = value[1:-1]
    value = value.replace("\\:", ":").replace("\\,", ",")
    return value.strip().lower()


def alert_tone_value(line):
    """Extract the snd= value from a full X-ACTIVITY-ALERT line, normalized."""
    if "snd=" not in line:
        return None
    return normalize_tone_value(line.split("snd=", 1)[1])


def set_call_alert(text, new_line):
    """Replace the ringtone (type=call) line; leave text tones alone."""
    groups = [g for g in split_logical(text)
              if not (ALERT_RE.match(g[0]) and is_call_alert(unfold(g)))]
    for i in range(len(groups) - 1, -1, -1):
        if unfold(groups[i]).strip().upper() == "END:VCARD":
            groups.insert(i, [new_line])
            return join_logical(groups)
    raise ValueError("vCard has no END:VCARD line")


def make_alert_line(tone):
    tone = tone.strip()
    if tone.upper().startswith("X-ACTIVITY-ALERT"):
        return tone
    if ":" not in tone and not tone.startswith("<"):
        tone = "system:" + tone
    return "X-ACTIVITY-ALERT:type=call\\,snd=" + tone


# ------------------------------------------------------------------- CardDAV
def responses(root):
    for resp in root.findall(f"{DAV}response"):
        href = resp.findtext(f"{DAV}href")
        props = {}
        for ps in resp.findall(f"{DAV}propstat"):
            if " 200" not in (ps.findtext(f"{DAV}status") or ""):
                continue
            prop = ps.find(f"{DAV}prop")
            if prop is not None:
                for child in prop:
                    props[child.tag] = child
        yield href, props


class PutConflict(Exception):
    """HTTP 412: the card changed on the server since it was read (If-Match failed)."""

    def __init__(self, status_code, text):
        self.status_code = status_code
        self.text = text
        super().__init__(f"HTTP {status_code} on PUT (etag mismatch)")


class CardDav:
    def __init__(self, session, addressbook_url):
        self.s = session
        self.url = addressbook_url

    def xml(self, method, url, body, depth=None):
        headers = {"Content-Type": "application/xml; charset=utf-8"}
        if depth is not None:
            headers["Depth"] = str(depth)
        r = self.s.request(method, url, data=body.encode("utf-8"), headers=headers)
        if r.status_code not in (200, 207):
            raise SystemExit(f"{method} {url} failed: HTTP {r.status_code}\n{r.text[:800]}")
        return r.url, ET.fromstring(r.content)

    def list_hrefs(self):
        body = ('<?xml version="1.0" encoding="utf-8"?>'
                '<d:propfind xmlns:d="DAV:"><d:prop><d:getetag/><d:resourcetype/>'
                '</d:prop></d:propfind>')
        try:
            url, root = self.xml("PROPFIND", self.url, body, depth=1)
        except SystemExit:
            body = ('<?xml version="1.0" encoding="utf-8"?>'
                    '<d:sync-collection xmlns:d="DAV:"><d:sync-token/>'
                    '<d:sync-level>1</d:sync-level><d:prop><d:getetag/></d:prop>'
                    '</d:sync-collection>')
            url, root = self.xml("REPORT", self.url, body, depth=0)
        hrefs = []
        for href, props in responses(root):
            if urljoin(url, href).rstrip("/") == self.url.rstrip("/"):
                continue
            rt = props.get(f"{DAV}resourcetype")
            if rt is not None and rt.find(f"{DAV}collection") is not None:
                continue
            hrefs.append(href)
        return url, hrefs

    def cards(self):
        base, hrefs = self.list_hrefs()
        for i in range(0, len(hrefs), 50):
            body = ('<?xml version="1.0" encoding="utf-8"?>'
                    '<c:addressbook-multiget xmlns:d="DAV:" '
                    'xmlns:c="urn:ietf:params:xml:ns:carddav">'
                    '<d:prop><d:getetag/><c:address-data/></d:prop>'
                    + "".join(f"<d:href>{escape(h)}</d:href>" for h in hrefs[i:i + 50])
                    + "</c:addressbook-multiget>")
            url, root = self.xml("REPORT", self.url, body)
            for href, props in responses(root):
                data = props.get(f"{CARD}address-data")
                if data is None or not data.text:
                    continue
                etag = props.get(f"{DAV}getetag")
                yield {"href": urljoin(url, href),
                       "etag": etag.text if etag is not None else None,
                       "text": data.text}

    def get(self, href):
        r = self.s.get(href)
        r.raise_for_status()
        return r.text

    def put(self, href, text, etag):
        """Write a card back with If-Match. Raises instead of exiting so a
        bulk caller can catch PutConflict (412) and skip+report one contact
        without aborting the whole run."""
        if not etag:
            raise ValueError("refusing to write without an ETag (no If-Match safety)")
        headers = {"Content-Type": "text/vcard; charset=utf-8", "If-Match": etag}
        r = self.s.put(href, data=text.encode("utf-8"), headers=headers)
        if r.status_code == 412:
            raise PutConflict(r.status_code, r.text[:800])
        if r.status_code not in (200, 201, 204):
            raise SystemExit(f"PUT failed: HTTP {r.status_code}\n{r.text[:800]}")

    def create(self, text, uid=None):
        """Create a brand-new contact. Returns its href. Uses If-None-Match so
        it refuses to overwrite a resource that already exists at that name."""
        import uuid as uuidlib
        if uid is None:
            uid = uuidlib.uuid4().hex
        href = urljoin(self.url, f"{uid}.vcf")
        headers = {"Content-Type": "text/vcard; charset=utf-8", "If-None-Match": "*"}
        r = self.s.put(href, data=text.encode("utf-8"), headers=headers)
        if r.status_code not in (200, 201, 204):
            raise SystemExit(f"Create failed: HTTP {r.status_code}\n{r.text[:800]}")
        return href


def google_client(return_creds=False):
    from google.auth.transport.requests import AuthorizedSession, Request
    from google.oauth2.credentials import Credentials
    from google_auth_oauthlib.flow import InstalledAppFlow

    token = HERE / "token_google.json"
    creds = Credentials.from_authorized_user_file(str(token), GOOGLE_SCOPES) if token.exists() else None
    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            secret = HERE / "client_secret.json"
            if not secret.exists():
                raise SystemExit(f"Missing {secret} (see setup notes at the top of this file).")
            creds = InstalledAppFlow.from_client_secrets_file(str(secret), GOOGLE_SCOPES).run_local_server(port=0)
        token.write_text(creds.to_json())
    email = os.environ.get("GOOGLE_EMAIL") or input("Google account e-mail: ").strip()
    url = f"https://www.googleapis.com/carddav/v1/principals/{email}/lists/default/"
    dav = CardDav(AuthorizedSession(creds), url)
    return (dav, creds) if return_creds else dav


def icloud_client():
    import requests

    user = os.environ.get("ICLOUD_USER") or input("Apple ID e-mail: ").strip()
    pw = os.environ.get("ICLOUD_APP_PASSWORD") or getpass.getpass("App-specific password: ")
    s = requests.Session()
    s.auth = (user, pw)
    s.headers["User-Agent"] = "ringtone-probe/1.0"
    dav = CardDav(s, "https://contacts.icloud.com/")

    def prop(url, inner, tag):
        body = ('<?xml version="1.0" encoding="utf-8"?><d:propfind xmlns:d="DAV:" '
                f'xmlns:c="urn:ietf:params:xml:ns:carddav"><d:prop>{inner}</d:prop></d:propfind>')
        final, root = dav.xml("PROPFIND", url, body, depth=0)
        for _, props in responses(root):
            el = props.get(tag)
            if el is not None and el.findtext(f"{DAV}href"):
                return urljoin(final, el.findtext(f"{DAV}href"))
        raise SystemExit(f"Could not find {tag} at {url}")

    principal = prop(dav.url, "<d:current-user-principal/>", f"{DAV}current-user-principal")
    home = prop(principal, "<c:addressbook-home-set/>", f"{CARD}addressbook-home-set")
    body = ('<?xml version="1.0" encoding="utf-8"?><d:propfind xmlns:d="DAV:">'
            '<d:prop><d:resourcetype/><d:displayname/></d:prop></d:propfind>')
    final, root = dav.xml("PROPFIND", home, body, depth=1)
    books = [urljoin(final, href) for href, props in responses(root)
             if props.get(f"{DAV}resourcetype") is not None
             and props[f"{DAV}resourcetype"].find(f"{CARD}addressbook") is not None]
    if not books:
        raise SystemExit("No iCloud address book found. Is iCloud Contacts switched on?")
    dav.url = books[0]
    return dav
