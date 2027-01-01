"""One-off probe run on a GitHub runner. Prints what Workday, iCIMS, SuccessFactors, Keka and Zoho return."""
import csv, json, re, sys, time, urllib.request, urllib.error, urllib.parse, ssl, socket, gzip, random
UA = "Mozilla/5.0 (compatible; jobwatch/2.1; reads public job listings)"
def req(url, data=None, accept="application/json", timeout=20, extra=None):
    h = {"User-Agent": UA, "Accept": accept, "Accept-Encoding": "gzip"}
    if extra: h.update(extra)
    body = None
    if data is not None: body = json.dumps(data).encode(); h["Content-Type"] = "application/json"
    t = time.time()
    try:
        r = urllib.request.urlopen(urllib.request.Request(url, data=body, headers=h), timeout=timeout)
        raw = r.read(3_000_000)
        if raw[:2] == b'\x1f\x8b': raw = gzip.decompress(raw)
        return r.status, raw.decode('utf-8', 'replace'), dict(r.headers), r.geturl(), round(time.time()-t, 2)
    except urllib.error.HTTPError as e:
        return e.code, (e.read()[:300] or b'').decode('utf-8', 'replace'), dict(e.headers or {}), url, round(time.time()-t, 2)
    except Exception as e:
        return 0, f"{type(e).__name__}: {getattr(e, 'reason', e)}", {}, url, round(time.time()-t, 2)

rows = list(csv.DictReader(open('companies.csv')))
by = lambda a: [r for r in rows if r['ats'] == a]
print("==== WORKDAY")
wd = by('workday')
random.seed(1); sample = random.sample(wd, 16)
for i, r in enumerate(sample):
    st, t, h, u, el = req(r['ats_endpoint'], data={"appliedFacets": {}, "limit": 20, "offset": 0, "searchText": "devops"})
    tot = json.loads(t).get('total') if st == 200 else ''
    print(f"{r['name'][:25]:25} {st} {el}s total={tot} ra={h.get('Retry-After')} srv={h.get('Server')} {t[:80] if st!=200 else ''}")
    time.sleep(2)
print("-- burst to one tenant")
ep = sample[0]['ats_endpoint']
for q in ['devops', 'kubernetes', 'devops kubernetes', 'devops OR kubernetes', 'site reliability', 'cloud', 'sre']:
    st, t, h, u, el = req(ep, data={"appliedFacets": {}, "limit": 20, "offset": 0, "searchText": q})
    print(q, st, el, json.loads(t).get('total') if st == 200 else t[:100], h.get('Retry-After'))
print("-- facets on citi")
citi = [r for r in wd if r['name'] == 'Citi']
if citi:
    st, t, h, u, el = req(citi[0]['ats_endpoint'], data={"appliedFacets": {}, "limit": 5, "offset": 0, "searchText": "devops"})
    print(st, el)
    if st == 200:
        d = json.loads(t)
        for f in d.get('facets', []):
            print('facet', f.get('facetParameter'), [(v.get('descriptor'), v.get('id'), v.get('count')) for v in (f.get('values') or [])[:6]])
            for v in f.get('values') or []:
                if 'values' in v: print('   sub', v.get('facetParameter'), [(x.get('descriptor'), x.get('id')) for x in v['values'] if 'ndia' in (x.get('descriptor') or '')][:5])
        print([ (j['title'], j.get('locationsText'), j.get('postedOn')) for j in d['jobPostings']])
print("-- 30 rapid requests across tenants, 0.35 s gap")
c = {}
for r in (wd * 2)[:30]:
    st, *_ = req(r['ats_endpoint'], data={"appliedFacets": {}, "limit": 20, "offset": 0, "searchText": "devops"})
    c[st] = c.get(st, 0) + 1; time.sleep(0.35)
print(c)

print("==== ICIMS")
for r in by('icims')[:10]:
    st, t, h, u, el = req(r['ats_endpoint'], accept="text/html")
    print(r['name'][:20], st, el, u[:90], t[:150].replace('\n', ' ') if st != 200 else len(t))
    host = urllib.parse.urlsplit(r['ats_endpoint']).netloc
    try: print('   dns', socket.gethostbyname(host))
    except Exception as e: print('   dns fail', e)
    if st == 200:
        links = re.findall(r'href="([^"]*/jobs/\d+/[^"]*)"', t)
        print('   job links', len(links), links[:3])

print("==== SUCCESSFACTORS")
for r in by('successfactors')[:25]:
    cu = r['careers_url']
    if not cu: continue
    p = urllib.parse.urlsplit(cu)
    base = f"{p.scheme}://{p.netloc}"
    st, t, h, u, el = req(base + "/search/?q=devops&locationsearch=India", accept="text/html")
    n = len(re.findall(r'class="jobTitle-link', t)) if st == 200 else ''
    rmk = ('rmk' in t.lower() or 'jobTitle-link' in t) if st == 200 else ''
    print(f"{r['name'][:22]:22} {st} {el}s {u[:70]} rmk={rmk} jobs={n}")
    if st == 200 and n:
        m = re.search(r'<a[^>]+class="jobTitle-link[^"]*"[^>]*href="([^"]+)"[^>]*>(.*?)</a>', t, re.S)
        print('    e.g.', m.groups() if m else '')
        dates = re.findall(r'class="jobDate[^"]*"[^>]*>\s*([^<]+)', t)[:3]
        print('    dates', dates)

print("==== KEKA no_data")
for name in ['iBase-t', 'Awfis', 'HealthAsyst', 'Infilect', 'Ripik.AI', 'MiHup']:
    r = [x for x in rows if x['name'] == name]
    if not r: continue
    base = r[0]['ats_endpoint'].split('/careers')[0]
    st, t, h, u, el = req(base + '/careers/', accept='text/html')
    ids = re.findall(r'[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}', t)
    print(name, st, u, len(t), 'uuids', ids[:4])
    i = t.find(ids[0]) if ids else -1
    if i >= 0: print('   ctx', t[max(0, i-120):i+60].replace('\n', ' '))
    else: print('   head', t[:300].replace('\n', ' '))

print("==== ZOHO no_data")
for name in ['Soroco', 'GroMo', 'Increff', 'Inshorts']:
    r = [x for x in rows if x['name'] == name]
    if not r: continue
    st, t, h, u, el = req(r[0]['ats_endpoint'], accept='text/html')
    print(name, st, u, len(t), 'jobs input' if 'id="jobs"' in t else 'no jobs input', t[:200].replace('\n', ' ') if st != 200 else '')
