#!/usr/bin/env python3
"""jobwatch: watch company career pages / ATS boards for new DevOps, SRE,
cloud and platform roles in India.

Stdlib only (Python 3.9+). Two commands:

  python3 jobwatch.py detect   # one-time (resumable): find each company's job system
  python3 jobwatch.py run      # daily: list matching India roles posted in the last 24h

See README.md for details. Reads/writes files next to this script by default.
"""
import argparse, csv, concurrent.futures as cf, datetime as dt, gzip, html, io, json
import os, re, sys, threading, time, unicodedata, urllib.error, urllib.parse, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
UA = "Mozilla/5.0 (X11; Linux x86_64) jobwatch/1.0 (+public job board reader)"
TIMEOUT = 20
COLS = ['company_id', 'name', 'category', 'hq_country', 'india_cities', 'careers_url', 'ats',
        'ats_slug', 'ats_endpoint', 'detect_status', 'sources']

# Public ATS directory used to map company names to board slugs (CC BY 4.0, LastRound AI).
ATS_DIRECTORY_URL = ("https://datahub.io/lastroundai-hiring-data/lastroundai-hiring-data/_r/-/"
                     "ats-directory/lastroundai-ats-company-directory-2026-08.csv")

# ---------------------------------------------------------------- matching rules
TITLE_RE = re.compile(r"""\b(dev\s*-?\s*ops|devsecops|sre|site\s+reliability|reliability\s+engineer|
    platform\s+engineer|platform\s+engineering|cloud\s+(engineer|ops|operations|infrastructure|
    administrator|admin|support\s+engineer|devops|platform|architect)|infrastructure\s+engineer|
    infra\s+engineer|kubernetes|k8s|build\s+(and|&)\s+release|release\s+engineer|
    production\s+engineer|observability|aws\s+engineer|azure\s+engineer|gcp\s+engineer|
    terraform|ci\s*/\s*cd|mlops|systems?\s+reliability|cloud\s+native)\b""", re.I | re.X)
SENIOR_EXCLUDE_RE = re.compile(r"\b(principal|staff|director|head|vp|vice\s+president|distinguished|"
                               r"chief|senior\s+manager|manager)\b", re.I)
SENIOR_FLAG_RE = re.compile(r"\b(senior|sr\.?|lead|architect|iii|iv)\b", re.I)
INDIA_RE = re.compile(r"""\b(india|bengaluru|bangalore|hyderabad|secunderabad|pune|chennai|mumbai|
    navi\s+mumbai|thane|gurugram|gurgaon|noida|greater\s+noida|delhi|new\s+delhi|ncr|kolkata|
    ahmedabad|gandhinagar|gift\s+city|kochi|cochin|trivandrum|thiruvananthapuram|coimbatore|
    jaipur|chandigarh|mohali|indore|bhopal|nagpur|vizag|visakhapatnam|vijayawada|guntur|
    mysore|mysuru|mangalore|mangaluru|bhubaneswar|lucknow|surat|vadodara|madurai|hubli|
    karnataka|telangana|maharashtra|tamil\s+nadu|kerala|haryana|andhra\s+pradesh|gujarat)\b""",
                      re.I | re.X)

