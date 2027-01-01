"""Probe 2: Workday pacing, Keka/Zoho shells, RMK scan of SuccessFactors + html companies, iCIMS links, job-page JSON-LD."""
import csv, json, re, sys, time, urllib.request, urllib.error, urllib.parse, gzip, random, concurrent.futures as cf
UA = "Mozilla/5.0 (compatible; jobwatch/2.1; reads public job listings)"
def req(url, data=None, accept="application/json", timeout=15, extra=None):
    h = {"User-Agent": UA, "Accept": accept, "Accept-Encoding": "gzip"}
    if extra: h.update(extra)
    body = None
    if data is not None: body = json.dumps(data).encode(); h["Content-Type"] = "application/json"
    try:
        r = urllib.request.urlopen(urllib.request.Request(url, data=body, headers=h), timeout=timeout)
        raw = r.read(3_000_000)
        if raw[:2] == b'\x1f\x8b': raw = gzip.decompress(raw)
        return r.status, raw.decode('utf-8', 'replace'), r.geturl()
    except urllib.error.HTTPError as e:
        return e.code, '', url
    except Exception as e:
        return 0, f"{type(e).__name__}", url
rows = list(csv.DictReader(open('companies.csv')))
by = lambda a: [r for r in rows if r['ats'] == a]
OR = "devops OR sre OR \"site reliability\" OR kubernetes OR \"platform engineer\" OR \"cloud engineer\" OR linux OR infrastructure"
print("==== WORKDAY pacing (one OR query per tenant)")
wd = by('workday'); random.seed(7); random.shuffle(wd)
for gap, n in ((3, 20), (6, 15), (10, 10)):
    c = {}; t0 = time.time()
    for r in wd[:n]:
        st, t, u = req(r['ats_endpoint'], data={"appliedFacets": {}, "limit": 20, "offset": 0, "searchText": OR})
        c[st] = c.get(st, 0) + 1
        if st == 200 and gap == 3 and c[200] <= 3:
            d = json.loads(t); print('  ', r['name'], d.get('total'), [(j['title'], j.get('locationsText'), j.get('postedOn')) for j in d['jobPostings'][:5]])
        time.sleep(gap)
    wd = wd[n:]
    print(f"gap {gap}s: {c}  ({round(time.time()-t0)}s)")
print("==== KEKA")
for name in ['iBase-t', 'Awfis', 'Ripik.AI']:
    r = [x for x in rows if x['name'] == name][0]
    base = r['ats_endpoint'].split('/careers')[0]
    st, t, u = req(base + '/careers/', accept='text/html')
    ids = re.findall(r'/ats/documents/([0-9a-f-]{36})/', t)
    if ids:
        st2, t2, _ = req(f"{base}/careers/api/embedjobs/default/active/{ids[0]}")
        print(name, 'orglogo uuid ->', st2, t2[:200])
    else:
        print(name, 'no uuid; scripts:', re.findall(r'<script[^>]*src="([^"]+)"', t)[:8], re.findall(r'api[^"\'\s]{0,80}', t)[:8])
        for path in ['/careers/api/embedjobs/default/active', '/careers/api/jobs/active', '/careers/api/embedjobs/active']:
            st2, t2, _ = req(base + path); print('   ', path, st2, t2[:150])
print("==== ZOHO new shell")
r = [x for x in rows if x['name'] == 'Soroco'][0]
st, t, u = req(r['ats_endpoint'], accept='text/html')
print(t[:2600])
base = r['ats_endpoint'].split('/jobs/')[0]
for path in ['/recruit/v2/public/Job_Openings?pagename=Careers&source=CareerSite', '/jobs/Careers?format=json',
             '/recruit/Portal.na?digest=&iframe=false', '/careers/api/jobs', '/recruit/v2/public/Job_Openings']:
    st2, t2, _ = req(base + path)
    print(path, st2, t2[:300].replace('\n', ' '))
print("==== RMK scan (SuccessFactors + html careers pages)")
cands = []
for r in by('successfactors'):
    if r['careers_url']:
        p = urllib.parse.urlsplit(r['careers_url']); cands.append((r, f"{p.scheme}://{p.netloc}"))
