"""Check the map's Department of Defense and Homeland Security award totals against USAspending.gov.

Reads schools.json, asks the public USAspending API for FY2021-25 obligations for each school's
matched recipient names, and writes results.csv and results.json into OUT (default award-check/).
It changes nothing on the map. While award-check.json has a "recheck" list, only those schools are
checked, and every recipient the search returns is kept, to show why a total did not match.
"""
import csv, json, os, re, sys, time, urllib.error, urllib.request
from concurrent.futures import ThreadPoolExecutor

API = os.environ.get("API", "https://api.usaspending.gov/api/v2")
OUT = os.environ.get("OUT", "award-check")
PERIOD = [{"start_date": "2020-10-01", "end_date": "2025-09-30"}]
AGENCY = {"dod": "Department of Defense", "dhs": "Department of Homeland Security"}


def post(path, body, tries=5):
    data = json.dumps(body).encode()
    for attempt in range(tries):
        req = urllib.request.Request(API + path, data, {"Content-Type": "application/json", "User-Agent": "award-check"})
        try:
            with urllib.request.urlopen(req, timeout=90) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code not in (429, 500, 502, 503, 504) or attempt == tries - 1:
                raise RuntimeError("%s %s: %s" % (e.code, path, e.read().decode(errors="replace")[:300]))
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            if attempt == tries - 1:
                raise RuntimeError("%s: %s" % (path, e))
        time.sleep(3 * 2 ** attempt)


def category(kind, filters):
    rows, page = [], 1
    while True:
        r = post("/search/spending_by_category/%s/" % kind, {"filters": filters, "limit": 100, "page": page})
        rows += r["results"]
        if not r["page_metadata"].get("hasNext") or page >= 20:
            return rows
        page += 1


def key(name):
    """A recipient name with case, punctuation and a leading or trailing "the" removed; "and" reads as "&"."""
    words = re.sub(r"[^A-Z0-9&]+", " ", name.upper().replace("&", " & ")).split()
    words = ["&" if w == "AND" else w for w in words]
    if words[:1] == ["THE"]:
        words = words[1:]
    if words[-1:] == ["THE"]:
        words = words[:-1]
    return " ".join(words)


def names_for(school):
    """The recipient names the map matched. Notes in brackets are not names."""
    names = [n for n in school.get("rec") or [] if not n.startswith("(")]
    names = [re.sub(r"\s*\((system-wide|includes)[^)]*\)\s*$", "", n, flags=re.I) for n in names]
    if not names:
        names = [re.sub(r"-Main Campus$", "", school["n"])]
    return names


def variants(name):
    """The ways USAspending may write one name: "and" or "&", "A&M" or "A & M"."""
    out = [name, key(name)]
    for v in list(out):
        out += [re.sub(r"\band\b", "&", v, flags=re.I), v.replace("&", "and").replace("AandM", "A and M"),
                v.replace("A & M", "A&M"), v.replace("A&M", "A & M")]
    return list(dict.fromkeys(out))


cache = {}


def recipients(agency, name):
    k = (agency, name)
    if k not in cache:
        rows = category("recipient", {"time_period": PERIOD, "recipient_search_text": [name],
                                      "agencies": [{"type": "awarding", "tier": "toptier", "name": AGENCY[agency]}]})
        cache[k] = rows
    return cache[k]


def branches(recipient_id):
    rows = category("awarding_subagency", {"time_period": PERIOD, "recipient_id": recipient_id,
                                           "agencies": [{"type": "awarding", "tier": "toptier", "name": AGENCY["dod"]}]})
    return {r["name"]: r["amount"] for r in rows}


def same(a, b):
    return abs(a - b) <= max(0.15, 0.02 * abs(a))


def candidates(school):
    """Every recipient each spelling of the school's names returns, with its amounts."""
    names = names_for(school) + [re.sub(r"-Main Campus$", "", school["n"])]
    spellings = list(dict.fromkeys([v for n in names for v in variants(n)] + school.get("search", [])))
    found = {}
    for agency in AGENCY:
        for text in spellings:
            rows = category("recipient", {"time_period": PERIOD, "recipient_search_text": [text],
                                          "agencies": [{"type": "awarding", "tier": "toptier", "name": AGENCY[agency]}]})
            for r in rows[:60]:
                rid = r.get("recipient_id") or (r.get("name"), r.get("code"))
                e = found.setdefault(rid, {"name": r.get("name"), "recipient_id": r.get("recipient_id"), "dod": 0, "dhs": 0, "searched": text})
                e[agency] = round((r.get("amount") or 0) / 1e6, 2)
    rows = sorted(found.values(), key=lambda e: -(e["dod"] + e["dhs"]))
    for e in rows[:12]:  # where each record is registered tells campuses with one name apart
        if e["recipient_id"]:
            e.update(place(e["recipient_id"]))
    return rows


