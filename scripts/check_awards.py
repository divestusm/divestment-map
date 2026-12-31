"""Check the map's Department of Defense and Homeland Security award totals against USAspending.gov.

Reads schools.json, asks the public USAspending API for FY2021-25 obligations for each school's
matched recipient names, and writes results.csv and results.json into OUT (default award-check/).
It changes nothing on the map. While award-check.json has a "recheck" list, only those schools are
checked, and every recipient the search returns is kept, to show why a total did not match. With
"wide" set instead, it looks for records under other names that contain each school's name. With
"ties" set, it finds the awards behind map entries that only link the USAspending home page.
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


SMALL = {"THE", "OF", "AT", "IN", "AND", "&", "MAIN", "CAMPUS"}


def core(name):
    """The name without the campus suffix USAspending rarely uses ("-Main Campus", "-Daytona Beach")."""
    name = re.sub(r"(-Main Campus| Campus Immersion)$", "", name)
    head, dash, _ = name.rpartition("-")
    return head if dash and re.search(r"University|College|Institute|School", head) else name


def words(name):
    return set(key(name).split()) - SMALL


def wide(school, claimed_ids, owners, shared):
    """Records under other names: they contain the school's name and no school on the map claims them."""
    out = {"id": school["id"], "school": school["n"], "city": school.get("c"), "state": school["s"],
           "map_dod": school.get("dod") or 0, "map_dhs": school.get("dhs") or 0, "extra": [], "error": ""}
    try:
        also = school.get("also", [])
        names = [school["n"], core(school["n"])] + also
        dashed = re.sub(r"(-Main Campus| Main Campus| Campus)$", "", school["n"])
        if "-" in dashed:  # "University of California-Riverside" is filed with a comma, a space or "at"
            names += [dashed.replace("-", ", "), dashed.replace("-", " at "), dashed.replace("-", " ")]
        else:
            names.append(dashed)
        texts = []
        for n in names:
            texts += variants(n)
            if re.search(r"\bSt\.? ", n):
                texts.append(re.sub(r"\bSt\.? ", "Saint ", n))
            if "Saint " in n:
                texts.append(n.replace("Saint ", "St. "))
        need = [words(n) for n in texts]
        if core(school["n"]) in shared:  # several campuses: the campus has to be named
            need = [words(school["n"])] + [words(v) for a in also for v in variants(a)]
        found = {}
        for agency in AGENCY:
            for text in dict.fromkeys(t.upper() for t in texts):
                for r in recipients(agency, text):
                    rid, name = r.get("recipient_id"), r.get("name") or ""
                    if not rid or rid in claimed_ids:
                        continue
                    # a never-matched school may share its filing name with a sister campus; the city tells them apart
                    if not school.get("nomatch") and owners.get(key(name), set()) - {school["id"]}:
                        continue
                    if not any(w <= words(name) for w in need if w):
                        continue
                    e = found.setdefault(rid, {"name": name, "recipient_id": rid, "dod": 0, "dhs": 0})
                    e[agency] = round((r.get("amount") or 0) / 1e6, 2)
        rows = sorted((e for e in found.values() if e["dod"] >= 0.05 or e["dhs"] >= 0.05),
                      key=lambda e: -(e["dod"] + e["dhs"]))[:12]
        for e in rows:
            e.update(place(e["recipient_id"]))
            if e["dod"] and e.get("in_state") == school["s"]:  # by record is the fuller figure
                e["sub"] = {b: round(v / 1e6, 2) for b, v in branches(e["recipient_id"]).items()}
        out["extra"] = rows
    except Exception as e:  # one school failing must not lose the rest
        out["error"] = str(e)[:300]
    return out


