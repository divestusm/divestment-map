"""Turn an approved 'Suggest a tie' or 'Add a school' issue into a change to the map data.
Reads the issue body from ISSUE_BODY and writes DATA_PATH in place."""
import json, os, re, sys
from datetime import datetime
from zoneinfo import ZoneInfo
from school_names import SAME_NAME, norm, size_key, suggest

CATS = {"mil", "imod", "inst", "money", "fossil", "campus", "tech", "police", "board", "govgrants", "lobbying"}
TIERS = {"documented", "reported", "lead"}
PACIFIC = {"AS", "FM", "GU", "MH", "MP", "PW"}   # these sit outside the usual US coordinates
STATES = PACIFIC | set("AL AK AZ AR CA CO CT DE DC FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY PR VI".split())
CONTROL = {"Public": "public", "Private nonprofit": "private", "Private for-profit": "forprofit"}

def fields(body):
    out, key = {}, None
    for line in body.replace("\r", "").split("\n"):
        m = re.match(r"^### (.+)$", line)
        if m:
            key = m.group(1).strip(); out[key] = []
        elif key:
            out[key].append(line)
    return {k: "\n".join(v).strip() for k, v in out.items() if "\n".join(v).strip() != "_No response_"}

def lc_israel(s):
    """Lowercase israel/israeli/israelis, keeping proper names that use the capital."""
    keep = ("Ner Israel", "Beth Israel")
    for i, k in enumerate(keep):
        s = s.replace(k, "\x00%d\x00" % i)
    s = re.sub(r"\bIsrael(i|is)?\b", lambda m: m.group(0).lower(), s)
    for i, k in enumerate(keep):
        s = s.replace("\x00%d\x00" % i, k)
    return s

def fail(msg, help_text="Fix that in this issue, then remove the `approved` label and add it again."):
    """Stop, leaving a comment for the workflow to post. Never put issue text in it."""
    print("ERROR:", msg)
    if os.environ.get("ERROR_FILE"):
        with open(os.environ["ERROR_FILE"], "w", encoding="utf-8") as fh:
            fh.write("This suggestion couldn't be added: %s\n\n%s\n" % (msg, help_text))
    sys.exit(1)

def no_school(name, data):
    exact = sorted((d for d in data if norm(d["n"]) == norm(name)),
                   key=lambda d: (d["id"] not in SAME_NAME, size_key(d)))
    hits = exact or suggest(name, data)
    missing = "If your school isn't listed, it may not be on the map yet. Add it first with the \"Add a school\" form."
    if not hits:
        fail("No school on the map is close to that ID or name.",
             "Check the spelling or try the full name, then remove the `approved` label and add it again. " + missing)
    d = hits[0]   # only the one most people would mean
    fail("No single school matches that ID or name.",
         "Did you mean %s (%s, %s)? Its School ID is `%s`.\n\n"
         "To use it, edit this issue and put that number under School ID, "
         "then remove the `approved` label and add it again.\n\n"
         "For a different campus or school, use its full name or ID. " % (d["n"], d["c"], d["s"], d["id"]) + missing)

def save(path, data):
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("[\n" + ",\n".join(json.dumps(d, ensure_ascii=False) for d in data) + "\n]\n")