def rmk(c):
    r, base = c
    st, t, u = req(base + "/search/?q=devops&sortColumn=referencedate&sortDirection=desc", accept='text/html')
    n = len(re.findall(r'jobTitle-link', t)) if st == 200 else -1
    return r, base, st, n
found = []
with cf.ThreadPoolExecutor(12) as ex:
    for r, base, st, n in ex.map(rmk, cands):
        if n > 0 or (st == 200 and 'rmkcdn' in ''): found.append((r['company_id'], r['name'], base, n))
print('SF with RMK search:', len(found), 'of', len(cands))
print('RMK_SF=' + json.dumps([(f[0], f[2]) for f in found]))
html_rows = [r for r in by('html') if r['category'] in ('GCC', 'product')]
def is_rmk(r):
    st, t, u = req(r['ats_endpoint'], accept='text/html')
    if st == 200 and ('rmkcdn' in t or 'jobTitle-link' in t or 'sf-rmk' in t.lower()):
        p = urllib.parse.urlsplit(u); return r, f"{p.scheme}://{p.netloc}"
    return r, None
rh = []
with cf.ThreadPoolExecutor(16) as ex:
    for r, base in ex.map(is_rmk, html_rows):
        if base: rh.append((r['company_id'], base))
print('html GCC/product pages that are RMK:', len(rh), 'of', len(html_rows))
print('RMK_HTML=' + json.dumps(rh))
print("==== ICIMS: real tenant links on careers pages")
for r in by('icims'):
    if not r['careers_url']: print(r['name'], 'no careers_url'); continue
    st, t, u = req(r['careers_url'], accept='text/html')
    hosts = sorted(set(re.findall(r'https?://([a-z0-9.-]+\.icims\.com)', t)))
    other = sorted(set(re.findall(r'(myworkdayjobs\.com|greenhouse\.io|lever\.co|successfactors|phenompeople|talentbrew|avature|eightfold)', t)))
    print(r['name'], st, hosts[:4], other)
print("==== job pages: JSON-LD?")
for u in ['https://alpha-grep.com/career-opportunity/?jid=7266949002', 'https://www.bitcot.com/job-openings/junior-devops-engineer/',
          'https://teknikoz.com/jobs/senior-devops-engineer-4712', 'https://kalgisoft.com/jobs/devops-engineers-this-ones-for-you/',
          'https://syllogisticsai.com/jobs/system-administrator/', 'https://careers.leegality.com/jobs/Careers/10926000064375041/DevOps-Engineer-ConsentIn-?source=CareerSite',
          'https://payu.in/PayU/job/Bengaluru-Data-Platform-Engineer/3752980/', 'https://altir.io/careers/network-and-computer-systems-admin',
          'https://www.careers.ford.com/en/job/chennai/cloud-devops-engineer-security-platforms/48560/105272662288',
          'https://careers.synopsys.com/job/bengaluru/senior-devops-engineer/44408/105241286016']:
    st, t, fu = req(u, accept='text/html')
    blocks = re.findall(r'<script[^>]+application/ld\+json[^>]*>(.*?)</script>', t, re.S | re.I)
    info = []
    for b in blocks:
        try: d = json.loads(b)
        except Exception: continue
        for it in (d if isinstance(d, list) else d.get('@graph', [d]) if isinstance(d, dict) else []):
            if isinstance(it, dict) and it.get('@type') == 'JobPosting':
                info.append((it.get('datePosted'), it.get('validThrough'), json.dumps(it.get('jobLocation'))[:120]))
    dm = re.findall(r'(?:posted|date)[^<]{0,30}?(\d{1,2}[ /-][A-Za-z]{3,9}[ /-]\d{4}|[A-Za-z]{3,9} \d{1,2}, \d{4}|\d{4}-\d{2}-\d{2})', t, re.I)[:3]
    print(st, u[:70], 'jsonld:', info[:2], 'dates:', dm)