# ---------------------------------------------------------------- polite HTTP
class Http:
    """Per-host rate limiting + small retry. Optional URL rewrite for offline tests."""
    def __init__(self, per_host_interval=0.3, rewrite=None):
        self.interval = per_host_interval
        self.rewrite = rewrite or os.environ.get("JOBWATCH_URL_REWRITE")
        self.lock = threading.Lock()
        self.next_ok = {}
        self.count = 0

    def _wait(self, host):
        with self.lock:
            now = time.monotonic()
            t = max(now, self.next_ok.get(host, 0))
            self.next_ok[host] = t + self.interval
            self.count += 1
        if t > now:
            time.sleep(t - now)

    def get(self, url, data=None, headers=None, accept="application/json"):
        """Returns (status, text). status 0 on network error."""
        real = url
        if self.rewrite:  # tests: http://127.0.0.1:PORT/<host>/<path>
            p = urllib.parse.urlsplit(url)
            url = self.rewrite.rstrip('/') + '/' + p.netloc + p.path + ('?' + p.query if p.query else '')
        host = urllib.parse.urlsplit(real).netloc
        h = {"User-Agent": UA, "Accept": accept, "Accept-Encoding": "gzip"}
        if headers: h.update(headers)
        body = None
        if data is not None:
            body = json.dumps(data).encode(); h["Content-Type"] = "application/json"
        for attempt in range(3):
            self._wait(host)
            try:
                req = urllib.request.Request(url, data=body, headers=h)
                with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
                    raw = r.read(5_000_000)
                    if r.headers.get("Content-Encoding") == "gzip":
                        raw = gzip.decompress(raw)
                    return r.status, raw.decode("utf-8", "replace")
            except urllib.error.HTTPError as e:
                if e.code in (429, 500, 502, 503, 504) and attempt < 2:
                    time.sleep(2 * (attempt + 1) + (5 if e.code == 429 else 0)); continue
                return e.code, ""
            except Exception:
                if attempt < 1:
                    time.sleep(1); continue
                return 0, ""
        return 0, ""

    def json(self, url, **kw):
        st, txt = self.get(url, **kw)
        if st != 200: return st, None
        try: return st, json.loads(txt)
        except Exception: return st, None

# ---------------------------------------------------------------- helpers
SUFFIX = (r'\b(private|pvt|limited|ltd|inc|llc|llp|corp|corporation|co|company|india|technologies|'
          r'technology|tech|solutions|software|services|labs|global|group|gcc|centre|center|'
          r'capability|innovation|systems|plc|gmbh|ag|sa|bv|holdings)\b')
def norm(n):
    n = unicodedata.normalize('NFKD', n or '').encode('ascii', 'ignore').decode().lower().replace('&', ' and ')
    n = re.sub(r'\(.*?\)', '', n); n = re.sub(r'[^a-z0-9 ]', ' ', n)
    k = re.sub(r'\s+', '', re.sub(SUFFIX, ' ', n))
    return k or re.sub(r'\s+', '', n)

def slug_candidates(name):
    base = unicodedata.normalize('NFKD', name).encode('ascii', 'ignore').decode().lower()
    base = re.sub(r'\(.*?\)', '', base).replace('&', 'and')
    words = re.findall(r'[a-z0-9]+', base)
    core = [w for w in words if not re.fullmatch(SUFFIX[3:-3], w)] or words
    c = []
    for ws in (core, words):
        if ws:
            c += [''.join(ws), '-'.join(ws)]
    if core: c.append(core[0])
    out = []
    for s in c:
        if 2 < len(s) <= 40 and s not in out: out.append(s)
    return out[:3]

def parse_iso(s):
    if not s: return None
    try:
        s = s.strip().replace('Z', '+00:00')
        d = dt.datetime.fromisoformat(s)
        return d if d.tzinfo else d.replace(tzinfo=dt.timezone.utc)
    except Exception:
        return None

def now_utc(): return dt.datetime.now(dt.timezone.utc)

def read_companies(path):
    with open(path, newline='', encoding='utf-8') as f:
        return list(csv.DictReader(f))

def write_companies(path, rows):
    tmp = path + '.tmp'
    with open(tmp, 'w', newline='', encoding='utf-8') as f:
        w = csv.DictWriter(f, fieldnames=COLS); w.writeheader()
        for r in rows: w.writerow({c: r.get(c, '') for c in COLS})
    os.replace(tmp, path)

