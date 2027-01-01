"""Probe 6: are the boards found by name real? Title, job count, India jobs."""
import csv, re, sys, collections
sys.path.insert(0, '.')
import jobwatch as jw
http = jw.Http(0.3)
rows = [r for r in csv.DictReader(open('companies.csv')) if r['detect_status'] == 'probe_verified' and r['detected_at'] >= '2027-01-01']
import concurrent.futures as cf
def look(r):
    st, txt = http.get(r['ats_endpoint'], accept='text/html', tries=1)
    m = re.search(r'<title[^>]*>(.*?)</title>', txt or '', re.I | re.S)
    jobs = jw.fetcher_for(r['ats'])(http, r['ats_endpoint'])
    india = sum(1 for j in jobs or [] if jw.INDIA_RE.search(j.get('location') or ''))
    return r, (m.group(1).strip()[:70] if m else ''), (None if jobs is None else len(jobs)), india
c = collections.Counter()
with cf.ThreadPoolExecutor(16) as ex:
    for r, title, n, india in ex.map(look, rows):
        c[(r['ats'], 'none' if n is None else 'empty' if n == 0 else 'india' if india else 'jobs-no-india')] += 1
        print(f"{r['category']:8} {r['ats']:9} jobs={n} india={india} | {r['name'][:30]} | {title}")
print(sorted(c.items()))