def place(recipient_id):
    try:
        req = urllib.request.Request(API + "/recipient/%s/" % recipient_id, headers={"User-Agent": "award-check"})
        with urllib.request.urlopen(req, timeout=90) as r:
            x = json.load(r)
        loc = x.get("location") or {}
        return {"city": loc.get("city_name"), "in_state": loc.get("state_code"), "uei": x.get("uei")}
    except Exception as e:
        return {"place_error": str(e)[:100]}


def check(school):
    names = names_for(school)
    if school.get("recheck"):  # the school's own name too, and any new name it has taken
        own = [re.sub(r"-Main Campus$", "", school["n"])] + school.get("also", [])
        names = list({key(n): n for n in names + own}.values())
    out = {"id": school["id"], "school": school["n"], "state": school["s"], "names": names,
           "map_dod": school.get("dod") or 0, "map_dhs": school.get("dhs") or 0, "links": [], "error": ""}
    try:
        ids = {}
        for agency in AGENCY:
            total = 0.0
            seen = set()
            for name, text in [(n, t) for n in out["names"] for t in variants(n)]:
                for r in recipients(agency, text):
                    if key(r.get("name") or "") != key(name):
                        continue
                    rid = r.get("recipient_id") or (r.get("name"), r.get("code"))
                    if rid in seen:
                        continue
                    seen.add(rid)
                    total += r.get("amount") or 0
                    if r.get("recipient_id"):
                        ids[r["recipient_id"]] = r["name"]
            out["found_" + agency] = round(total / 1e6, 1)
        out["links"] = [{"name": n, "url": "https://www.usaspending.gov/recipient/%s/latest" % i} for i, n in ids.items()]
        sub = {}
        for i in ids:
            for branch, amount in branches(i).items():
                sub[branch] = sub.get(branch, 0) + amount
        out["found_sub"] = {b: round(v / 1e6, 1) for b, v in sorted(sub.items(), key=lambda x: -x[1])}
        ok = same(out["map_dod"], out["found_dod"]) and same(out["map_dhs"], out["found_dhs"])
        out["status"] = "match" if ok else "differs"
        if school.get("recheck"):
            out["candidates"] = candidates(school)
    except Exception as e:  # one school failing must not lose the rest
        out["status"], out["error"] = "error", str(e)[:300]
    return out


def main():
    schools = [s for s in json.load(open("schools.json", encoding="utf-8"))
               if s.get("st") != "queued" and not s.get("nomatch")]
    if os.path.exists("award-check.json"):
        cfg = json.load(open("award-check.json", encoding="utf-8"))
        again = set(cfg.get("recheck") or [])
        if again:
            schools = [dict(s, recheck=True, also=cfg.get("also", {}).get(s["id"], []),
                            search=cfg.get("search", {}).get(s["id"], [])) for s in schools if s["id"] in again]
    if os.environ.get("LIMIT"):
        schools = schools[:int(os.environ["LIMIT"])]
    # Fail at once, with the reason, if the site cannot be reached or has changed.
    category("recipient", {"time_period": PERIOD, "recipient_search_text": ["Massachusetts Institute of Technology"],
                           "agencies": [{"type": "awarding", "tier": "toptier", "name": AGENCY["dod"]}]})
    print("checking %d schools" % len(schools), flush=True)
    results = []
    with ThreadPoolExecutor(4) as pool:
        for r in pool.map(check, schools):
            results.append(r)
            if len(results) % 100 == 0:
                print(len(results), "done", flush=True)
    os.makedirs(OUT, exist_ok=True)
    with open(os.path.join(OUT, "results.json"), "w", encoding="utf-8") as f:
        json.dump(results, f, ensure_ascii=False, indent=1)
    with open(os.path.join(OUT, "results.csv"), "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["id", "school", "state", "status", "DoD on map ($M)", "DoD found ($M)",
                    "DHS on map ($M)", "DHS found ($M)", "USAspending pages", "error"])
        for r in results:
            w.writerow([r["id"], r["school"], r["state"], r["status"], r["map_dod"], r.get("found_dod", ""),
                        r["map_dhs"], r.get("found_dhs", ""), " ".join(x["url"] for x in r["links"]), r["error"]])
    count = {s: sum(r["status"] == s for r in results) for s in ("match", "differs", "error")}
    line = "%d schools: %d match, %d differ, %d errors" % (len(results), count["match"], count["differs"], count["error"])
    print(line)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as f:
            f.write(line + "\n")
    if count["error"] == len(results):
        sys.exit("every school failed: " + results[0]["error"])


if __name__ == "__main__":
    main()
