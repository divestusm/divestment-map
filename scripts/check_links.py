#!/usr/bin/env python3
"""Open every source link in schools.json once.

Lists the links that fail, and the ties whose pages may not back them: no page names
the school, or the pages share almost none of the names in the tie.
"""
import collections, concurrent.futures, html, json, os, re, socket, urllib.error, urllib.parse, urllib.request

HEADERS = {
    'User-Agent': 'Mozilla/5.0 (compatible; link-checker)',
    'Accept': 'text/html,application/xhtml+xml,application/pdf,*/*',
    'Accept-Language': 'en-US,en;q=0.9',
}

# Words too common to show that a page is about a particular claim.
COMMON = set("""university college school trustee trustees board regent regents president chancellor
member chair director former retired current united states national american state system campus
institute department office program center the this that with from their january february march april
may june july august september october november december general company corporation inc its also
officer chief executive vice senior lists listed roster page says according report""".split())


def words(s):
    return ' '.join(re.sub(r'[^a-z0-9]+', ' ', s.lower().replace("'", '').replace('\u2019', '')).split())


def page_text(body, kind):
    """Plain words of an HTML or text page, or None for anything else (PDFs, images)."""
    if body[:5] == b'%PDF-' or not ('html' in kind or 'text' in kind):
        return None
    s = body.decode('utf-8', 'replace')
    s = re.sub(r'(?is)<(script|style)\b.*?</\1>', ' ', s)
    s = words(html.unescape(re.sub(r'<[^>]+>', ' ', s)))
    return ' %s ' % s if len(s) > 400 else None  # too short to judge (error page, script-only page)


def site(url):
    return '.'.join(urllib.parse.urlparse(url if '//' in url else '//' + url).netloc.lower().split('.')[-2:])


def names_school(text, d):
    """True when the page holds every distinctive word of the school's or its system's name."""
    for name in (d['n'], d['n'].split('-')[0], d.get('sys') or ''):
        core = [w for w in words(re.sub(r'\(.*?\)', '', name)).split() if w not in COMMON and w not in ('of', 'at', 'and')]
        if core and all(' %s ' % w in text for w in core):
            return True
    return False


def doubts(schools, pages):
    """Ties whose readable sources may not back them."""
    out = {}
    for d in schools:
        own = {site(d.get('w') or ''), site((d.get('bb') or {}).get('src') or '')} - {''}
        for t in d['ties']:
            urls = [s['url'] for s in t['src']]
            texts = [pages.get(u) for u in urls]
            if t['tier'] not in ('documented', 'reported') or not urls or None in texts:
                continue  # judge only ties where every source could be read
            both = ' '.join(texts)
            reasons = []
            if not any(site(u) in own for u in urls) and not any(names_school(x, d) for x in texts):
                reasons.append('no source page names the school')
            skip = set(words(d['n']).split()) | COMMON
            terms = {w for n in re.findall(r"\b[A-Z][A-Za-z'\u2019\-]{3,}\b", t['title'] + ' ' + t['detail'])
                     for w in words(n).split() if len(w) > 3 and w not in skip}
            if len(terms) >= 3 and sum(' %s ' % w in both for w in terms) < 0.3 * len(terms):
                reasons.append('sources share few of the names in the tie')
            if reasons:
                row = out.setdefault((t['title'], tuple(urls), tuple(reasons)),
                                     {'title': t['title'], 'urls': urls, 'reasons': reasons, 'schools': []})
                name = '%s (%s)' % (d['n'], d['id'])
                if name not in row['schools']:
                    row['schools'].append(name)
    return list(out.values())


def links(schools):
    """Map each URL to the schools that cite it."""
    found = collections.defaultdict(set)
    for d in schools:
            name = '%s (%s)' % (d['n'], d['id'])
            for t in d['ties']:
                for s in t['src']:
                    if 'no longer opens' not in s['label']:  # already marked on the map
                        found[s['url']].add(name)
            board = d.get('bb') or {}
            for key in ('src', 'wiki'):
                if key == 'src' and 'no longer opens' in str(board.get('label') or ''):
                    continue
                if str(board.get(key) or '').startswith('http'):
                    found[board[key]].add(name)
    return found


