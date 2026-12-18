"""Sync certification dates in data/resume.json from a Microsoft Learn transcript.

Reads a shared Microsoft Learn transcript and updates the "issued" and
"expires" months of the certifications and Applied Skills it lists. It only
changes dates: it never adds or removes a certification, and it reports what
it could not match so you can handle that by hand.

Usage:
    python tools/sync_certifications.py <transcript link or share id> [--dry-run]

The share link comes from Microsoft Learn: Profile > Transcript > Share link.
It uses the Python standard library only.
"""

import argparse
import json
import re
import sys
import urllib.request
from pathlib import Path

RESUME = Path(__file__).resolve().parent.parent / "data" / "resume.json"
API = "https://learn.microsoft.com/api/profiles/transcript/share/{}?locale=en-us"
# Only these issuers appear on a Learn transcript. Anything else (MCT,
# other vendors, courses) is left alone and not reported as missing.
LEARN_ISSUERS = {"Microsoft", "GitHub"}
SKIPPED_GROUPS = {"trainer", "professional", "training"}


def share_id(value):
    match = re.search(r"/transcript/([A-Za-z0-9]+)", value)
    if match:
        return match.group(1)
    if re.fullmatch(r"[A-Za-z0-9]+", value):
        return value
    sys.exit(f"Not a transcript link or share id: {value}")


def fetch(sid):
    request = urllib.request.Request(API.format(sid), headers={"User-Agent": "resume-portfolio-sync"})
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.load(response)


def key(name):
    """Normalize a certification name so Learn and resume spellings match.

    "Microsoft Certified: Azure Fundamentals" and "Azure Fundamentals" both
    become "azure fundamentals"; "Microsoft 365 Certified: Fundamentals"
    becomes "365 fundamentals", like "Microsoft 365 Fundamentals".
    """
    text = name.lower()
    text = re.sub(r"^microsoft applied skills:", "", text)
    text = re.sub(r"\b(microsoft|certified)\b", "", text)
    text = re.sub(r"[^a-z0-9]+", " ", text)
    return text.strip()


def month(timestamp):
    return timestamp[:7] if timestamp else None


def transcript_entries(data):
    """Yield (name, issued, expires) for every credential on the transcript."""
    certs = data.get("certificationData") or {}
    for item in (certs.get("activeCertifications") or []) + (certs.get("historicalCertifications") or []):
        yield item["name"], month(item.get("dateEarned")), month(item.get("expiration"))
    applied = data.get("appliedSkillsData") or {}
    for item in applied.get("appliedSkillsCredentials") or []:
        yield item["title"], month(item.get("awardedOn")), None


def plain(value):
    return value.get("en") if isinstance(value, dict) else value


def first_line(text, cert):
    """Return the span of the line that opens this certification's entry."""
    if cert.get("code"):
        pattern = r'^.*"code": ' + re.escape(json.dumps(cert["code"])) + r".*$"
    else:
        pattern = r'^.*"name": ' + re.escape(json.dumps(cert["name"], ensure_ascii=False)) + r".*$"
    matches = list(re.finditer(pattern, text, flags=re.MULTILINE))
    if len(matches) != 1:
        return None
    return matches[0].span()


def set_field(line, field, value, after):
    """Set a "YYYY-MM" field on an entry's line, adding it after `after` if missing."""
    if f'"{field}": ' in line:
        new, count = re.subn(rf'"{field}": "[0-9-]*"', f'"{field}": "{value}"', line)
    else:
        new, count = re.subn(rf'("{after}": "[^"]*")', rf'\1, "{field}": "{value}"', line, count=1)
    if count != 1:
        sys.exit(f'Could not set "{field}" on this line, nothing was written:\n{line.strip()}')
    return new


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("transcript", help="Microsoft Learn transcript share link or share id")
    parser.add_argument("--dry-run", action="store_true", help="show the changes without writing them")
    args = parser.parse_args()

    transcript = {}
    for name, issued, expires in transcript_entries(fetch(share_id(args.transcript))):
        transcript[key(name)] = (name, issued, expires)

    text = RESUME.read_text(encoding="utf-8")
    resume = json.loads(text)
    changes, notes, matched = [], [], set()

    for cert in resume["certifications"]:
        if cert.get("issuer") not in LEARN_ISSUERS or cert.get("group") in SKIPPED_GROUPS:
            continue
        label = cert.get("code") or plain(cert["name"])
        entry = transcript.get(key(plain(cert["name"])))
        if not entry:
            notes.append(f"{label}: not on the transcript, left as is")
            continue
        matched.add(key(plain(cert["name"])))
        _, issued, expires = entry

        span = first_line(text, cert)
        if not span:
            notes.append(f"{label}: could not find its line in resume.json, update it by hand")
            continue
        line = text[span[0]:span[1]]
        new = line
        if issued and cert.get("issued") != issued:
            changes.append(f"{label}: issued {cert.get('issued')} -> {issued}")
            new = set_field(new, "issued", issued, "group")
        if expires and cert.get("expires") != expires:
            changes.append(f"{label}: expires {cert.get('expires')} -> {expires}")
            new = set_field(new, "expires", expires, "issued")
        if not expires and cert.get("expires"):
            notes.append(f"{label}: resume says it expires {cert['expires']}, the transcript shows no expiry")
        if new != line:
            text = text[:span[0]] + new + text[span[1]:]

    for k, (name, _, _) in transcript.items():
        if k not in matched:
            notes.append(f"Not on the resume: {name}")

    print("\n".join(changes) if changes else "All dates already match the transcript.")
    if notes:
        print("\nNotes:")
        print("\n".join(f"  {n}" for n in notes))

    if changes and not args.dry_run:
        json.loads(text)  # never write a file that does not parse
        RESUME.write_text(text, encoding="utf-8", newline="\n")
        print(f"\nUpdated {RESUME.relative_to(Path.cwd()) if RESUME.is_relative_to(Path.cwd()) else RESUME}. Review with git diff.")


if __name__ == "__main__":
    main()
