#!/usr/bin/env python3
"""Open every source link in schools.json once and list the ones that fail."""
import collections, concurrent.futures, json, os, re, socket, urllib.error, urllib.parse, urllib.request

HEADERS = {
    'User-Agent': 'Mozilla/5.0 (compatible; link-checker)',
    'Accept': 'text/html,application/xhtml+xml,application/pdf,*/*',
    'Accept-Language': 'en-US,en;q=0.9',
}


def links():
    """Map each URL to the schools that cite it."""
    found = collections.defaultdict(set)
    with open('schools.json', encoding='utf-8') as f:
        for d in json.load(f):
            name = '%s (%s)' % (d['n'], d['id'])
            for t in d['ties']:
                for s in t['src']:
                    found[s['url']].add(name)
            board = d.get('bb') or {}
            for key in ('src', 'wiki'):
                if str(board.get(key) or '').startswith('http'):
                    found[board[key]].add(name)
    return found


def check(url):
    """Return (url, group, detail). Groups: ok, dead, check, blocked."""
    quoted = urllib.parse.quote(url, safe=":/?&=%#+,;@!$'()*[]~-._")
    try:
        with urllib.request.urlopen(urllib.request.Request(quoted, headers=HEADERS), timeout=30) as r:
            head = r.read(60000)
            title = re.search(rb'<title[^>]*>(.*?)</title>', head, re.S | re.I)
            title = title.group(1).decode('utf-8', 'replace').strip() if title else ''
            if re.search(r'page (was )?not found|\b404\b|page (does not|doesn.t) exist', title, re.I):
                return url, 'dead', 'page says not found'
            was, now = urllib.parse.urlparse(url), urllib.parse.urlparse(r.geturl())
            if was.path.strip('/') and not now.path.strip('/') and not now.query:
                return url, 'check', 'now goes to the home page'
            return url, 'ok', ''
    except urllib.error.HTTPError as e:
        if e.code in (404, 410):
            return url, 'dead', str(e.code)
        return url, 'blocked', str(e.code)
    except Exception as e:  # one bad link must not stop the run
        reason = getattr(e, 'reason', e)
        if isinstance(reason, socket.gaierror):
            return url, 'dead', 'site name not found'
        return url, 'blocked', str(reason)[:120]


def main():
    found = links()
    with concurrent.futures.ThreadPoolExecutor(32) as pool:
        results = sorted(pool.map(check, found))
    count = collections.Counter(group for _, group, _ in results)
    os.makedirs('link-check', exist_ok=True)
    with open('link-check/report.json', 'w', encoding='utf-8') as f:
        json.dump([{'url': u, 'result': g, 'detail': x, 'schools': sorted(found[u])}
                   for u, g, x in results if g != 'ok'], f, indent=1, ensure_ascii=False)
    lines = ['# Link check', '',
             '%d links: %d opened, %d dead, %d to look at, %d refused the checker (they may work in a browser).'
             % (len(results), count['ok'], count['dead'], count['check'], count['blocked']), '']
    for group, heading in (('dead', 'Dead'), ('check', 'To look at')):
        lines += ['## ' + heading, '']
        lines += ['- %s (%s): %s' % (u, x, '; '.join(sorted(found[u])[:3])) for u, g, x in results if g == group]
        lines.append('')
    with open('link-check/summary.md', 'w', encoding='utf-8') as f:
        f.write('\n'.join(lines))
    print(lines[2])


if __name__ == '__main__':
    main()