def add_school(f, data, today):
    """A school from the 'Add a school' form. It starts as not yet researched, with no ties."""
    def line(label): return lc_israel(" ".join(f.get(label, "").split()))
    name, city, system = line("School name"), line("City"), line("University system")
    state, ctl = f.get("State", "").strip(), CONTROL.get(f.get("Control", "").strip())
    web, sid = f.get("Website", "").strip(), f.get("NCES ID", "").strip()
    if not name or not city: fail("School name and city are required.")
    if len(name) > 120 or len(city) > 60 or len(system) > 80: fail("School name, city or system is too long.")
    if state not in STATES: fail("Unknown state.")
    if not ctl: fail("Unknown control type.")
    if web and "://" not in web: web = "https://" + web
    if not re.match(r"^https://[^\s<>\"']+\.[^\s<>\"']+$", web): fail("The website must be an https link.")
    m = re.match(r"^\(?\s*(-?\d{1,2}(?:\.\d+)?)\s*,\s*(-?\d{1,3}(?:\.\d+)?)\s*\)?$", f.get("Campus location", "").strip())
    if not m: fail("Campus location should be two numbers, like `38.9869, -76.9426`.")
    lat, lon = round(float(m.group(1)), 4), round(float(m.group(2)), 4)
    if not (-15 <= lat <= 72 and -180 <= lon <= 180 if state in PACIFIC else 17 <= lat <= 72 and -180 <= lon <= -64):
        fail("That location is outside the state's part of the world. Latitude comes first, and longitude usually has a minus sign.")
    if sid and not re.match(r"^\d{6}$", sid): fail("The NCES ID is six digits. Leave it blank if unsure.")
    same = next((d for d in data if d["id"] == sid or (d["s"] == state and norm(d["n"]) == norm(name))), None)
    if same:
        fail("That school is already on the map: %s (%s, %s), School ID `%s`." % (same["n"], same["c"], same["s"], same["id"]),
             "Use \"Suggest a tie\" to add to it.")
    # Without an NCES ID, use a seven-digit number from the issue, which can't clash with a real one.
    sid = sid or "9%06d" % int(os.environ["ISSUE_NUMBER"])
    data.append({"id": sid, "n": name, "c": city, "s": state, "la": lat, "lo": lon, "w": web, "sys": system,
                 "ctl": ctl, "r1": False, "st": "queued", "dod": 0, "dhs": 0, "cc": [], "ties": [],
                 "bb": {"checked": False, "safe": True, "president": "", "src": "", "note": ""},
                 "added": today, "checked": today[:7]})   # "added" puts it on the What's new list
    return name

f = fields(os.environ["ISSUE_BODY"])
path = os.environ.get("DATA_PATH", "schools.json")
data = json.load(open(path, encoding="utf-8"))
today = datetime.now(ZoneInfo("America/New_York")).date().isoformat()

if "Campus location" in f and "Category" not in f:
    name = add_school(f, data, today)
    save(path, data)
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as fh:
            fh.write("kind=school\n")
    print("Added school", name)
    sys.exit(0)

sid, name = f.get("School ID", "").strip(), f.get("School name", "").strip()
rec = None
if sid:
    rec = next((d for d in data if d["id"] == sid), None)
if rec is None and name:
    hits = [d for d in data if norm(d["n"]) == norm(name)]
    rec = hits[0] if len(hits) == 1 else None
if rec is None:
    no_school(name, data)

m = re.search(r"\((\w+)\)\s*$", f.get("Category", ""))
cat = m.group(1) if m else ""
tier = f.get("Evidence level", "").split(" ")[0].lower()
title, detail = lc_israel(f.get("Short title", "").strip()), lc_israel(f.get("Details", "").strip())
if cat not in CATS: fail("Unknown category.")
if tier not in TIERS: fail("Unknown evidence level.")
if not title or not detail: fail("Title and details are required.")
if len(title) > 200 or len(detail) > 2000: fail("Title or details too long.")

src = []
for line in f.get("Source links", "").splitlines():
    line = line.strip()
    if not line: continue
    label, _, url = line.rpartition("|") if "|" in line else ("", "", line)
    url = url.strip(); label = label.strip()
    if not re.match(r"^https://[^\s<>\"']+$", url): fail("Every source must be an https link.")
    src.append({"label": lc_israel(label) or re.sub(r"^https://(www\.)?", "", url).split("/")[0], "url": url})
if not src: fail("At least one source link is required.")

if any(t["title"] == title for t in rec["ties"]):
    fail("This school already has a tie with that title.")
# "added" puts the tie on the map's What's new list.
rec["ties"].append({"cat": cat, "tier": tier, "title": title, "detail": detail, "src": src, "added": today})
rec["checked"] = today[:7]   # the map's "Last checked" date
cc = rec.setdefault("cc", [])
if cat not in cc:
    cc.append(cat)
if cat == "board":
    rec["bb"]["safe"] = False

save(path, data)
print("Added", cat, "tie to", rec["n"])
