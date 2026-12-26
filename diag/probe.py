# Diagnostic probes run on GitHub Actions (temporary; not part of the pipeline). Round 2.
import json, re, time, urllib.request, urllib.error, urllib.parse, gzip, html as H
UA = "Mozilla/5.0 (compatible; jobwatch/2.0; reads public job listings)"

def get(url, data=None, accept="application/json,text/html;q=0.9,*/*;q=0.8", headers=None):
    h = {"User-Agent": UA, "Accept": accept, "Accept-Encoding": "gzip"}
    if headers: h.update(headers)
    body = None
    if data is not None:
        body = json.dumps(data).encode(); h["Content-Type"] = "application/json"
    def dec(raw, enc):
        if enc == 'gzip' or raw[:2] == b'\x1f\x8b':
            try: raw = gzip.decompress(raw)
            except Exception: pass
        return raw.decode('utf-8', 'replace')
    try:
        req = urllib.request.Request(url, data=body, headers=h)
        with urllib.request.urlopen(req, timeout=25) as r:
            return r.status, r.geturl(), dec(r.read(4_000_000), r.headers.get("Content-Encoding"))
    except urllib.error.HTTPError as e:
        try: t = dec(e.read(20000), e.headers.get("Content-Encoding"))
        except Exception: t = ''
        return e.code, url, t
    except Exception as e:
        return 0, url, type(e).__name__ + ': ' + str(e)[:200]

out = []
def show(label, url, n=800, **kw):
    st, final, txt = get(url, **kw)
    out.append(f"\n### {label}\n{'POST' if kw.get('data') else 'GET'} {url}\n-> {st} final={final} len={len(txt)}\n{txt[:n]}")
    return st, final, txt
q = urllib.parse.quote

# Darwinbox 403 body (what blocks us)
st, f, t = get('https://clevertap.darwinbox.in/ms/candidate/careers')
out.append('\n### darwinbox 403 body: ' + re.sub(r'\s+', ' ', re.sub(r'<[^>]+>', ' ', t))[:600])

# Keka: find API paths in the SPA bundle
st, f, t = get('https://cloudthat.keka.com/careers/')
out.append('\n### keka shell\n' + t[:1700])
for s in re.findall(r'(?:src|href)="([^"]+\.js[^"]*)"', t)[:6]:
    u = urllib.parse.urljoin(f, s)
    s2, f2, j = get(u)
    apis = sorted(set(re.findall(r'["\'`]([^"\'`\s]{0,60}api/[A-Za-z0-9_/\-{}$.]{3,80})["\'`]', j)))
    out.append(f'  {u} -> {s2} len={len(j)} apis={apis[:60]}')
    for sub in sorted(set(re.findall(r'["\']([a-z0-9._/-]+\.js)["\']', j)))[:15]:
        if 'main' in sub or 'chunk' in sub or 'app' in sub:
            u3 = urllib.parse.urljoin(u, sub)
            s3, _, j3 = get(u3)
            apis3 = sorted(set(re.findall(r'["\'`]([^"\'`\s]{0,60}api/[A-Za-z0-9_/\-{}$.]{3,80})["\'`]', j3)))
            if apis3: out.append(f'    {u3} -> {s3} apis={apis3[:60]}')
for p in ['/careers/api/organization/jobs', '/careers/api/jobs', '/careers/api/organization/alljobs?status=1',
          '/careers/api/embedjobs/default/active', '/careers/api/organization/careerpage']:
    show('keka ' + p, 'https://cloudthat.keka.com' + p, 400)

# Zoho Recruit: embedded jobs JSON
st, f, t = get('https://cloudifyops.zohorecruit.in/jobs/Careers')
m = re.search(r'<input[^>]+id=["\']jobs["\'][^>]*value=["\']([^"\']*)["\']', t) or \
    re.search(r'<input[^>]+value=["\']([^"\']*)["\'][^>]*id=["\']jobs["\']', t)
if m:
    try:
        jobs = json.loads(H.unescape(m.group(1)))
        out.append(f'\n### zoho jobs: {len(jobs)}; keys={sorted(jobs[0].keys()) if jobs else None}\n' +
                   json.dumps(jobs[:2])[:2500])
    except Exception as ex:
        out.append(f'\n### zoho jobs parse error {ex}: ' + m.group(1)[:500])
else:
    i = t.find('id="jobs"'); out.append('\n### zoho no jobs input; ctx ' + t[max(0, i - 200):i + 400])

# Freshteam
st, f, t = get('https://nxtwave.freshteam.com/hire/widgets/jobs.json')
try:
    d = json.loads(t)
    j0 = dict(d['jobs'][0]); j0['description'] = j0.get('description', '')[:80]
    out.append(f"\n### freshteam keys={list(d.keys())} job keys={sorted(j0)}\n{json.dumps(j0)[:1500]}\n"
               f"branches={json.dumps(d.get('branches'))[:600]}")