# ---------------------------------------------------------------- ATS adapters
# Each fetch_* returns a list of dicts: id, title, location, url, posted_at (datetime|None)
def ep_for(ats, slug):
    return {
        'greenhouse': f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs",
        'lever': f"https://api.lever.co/v0/postings/{slug}?mode=json",
        'lever_eu': f"https://api.eu.lever.co/v0/postings/{slug}?mode=json",
        'ashby': f"https://api.ashbyhq.com/posting-api/job-board/{slug}",
        'smartrecruiters': f"https://api.smartrecruiters.com/v1/companies/{slug}/postings?country=in&limit=100",
    }.get(ats, '')

def fetch_greenhouse(http, ep):
    st, d = http.json(ep)
    if not d: return None
    out = []
    for j in d.get('jobs', []):
        out.append(dict(id=str(j.get('id')), title=j.get('title', ''),
                        location=(j.get('location') or {}).get('name', ''),
                        url=j.get('absolute_url', ''),
                        posted_at=parse_iso(j.get('first_published')),
                        updated_at=parse_iso(j.get('updated_at'))))
    return out

def fetch_lever(http, ep):
    st, d = http.json(ep)
    if not isinstance(d, list): return None
    out = []
    for j in d:
        cat = j.get('categories') or {}
        locs = [cat.get('location') or ''] + list(cat.get('allLocations') or [])
        ts = j.get('createdAt')
        out.append(dict(id=j.get('id', ''), title=j.get('text', ''),
                        location='; '.join(x for x in dict.fromkeys(locs) if x) + (' ' + (j.get('country') or '')),
                        url=j.get('hostedUrl', ''),
                        posted_at=dt.datetime.fromtimestamp(ts / 1000, dt.timezone.utc) if ts else None))
    return out

def fetch_ashby(http, ep):
    st, d = http.json(ep)
    if not d: return None
    out = []
    for j in d.get('jobs', []):
        if j.get('isListed') is False: continue
        locs = [j.get('location') or ''] + [x.get('location', '') for x in (j.get('secondaryLocations') or [])]
        country = (((j.get('address') or {}).get('postalAddress') or {}).get('addressCountry')) or ''
        out.append(dict(id=j.get('id', ''), title=j.get('title', ''),
                        location='; '.join(x for x in locs if x) + (' ' + country if country else ''),
                        url=j.get('jobUrl', ''), posted_at=parse_iso(j.get('publishedAt'))))
    return out

def fetch_smartrecruiters(http, ep):
    out, offset = [], 0
    while True:
        st, d = http.json(ep + f"&offset={offset}")
        if not d: return out or None
        for j in d.get('content', []):
            loc = j.get('location') or {}
            out.append(dict(id=j.get('id', ''), title=j.get('name', ''),
                            location=', '.join(x for x in [loc.get('city'), loc.get('region'),
                                                           'India' if (loc.get('country') or '').lower() == 'in' else loc.get('country')] if x),
                            url=f"https://jobs.smartrecruiters.com/{j.get('company', {}).get('identifier', '')}/{j.get('id', '')}",
                            posted_at=parse_iso(j.get('releasedDate'))))
        offset += 100
        if offset >= d.get('totalFound', 0) or offset > 1000: return out

WD_SEARCHES = ["devops", "site reliability", "SRE", "platform engineer", "cloud", "kubernetes", "infrastructure"]
def fetch_workday(http, ep):
    # ep = https://{tenant}.wd{n}.myworkdayjobs.com/wday/cxs/{tenant}/{site}/jobs
    host = urllib.parse.urlsplit(ep)
    site = ep.rstrip('/').split('/')[-2]
    out, seen = [], set()
    for q in WD_SEARCHES:
        st, d = http.json(ep, data={"appliedFacets": {}, "limit": 20, "offset": 0, "searchText": q})
        if d is None:
            if not out and q == WD_SEARCHES[0]: return None
            continue
        for j in d.get('jobPostings', []):
            path = j.get('externalPath', '')
            if path in seen: continue
            seen.add(path)
            out.append(dict(id=path, title=j.get('title', ''), location=j.get('locationsText', ''),
                            url=f"{host.scheme}://{host.netloc}/{site}{path}",
                            posted_at=workday_posted(j.get('postedOn', ''))))
    return out

