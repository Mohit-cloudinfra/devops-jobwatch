# Diagnostic probes (temporary). Round 5.
import json, re, time, urllib.request, urllib.error, urllib.parse, gzip
UA = "Mozilla/5.0 (compatible; jobwatch/2.1; reads public job listings)"
def get(url, data=None):
    h = {"User-Agent": UA, "Accept": "application/json,text/html;q=0.9", "Accept-Encoding": "gzip"}
    body = None
    if data is not None: body = json.dumps(data).encode(); h["Content-Type"] = "application/json"
    try:
        with urllib.request.urlopen(urllib.request.Request(url, data=body, headers=h), timeout=25) as r:
            raw = r.read(3_000_000)
            if raw[:2] == b'\x1f\x8b': raw = gzip.decompress(raw)
            return r.status, raw.decode('utf-8', 'replace')
    except urllib.error.HTTPError as e:
        b = e.read(3000)
        if b[:2] == b'\x1f\x8b': b = gzip.decompress(b)
        return e.code, b.decode('utf-8', 'replace')
    except Exception as e:
        return 0, str(e)
out = []
st, t = get('https://cloudthat.keka.com/careers/api/embedjobs/default/active/0f81f802-65fe-44de-96af-5e42436d1e3c')
try:
    d = json.loads(t); j = dict(d[0]); j['description'] = j.get('description', '')[:60]
    out.append(f'### keka n={len(d)} keys={sorted(j)}\n' + json.dumps(j)[:2500])
except Exception as e:
    out.append(f'### keka {st} {e} {t[:300]}')
for n in ['AstraZeneca', 'Synopsys', 'Lam Research', 'The Hartford', 'H&R Block', 'Hapag-Lloyd', 'Onfido', 'Equiniti']:
    st, t = get('https://autocomplete.clearbit.com/v1/companies/suggest?query=' + urllib.parse.quote(n))
    out.append(f'clearbit {n} -> {st} {t[:200]}'); time.sleep(0.6)
for u in ['https://www.astrazeneca.com', 'https://www.synopsys.com', 'https://careers.synopsys.com/', 'https://careers.astrazeneca.com/']:
    st, t = get(u); out.append(f'site {u} -> {st} len={len(t)} {re.sub(chr(10), " ", t[:150])}')
st, t = get('https://moog.wd5.myworkdayjobs.com/wday/cxs/moog/MOOG_External_Career_Site/jobs',
            data={"appliedFacets": {}, "limit": 20, "offset": 0, "searchText": "devops"})
out.append(f'workday moog -> {st} {t[:400]}')
st, t = get('https://levistraussandco.wd5.myworkdayjobs.com/wday/cxs/levistraussandco/External/jobs',
            data={"appliedFacets": {}, "limit": 20, "offset": 0, "searchText": "cloud"})
out.append(f'workday levis -> {st} {t[:400]}')
open('diag/out.txt', 'w').write('\n'.join(out))
