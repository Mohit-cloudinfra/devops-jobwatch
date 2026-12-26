# Diagnostic probes run on GitHub Actions (temporary; not part of the pipeline).
import json, re, urllib.request, urllib.error, urllib.parse, gzip
UA = "Mozilla/5.0 (compatible; jobwatch/2.0; reads public job listings)"

def get(url, data=None, accept="application/json,text/html;q=0.9,*/*;q=0.8", headers=None):
    h = {"User-Agent": UA, "Accept": accept, "Accept-Encoding": "gzip"}
    if headers: h.update(headers)
    body = None
    if data is not None:
        body = json.dumps(data).encode(); h["Content-Type"] = "application/json"
    try:
        req = urllib.request.Request(url, data=body, headers=h)
        with urllib.request.urlopen(req, timeout=20) as r:
            raw = r.read(3_000_000)
            if r.headers.get("Content-Encoding") == "gzip": raw = gzip.decompress(raw)
            return r.status, r.geturl(), raw.decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        try: t = e.read(2000).decode('utf-8', 'replace')
        except Exception: t = ''
        return e.code, url, t
    except Exception as e:
        return 0, url, type(e).__name__ + ': ' + str(e)[:200]

out = []
def show(label, url, n=600, **kw):
    st, final, txt = get(url, **kw)
    out.append(f"\n### {label}\nGET {url}\n-> {st} final={final} len={len(txt)}\n{txt[:n]}")
    return st, final, txt

q = urllib.parse.quote

# Darwinbox: page + discover API paths from JS bundles
for t in ['clevertap', 'bigbasket', 'unacademy']:
    st, final, txt = show(f'darwinbox page {t}', f'https://{t}.darwinbox.in/ms/candidate/careers', 300)
    for p in ['/ms/candidatev2/main/careers/allJobs', '/ms/candidateapi/job?page=1&limit=10',
              '/ms/candidate/careers/jobs', '/']:
        show(f'darwinbox {t} {p}', f'https://{t}.darwinbox.in{p}', 300)
    if st == 200:
        js = re.findall(r'src="([^"]+\.js)"', txt)
        out.append('scripts: ' + ' '.join(js[:20]))
        for s in js[:8]:
            u = urllib.parse.urljoin(final, s)
            s2, f2, j = get(u)
            paths = sorted(set(re.findall(r'["\'](/?(?:ms/)?candidate[a-z0-9]*/[A-Za-z0-9_/\-]{3,80})["\']', j)))
            out.append(f'  {u} -> {s2} len={len(j)} paths={paths[:80]}')

# Keka
for t in ['cloudthat', 'minfy', 'oneture']:
    show(f'keka page {t}', f'https://{t}.keka.com/careers/', 300)
    show(f'keka api {t}', f'https://{t}.keka.com/careers/api/organization/alljobs', 800)

# Zoho Recruit
for t in ['geeksforgeeks', 'cloudifyops']:
    st, f, txt = show(f'zoho page {t}', f'https://{t}.zohorecruit.in/jobs/Careers', 200)
    out.append('  zoho ids: ' + repr(re.findall(r'(?:id|name)="([A-Za-z_]*[Jj]ob[A-Za-z_]*)"', txt)[:20]))
    i = txt.find('Job_Opening_Name')
    out.append('  zoho Job_Opening_Name ctx: ' + (txt[max(0, i - 300):i + 600] if i >= 0 else 'none'))

# Freshteam
show('freshteam widget', 'https://nxtwave.freshteam.com/hire/widgets/jobs.json', 800)
show('freshteam page', 'https://nxtwave.freshteam.com/jobs', 300)

# Domain discovery
for name in ['3M', 'ABB', 'Abbott', 'Allstate India', 'Allianz Technology', 'Amadeus', 'Rapyder', 'SquareOps']:
    st, f, txt = get('https://www.wikidata.org/w/api.php?action=wbsearchentities&format=json&language=en'
                     '&type=item&limit=5&search=' + q(name))
    try: hits = json.loads(txt).get('search', [])
    except Exception: hits = []
    out.append(f"\n### wikidata {name} -> {st}: " +
               json.dumps([(h['id'], h.get('label'), h.get('description')) for h in hits]))
    if hits:
        ids = '|'.join(h['id'] for h in hits[:3])
        st2, f2, t2 = get(f'https://www.wikidata.org/w/api.php?action=wbgetentities&format=json&props=claims&ids={ids}')
        try:
            for k, e in json.loads(t2)['entities'].items():
                p = e.get('claims', {}).get('P856', [])
                out.append(f"   {k} P856={[c['mainsnak'].get('datavalue', {}).get('value') for c in p]}")
        except Exception as ex:
            out.append(f'   getentities {st2} {ex}')
    show(f'clearbit {name}', 'https://autocomplete.clearbit.com/v1/companies/suggest?query=' + q(name), 300)

# Careers pages of some GCCs: which job systems appear
SIG = re.compile(r'(myworkdayjobs\.com|oraclecloud\.com/hcmUI|phenompeople|eightfold\.ai|successfactors|icims\.com|'
                 r'greenhouse\.io|lever\.co|smartrecruiters|taleo\.net|avature|jobvite|brassring|ultipro|'
                 r'darwinbox|keka\.com|zohorecruit|workable|recruitee|bamboohr|breezy\.hr|teamtailor|personio|'
                 r'"phApp"|jibe|csod\.com|radancy|beamery)', re.I)
for site in ['https://www.3m.com', 'https://careers.3m.com', 'https://www.abb.com/global/en/careers',
             'https://www.jobs.abbott', 'https://careers.adobe.com', 'https://careers.amd.com',
             'https://www.adp.com/careers.aspx', 'https://careers.allstate.com', 'https://jobs.amadeus.com',
             'https://careers.ansys.com', 'https://www.aptiv.com/en/jobs', 'https://careers.amgen.com',
             'https://careers.qualcomm.com', 'https://jobs.lowes.com', 'https://careers.walmart.com']:
    st, f, txt = get(site, accept='text/html')
    sigs = sorted(set(m.lower() for m in SIG.findall(txt)))
    links = [h for h in re.findall(r'href="([^"]+)"', txt) if re.search(r'job|career|search', h, re.I)][:12]
    out.append(f"\n### page {site} -> {st} final={f} len={len(txt)} sigs={sigs}\n   links={links}")

open('diag/out.txt', 'w').write('\n'.join(out))