def workday_posted(txt):
    t = (txt or '').lower()
    n = now_utc()
    if 'today' in t: return n
    if 'yesterday' in t: return n - dt.timedelta(days=1)
    m = re.search(r'(\d+)\+?\s+days?', t)
    if m: return n - dt.timedelta(days=int(m.group(1)) + (1 if '+' in t else 0))
    return None

LINK_RE = re.compile(r'<a\b[^>]*href=["\']([^"\']+)["\'][^>]*>(.*?)</a>', re.I | re.S)
def fetch_html(http, ep):
    """Generic careers page: JSON-LD JobPosting blocks + anchor texts that look like job titles.
    No dates, so newness comes from the seen-jobs file."""
    st, txt = http.get(ep, accept="text/html,application/xhtml+xml")
    if st != 200 or not txt: return None
    out = []
    for block in re.findall(r'<script[^>]+application/ld\+json[^>]*>(.*?)</script>', txt, re.S | re.I):
        try: data = json.loads(block)
        except Exception: continue
        for it in (data if isinstance(data, list) else data.get('@graph', [data]) if isinstance(data, dict) else []):
            if isinstance(it, dict) and it.get('@type') == 'JobPosting':
                loc = json.dumps(it.get('jobLocation', ''))
                out.append(dict(id=it.get('url') or it.get('title', ''), title=it.get('title', ''),
                                location=loc, url=it.get('url', ep), posted_at=parse_iso(it.get('datePosted'))))
    for href, label in LINK_RE.findall(txt):
        label = html.unescape(re.sub(r'<[^>]+>', ' ', label)).strip()
        label = re.sub(r'\s+', ' ', label)
        if 4 < len(label) < 140 and TITLE_RE.search(label):
            url = urllib.parse.urljoin(ep, html.unescape(href))
            out.append(dict(id=url, title=label, location='', url=url, posted_at=None))
    return out

FETCHERS = {'greenhouse': fetch_greenhouse, 'lever': fetch_lever, 'lever_eu': fetch_lever,
            'ashby': fetch_ashby, 'smartrecruiters': fetch_smartrecruiters,
            'workday': fetch_workday, 'html': fetch_html}

# ---------------------------------------------------------------- detection
ATS_PATTERNS = [  # (ats, regex on careers page HTML/links, slug group builder)
    ('greenhouse', re.compile(r'(?:boards|job-boards)(?:\.eu)?\.greenhouse\.io/(?:embed/job_board\?for=)?([A-Za-z0-9_-]+)', re.I)),
    ('greenhouse', re.compile(r'greenhouse\.io/embed/job_board/js\?for=([A-Za-z0-9_-]+)', re.I)),
    ('lever', re.compile(r'jobs\.lever\.co/([A-Za-z0-9_.-]+)', re.I)),
    ('lever_eu', re.compile(r'jobs\.eu\.lever\.co/([A-Za-z0-9_.-]+)', re.I)),
    ('ashby', re.compile(r'jobs\.ashbyhq\.com/([A-Za-z0-9_.%-]+)', re.I)),
    ('smartrecruiters', re.compile(r'(?:careers|jobs)\.smartrecruiters\.com/([A-Za-z0-9_-]+)', re.I)),
    ('workday', re.compile(r'([a-z0-9-]+)\.(wd\d+)\.myworkdayjobs\.com/(?:[a-z]{2}-[A-Z]{2}/)?([A-Za-z0-9_-]+)', re.I)),
    ('darwinbox', re.compile(r'([a-z0-9-]+)\.darwinbox\.(?:in|com)', re.I)),
    ('keka', re.compile(r'([a-z0-9-]+)\.keka\.com/careers', re.I)),
    ('zoho', re.compile(r'([a-z0-9-]+)\.zohorecruit\.(?:in|com)', re.I)),
    ('freshteam', re.compile(r'([a-z0-9-]+)\.freshteam\.com/jobs', re.I)),
    ('icims', re.compile(r'([a-z0-9-]+)\.icims\.com', re.I)),
    ('successfactors', re.compile(r'(career\d*\.successfactors\.(?:com|eu)[^"\'\s<>]*)', re.I)),
    ('workable', re.compile(r'apply\.workable\.com/([A-Za-z0-9_-]+)', re.I)),
]
BAD_SLUGS = {'embed', 'v1', 'api', 'js', 'jobs', 'careers', 'www', 'static', 'assets'}