except Exception as ex:
    out.append(f'\n### freshteam parse {ex}')

# Phenom
show('phenom search page adobe', 'https://careers.adobe.com/us/en/search-results?keywords=devops', 200)
st, f, t = get('https://careers.adobe.com/us/en/search-results?keywords=devops')
i = t.find('eagerLoadRefineSearch')
out.append('  eagerLoad ctx: ' + (t[i:i + 2500] if i >= 0 else 'none'))
i = t.find('phApp.ddo'); out.append('  phApp.ddo ctx: ' + (t[i:i + 300] if i >= 0 else 'none'))
out.append('  refNum: ' + repr(re.findall(r'"refNum"\s*:\s*"([^"]+)"', t)[:3]) +
           ' pageId/locale: ' + repr(re.findall(r'"(?:locale|siteType|country)"\s*:\s*"([^"]+)"', t)[:6]))
show('phenom widgets adobe', 'https://careers.adobe.com/widgets', 2500, data={
    "lang": "en_us", "deviceType": "desktop", "country": "us", "pageName": "search-results",
    "ddoKey": "refineSearch", "sortBy": "Most recent", "subsearch": "", "from": 0, "jobs": True,
    "counts": True, "all_fields": ["category", "country", "city"], "size": 10, "clearAll": False,
    "jdsource": "facets", "isSliderEnable": False, "pageId": "page11", "siteType": "external",
    "keywords": "devops", "global": True, "selected_fields": {"country": ["India"]}})

# Eightfold
show('eightfold qualcomm', 'https://careers.qualcomm.com/api/apply/v2/jobs?domain=qualcomm.com&start=0&num=10'
     '&query=devops&location=India&sort_by=timestamp', 2500)
show('eightfold amgen', 'https://amgen.eightfold.ai/api/apply/v2/jobs?domain=amgen.com&start=0&num=5'
     '&query=cloud&location=India&sort_by=timestamp', 1500)

# Radancy / TalentBrew
for u in ['https://careers.3m.com/en/search-jobs/devops/India', 'https://careers.3m.com/en/search-jobs?k=devops&l=India',
          'https://careers.3m.com/en/search-jobs/results?ActiveFacetID=0&CurrentPage=1&RecordsPerPage=15&Keywords=engineer&Location=India&SearchResultsModuleName=Search+Results&SearchFiltersModuleName=Search+Filters&SortCriteria=0&SortDirection=0&SearchType=5']:
    st, f, t = get(u)
    links = re.findall(r'<a[^>]+href="(/en/job/[^"]+)"[^>]*>(.*?)</a>', t, re.S)[:8]
    out.append(f'\n### radancy {u} -> {st} len={len(t)} joblinks={[(a, re.sub(r"<[^>]+>|\\s+", " ", b)[:80]) for a, b in links]}\n{t[:300]}')

# Oracle HCM
show('oracle jpmc', 'https://jpmc.fa.oraclecloud.com/hcmRestApi/resources/latest/recruitingCEJobRequisitions?onlyData=true'
     '&expand=requisitionList.secondaryLocations&finder=findReqs;siteNumber=CX_1001,limit=5,keyword=%22devops%22,'
     'sortBy=POSTING_DATES_DESC', 2500)

# ADP / jobs.adp.com
st, f, t = get('https://jobs.adp.com/en/')
out.append('\n### jobs.adp.com sigs ' + repr(sorted(set(re.findall(r'(myworkdayjobs|phenom|eightfold|radancy|tbcdn|talentbrew|jibe|icims|successfactors|avature|clinch|smashfly|symphony)', t, re.I)))))

# Domain discovery: clearbit (small firms) + wikidata with spacing
for name in ['Rapyder Cloud Solutions', 'CloudJournee', 'Ampity Infotech', 'Workmates Core2Cloud', 'Signiance Technologies',
             'Wrkyai', 'Microfinanceai', 'Simplismart', 'AidenAI', 'Accelya Group', 'Alepo', 'ABC Fitness', 'Adeptia']:
    st, f, t = get('https://autocomplete.clearbit.com/v1/companies/suggest?query=' + q(name))
    out.append(f'clearbit {name} -> {st} {t[:220]}')
    time.sleep(0.3)
for name in ['Amadeus', 'ABB', 'Accelya Group', 'Alepo', 'Adeptia']:
    st, f, t = get('https://www.wikidata.org/w/api.php?action=wbsearchentities&format=json&language=en'
                   '&type=item&limit=3&search=' + q(name))
    out.append(f'wikidata {name} -> {st} {t[:300]}')
    time.sleep(1.5)

open('diag/out.txt', 'w').write('\n'.join(out))
