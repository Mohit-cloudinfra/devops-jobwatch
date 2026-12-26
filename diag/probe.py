# Diagnostic probes run on GitHub Actions (temporary; not part of the pipeline). Round 4.
import json, re, urllib.request, urllib.error, urllib.parse, gzip, html as H
UA = "Mozilla/5.0 (compatible; jobwatch/2.1; reads public job listings)"
def get(url, accept="application/json,text/html;q=0.9,*/*;q=0.8"):
    try:
        req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": accept, "Accept-Encoding": "gzip"})
        with urllib.request.urlopen(req, timeout=25) as r:
            raw = r.read(4_000_000)
            if raw[:2] == b'\x1f\x8b': raw = gzip.decompress(raw)
            return r.status, raw.decode('utf-8', 'replace')
    except urllib.error.HTTPError as e:
        return e.code, ''
    except Exception as e:
        return 0, str(e)
out = []
st, js = get('https://cloudthat.keka.com/careers/api/embedjobs/js/0f81f802-65fe-44de-96af-5e42436d1e3c')
out.append(f'### keka embed js {st} len={len(js)}')
out.append('urls: ' + repr(sorted(set(re.findall(r'["\'`]([^"\'`\s]{0,100}(?:api|jobs)[^"\'`\s]{0,120})["\'`]', js)))[:80]))
for kw in ('fetch(', 'ajax', 'XMLHttpRequest', '.get(', 'url:'):
    for m in list(re.finditer(re.escape(kw), js))[:4]:
        out.append(f'  ctx[{kw}]: ' + js[max(0, m.start() - 200):m.start() + 300].replace('\n', ' '))
for p in ['/careers/api/embedjobs/default/active/0f81f802-65fe-44de-96af-5e42436d1e3c',
          '/careers/api/embedjobs/active/0f81f802-65fe-44de-96af-5e42436d1e3c',
          '/careers/api/embedjobs/0f81f802-65fe-44de-96af-5e42436d1e3c']:
    st, t = get('https://cloudthat.keka.com' + p)
    out.append(f'### keka try {p} -> {st} {t[:600]}')
st, t = get('https://cloudifyops.zohorecruit.in/jobs/Careers')
m = re.search(r'<input[^>]+id=["\']jobs["\'][^>]*value=["\']([^"\']*)["\']', t)
if m:
    jobs = json.loads(H.unescape(m.group(1)))
    out.append('### zoho sample ' + json.dumps([{k: j.get(k) for k in ('id', 'Posting_Title', 'City', 'State', 'Country', 'Date_Opened', 'Work_Experience', 'Remote_Job', 'Publish')} for j in jobs[:4]]))
    out.append('  links: ' + repr(re.findall(r'/jobs/Careers/\d+[^"\'\s]*', t)[:3]))
st, t = get('https://eeho.fa.us2.oraclecloud.com/hcmRestApi/resources/latest/recruitingCEJobRequisitions?onlyData=true'
            '&expand=requisitionList.secondaryLocations&finder=findReqs;siteNumber=CX_45001,limit=2,keyword=%22cloud%22,sortBy=POSTING_DATES_DESC')
try:
    r = json.loads(t)['items'][0]['requisitionList'][0]
    out.append('### oracle req ' + json.dumps({k: v for k, v in r.items() if v not in (None, '', [], False)})[:2000])
except Exception as e:
    out.append(f'### oracle {st} {e}')
open('diag/out.txt', 'w').write('\n'.join(out))