def endpoint_from_detection(ats, m):
    if ats == 'workday':
        tenant, wd, site = m.group(1).lower(), m.group(2).lower(), m.group(3)
        if site.lower() in ('wday', 'en-us'): return None
        return tenant, f"https://{tenant}.{wd}.myworkdayjobs.com/wday/cxs/{tenant}/{site}/jobs"
    slug = m.group(1)
    if slug.lower() in BAD_SLUGS: return None
    if ep_for(ats, slug):
        return slug, ep_for(ats, slug)
    # HTML-only systems: watch the hosted job list page itself
    pages = {'darwinbox': f"https://{slug}.darwinbox.in/ms/candidate/careers",
             'keka': f"https://{slug}.keka.com/careers/",
             'zoho': f"https://{slug}.zohorecruit.in/jobs/Careers",
             'freshteam': f"https://{slug}.freshteam.com/jobs",
             'icims': f"https://{slug}.icims.com/jobs/search?ss=1&searchKeyword=devops",
             'workable': f"https://apply.workable.com/{slug}/",
             'successfactors': f"https://{slug}"}
    return slug, pages.get(ats)

def detect_from_page(http, url):
    st, txt = http.get(url, accept="text/html,application/xhtml+xml")
    if st != 200 or not txt: return None
    for ats, rx in ATS_PATTERNS:
        for m in rx.finditer(txt):
            r = endpoint_from_detection(ats, m)
            if r and r[1]: return ats, r[0], r[1]
    return 'html', '', url  # no ATS found: watch the careers page itself

def name_matches(board_name, company):
    a, b = norm(board_name), norm(company)
    return bool(a) and bool(b) and (a == b or (len(b) >= 4 and (a.startswith(b) or b.startswith(a))))

def verify_probe(http, ats, slug, company):
    """Probe a candidate slug. Accept only when the board answers AND either its own
    name matches the company (Greenhouse) or it lists at least one India location."""
    ep = ep_for(ats, slug)
    if ats == 'greenhouse':
        st, meta = http.json(f"https://boards-api.greenhouse.io/v1/boards/{slug}")
        if not meta or not name_matches(meta.get('name', ''), company): return None
        return ep
    jobs = FETCHERS[ats](http, ep)
    if not jobs: return None
    if any(INDIA_RE.search(j['location'] or '') for j in jobs): return ep
    return None

def load_directory(http, cache_path):
    """name -> [(ats, slug)] from the public ATS directory (cached locally)."""
    if not os.path.exists(cache_path):
        st, txt = http.get(ATS_DIRECTORY_URL, accept="text/csv")
        if st == 200 and txt:
            with open(cache_path, 'w', encoding='utf-8') as f: f.write(txt)
        else:
            print(f"  (could not download ATS directory, status {st}; continuing with probes only)")
            return {}
    idx = {}
    with open(cache_path, encoding='utf-8') as f:
        for r in csv.DictReader(f):
            ats = (r.get('ats_vendor') or '').strip().lower()
            slug = (r.get('board_slug') or '').strip()
            if ats in ('greenhouse', 'lever', 'ashby') and slug:
                idx.setdefault(norm(r.get('company_name', '')), []).append((ats, slug))
    return idx