def refuses_robots(url):
    """U.S. military and DHS sites answer automated requests with a 403 or a false 404."""
    host = urllib.parse.urlparse(url).netloc.lower()
    return host.endswith('.mil') or host == 'dhs.gov' or host.endswith('.dhs.gov')


def check(url):
    """Return (url, group, detail, text). Groups: ok, dead, check, blocked."""
    quoted = urllib.parse.quote(url, safe=":/?&=%#+,;@!$'()*[]~-._")
    try:
        with urllib.request.urlopen(urllib.request.Request(quoted, headers=HEADERS), timeout=30) as r:
            head = r.read(2000000)
            text = page_text(head, r.headers.get('Content-Type') or '')
            title = re.search(rb'<title[^>]*>(.*?)</title>', head, re.S | re.I)
            title = title.group(1).decode('utf-8', 'replace').strip() if title else ''
            if re.search(r'page (was )?not found|\b404\b|page (does not|doesn.t) exist', title, re.I):
                return url, 'blocked' if refuses_robots(url) else 'dead', 'page says not found', None
            was, now = urllib.parse.urlparse(url), urllib.parse.urlparse(r.geturl())
            if was.path.strip('/') and not now.path.strip('/') and not now.query:
                return url, 'check', 'now goes to the home page', None
            return url, 'ok', '', text
    except urllib.error.HTTPError as e:
        if e.code in (404, 410) and not refuses_robots(url):
            return url, 'dead', str(e.code), None
        return url, 'blocked', str(e.code), None
    except Exception as e:  # one bad link must not stop the run
        reason = getattr(e, 'reason', e)
        if isinstance(reason, socket.gaierror):
            # The runner's lookup fails for some live sites, so this is not proof of a dead page.
            return url, 'blocked', 'site name not found', None
        return url, 'blocked', str(reason)[:120], None


def main():
    with open('schools.json', encoding='utf-8') as f:
        schools = json.load(f)
    found = links(schools)
    with concurrent.futures.ThreadPoolExecutor(32) as pool:
        checked = sorted(pool.map(check, found), key=lambda r: r[0])
    pages = {u: text for u, _, _, text in checked}
    results = [r[:3] for r in checked]
    unsure = doubts(schools, pages)
    count = collections.Counter(group for _, group, _ in results)
    os.makedirs('link-check', exist_ok=True)
    with open('link-check/report.json', 'w', encoding='utf-8') as f:
        json.dump({'links': [{'url': u, 'result': g, 'detail': x, 'schools': sorted(found[u])}
                             for u, g, x in results if g != 'ok'],
                   'claims': unsure}, f, indent=1, ensure_ascii=False)
    lines = ['# Link check', '',
             '%d links: %d opened, %d dead, %d to look at, %d refused the checker (they may work in a browser).'
             % (len(results), count['ok'], count['dead'], count['check'], count['blocked']), '']
    for group, heading in (('dead', 'Dead'), ('check', 'To look at')):
        lines += ['## ' + heading, '']
        lines += ['- %s (%s): %s' % (u, x, '; '.join(sorted(found[u])[:3])) for u, g, x in results if g == group]
        lines.append('')
    lines += ['## Ties to read against their source (%d)' % len(unsure), '',
              'Found by word matching, so some are fine. Pages that could not be read are not judged.', '']
    lines += ['- %s: %s [%s] %s' % ('; '.join(r['schools'][:3]), r['title'], ', '.join(r['reasons']), ' '.join(r['urls']))
              for r in unsure]
    with open('link-check/summary.md', 'w', encoding='utf-8') as f:
        f.write('\n'.join(lines))
    print(lines[2])


if __name__ == '__main__':
    main()