def run_wide(schools):
    ledger = json.load(open("award-check.json", encoding="utf-8"))["schools"]
    claimed_ids = {link[1] for e in ledger.values() for link in e.get("l", [])}
    owners, cores = {}, {}
    for s in schools:
        for n in [s["n"]] + (s.get("rec") or []):
            owners.setdefault(key(n), set()).add(s["id"])
        cores[core(s["n"])] = cores.get(core(s["n"]), 0) + 1
    shared = {c for c, n in cores.items() if n > 1}
    results = []
    with ThreadPoolExecutor(5) as pool:
        for r in pool.map(lambda s: wide(s, claimed_ids, owners, shared), schools):
            results.append(r)
            if len(results) % 100 == 0:
                print(len(results), "done", flush=True)
    os.makedirs(OUT, exist_ok=True)
    with open(os.path.join(OUT, "results.json"), "w", encoding="utf-8") as f:
        json.dump(results, f, ensure_ascii=False, indent=1)
    line = "%d schools: %d have records under other names, %d errors" % (
        len(results), sum(bool(r["extra"]) for r in results), sum(bool(r["error"]) for r in results))
    print(line)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as f:
            f.write(line + "\n")
    if all(r["error"] for r in results):
        sys.exit("every school failed: " + results[0]["error"])


TIE = re.compile(r"(.*?) awards?(?:\(s\))? (?:totaling|of) \$[\d.]+[KMB] \(FY21-25(?:, \d+ awards)?, USAspending(?:, via (.*?))?\)")
CODES = (["A", "B", "C", "D"], ["02", "03", "04", "05"], ["IDV_A", "IDV_B", "IDV_B_A", "IDV_B_B", "IDV_B_C", "IDV_C", "IDV_D", "IDV_E"])


def awards(name, level, agency):
    """Every FY21-25 award one agency made to recipients matching a name."""
    out = []
    for codes in CODES:
        for page in range(1, 6):
            r = post("/search/spending_by_award/", {"filters": {
                "award_type_codes": codes, "time_period": PERIOD, "recipient_search_text": [name],
                "agencies": [{"type": "awarding", "tier": level, "name": agency}]},
                "fields": ["Award ID", "Recipient Name", "Award Amount", "Description", "generated_internal_id"],
                "sort": "Award Amount" if codes[0][0] != "I" else "Award ID", "order": "desc", "limit": 100, "page": page})
            out += r["results"]
            if not r["page_metadata"].get("hasNext"):
                break
    return out


def squash(text):
    return re.sub(r"[^A-Z0-9]+", "", (text or "").upper())


def plain(text):
    """An award description without the funding codes some start with, squashed."""
    return squash(re.sub(r"TAS::.*?::TAS", " ", text or ""))


def by_description(detail, level, agency):
    """Awards whose description starts the way the entry does, whoever received them."""
    text = re.sub(r"\s*(\.\.\.|\u2026)\s*$", "", detail).strip()
    phrase = text if len(text) <= 60 else text[:60].rsplit(" ", 1)[0]
    if len(phrase) < 12:
        return []
    out = []
    for codes in CODES:
        r = post("/search/spending_by_award/", {"filters": {
            "award_type_codes": codes, "time_period": PERIOD, "keywords": [phrase],
            "agencies": [{"type": "awarding", "tier": level, "name": agency}]},
            "fields": ["Award ID", "Recipient Name", "Award Amount", "Description", "generated_internal_id"],
            "sort": "Award Amount" if codes[0][0] != "I" else "Award ID", "order": "desc", "limit": 100, "page": 1})
        out += [a for a in r["results"] if squash(text)[:60] in plain(a.get("Description"))]
    return out