def detect_one(http, row, directory, probe):
    name = row['name']
    # 1) careers page given by a source: read it and look for the job system it links to
    if row.get('careers_url'):
        r = detect_from_page(http, row['careers_url'])
        if r and r[0] != 'html':
            return dict(ats=r[0], ats_slug=r[1], ats_endpoint=r[2], detect_status='detected_from_careers_page')
    # 2) public ATS directory match by name, verified live
    for ats, slug in directory.get(norm(name), []):
        ep = ep_for(ats, slug)
        st, _ = http.get(ep)
        if st == 200:
            return dict(ats=ats, ats_slug=slug, ats_endpoint=ep, detect_status='directory_match_verified')
    # 3) probe likely slugs on the open ATS APIs, accept only verified boards
    if probe:
        for slug in slug_candidates(name):
            for ats in ('greenhouse', 'lever', 'ashby', 'smartrecruiters'):
                ep = verify_probe(http, ats, slug, name)
                if ep:
                    return dict(ats=ats, ats_slug=slug, ats_endpoint=ep, detect_status='probe_verified')
    # 4) careers page with no known job system: watch the page itself
    if row.get('careers_url'):
        return dict(ats='html', ats_slug='', ats_endpoint=row['careers_url'], detect_status='careers_page_html')
    return dict(ats='', ats_slug='', ats_endpoint='', detect_status='no_endpoint_found')

def cmd_detect(a):
    http = Http(a.interval)
    rows = read_companies(a.companies)
    directory = load_directory(http, os.path.join(a.state_dir, 'ats_directory.csv'))
    todo = [r for r in rows if a.redo or r.get('detect_status') in ('', 'pending_detect', 'seed_from_source')]
    if a.limit: todo = todo[:a.limit]
    print(f"detect: {len(todo)} companies to check, {len(directory)} directory names loaded")
    t0, done, lock = time.time(), 0, threading.Lock()
    def work(r):
        try: res = detect_one(http, r, directory, not a.no_probe)
        except Exception as e: res = dict(detect_status=f'error:{type(e).__name__}')
        return r, res
    deadline = t0 + a.max_minutes * 60 if a.max_minutes else None
    stop = threading.Event()
    def work2(r):
        if deadline and time.time() > deadline:
            stop.set(); return r, None
        return work(r)
    with cf.ThreadPoolExecutor(a.workers) as ex:
        for r, res in ex.map(work2, todo):
            if res is None: continue  # time budget reached; left pending for the next run
            r.update(res); done += 1
            if done % 100 == 0:
                with lock: write_companies(a.companies, rows)  # checkpoint, resumable
                print(f"  {done}/{len(todo)}  {time.time() - t0:.0f}s  requests={http.count}")
    write_companies(a.companies, rows)
    from collections import Counter
    if stop.is_set(): print(f"  time budget of {a.max_minutes} min reached; rerun detect to continue")
    print(f"detect done in {time.time() - t0:.0f}s, {http.count} requests")
    print("  status:", dict(Counter(r['detect_status'] for r in rows)))
    print("  ats:", dict(Counter(r['ats'] or '-' for r in rows)))

# ---------------------------------------------------------------- daily run
def load_seen(path):
    if os.path.exists(path):
        with open(path, encoding='utf-8') as f: return json.load(f)
    return {}

