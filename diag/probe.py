"""Probe 3: look for public job boards (Keka, Zoho Recruit, Workable, Freshteam, Recruitee, Breezy,
BambooHR, Personio) under likely names of companies that have no job system found yet."""
import csv, json, re, time, urllib.request, urllib.error, gzip, random, concurrent.futures as cf, html as H
UA = "Mozilla/5.0 (compatible; jobwatch/2.2; reads public job listings)"
def req(url, accept="application/json", timeout=10):
    h = {"User-Agent": UA, "Accept": accept, "Accept-Encoding": "gzip"}
    try:
        r = urllib.request.urlopen(urllib.request.Request(url, headers=h), timeout=timeout)
        raw = r.read(2_000_000)
        if raw[:2] == b'\x1f\x8b': raw = gzip.decompress(raw)
        return r.status, raw.decode('utf-8', 'replace'), r.geturl()
    except urllib.error.HTTPError as e:
        return e.code, '', url
    except Exception as e:
        return 0, type(e).__name__, url
rows = list(csv.DictReader(open('companies.csv')))
STOP = r'\b(private|pvt|limited|ltd|inc|llc|llp|corp|corporation|co|company|india|technologies|technology|solutions|software|systems|services|labs?|tech|infotech|global|group|the)\b'
def norm(n): return re.sub(r'[^a-z0-9]', '', re.sub(STOP, '', (n or '').lower()))
def slugs(name):
    base = re.sub(r'\(.*?\)', '', name)
    words = re.findall(r'[a-z0-9]+', base.lower())
    out = [norm(base), ''.join(words), '-'.join(words)]
    return [s for s in dict.fromkeys(out) if 2 < len(s) < 40]
def named(txt, name):
    n = norm(name)
    return bool(n) and n in norm(H.unescape(re.sub(r'<[^>]+>', ' ', txt[:80000])))
def probe(r):
    hits = []
    for s in slugs(r['name']):
        st, t, u = req(f"https://{s}.keka.com/careers/", accept='text/html')
        if st == 200 and 'keka' in t.lower() and f"{s}.keka.com" in u: hits.append(('keka', s, named(t, r['name'])))
        for dom in ('in', 'com'):
            st, t, u = req(f"https://{s}.zohorecruit.{dom}/jobs/Careers", accept='text/html')
            if st == 200 and 'does not exist' not in t and 'zohorecruit' in u: hits.append(('zoho.' + dom, s, named(t, r['name'])))
        st, t, u = req(f"https://apply.workable.com/api/v1/widget/accounts/{s}")
        if st == 200:
            try: nm = json.loads(t).get('name', '')
            except Exception: nm = ''
            hits.append(('workable', s, bool(nm) and norm(nm) == norm(r['name'])))
        st, t, u = req(f"https://{s}.freshteam.com/hire/widgets/jobs.json")
        if st == 200 and '"jobs"' in t: hits.append(('freshteam', s, 'india' in t.lower()))
        st, t, u = req(f"https://{s}.recruitee.com/api/offers/")
        if st == 200 and '"offers"' in t: hits.append(('recruitee', s, norm(r['name']) in norm(t[:8000])))
        st, t, u = req(f"https://{s}.breezy.hr/json")
        if st == 200 and t.startswith('['): hits.append(('breezy', s, norm(r['name']) in norm(t[:8000])))
        st, t, u = req(f"https://{s}.bamboohr.com/careers/list")
        if st == 200 and '"result"' in t: hits.append(('bamboohr', s, 'india' in t.lower()))
        st, t, u = req(f"https://{s}.jobs.personio.de/xml", accept='application/xml')
        if st == 200 and '<position' in t: hits.append(('personio', s, 'india' in t.lower() or 'bangalore' in t.lower()))
    return r, hits
none = [r for r in rows if not r['ats']]
plain = [r for r in rows if r['ats'] == 'html']
random.seed(5)
sample = (random.sample([r for r in none if r['category'] == 'GCC'], 120) +
          random.sample([r for r in none if r['category'] != 'GCC'], 220) + random.sample(plain, 120))
tally = {}
with cf.ThreadPoolExecutor(24) as ex:
    for r, hits in ex.map(probe, sample):
        grp = ('none-GCC' if r['category'] == 'GCC' else 'none-other') if not r['ats'] else 'html'
        for h in hits:
            k = (grp, h[0], bool(h[2])); tally[k] = tally.get(k, 0) + 1
        if hits: print(grp, r['category'], r['name'], hits)
print("sample sizes: none-GCC 120, none-other 220, html 120")
print("TALLY (group, system, verified):", sorted(tally.items(), key=lambda x: -x[1]))