def tie_check(item):
    """One map entry that only links the USAspending home page: find the awards behind it."""
    school, tie = item
    m = TIE.match(tie["title"])
    out = {"id": school["id"], "school": school["n"], "title": tie["title"], "awards": [], "agency_total": 0, "error": ""}
    try:
        agency, via = m.group(1), m.group(2)
        level = "toptier" if agency in AGENCY.values() else "subtier"
        if via:  # spell out SUNY and CUNY, and try the school's own names too
            full = via.replace("SUNY", "the State University of New York").replace("CUNY", "the City University of New York")
            names = [via, full] + names_for(school)
        else:
            names = names_for(school)
        found = {}
        for name in names:
            for text in variants(name)[:4]:
                for a in awards(text.upper(), level, agency):
                    if key(a.get("Recipient Name") or "") in {key(n) for n in names}:
                        found[a.get("generated_internal_id")] = a
        if not found and level == "subtier":  # list the school's other Defense awards, to review by hand
            for text in [t.upper() for n in names for t in variants(n)[:4]]:
                for a in awards(text, "toptier", AGENCY["dod"]):
                    if key(a.get("Recipient Name") or "") in {key(n) for n in names}:
                        out.setdefault("other_dod", {})[a.get("generated_internal_id")] = a
        rows = sorted(found.values(), key=lambda a: -(a.get("Award Amount") or 0))
        start = squash(tie["detail"].rstrip(". "))[:40]
        hits = [a for a in rows if start and start[:25] in plain(a.get("Description"))]
        if not hits:  # the recipient may be filed under another name: look the description up
            hits = by_description(tie["detail"], level, agency)[:10]
        keep = {a.get("generated_internal_id"): a for a in hits + rows[:100]}.values()
        out["agency_total"], out["agency_count"] = round(sum(a.get("Award Amount") or 0 for a in rows) / 1e6, 3), len(rows)
        out["awards"] = [{"amount": a.get("Award Amount"), "id": a.get("Award ID"), "recipient": a.get("Recipient Name"),
                          "description": (a.get("Description") or "")[:200], "described": a in hits,
                          "url": "https://www.usaspending.gov/award/%s" % a.get("generated_internal_id")} for a in keep]
    except Exception as e:
        out["error"] = str(e)[:300]
    return out


def run_ties(schools):
    items = [(s, t) for s in schools for t in s.get("ties", []) if t.get("unchecked") and TIE.match(t["title"])
             and all(x["url"] == "https://www.usaspending.gov/" for x in t.get("src", []))]
    print("checking %d award entries" % len(items), flush=True)
    with ThreadPoolExecutor(5) as pool:
        results = list(pool.map(tie_check, items))
    os.makedirs(OUT, exist_ok=True)
    with open(os.path.join(OUT, "results.json"), "w", encoding="utf-8") as f:
        json.dump(results, f, ensure_ascii=False, indent=1)
    line = "%d entries: %d with a matching award, %d errors" % (
        len(results), sum(any(a["described"] for a in r["awards"]) for r in results), sum(bool(r["error"]) for r in results))
    print(line)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as f:
            f.write(line + "\n")
    if results and all(r["error"] for r in results):
        sys.exit("every entry failed: " + results[0]["error"])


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
    everyone = [s for s in json.load(open("schools.json", encoding="utf-8")) if s.get("st") != "queued"]
    schools = [s for s in everyone if not s.get("nomatch")]
    wanted_wide = False
    if os.path.exists("award-check.json"):
        cfg = json.load(open("award-check.json", encoding="utf-8"))
        if cfg.get("ties"):
            return run_ties(everyone)
        wanted_wide = bool(cfg.get("wide"))
        again = set(cfg.get("recheck") or [])
        if again:
            if wanted_wide:  # a listed school is searched even if it was never matched
                schools = everyone
            schools = [dict(s, recheck=True, also=cfg.get("also", {}).get(s["id"], []),
                            search=cfg.get("search", {}).get(s["id"], [])) for s in schools if s["id"] in again]
    if os.environ.get("LIMIT"):
        schools = schools[:int(os.environ["LIMIT"])]
    # Fail at once, with the reason, if the site cannot be reached or has changed.
    category("recipient", {"time_period": PERIOD, "recipient_search_text": ["Massachusetts Institute of Technology"],
                           "agencies": [{"type": "awarding", "tier": "toptier", "name": AGENCY["dod"]}]})
    print("checking %d schools" % len(schools), flush=True)
    if wanted_wide:
        return run_wide(schools)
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
