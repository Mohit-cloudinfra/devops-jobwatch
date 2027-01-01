"""Probe 4: do plain careers-page companies publish job pages in their sitemap (with lastmod dates)?"""
import csv, re, gzip, random, urllib.request, urllib.error, urllib.parse, concurrent.futures as cf, datetime as dt
UA = "Mozilla/5.0 (compatible; jobwatch/2.2; reads public job listings)"
def get(url, timeout=12):
    try:
        r = urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Encoding": "gzip"}), timeout=timeout)
        raw = r.read(8_000_000)
        if raw[:2] == b'\x1f\x8b': raw = gzip.decompress(raw)
        return r.status, raw.decode('utf-8', 'replace')
    except urllib.error.HTTPError as e: return e.code, ''
    except Exception as e: return 0, ''
JOB = re.compile(r'/(jobs?|careers?|openings?|positions?|vacanc\w*|job-openings?|current-openings?|opportunit\w*)/[^/?#]+', re.I)
def sitemaps(site):
    st, t = get(f"https://{site}/robots.txt")
    maps = re.findall(r'(?im)^\s*sitemap:\s*(\S+)', t) if st == 200 else []
    return maps or [f"https://{site}/sitemap.xml", f"https://{site}/sitemap_index.xml", f"https://{site}/wp-sitemap.xml"]
def entries(xml):
    return re.findall(r'<loc>\s*([^<\s]+)\s*</loc>(?:\s*<lastmod>\s*([^<\s]+))?', xml)
def probe(r):
    site = (r['website'] or urllib.parse.urlsplit(r['ats_endpoint']).netloc).replace('www.', '')
    if not site: return r, None
    seen, jobs, todo = set(), [], sitemaps('www.' + site if not site.startswith('http') else site)[:3]
    n = 0
    while todo and n < 8:
        u = todo.pop(0); n += 1
        if u in seen: continue
        seen.add(u)
        st, t = get(u)
        if st != 200 or '<loc>' not in t: continue
        for loc, lm in entries(t):
            if loc.endswith('.xml') or '.xml?' in loc or 'sitemap' in loc.lower():
                if re.search(r'job|career|opening|position|vacanc|post', loc, re.I) or n < 3: todo.append(loc)
            elif JOB.search(urllib.parse.urlsplit(loc).path):
                jobs.append((loc, lm))
    return r, jobs
rows = list(csv.DictReader(open('companies.csv')))
plain = [r for r in rows if r['ats'] == 'html']
random.seed(9); sample = random.sample(plain, 200)
has, dated, recent = 0, 0, 0
now = dt.datetime.now(dt.timezone.utc)
with cf.ThreadPoolExecutor(24) as ex:
    for r, jobs in ex.map(probe, sample):
        if not jobs: continue
        has += 1
        d = [lm for _, lm in jobs if lm]
        if d: dated += 1
        fresh = [j for j in jobs if j[1] and j[1][:10] >= (now - dt.timedelta(days=14)).strftime('%Y-%m-%d')]
        if fresh: recent += 1
        print(r['category'], r['name'], len(jobs), 'dated' if d else 'undated', 'e.g.', jobs[:2], 'fresh14d:', fresh[:2])
print(f"of 200 plain careers-page companies: {has} list job pages in a sitemap, {dated} with lastmod, {recent} with a job page changed in 14 days")
