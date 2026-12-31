"""Keeps the Coast Guard notices of the past year, so the app's reading rules can be tried on every one of them and a notice that
came and went during the week can still be reviewed on Sunday.

    python tools/kept/keep.py out/notices.json kept/past-notices.json

Reads the file the notices job has just made and adds what is new to the kept file, or takes the newer wording of a notice it
already has. When there is no kept file yet it starts from seed.json: the notices of September 2 to December 29, 2026.

Only the fields the app reads are kept, as published: without the names, phone numbers and email addresses of people (without_people
in tools/notices/collect.py). As a second check, a notice that still holds a phone number or an email address, or a word that may be a
name (check maybe_name), is kept without its words and marked left_out, so it comes up on the review list. NWS alerts are not kept: the app
asks NWS itself."""
import json, pathlib, re, sys
from datetime import date, timedelta

KEEP_DAYS = 400
FIELDS = ("id", "kind", "number", "title", "type", "place", "area", "text", "aids", "issued", "starts", "ends", "message_ends", "no_entry", "checks", "time_confirmed", "points", "url", "bounds", "daily")
CONTACT = re.compile(r"\S@\S|\(?\b\d{3}\)?[-. ]{1,2}\d{3}[-. ]\d{4}\b")


def facts(n):
    k = {f: n.get(f) for f in FIELDS if f in n or f not in ("bounds", "daily")}
    if "maybe_name" in (n.get("checks") or []) or CONTACT.search(json.dumps(k, ensure_ascii=False).replace(str(k["url"]), "")):
        k.update(text="", title=k["type"], place="", aids=[], left_out=True)
    return k


def keep(kept, published, today):
    """The kept list with what the published file adds: {id: notice} in, sorted list out."""
    day, oldest = today.isoformat(), (today - timedelta(days=KEEP_DAYS)).isoformat()
    for n in published["notices"]:
        if not n["id"].startswith(("bnm:", "fr:")):
            continue
        old = kept.get(n["id"], {})
        kept[n["id"]] = {**facts(n), "first_seen": old.get("first_seen", day), "last_seen": day}
    return sorted((n for n in kept.values() if n["last_seen"] >= oldest), key=lambda n: (n["first_seen"], n["id"]))


def main(published, store):
    path = pathlib.Path(store)
    old = path if path.exists() else pathlib.Path(__file__).with_name("seed.json")
    kept = {n["id"]: n for n in json.loads(old.read_text())["notices"]}
    if not kept:
        raise SystemExit("The kept file is empty, so nothing was written.")
    new = keep(kept, json.loads(pathlib.Path(published).read_text()), date.today())
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"kept": date.today().isoformat(), "notices": new}, ensure_ascii=False, indent=1) + "\n")
    print(f"{len(new)} notices kept, {sum(n['first_seen'] == date.today().isoformat() for n in new)} new today")


if __name__ == "__main__":
    main(*sys.argv[1:3])