def cmd_run(a):
    http = Http(a.interval)
    rows = [r for r in read_companies(a.companies) if r.get('ats') in FETCHERS and r.get('ats_endpoint')]
    if a.limit: rows = rows[:a.limit]
    seen_path = os.path.join(a.state_dir, 'seen_jobs.json')
    seen = load_seen(seen_path)
    cutoff = now_utc() - dt.timedelta(hours=a.hours)
    print(f"run: checking {len(rows)} companies with a job endpoint (window {a.hours}h)")
    t0 = time.time()
    def work(r):
        try: return r, FETCHERS[r['ats']](http, r['ats_endpoint'])
        except Exception: return r, None
    hits, failed = [], []
    with cf.ThreadPoolExecutor(a.workers) as ex:
        for r, jobs in ex.map(work, rows):
            cid = r['company_id']
            if jobs is None: failed.append(r['name']); continue
            first_time = cid not in seen
            known = set(seen.get(cid, []))
            for j in jobs:
                if not TITLE_RE.search(j['title'] or ''): continue
                if not a.allow_senior and SENIOR_EXCLUDE_RE.search(j['title']): continue
                loc = j['location'] or ''
                if j['location'] and not INDIA_RE.search(loc): continue
                if not j['location'] and r['ats'] != 'html': continue
                p = j.get('posted_at')
                is_new_id = j['id'] not in known
                if p is not None:
                    take = p >= cutoff
                    why = 'posted_in_window' if take else ''
                else:
                    take = is_new_id and not first_time
                    why = 'new_since_last_run' if take else ''
                if take:
                    hits.append(dict(company=r['name'], category=r['category'], title=j['title'],
                                     location=loc or 'see posting', url=j['url'], ats=r['ats'],
                                     posted_at=p.isoformat() if p else '', reason=why,
                                     senior_flag='yes' if SENIOR_FLAG_RE.search(j['title']) else ''))
            seen[cid] = sorted(known | {j['id'] for j in jobs})[-2000:]
    # de-duplicate by url
    uniq = {h['url'] or (h['company'] + h['title']): h for h in hits}
    hits = sorted(uniq.values(), key=lambda h: (h['posted_at'] == '', h['posted_at']), reverse=False)
    hits.sort(key=lambda h: h['posted_at'], reverse=True)
    os.makedirs(a.out_dir, exist_ok=True)
    day = dt.datetime.now(dt.timezone(dt.timedelta(hours=5, minutes=30))).strftime('%Y-%m-%d')
    meta = dict(run_at_utc=now_utc().isoformat(), companies_checked=len(rows), failed=len(failed),
                requests=http.count, seconds=round(time.time() - t0), window_hours=a.hours, matches=len(hits))
    for name in (f'{day}.json', 'latest.json'):
        with open(os.path.join(a.out_dir, name), 'w', encoding='utf-8') as f:
            json.dump(dict(meta=meta, jobs=hits, failed_companies=failed), f, indent=1)
    for name in (f'{day}.csv', 'latest.csv'):
        with open(os.path.join(a.out_dir, name), 'w', newline='', encoding='utf-8') as f:
            w = csv.DictWriter(f, fieldnames=['company', 'category', 'title', 'location', 'url', 'ats',
                                              'posted_at', 'reason', 'senior_flag'])
            w.writeheader(); w.writerows(hits)
    with open(seen_path + '.tmp', 'w', encoding='utf-8') as f: json.dump(seen, f)
    os.replace(seen_path + '.tmp', seen_path)
    print(json.dumps(meta))

def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--companies', default=os.path.join(HERE, 'companies.csv'))
    ap.add_argument('--state-dir', default=os.path.join(HERE, 'state'))
    ap.add_argument('--out-dir', default=os.path.join(HERE, 'results'))
    ap.add_argument('--workers', type=int, default=16)
    ap.add_argument('--interval', type=float, default=0.3, help='min seconds between requests to one host')
    ap.add_argument('--limit', type=int, default=0, help='only the first N companies (testing)')
    sub = ap.add_subparsers(dest='cmd', required=True)
    d = sub.add_parser('detect'); d.add_argument('--redo', action='store_true'); d.add_argument('--no-probe', action='store_true')
    d.add_argument('--max-minutes', type=int, default=0, help='stop after N minutes; rerun continues')
    r = sub.add_parser('run'); r.add_argument('--hours', type=int, default=24); r.add_argument('--allow-senior', action='store_true')
    a = ap.parse_args()
    os.makedirs(a.state_dir, exist_ok=True)
    {'detect': cmd_detect, 'run': cmd_run}[a.cmd](a)

if __name__ == '__main__':
    main()
