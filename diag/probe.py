# Diagnostic probes run on GitHub Actions (temporary; not part of the pipeline). Round 3.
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

# Keka: the portal document and what it calls
st, f, t = get('https://cloudthat.keka.com/careers/')
m = re.search(r"fetch\('([^']+careerportal[^']+)'", t)
if m:
    u = urllib.parse.urljoin(f, m.group(1))
    st, f2, d = get(u, accept='text/html')
    out.append(f'\n### keka doc {u} -> {st} len={len(d)}')
    out.append('  apis: ' + repr(sorted(set(re.findall(r'["\'`]((?:https?://[^"\'`\s]+)?/[^"\'`\s]*api[^"\'`\s]{2,120})["\'`]', d)))[:60]))
    out.append('  scripts: ' + repr(re.findall(r'src=["\']([^"\']+)["\']', d)[:20]))
    for s in re.findall(r'src=["\']([^"\']+\.js[^"\']*)["\']', d)[:8]:
        u2 = urllib.parse.urljoin(u, s)
        s2, _, j = get(u2)
        apis = sorted(set(re.findall(r'["\'`]([^"\'`\s]{0,80}api/[A-Za-z0-9_/\-{}$.?=&]{3,100})["\'`]', j)))
        out.append(f'  js {u2} -> {s2} len={len(j)} apis={apis[:80]}')
    i = d.find('job'); out.append('  doc sample: ' + re.sub(r'\s+', ' ', d[:3000]))

# Phenom job keys
st, f, t = get('https://careers.adobe.com/widgets', data={
    "lang": "en_us", "deviceType": "desktop", "country": "us", "pageName": "search-results",
    "ddoKey": "refineSearch", "sortBy": "Most recent", "subsearch": "", "from": 0, "jobs": True,
    "counts": True, "all_fields": ["country"], "size": 3, "clearAll": False,
    "jdsource": "facets", "isSliderEnable": False, "keywords": "devops", "global": True,
    "selected_fields": {"country": ["India"]}})
try:
    jobs = json.loads(t)['refineSearch']['data']['jobs']
    j = jobs[0]
    out.append('\n### phenom keys ' + repr(sorted(j.keys())))
    out.append(json.dumps({k: j.get(k) for k in ('title', 'jobId', 'jobSeqNo', 'postedDate', 'dateCreated', 'city', 'country',
                                                 'location', 'applyUrl', 'reqId', 'category', 'cityCountry')})[:1500])
except Exception as ex:
    out.append(f'\n### phenom parse {ex} {t[:300]}')
# Phenom minimal body (no pageId) on another tenant
show('phenom lowes', 'https://talent.lowes.com/widgets', 600, data={
    "lang": "en_us", "deviceType": "desktop", "country": "us", "pageName": "search-results",
    "ddoKey": "refineSearch", "sortBy": "Most recent", "from": 0, "jobs": True, "counts": False,
    "size": 3, "keywords": "engineer", "global": True, "selected_fields": {"country": ["India"]}})

# Eightfold page: embedded positions?
for u in ['https://careers.qualcomm.com/careers?query=devops&location=India', 'https://amgen.eightfold.ai/careers?query=cloud&location=India']:
    st, f, t = get(u, accept='text/html')
    i = t.find('"positions"')
    out.append(f'\n### eightfold page {u} -> {st} len={len(t)} positions_ctx=' + (t[i:i + 1200] if i >= 0 else 'none'))
    out.append('  apis: ' + repr(sorted(set(re.findall(r'["\'](/api/[A-Za-z0-9_/\-]{3,80})["\']', t)))[:40]))
show('eightfold pcsx search', 'https://careers.qualcomm.com/api/pcsx/search?domain=qualcomm.com&query=devops&location=India&start=0', 800)

# Zoho Date_Opened sample
st, f, t = get('https://geeksforgeeks.zohorecruit.in/jobs/Careers')
m = re.search(r'<input[^>]+id=["\']jobs["\'][^>]*value=["\']([^"\']*)["\']', t)
if m:
    jobs = json.loads(H.unescape(m.group(1)))
    out.append('\n### zoho sample ' + json.dumps([{k: j.get(k) for k in ('id', 'Posting_Title', 'City', 'State', 'Country', 'Date_Opened', 'Work_Experience', 'Remote_Job', 'Job_Type')} for j in jobs[:4]]))
    i = t.find('/jobs/Careers/'); out.append('  link sample: ' + t[i:i + 200] if i >= 0 else '  no link sample')

# Other open APIs
show('workable widget', 'https://apply.workable.com/api/v1/widget/accounts/workable', 1200)
show('recruitee', 'https://recruitee.recruitee.com/api/offers/', 1200)
show('breezy', 'https://breezy.breezy.hr/json', 800)
show('bamboohr', 'https://bamboohr.bamboohr.com/careers/list', 800)
show('oracle eeho', 'https://eeho.fa.us2.oraclecloud.com/hcmRestApi/resources/latest/recruitingCEJobRequisitions?onlyData=true'
     '&expand=requisitionList.secondaryLocations&finder=findReqs;siteNumber=CX_45001,limit=3,keyword=%22cloud%22,'
     'sortBy=POSTING_DATES_DESC', 2500)
show('smartrecruiters list', 'https://api.smartrecruiters.com/v1/companies/Visa/postings?country=in&limit=2', 600)

open('diag/out.txt', 'w').write('\n'.join(out))
