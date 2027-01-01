"""Probe 5: which job systems do GCC careers pages (plain pages, and no system found) mention?"""
import csv, re, gzip, urllib.request, urllib.error, urllib.parse, concurrent.futures as cf, collections
UA = "Mozilla/5.0 (compatible; jobwatch/2.2; reads public job listings)"
def get(url):
    try:
        r = urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "text/html", "Accept-Encoding": "gzip"}), timeout=12)
        raw = r.read(4_000_000)
        if raw[:2] == b'\x1f\x8b': raw = gzip.decompress(raw)
        return r.status, raw.decode('utf-8', 'replace')
    except urllib.error.HTTPError as e: return e.code, ''
    except Exception: return 0, ''
FP = {k: re.compile(v, re.I) for k, v in {
    'workday': r'myworkdayjobs\.com|myworkdaysite', 'successfactors': r'successfactors|rmkcdn|sapsf', 'eightfold': r'eightfold\.ai',
    'avature': r'avature\.net|/avature', 'taleo': r'taleo\.net', 'icims': r'icims\.com', 'phenom': r'phenompeople',
    'oracle': r'oraclecloud\.com', 'jobvite': r'jobvite\.com', 'smartrecruiters': r'smartrecruiters', 'greenhouse': r'greenhouse\.io',
    'lever': r'lever\.co', 'darwinbox': r'darwinbox', 'beamery': r'beamery', 'brassring': r'brassring|kenexa',
    'cornerstone': r'csod\.com', 'ukg': r'ultipro|ukg\.com|recruiting\.ultipro', 'adp': r'workforcenow\.adp', 'jibe': r'jibeapply|icims.*jibe|/jibe',
    'radancy': r'talentbrew|radancy', 'paradox': r'paradox\.ai', 'gem': r'jobs\.gem\.com', 'teamtailor': r'teamtailor',
    'personio': r'personio', 'bamboohr': r'bamboohr', 'recruitee': r'recruitee', 'keka': r'keka\.com', 'zoho': r'zohorecruit',
    'google_jobs_jsonld': r'"@type"\s*:\s*"JobPosting"'}.items()}
rows = list(csv.DictReader(open('companies.csv')))
gcc = [r for r in rows if r['category'] == 'GCC' and r['ats'] in ('', 'html')]
def look(r):
    u = r['careers_url'] or r['ats_endpoint'] or (f"https://{r['website']}/careers" if r['website'] else '')
    if not u: return r, None
    st, t = get(u)
    return r, [k for k, rx in FP.items() if rx.search(t)] if st == 200 else f"http_{st}"
c, ex_ = collections.Counter(), collections.defaultdict(list)
with cf.ThreadPoolExecutor(24) as ex:
    for r, f in ex.map(look, gcc):
        grp = r['ats'] or 'none'
        if f is None: c[(grp, 'no url')] += 1; continue
        if isinstance(f, str): c[(grp, f)] += 1; continue
        if not f: c[(grp, 'nothing')] += 1
        for k in f:
            c[(grp, k)] += 1
            if len(ex_[k]) < 6: ex_[k].append(r['name'])
print("GCC rows checked:", len(gcc))
for k, v in sorted(c.items(), key=lambda x: -x[1]): print(v, k)
for k, v in ex_.items(): print(k, v)
