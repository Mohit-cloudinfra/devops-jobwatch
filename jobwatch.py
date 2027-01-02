#!/usr/bin/env python3
"""jobwatch: watch company career pages / ATS boards for new DevOps, SRE,
cloud and platform roles in India.

Stdlib only (Python 3.9+). Commands:

  python3 jobwatch.py detect --auto  # nightly: finish/repair each company's job system
  python3 jobwatch.py run            # daily: list matching India roles posted in the last 24h
  python3 jobwatch.py health         # print the health summary of the last run

See README.md for details. Reads/writes files next to this script by default.
"""
import argparse, csv, concurrent.futures as cf, datetime as dt, gzip, html, json, random
import os, re, sys, threading, time, unicodedata, urllib.error, urllib.parse, urllib.request
from collections import Counter

VERSION = "2.4"
HERE = os.path.dirname(os.path.abspath(__file__))
# Generic, no personal details.
UA = "Mozilla/5.0 (compatible; jobwatch/2.2; reads public job listings)"
TIMEOUT = 20
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
COLS = ['company_id', 'name', 'category', 'tags', 'hq_country', 'india_cities', 'website', 'careers_url',
        'ats', 'ats_slug', 'ats_endpoint', 'detect_status', 'detected_at', 'sources']
PENDING = ('', 'pending_detect', 'seed_from_source', 'rediscover')
# Job systems whose sites refuse automated reads (Darwinbox sits behind a Cloudflare block that
# answers 403 to every non-browser client). They are not fetched daily; health lists them
# under cannot_read so they can be checked by hand.
BLOCKED_ATS = ('darwinbox', 'icims', 'successfactors')
BLOCKED_WHY = {
    'darwinbox': 'site blocks automated reads (Cloudflare)',
    # Checked from a GitHub runner on 2027-01-01: every iCIMS job-site name returned "no address"
    # to GitHub's machines (the same names are linked from the companies' own careers pages).
    'icims': "job site can't be reached from GitHub's machines",
    # Only the bare career{N}.successfactors.com address was found, which has no job list. Companies
    # whose own careers domain runs the SuccessFactors career site were moved to the 'rmk' reader.
    'successfactors': 'SuccessFactors login page only; job list needs a browser',
}
# Slower pacing for shared public lookup services used to find company websites.
# Workday sits behind Cloudflare, which answers 429 (too many requests) to most requests from
# GitHub's machines (seen 2027-01-01, at any pacing). One search per tenant, spaced out, from one
# machine; refused tenants get one retry after a pause and are otherwise left for the next run.
HOST_INTERVAL = {'www.wikidata.org': 1.5, 'autocomplete.clearbit.com': 0.6, 'myworkdayjobs.com': 1.5}
# Platforms that rate-limit one client across all of their tenants (Workday answered 429 when many
# tenants were read in parallel): their tenants share one request queue.
SHARED_HOSTS = [('.myworkdayjobs.com', 'myworkdayjobs.com')]

# Public ATS directory used to map company names to board slugs (CC BY 4.0, LastRound AI).
ATS_DIRECTORY_URL = ("https://datahub.io/lastroundai-hiring-data/lastroundai-hiring-data/_r/-/"
                     "ats-directory/lastroundai-ats-company-directory-2026-08.csv")

# ---------------------------------------------------------------- matching rules
TITLE_RE = re.compile(r"""\b(dev\s*-?\s*ops|devsecops|sre|site\s+reliability|reliability\s+engineer|
    platform\s+engineer|platform\s+engineering|cloud\s+(engineer|ops|operations|infrastructure|
    administrator|admin|support\s+engineer|devops|platform|architect)|infrastructure\s+engineer|
    infra\s+engineer|kubernetes|k8s|build\s+(and|&)\s+release|release\s+engineer|
    production\s+engineer|observability|aws\s+engineer|azure\s+engineer|gcp\s+engineer|
    terraform|ci\s*/\s*cd|mlops|systems?\s+reliability|cloud\s+native|
    (linux|unix)\s+(admin|administrator|administration|engineer|system\s+administrator|support\s+engineer)|
    sys\s*admin|system\s+administrator|systems\s+administrator|
    infrastructure\s+(specialist|administrator|analyst|operations|consultant|developer)|
    devops|gitops|openshift|eks|aks)\b""", re.I | re.X)
# Titles that look like matches but are not infrastructure roles.
TITLE_EXCLUDE_RE = re.compile(r'\b(sales|account\s+(executive|manager)|business\s+development|recruiter|'
                              r'talent\s+acquisition|marketing|intern(ship)?|trainer|instructor|teacher|'
                              r'faculty|mentor|content\s+writer)\b', re.I)
REMOTE_RE = re.compile(r'\b(remote|anywhere|work\s+from\s+home|wfh|hybrid)\b', re.I)
SENIOR_EXCLUDE_RE = re.compile(r"\b(principal|staff|director|head|vp|vice\s+president|distinguished|"
                               r"chief|senior\s+manager|manager)\b", re.I)
DATA_ROLE_RE = re.compile(r"\b(data\s+(platform|engineer|engineering|ops)|mlops|ml\s+ops|machine\s+learning|analytics)\b", re.I)

def likely_fit(title, exp_min):
    """Quick pre-check for the morning search: 'no' with a reason when the role is plainly not his
    (senior title, asks 4+ years, data/ML role). It never drops a job; the search still opens the page."""
    why = []
    if SENIOR_FLAG_RE.search(title or ''): why.append('senior title')
    if exp_min is not None and exp_min > 3: why.append(f'asks {exp_min:g}+ years')
    if DATA_ROLE_RE.search(title or ''): why.append('data/ML role')
    return ('no' if why else 'yes'), '; '.join(why)

SENIOR_FLAG_RE = re.compile(r"\b(senior|sr\.?|lead|architect|iii|iv)\b", re.I)
INDIA_RE = re.compile(r"""\b(india|bengaluru|bangalore|hyderabad|secunderabad|pune|chennai|mumbai|
    navi\s+mumbai|thane|gurugram|gurgaon|noida|greater\s+noida|delhi|new\s+delhi|ncr|kolkata|
    ahmedabad|gandhinagar|gift\s+city|kochi|cochin|trivandrum|thiruvananthapuram|coimbatore|
    jaipur|chandigarh|mohali|indore|bhopal|nagpur|vizag|visakhapatnam|vijayawada|guntur|
    mysore|mysuru|mangalore|mangaluru|bhubaneswar|lucknow|surat|vadodara|madurai|hubli|
    karnataka|telangana|maharashtra|tamil\s+nadu|kerala|haryana|andhra\s+pradesh|gujarat)\b""",
                      re.I | re.X)

# Fit score: Sai's core skills. Lambda / DynamoDB are deliberately not boosted.
SKILLS = [  # (name, regex, points)
    ('terraform', re.compile(r'\bterraform\b|\bopentofu\b', re.I), 15),
    ('kubernetes', re.compile(r'\bkubernetes\b|\bk8s\b|\beks\b|\baks\b|\bgke\b|\bhelm\b|\bopenshift\b', re.I), 15),
    ('aws', re.compile(r'\baws\b|amazon web services|\bec2\b|\bcloudformation\b', re.I), 13),
    ('docker', re.compile(r'\bdocker\b|\bcontainers?\b|\bpodman\b', re.I), 12),
    ('linux', re.compile(r'\blinux\b|\bunix\b|\brhel\b|\bubuntu\b|\bbash\b|shell scripting', re.I), 12),
    ('prometheus', re.compile(r'\bprometheus\b', re.I), 10),
    ('grafana', re.compile(r'\bgrafana\b', re.I), 8),
]
CORE_TITLE_RE = re.compile(r'\b(dev\s*-?\s*ops|sre|site\s+reliability|platform\s+engineer|cloud\s+engineer|'
                           r'infrastructure\s+engineer|kubernetes|linux\s+(admin|administrator|engineer))\b', re.I)
MAX_EXP_KEEP = 4          # minimum stated experience above this -> dropped
EXP_RE = re.compile(r'(\d{1,2}(?:\.\d)?)\s*\+?\s*(?:(?:-|–|—|to)\s*(\d{1,2}(?:\.\d)?)\s*\+?\s*)?'
                    r'(?:years?|yrs?)\b', re.I)

# ---------------------------------------------------------------- polite HTTP
class Http:
    """Per-host rate limiting, retries with exponential backoff + jitter, Retry-After,
    per-request timeouts. Never raises. Optional URL rewrite for offline tests."""
    def __init__(self, per_host_interval=0.3, rewrite=None):
        self.interval = per_host_interval
        self.rewrite = rewrite or os.environ.get("JOBWATCH_URL_REWRITE")
        self.lock = threading.Lock()
        self.next_ok = {}
        self.count = 0
        self.local = threading.local()   # last status/error seen by this thread

    def _wait(self, host):
        for suffix, key in SHARED_HOSTS:          # one queue for all tenants of a shared platform
            if host.endswith(suffix): host = key; break
        gap = max(self.interval, HOST_INTERVAL.get(host, 0)) if self.interval else 0
        with self.lock:
            now = time.monotonic()
            t = max(now, self.next_ok.get(host, 0))
            self.next_ok[host] = t + gap
            self.count += 1
        if t > now:
            time.sleep(t - now)

    def _backoff(self, host, attempt, retry_after=None, status=0):
        delay = min(30.0, (2 ** attempt) + random.uniform(0, 1))
        if status == 429 and any(host.endswith(sfx) for sfx, _ in SHARED_HOSTS):
            delay = 15.0 + 10 * attempt + random.uniform(0, 3)   # Cloudflare rate limit: wait it out
        if retry_after:
            try: delay = min(60.0, max(delay, float(retry_after)))
            except ValueError: pass
        for suffix, key in SHARED_HOSTS:
            if host.endswith(suffix): host = key; break
        with self.lock:   # also slow every other request to this host
            self.next_ok[host] = max(self.next_ok.get(host, 0), time.monotonic() + delay)
        time.sleep(delay)

    def get(self, url, data=None, headers=None, accept="application/json", timeout=TIMEOUT, tries=3):
        """Returns (status, text). status 0 on network error."""
        real = url
        if self.rewrite:  # tests: http://127.0.0.1:PORT/<host>/<path>
            p = urllib.parse.urlsplit(url)
            url = self.rewrite.rstrip('/') + '/' + p.netloc + (p.path or '/') + ('?' + p.query if p.query else '')
        host = urllib.parse.urlsplit(real).netloc
        h = {"User-Agent": UA, "Accept": accept, "Accept-Encoding": "gzip"}
        if headers: h.update(headers)
        body = None
        if data is not None:
            body = json.dumps(data).encode(); h["Content-Type"] = "application/json"
        status, err = 0, ''
        for attempt in range(tries):
            self._wait(host)
            try:
                req = urllib.request.Request(url, data=body, headers=h)
                with urllib.request.urlopen(req, timeout=timeout) as r:
                    raw = r.read(5_000_000)
                    if r.headers.get("Content-Encoding") == "gzip" or raw[:2] == b'\x1f\x8b':
                        raw = gzip.decompress(raw)
                    self.local.status, self.local.error = r.status, ''
                    self.local.final_url = r.geturl() if not self.rewrite else real
                    return r.status, raw.decode("utf-8", "replace")
            except urllib.error.HTTPError as e:
                status, err = e.code, f"http_{e.code}"
                if e.code == 429 and any(host.endswith(sfx) for sfx, _ in SHARED_HOSTS):
                    break   # Cloudflare refuses this machine's address; retrying now only adds load
                if e.code in (408, 425, 429, 500, 502, 503, 504) and attempt < tries - 1:
                    self._backoff(host, attempt, e.headers.get('Retry-After') if e.headers else None, e.code)
                    continue
                break
            except Exception as e:
                status, err = 0, type(e).__name__
                if attempt < min(tries, 2) - 1:
                    self._backoff(host, attempt); continue
                break
        self.local.status, self.local.error = status, err
        return status, ""

    def json(self, url, **kw):
        st, txt = self.get(url, **kw)
        if st != 200: return st, None
        try: return st, json.loads(txt)
        except Exception:
            self.local.error = 'bad_json'
            return st, None

    def final_url(self, default=''):
        return getattr(self.local, 'final_url', '') or default

    def last_error(self):
        return getattr(self.local, 'error', '') or 'no_data'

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
def today_ist(): return dt.datetime.now(IST).strftime('%Y-%m-%d')
def morning_date():
    """The morning a run is for: runs from noon IST onwards count for the next morning."""
    n = dt.datetime.now(IST)
    return (n + dt.timedelta(days=1) if n.hour >= 12 else n).strftime('%Y-%m-%d')

def previous_day(day):
    return (dt.date.fromisoformat(day) - dt.timedelta(days=1)).isoformat()

def strip_html(s):
    s = html.unescape(s or '')
    s = re.sub(r'<(script|style)[^>]*>.*?</\1>', ' ', s, flags=re.S | re.I)
    s = re.sub(r'<[^>]+>', ' ', s)
    return re.sub(r'\s+', ' ', html.unescape(s)).strip()

def read_companies(path):
    with open(path, newline='', encoding='utf-8') as f:
        rows = list(csv.DictReader(f))
    for r in rows:
        for c in COLS: r[c] = r.get(c) or ''
    return rows

def write_companies(path, rows):
    tmp = path + '.tmp'
    with open(tmp, 'w', newline='', encoding='utf-8') as f:
        w = csv.DictWriter(f, fieldnames=COLS); w.writeheader()
        for r in rows: w.writerow({c: r.get(c, '') for c in COLS})
    os.replace(tmp, path)

def load_json(path, default):
    try:
        with open(path, encoding='utf-8') as f: return json.load(f)
    except (OSError, ValueError):
        return default

def save_json(path, obj, indent=None):
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f: json.dump(obj, f, indent=indent)
    os.replace(tmp, path)

# ---------------------------------------------------------------- ATS adapters
# Each fetch_* returns a list of dicts: id, title, location, url, posted_at (datetime|None),
# and optionally desc (plain text) and salary (text). None means the fetch failed.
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
    if not isinstance(d, dict): return None
    out = []
    for j in d.get('jobs', []):
        out.append(dict(id=str(j.get('id')), title=j.get('title', ''),
                        location=(j.get('location') or {}).get('name', ''),
                        url=j.get('absolute_url', ''),
                        posted_at=parse_iso(j.get('first_published')),
                        updated_at=parse_iso(j.get('updated_at'))))
    return out

def lever_salary(sr):
    if not isinstance(sr, dict) or not sr.get('min'): return ''
    return f"{sr.get('currency', '')} {sr.get('min')}-{sr.get('max', '')} {sr.get('interval', '')}".strip()

def fetch_lever(http, ep):
    st, d = http.json(ep)
    if not isinstance(d, list): return None
    out = []
    for j in d:
        cat = j.get('categories') or {}
        locs = [cat.get('location') or ''] + list(cat.get('allLocations') or [])
        ts = j.get('createdAt')
        desc = ' '.join([j.get('descriptionPlain') or '', j.get('additionalPlain') or ''] +
                        [strip_html(x.get('content', '')) for x in (j.get('lists') or []) if isinstance(x, dict)])
        out.append(dict(id=j.get('id', ''), title=j.get('text', ''),
                        location='; '.join(x for x in dict.fromkeys(locs) if x) + (' ' + (j.get('country') or '')),
                        url=j.get('hostedUrl', ''), desc=desc.strip(), salary=lever_salary(j.get('salaryRange')),
                        posted_at=dt.datetime.fromtimestamp(ts / 1000, dt.timezone.utc) if ts else None))
    return out

def fetch_ashby(http, ep):
    st, d = http.json(ep + ('&' if '?' in ep else '?') + 'includeCompensation=true')
    if not isinstance(d, dict): return None
    out = []
    for j in d.get('jobs', []):
        if j.get('isListed') is False: continue
        locs = [j.get('location') or ''] + [x.get('location', '') for x in (j.get('secondaryLocations') or [])]
        country = (((j.get('address') or {}).get('postalAddress') or {}).get('addressCountry')) or ''
        comp = j.get('compensation') or {}
        out.append(dict(id=j.get('id', ''), title=j.get('title', ''),
                        location='; '.join(x for x in locs if x) + (' ' + country if country else ''),
                        url=j.get('jobUrl', ''), posted_at=parse_iso(j.get('publishedAt')),
                        desc=j.get('descriptionPlain') or strip_html(j.get('descriptionHtml', '')),
                        salary=comp.get('compensationTierSummary') or comp.get('scrapeableCompensationSalarySummary') or ''))
    return out

def fetch_smartrecruiters(http, ep):
    out, offset = [], 0
    while True:
        st, d = http.json(ep + f"&offset={offset}")
        if not isinstance(d, dict): return out or None
        for j in d.get('content', []):
            loc = j.get('location') or {}
            out.append(dict(id=j.get('id', ''), title=j.get('name', ''),
                            location=', '.join(x for x in [loc.get('city'), loc.get('region'),
                                                           'India' if (loc.get('country') or '').lower() == 'in' else loc.get('country')] if x),
                            url=f"https://jobs.smartrecruiters.com/{j.get('company', {}).get('identifier', '')}/{j.get('id', '')}",
                            posted_at=parse_iso(j.get('releasedDate'))))
        offset += 100
        if offset >= d.get('totalFound', 0) or offset > 1000: return out

# One OR search per tenant (Workday's search understands OR), newest pages first. Six separate
# searches per tenant used to trip Cloudflare's rate limit.
WD_QUERY = ('devops OR sre OR "site reliability" OR kubernetes OR "platform engineer" OR "cloud engineer" OR '
            '"cloud operations" OR "infrastructure engineer" OR "linux administrator" OR "system administrator" OR terraform')
WD_PAGES = 3
def fetch_workday(http, ep):
    # ep = https://{tenant}.wd{n}.myworkdayjobs.com/wday/cxs/{tenant}/{site}/jobs
    host = urllib.parse.urlsplit(ep)
    site = ep.rstrip('/').split('/')[-2]
    out, seen = [], set()
    for page in range(WD_PAGES):
        st, d = http.json(ep, data={"appliedFacets": {}, "limit": 20, "offset": 20 * page, "searchText": WD_QUERY})
        if not isinstance(d, dict):
            if page == 0: return None
            break
        posts = d.get('jobPostings') or []
        for j in posts:
            path = j.get('externalPath', '')
            if path in seen: continue
            seen.add(path)
            out.append(dict(id=path, title=j.get('title', ''), location=j.get('locationsText', ''),
                            url=f"{host.scheme}://{host.netloc}/{site}{path}",
                            posted_at=workday_posted(j.get('postedOn', ''))))
        if len(posts) < 20 or 20 * (page + 1) >= (d.get('total') or 0): break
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
# A link on a careers page counts as a job only if it reads like a job title and points at a job
# page. Without this, service pages ("DevOps Consulting"), blog posts and "Hire DevOps engineers"
# pages were reported as jobs (22 of 25 matches on 28 Dec 2026).
ROLE_NOUN_RE = re.compile(r'\b(engineers?|administrators?|admins?|architects?|developers?|specialists?|leads?|'
                          r'analysts?|associates?|consultants?|operators?|trainees?|freshers?|executives?|'
                          r'sres?|sysadmins?|technicians?|interns?)\b', re.I)
NOT_JOB_LABEL_RE = re.compile(r'\b(hire|hiring\s+company|consulting|services?|solutions?|as\s+a\s+service|'
                              r'outsourc\w*|agency|company\s+in|companies|managed|case\s+stud\w*|learn\s+more|'
                              r'read\s+more|blog|guide|how\s+to|what\s+is|course|training|certification|'
                              r'tutorial|webinar|whitepaper|cost|pricing)\b', re.I)
NOT_JOB_SEGS = {'blog', 'blogs', 'service', 'services', 'solution', 'solutions', 'case-studies', 'case-study',
                'casestudies', 'resources', 'resource', 'news', 'insights', 'insight', 'work', 'portfolio',
                'industries', 'industry', 'products', 'product', 'technologies', 'technology', 'expertise',
                'offerings', 'what-we-do', 'webinars', 'events', 'podcast', 'podcasts', 'articles', 'article',
                'learn', 'docs', 'documentation', 'about', 'about-us', 'partners', 'partner', 'tag', 'tags',
                'category', 'author', 'glossary', 'academy', 'courses', 'course', 'training', 'press', 'media',
                'success-stories', 'clients', 'our-services', 'capabilities', 'cloud-consulting-services'}
JOB_URL_RE = re.compile(r'job|career|opening|position|vacanc|requisition|apply|opportunit|recruit|hiring|'
                        r'gh_jid|[?&]jid=|/role', re.I)
JOB_HOST_RE = re.compile(r'zohorecruit|keka\.com|greenhouse\.io|lever\.co|ashbyhq|workable|smartrecruiters|'
                         r'freshteam|darwinbox|wellfound|instahyre|naukri|breezy\.hr|recruitee|icims|'
                         r'myworkdayjobs|successfactors|bamboohr|jobvite|teamtailor|personio|hirist|cutshort|'
                         r'oraclecloud\.com|kekahire|springrecruit|turbohire', re.I)
def looks_like_job_link(label, url):
    if not ROLE_NOUN_RE.search(label) or NOT_JOB_LABEL_RE.search(label): return False
    u = urllib.parse.urlsplit(url)
    if u.scheme not in ('http', 'https'): return False
    segs = [x.lower() for x in u.path.split('/') if x]
    if any(x in NOT_JOB_SEGS or x.startswith(('hire', 'blog')) or 'case-stud' in x for x in segs): return False
    return bool(JOB_HOST_RE.search(u.netloc) or JOB_URL_RE.search(u.path + '?' + u.query))

def fetch_html(http, ep):
    """Generic careers page: JSON-LD JobPosting blocks + anchor texts that look like job titles.
    Usually no dates, so newness comes from the seen-jobs file."""
    st, txt = http.get(ep, accept="text/html,application/xhtml+xml")
    if st != 200 or not txt: return None
    out = []
    for block in re.findall(r'<script[^>]+application/ld\+json[^>]*>(.*?)</script>', txt, re.S | re.I):
        try: data = json.loads(block)
        except Exception: continue
        for it in (data if isinstance(data, list) else data.get('@graph', [data]) if isinstance(data, dict) else []):
            if isinstance(it, dict) and it.get('@type') == 'JobPosting':
                loc = json.dumps(it.get('jobLocation', ''))
                sal = it.get('baseSalary')
                out.append(dict(id=it.get('url') or it.get('title', ''), title=it.get('title', ''),
                                location=loc, url=it.get('url', ep), posted_at=parse_iso(it.get('datePosted')),
                                desc=strip_html(it.get('description', '')),
                                salary=json.dumps(sal)[:200] if sal else ''))
    for href, label in LINK_RE.findall(txt):
        label = html.unescape(re.sub(r'<[^>]+>', ' ', label)).strip()
        label = re.sub(r'\s+', ' ', label)
        if 4 < len(label) < 140 and TITLE_RE.search(label):
            url = urllib.parse.urljoin(ep, html.unescape(href))   # id keeps any #fragment, as before 2.2
            if looks_like_job_link(label, url.split('#')[0]):
                out.append(dict(id=url, title=label, location='', url=url, posted_at=None))
    return out

def parse_date_any(s):
    """ISO timestamps plus plain dates such as 2026-12-20, 12/20/2026, 20-12-2026, Dec 20, 2026."""
    if not s: return None
    d = parse_iso(str(s).replace('+0000', '+00:00'))
    if d: return d
    for fmt in ('%Y-%m-%d', '%m/%d/%Y', '%d-%m-%Y', '%d/%m/%Y', '%b %d, %Y', '%d %b %Y', '%B %d, %Y'):
        try: return dt.datetime.strptime(str(s).strip()[:20], fmt).replace(tzinfo=dt.timezone.utc)
        except ValueError: pass
    return None

def fetch_zoho(http, ep):
    """Zoho Recruit careers page: the job list is embedded as JSON in <input id="jobs" value="...">."""
    st, txt = http.get(ep, accept="text/html,application/xhtml+xml")
    if st == 200 and 'does not exist' in txt[:20000] and '.zohorecruit.in' in ep:
        # Detection used to write every Zoho board as .in; many live on .com or .eu
        for dom in ('.zohorecruit.com', '.zohorecruit.eu'):
            alt = ep.replace('.zohorecruit.in', dom)
            st, txt = http.get(alt, accept="text/html,application/xhtml+xml")
            if st == 200 and 'does not exist' not in txt[:20000]: ep = alt; break
    if st != 200 or not txt: return None
    m = (re.search(r'<input[^>]+id=["\']jobs["\'][^>]*value=["\']([^"\']*)["\']', txt) or
         re.search(r'<input[^>]+value=["\']([^"\']*)["\'][^>]*id=["\']jobs["\']', txt))
    if not m: return None
    try: data = json.loads(html.unescape(m.group(1)))
    except ValueError: return None
    base = ep.split('/jobs/')[0]
    out = []
    for j in data if isinstance(data, list) else []:
        if j.get('Publish') is False: continue
        title = j.get('Posting_Title') or j.get('Job_Opening_Name') or ''
        slug = re.sub(r'[^A-Za-z0-9]+', '-', title).strip('-')
        loc = ', '.join(str(x) for x in (j.get('City'), j.get('State'), j.get('Country')) if x)
        if j.get('Remote_Job') is True: loc = (loc + ' (remote)').strip()
        out.append(dict(id=str(j.get('id', '')), title=title, location=loc,
                        url=f"{base}/jobs/Careers/{j.get('id', '')}/{slug}?source=CareerSite",
                        posted_at=parse_date_any(j.get('Date_Opened')),
                        desc=(f"Experience: {j.get('Work_Experience') or ''}. " + strip_html(j.get('Job_Description') or '')).strip()))
    return out

def fetch_freshteam(http, ep):
    """Freshteam public widget feed: https://{slug}.freshteam.com/hire/widgets/jobs.json"""
    st, d = http.json(ep)
    if not isinstance(d, dict) or 'jobs' not in d: return None
    branches = {b.get('id'): b for b in d.get('branches') or [] if isinstance(b, dict)}
    out = []
    for j in d.get('jobs') or []:
        if j.get('deleted'): continue
        b = branches.get(j.get('branch_id')) or {}
        loc = b.get('location') or ', '.join(x for x in (b.get('city'), b.get('country_code')) if x)
        if j.get('remote'): loc = f"{loc}; remote {j.get('preferred_remote_job_locations') or ''}".strip('; ')
        out.append(dict(id=str(j.get('id', '')), title=j.get('title', ''), location=loc,
                        url=j.get('url', ''), posted_at=parse_iso(j.get('created_at')),
                        desc=strip_html(j.get('description', '')),
                        salary=str(j.get('ctc_details') or '') if j.get('show_ctc_in_portal') else ''))
    return out

PHENOM_SEARCHES = ["devops", "site reliability", "cloud", "kubernetes", "platform engineer", "infrastructure", "linux"]
def fetch_phenom(http, ep):
    """Phenom career sites. ep = https://{host}/widgets#{country}/{lang}, e.g. .../widgets#us/en_us.
    The site's own search API, filtered to India, a few infra keywords, newest first."""
    url, _, frag = ep.partition('#')
    country, _, lang = frag.partition('/')
    host = urllib.parse.urlsplit(url)
    out, seen, any_ok = [], set(), False
    for kw in PHENOM_SEARCHES:
        st, d = http.json(url, data={
            "lang": lang or "en_us", "deviceType": "desktop", "country": country or "us",
            "pageName": "search-results", "ddoKey": "refineSearch", "sortBy": "Most recent", "subsearch": "",
            "from": 0, "jobs": True, "counts": False, "all_fields": ["country"], "size": 50, "clearAll": False,
            "jdsource": "facets", "isSliderEnable": False, "keywords": kw, "global": True,
            "selected_fields": {"country": ["India"]}})
        try: jobs = d['refineSearch']['data']['jobs']
        except (TypeError, KeyError):
            if not any_ok and kw == PHENOM_SEARCHES[0]: return None
            continue
        any_ok = True
        for j in jobs or []:
            jid = str(j.get('jobSeqNo') or j.get('jobId') or '')
            if not jid or jid in seen: continue
            seen.add(jid)
            path_lang = (lang or 'en_us').split('_')[0]
            out.append(dict(id=jid, title=j.get('title', ''),
                            location='; '.join(j.get('multi_location') or []) or j.get('location') or j.get('country') or '',
                            url=f"{host.scheme}://{host.netloc}/{country or 'us'}/{path_lang}/job/{j.get('jobId', '')}",
                            posted_at=parse_date_any(j.get('postedDate') or j.get('dateCreated')),
                            desc=j.get('descriptionTeaser') or ''))
    return out

ORACLE_SEARCHES = ["devops", "site reliability", "cloud", "kubernetes", "platform", "infrastructure", "linux"]
def fetch_oracle(http, ep):
    """Oracle Recruiting Cloud. ep = https://{pod}.fa.{dc}.oraclecloud.com/...|{siteNumber}"""
    base, _, site = ep.partition('|')
    host = urllib.parse.urlsplit(base)
    root = f"{host.scheme}://{host.netloc}"
    out, seen, any_ok = [], set(), False
    for kw in ORACLE_SEARCHES:
        q = urllib.parse.quote(f'"{kw}"')
        st, d = http.json(f"{root}/hcmRestApi/resources/latest/recruitingCEJobRequisitions?onlyData=true"
                          f"&expand=requisitionList.secondaryLocations&finder=findReqs;siteNumber={site},"
                          f"limit=50,keyword={q},sortBy=POSTING_DATES_DESC")
        items = (d or {}).get('items') if isinstance(d, dict) else None
        if not items:
            if not any_ok and kw == ORACLE_SEARCHES[0] and not isinstance(d, dict): return None
            continue
        any_ok = True
        for r in items[0].get('requisitionList') or []:
            rid = str(r.get('Id', ''))
            if not rid or rid in seen: continue
            seen.add(rid)
            locs = [r.get('PrimaryLocation') or ''] + [x.get('Name', '') for x in r.get('secondaryLocations') or [] if isinstance(x, dict)]
            if (r.get('PrimaryLocationCountry') or '').upper() == 'IN': locs.append('India')
            out.append(dict(id=rid, title=r.get('Title', ''), location='; '.join(x for x in locs if x),
                            url=f"{root}/hcmUI/CandidateExperience/en/sites/{site}/job/{rid}",
                            posted_at=parse_date_any(r.get('PostedDate')),
                            desc=r.get('ShortDescriptionStr') or ''))
    return out

RADANCY_SEARCHES = ["devops", "site reliability", "cloud engineer", "kubernetes", "platform engineer", "infrastructure", "linux"]
def fetch_radancy(http, ep):
    """Radancy / TalentBrew career sites. ep = https://{host}/{prefix}/search-jobs
    Keyword searches; job links look like /{prefix}/job/{city}/{title}/{org}/{id}."""
    out, seen, any_ok = [], set(), False
    for kw in RADANCY_SEARCHES:
        st, txt = http.get(f"{ep}?k={urllib.parse.quote(kw)}&l=India", accept="text/html,application/xhtml+xml")
        if st != 200 or not txt:
            if not any_ok and kw == RADANCY_SEARCHES[0]: return None
            continue
        any_ok = True
        for href, label in LINK_RE.findall(txt):
            m = re.search(r'/job/([^/]+)/[^/]+/\d+/(\d+)', href)
            if not m or m.group(2) in seen: continue
            seen.add(m.group(2))
            title = re.sub(r'\s+', ' ', html.unescape(re.sub(r'<[^>]+>', ' ', label))).strip()
            out.append(dict(id=m.group(2), title=title, location=m.group(1).replace('-', ' ').title(),
                            url=urllib.parse.urljoin(ep, html.unescape(href)), posted_at=None))
    return out

def fetch_keka(http, ep):
    """Keka careers: the page shell names a portal id; its job list is
    https://{slug}.keka.com/careers/api/embedjobs/default/active/{id}"""
    base = ep.split('/careers')[0]
    st, txt = http.get(base + '/careers/', accept="text/html,application/xhtml+xml")
    if st != 200 or not txt: return None
    m = (re.search(r'/ats/documents/([0-9a-f-]{36})/careerportal', txt) or re.search(r"identifier:\s*'([0-9a-f-]{36})'", txt)
         or re.search(r'/ats/documents/([0-9a-f-]{36})/', txt))   # newer shells only show it in the logo path
    if not m: return None
    st, d = http.json(f"{base}/careers/api/embedjobs/default/active/{m.group(1)}")
    if not isinstance(d, list): return None
    out = []
    for j in d:
        locs = []
        for l in j.get('jobLocations') or []:
            if isinstance(l, dict):
                locs.append(', '.join(x for x in (l.get('city') or l.get('name'), l.get('countryName')) if x))
        sr = j.get('salaryRange') or {}
        sal = (f"{sr.get('currency', '')} {sr.get('min')}-{sr.get('max')}" if isinstance(sr, dict) and sr.get('min') else '')
        out.append(dict(id=str(j.get('id', '')), title=j.get('title', ''), location='; '.join(x for x in locs if x),
                        url=f"{base}/careers/jobdetails/{j.get('id', '')}", posted_at=parse_iso(j.get('publishedOn')),
                        desc=f"Experience: {j.get('experience') or ''}. {j.get('excerpt') or strip_html(j.get('description', ''))}",
                        salary=sal))
    return out

def fetch_breezy(http, ep):
    """Breezy HR public feed: https://{slug}.breezy.hr/json"""
    st, d = http.json(ep)
    if not isinstance(d, list): return None
    out = []
    for j in d:
        locs = [x.get('name', '') + ' ' + ((x.get('country') or {}).get('name') or '') for x in j.get('locations') or []]
        loc = j.get('location') or {}
        locs.append(loc.get('name', '') + ' ' + ((loc.get('country') or {}).get('name') or '') +
                    (' remote' if loc.get('is_remote') else ''))
        out.append(dict(id=j.get('id', ''), title=j.get('name', ''), location='; '.join(dict.fromkeys(x.strip() for x in locs if x.strip())),
                        url=j.get('url', ''), posted_at=parse_iso(j.get('published_date')), salary=j.get('salary') or ''))
    return out

def fetch_recruitee(http, ep):
    """Recruitee public offers API: https://{slug}.recruitee.com/api/offers/"""
    st, d = http.json(ep)
    if not isinstance(d, dict) or 'offers' not in d: return None
    out = []
    for j in d.get('offers') or []:
        loc = ', '.join(x for x in (j.get('city'), j.get('country')) if x) + (' remote' if j.get('remote') else '')
        out.append(dict(id=str(j.get('id', '')), title=j.get('title', ''), location=loc,
                        url=j.get('careers_url', ''), posted_at=parse_date_any(j.get('published_at') or j.get('created_at')),
                        desc=strip_html(j.get('description', '') + ' ' + j.get('requirements', ''))))
    return out

def fetch_bamboohr(http, ep):
    """BambooHR careers: https://{slug}.bamboohr.com/careers/list (JSON). The list has no dates, so
    the few jobs whose title matches get their detail call, which carries datePosted."""
    st, d = http.json(ep)
    if not isinstance(d, dict) or 'result' not in d: return None
    base = ep.rsplit('/list', 1)[0]
    out = []
    for j in d.get('result') or []:
        loc = j.get('atsLocation') or j.get('location') or {}
        place = ', '.join(str(x) for x in (loc.get('city'), loc.get('state'), loc.get('country')) if x) if isinstance(loc, dict) else ''
        if j.get('isRemote'): place = (place + ' remote').strip()
        title, jid = j.get('jobOpeningName', ''), str(j.get('id', ''))
        posted = None
        if TITLE_RE.search(title):
            st2, dd = http.json(f"{base}/{jid}/detail")
            posted = parse_date_any(((dd or {}).get('result') or {}).get('jobOpening', {}).get('datePosted')) if isinstance(dd, dict) else None
        out.append(dict(id=jid, title=title, location=place, url=f"{base}/{jid}", posted_at=posted))
    return out

RMK_SEARCHES = ["devops", "site reliability", "kubernetes", "cloud", "platform", "linux", "infrastructure"]
RMK_ROW_RE = re.compile(r'<tr[^>]*class="[^"]*data-row[^"]*"[^>]*>(.*?)</tr>', re.S | re.I)
def fetch_rmk(http, ep):
    """SAP SuccessFactors career sites (Recruiting Marketing, "RMK") on the company's own domain.
    ep = https://{host}/search/ ; keyword searches, newest first. Rows carry title, location, date."""
    out, seen, any_ok = [], set(), False
    for kw in RMK_SEARCHES:
        st, txt = http.get(f"{ep}?q={urllib.parse.quote(kw)}&sortColumn=referencedate&sortDirection=desc",
                           accept="text/html,application/xhtml+xml")
        if st != 200 or not txt:
            if not any_ok and kw == RMK_SEARCHES[0]: return None
            continue
        if 'jobTitle-link' not in txt and 'data-row' not in txt:
            if not any_ok and kw == RMK_SEARCHES[0] and 'rmk' not in txt.lower(): return None
            continue
        any_ok = True
        for row in RMK_ROW_RE.findall(txt):
            m = re.search(r'<a[^>]+href="([^"]*/job/[^"]+)"[^>]*class="[^"]*jobTitle-link[^"]*"[^>]*>(.*?)</a>', row, re.S) or \
                re.search(r'<a[^>]+class="[^"]*jobTitle-link[^"]*"[^>]*href="([^"]*/job/[^"]+)"[^>]*>(.*?)</a>', row, re.S)
            if not m: continue
            href = html.unescape(m.group(1))
            jid = (re.search(r'/(\d{6,})/?$', href) or re.search(r'(.*)', href)).group(1)
            if jid in seen: continue
            seen.add(jid)
            loc = re.search(r'class="[^"]*jobLocation[^"]*"[^>]*>(.*?)</span>', row, re.S)
            date = re.search(r'class="[^"]*jobDate[^"]*"[^>]*>(.*?)</span>', row, re.S)
            d = parse_date_any(strip_html(date.group(1))) if date else None
            out.append(dict(id=jid, title=strip_html(m.group(2)), location=strip_html(loc.group(1)) if loc else '',
                            url=urllib.parse.urljoin(ep, href), posted_at=d))
    return out

FETCHERS = {'greenhouse': fetch_greenhouse, 'lever': fetch_lever, 'lever_eu': fetch_lever,
            'ashby': fetch_ashby, 'smartrecruiters': fetch_smartrecruiters,
            'workday': fetch_workday, 'html': fetch_html, 'zoho': fetch_zoho, 'freshteam': fetch_freshteam,
            'phenom': fetch_phenom, 'oracle': fetch_oracle, 'keka': fetch_keka, 'radancy': fetch_radancy, 'breezy': fetch_breezy,
            'recruitee': fetch_recruitee, 'rmk': fetch_rmk, 'bamboohr': fetch_bamboohr}
# Hosted job pages with no reader of their own (iCIMS, Workable, SuccessFactors) are read as plain pages.
def fetcher_for(ats): return FETCHERS.get(ats, fetch_html)
DATED_ATS = ('greenhouse', 'lever', 'lever_eu', 'ashby', 'smartrecruiters', 'workday', 'phenom', 'oracle',
             'freshteam', 'breezy', 'recruitee', 'keka', 'rmk')

def detail_text(http, ats, ep, job):
    """Job description for the few jobs that already matched (to read experience and salary)."""
    try:
        if ats == 'greenhouse':
            st, d = http.json(f"{ep}/{job['id']}")
            if isinstance(d, dict): return strip_html(d.get('content', ''))
        elif ats == 'workday':
            base = ep[:-len('/jobs')] if ep.endswith('/jobs') else ep
            st, d = http.json(base + job['id'])
            if isinstance(d, dict): return strip_html((d.get('jobPostingInfo') or {}).get('jobDescription', ''))
        elif ats == 'smartrecruiters':
            m = re.search(r'/companies/([^/]+)/postings', ep)
            if m:
                st, d = http.json(f"https://api.smartrecruiters.com/v1/companies/{m.group(1)}/postings/{job['id']}")
                if isinstance(d, dict):
                    secs = ((d.get('jobAd') or {}).get('sections') or {})
                    return ' '.join(strip_html((v or {}).get('text', '')) for v in secs.values() if isinstance(v, dict))
    except Exception:
        pass
    return ''

# ---------------------------------------------------------------- job scoring
def parse_experience(text):
    """Return (min_years, max_years) stated near the word 'experience', or (None, None)."""
    if not text: return None, None
    lows, highs = [], []
    for m in EXP_RE.finditer(text):
        ctx = text[max(0, m.start() - 80): m.end() + 80].lower()
        if 'experienc' not in ctx and ' exp' not in ctx: continue
        lo = float(m.group(1)); hi = float(m.group(2)) if m.group(2) else None
        if lo > 25 or (hi is not None and (hi < lo or hi > 30)): continue
        lows.append(lo)
        if hi is not None: highs.append(hi)
    if not lows: return None, None
    lo = max(lows)                     # the overall requirement is usually the largest minimum
    hi = max(highs) if highs else None
    if hi is not None and hi < lo: hi = None
    return lo, hi

SAL_LPA_RE = re.compile(r'(?:₹|rs\.?|inr)?\s*(\d{1,3}(?:\.\d{1,2})?)\s*(?:-|–|—|to)\s*(?:₹|rs\.?|inr)?\s*'
                        r'(\d{1,3}(?:\.\d{1,2})?)\s*(?:lpa|lakhs?|lacs?|l\.?p\.?a\.?)(?![a-z])', re.I)
SAL_LPA1_RE = re.compile(r'(?:up\s*to|upto|max(?:imum)?|ctc[^0-9]{0,15})\s*(?:₹|rs\.?|inr)?\s*(\d{1,3}(?:\.\d{1,2})?)\s*'
                         r'(?:lpa|lakhs?|lacs?)(?![a-z])', re.I)
SAL_INR_RE = re.compile(r'(?:₹|inr|rs\.?)\s*([\d,]{6,})\s*(?:-|–|—|to)\s*(?:₹|inr|rs\.?)?\s*([\d,]{6,})', re.I)
SAL_M_RE = re.compile(r'(?:₹|inr)\s*(\d+(?:\.\d+)?)\s*([mk])\s*(?:-|–|—|to)\s*(?:₹|inr)?\s*(\d+(?:\.\d+)?)\s*([mk])', re.I)
LEVER_INR_RE = re.compile(r'INR\s+(\d+)-(\d+)\s+per-year', re.I)

def parse_salary(salary_text, desc):
    """Return (text, lpa_min, lpa_max). Only INR yearly figures are converted to LPA."""
    st = (salary_text or '').strip()
    m = LEVER_INR_RE.match(st)
    if m: return st, round(int(m.group(1)) / 1e5, 1), round(int(m.group(2)) / 1e5, 1)
    for src in (st, desc or ''):
        if not src: continue
        m = SAL_LPA_RE.search(src)
        if m: return m.group(0).strip()[:120], float(m.group(1)), float(m.group(2))
        m = SAL_M_RE.search(src)
        if m:
            f = lambda v, u: float(v) * (10.0 if u.lower() == 'm' else 0.01)
            return m.group(0).strip()[:120], round(f(m.group(1), m.group(2)), 1), round(f(m.group(3), m.group(4)), 1)
        m = SAL_INR_RE.search(src)
        if m:
            a, b = (int(x.replace(',', '')) for x in m.groups())
            if (100_000 <= a <= b <= 50_000_000 and
                    not re.search(r'per\s*month|/\s*month|monthly', src[m.end():m.end() + 30], re.I)):
                return m.group(0).strip()[:120], round(a / 1e5, 1), round(b / 1e5, 1)
        m = SAL_LPA1_RE.search(src)
        if m: return m.group(0).strip()[:120], None, float(m.group(1))
    return st[:120], None, None

def fit_score(title, desc):
    text = f"{title}\n{desc or ''}"
    matched = [name for name, rx, _ in SKILLS if rx.search(text)]
    score = sum(p for name, rx, p in SKILLS if name in matched)
    if CORE_TITLE_RE.search(title or ''): score += 15
    return min(100, score), matched

# ---------------------------------------------------------------- detection
ATS_PATTERNS = [  # (ats, regex on careers page HTML/links); earlier entries win
    ('greenhouse', re.compile(r'(?:boards|job-boards)(?:\.eu)?\.greenhouse\.io/(?:embed/job_board\?for=)?([A-Za-z0-9_-]+)', re.I)),
    ('greenhouse', re.compile(r'greenhouse\.io/embed/job_board/js\?for=([A-Za-z0-9_-]+)', re.I)),
    ('lever', re.compile(r'jobs\.lever\.co/([A-Za-z0-9_.-]+)', re.I)),
    ('lever_eu', re.compile(r'jobs\.eu\.lever\.co/([A-Za-z0-9_.-]+)', re.I)),
    ('ashby', re.compile(r'jobs\.ashbyhq\.com/([A-Za-z0-9_.%-]+)', re.I)),
    ('smartrecruiters', re.compile(r'(?:careers|jobs)\.smartrecruiters\.com/([A-Za-z0-9_-]+)', re.I)),
    ('freshteam', re.compile(r'([a-z0-9-]+)\.freshteam\.com/(?:jobs|hire)', re.I)),
    ('zoho', re.compile(r'([a-z0-9-]+)\.zohorecruit\.(?:in|com)', re.I)),
    ('keka', re.compile(r'([a-z0-9-]+)\.keka\.com/careers', re.I)),
    ('breezy', re.compile(r'([a-z0-9-]+)\.breezy\.hr', re.I)),
    ('recruitee', re.compile(r'([a-z0-9-]+)\.recruitee\.com', re.I)),
    ('bamboohr', re.compile(r'([a-z0-9-]+)\.bamboohr\.com/(?:careers|jobs)', re.I)),
    ('oracle', re.compile(r'([a-z0-9-]+\.fa(?:\.[a-z0-9-]+)?\.oraclecloud\.com)/hcmUI/CandidateExperience/[A-Za-z_-]+/sites/([A-Za-z0-9_]+)', re.I)),
    ('workday', re.compile(r'([a-z0-9-]+)\.(wd\d+)\.myworkdayjobs\.com/(?:[a-z]{2}-[A-Z]{2}/)?([A-Za-z0-9_-]+)', re.I)),
    ('darwinbox', re.compile(r'([a-z0-9-]+)\.darwinbox\.(?:in|com)', re.I)),
    ('icims', re.compile(r'([a-z0-9-]+)\.icims\.com', re.I)),
    ('successfactors', re.compile(r'(career\d*\.successfactors\.(?:com|eu)[^"\'\s<>]*)', re.I)),
    ('workable', re.compile(r'apply\.workable\.com/([A-Za-z0-9_-]+)', re.I)),
]
# Systems recognised from the page itself rather than a link (the page is the job site).
PHENOM_RE = re.compile(r'cdn\.phenompeople\.com|phApp\.ddo', re.I)
RADANCY_RE = re.compile(r'tbcdn\.talentbrew\.com|radancy', re.I)
RMK_RE = re.compile(r'rmkcdn\.successfactors\.com|class="jobTitle-link', re.I)   # SuccessFactors career site
BAD_SLUGS = {'embed', 'v1', 'api', 'js', 'jobs', 'careers', 'www', 'static', 'assets', 'cdn', 'app', 'help',
             'support', 'blog', 'status', 'login', 'hr', 'www2'}
CAREER_LINK_RE = re.compile(r'career|jobs?\b|join[\s_-]*(?:us|our)|work[\s_-]*with[\s_-]*us|openings|hiring|vacanc', re.I)
# Links on a careers landing page that lead on to the actual job list.
JOBLIST_LINK_RE = re.compile(r'search[\s_-]*(?:all[\s_-]*)?jobs|job[\s_-]*search|(?:view|see|browse|explore|find)[\s_-]*(?:all[\s_-]*)?'
                             r'(?:open[\s_-]*)?(?:jobs|roles|positions|openings|opportunities|vacancies)|open[\s_-]*(?:positions|roles|jobs)|'
                             r'current[\s_-]*(?:openings|opportunities|vacancies)|job[\s_-]*openings|all[\s_-]*jobs|'
                             r'apply[\s_-]*now|/search-jobs|/job-search|/openings|/positions|/vacancies|/jobs/?$', re.I)
PARKED_RE = re.compile(r'domain (?:is )?for sale|buy this domain|parked (?:free|domain)|this domain may be for sale', re.I)
GUESS_TLDS = ['.com', '.in', '.co.in', '.io', '.ai', '.cloud', '.tech']
SKIP_LINK_RE = re.compile(r'\.(?:pdf|jpe?g|png|gif|svg|webp|mp4|zip|docx?)(?:\?|$)|linkedin\.com|facebook\.com|twitter\.com|'
                          r'x\.com/|instagram\.com|youtube\.com|glassdoor|naukri\.com|indeed\.|mailto:|tel:|javascript:', re.I)

def endpoint_from_detection(ats, m):
    if ats == 'workday':
        tenant, wd, site = m.group(1).lower(), m.group(2).lower(), m.group(3)
        if site.lower() in ('wday', 'en-us'): return None
        return tenant, f"https://{tenant}.{wd}.myworkdayjobs.com/wday/cxs/{tenant}/{site}/jobs"
    if ats == 'oracle':
        host, site = m.group(1).lower(), m.group(2)
        return site, f"https://{host}/hcmRestApi|{site}"
    slug = html.unescape(m.group(1))
    if slug.lower() in BAD_SLUGS: return None
    if ats == 'icims' and re.match(r'(statuspage|cdn\d*|www|images?|static|assets|status|media)$', slug.lower()): return None
    if ep_for(ats, slug):
        return slug, ep_for(ats, slug)
    pages = {'darwinbox': f"https://{slug}.darwinbox.in/ms/candidate/careers",
             'keka': f"https://{slug}.keka.com/careers/",
             'zoho': f"https://{slug}.zohorecruit.{'com' if '.zohorecruit.com' in m.group(0).lower() else 'in'}/jobs/Careers",
             'freshteam': f"https://{slug}.freshteam.com/hire/widgets/jobs.json",
             'breezy': f"https://{slug}.breezy.hr/json",
             'recruitee': f"https://{slug}.recruitee.com/api/offers/",
             'bamboohr': f"https://{slug}.bamboohr.com/careers/list",
             'icims': f"https://{slug}.icims.com/jobs/search?ss=1&searchKeyword=devops&in_iframe=1",
             'workable': f"https://apply.workable.com/{slug}/",
             'successfactors': f"https://{slug}"}
    return slug, pages.get(ats)

def page_system(txt, page_url):
    """Career sites run by Phenom or Radancy, recognised from the page itself."""
    if not page_url: return None
    u = urllib.parse.urlsplit(page_url)
    if PHENOM_RE.search(txt[:400000]):
        segs = [x for x in u.path.split('/') if x]
        country, lang = (segs[0], segs[1]) if len(segs) >= 2 and len(segs[1]) == 2 else ('us', 'en')
        return 'phenom', u.netloc, f"https://{u.netloc}/widgets#{country}/{lang}_{country}"
    if RMK_RE.search(txt[:400000]):
        return 'rmk', u.netloc, f"https://{u.netloc}/search/"
    if RADANCY_RE.search(txt[:400000]):
        m = re.search(r'href=["\'](/(?:[a-z]{2}(?:-[a-z]{2})?/)?search-jobs)["\'/?]', txt, re.I)
        if m: return 'radancy', u.netloc, f"https://{u.netloc}{m.group(1)}"
    return None

def ats_in_text(txt, page_url=''):
    for ats, rx in ATS_PATTERNS:
        if ats == 'workday':      # a site's own Phenom search (India filter) beats its Workday apply links
            ps = page_system(txt, page_url)
            if ps and ps[0] == 'phenom': return ps
        for m in rx.finditer(txt):
            r = endpoint_from_detection(ats, m)
            if r and r[1]: return ats, r[0], r[1]
    return page_system(txt, page_url)

def page_links(txt, base, rx):
    out = []
    for href, label in LINK_RE.findall(txt):
        href = html.unescape(href).strip()
        if SKIP_LINK_RE.search(href): continue
        if rx.search(href) or rx.search(strip_html(label)):
            u = urllib.parse.urljoin(base, href).split('#')[0]
            if u.startswith('http') and u not in out and u.rstrip('/') != base.rstrip('/'):
                out.append(u)
    return out

def detect_from_page(http, url, hop=True, quick=False):
    """Careers page -> job system it links to (or is). With hop, also follows up to 3 'search jobs /
    open positions' links on the page. Falls back to watching the page itself ('html')."""
    st, txt = http.get(url, accept="text/html,application/xhtml+xml",
                       timeout=10 if quick else TIMEOUT, tries=1 if quick else 2)
    if st != 200 or not txt: return None
    final = http.final_url(url)
    hit = ats_in_text(txt, final)
    if hit: return hit
    if hop:
        for u in page_links(txt, final, JOBLIST_LINK_RE)[:3]:
            r = detect_from_page(http, u, hop=False)
            if r and r[0] != 'html': return r
    return 'html', '', url  # no job system found: watch the careers page itself

def name_on_page(txt, company):
    """True when the page's title or opening text names the company (guards guessed domains)."""
    key = norm(company)
    if len(key) < 4: return False
    m = re.search(r'<title[^>]*>(.*?)</title>', txt, re.I | re.S)
    head = (m.group(1) if m else '') + ' ' + strip_html(txt[:20000])[:3000]
    h = re.sub(r'[^a-z0-9]', '', head.lower())
    return key[:max(4, min(len(key), 10))] in h

def bare_domain(site):
    return re.sub(r'^https?://', '', site or '').split('/')[0].lower().removeprefix('www.')

def detect_from_website(http, website, company, guessed):
    """Homepage -> ATS link on it, or its careers link -> ATS. If the homepage gives nothing, also
    tries careers.<domain>, jobs.<domain> and <domain>/careers.
    Returns (result|None, careers_url|''); result is (ats, slug, endpoint)."""
    url = website if website.startswith('http') else 'https://' + website
    st, txt = http.get(url, accept="text/html,application/xhtml+xml",
                       timeout=10 if guessed is True else TIMEOUT, tries=1 if guessed is True else 2)
    if guessed is True and (st != 200 or not txt or PARKED_RE.search(txt[:20000]) or not name_on_page(txt, company)):
        return None, ''
    if guessed == 'lookup' and st == 200 and txt and not name_on_page(txt, company):
        return None, None     # the looked-up domain belongs to someone else
    links = []
    if st == 200 and txt:
        final = http.final_url(url)
        hit = ats_in_text(txt, final)
        if hit: return hit, ''
        links = page_links(txt, final, CAREER_LINK_RE)
    dom = bare_domain(url)
    extras = [f"https://careers.{dom}/", f"https://jobs.{dom}/", f"https://{dom}/careers"]
    links = [u for u in links if u not in extras][:3] + extras
    careers = ''
    for u in links:
        r = detect_from_page(http, u, quick=u in extras)
        if not r: continue
        if r[0] != 'html': return r, u
        careers = careers or u
    if st != 200 and not careers: return None, ''
    return None, careers or url   # site exists: remember it even if no job system was found

def guessed_sites(name, tlds=GUESS_TLDS, stems_max=2):
    stems = []
    for s in slug_candidates(name):
        s = s.replace('-', '')
        if len(s) >= 4 and s not in stems: stems.append(s)
    return [s + t for s in stems[:stems_max] for t in tlds]

def name_matches(board_name, company):
    a, b = norm(board_name), norm(company)
    return bool(a) and bool(b) and (a == b or (len(b) >= 4 and (a.startswith(b) or b.startswith(a))))

COMPANY_DESC_RE = re.compile(r'compan|corporat|conglomerate|manufactur|bank|firm|business|provider|developer|maker|'
                             r'retailer|airline|insur|group|enterprise|startup|platform|software|pharmaceutic|'
                             r'consult|services|technolog|subsidiary|brand|organi[sz]ation|multinational|operator', re.I)

def discover_sites(http, row):
    """Candidate websites for a company with none on file, best first: [(domain, guessed)].
    1) Clearbit's public name autocomplete, accepted only when the returned name matches;
    2) Wikidata's official website (P856) for GCCs and product companies;
    3) plain domain guesses (checked later: the page must name the company)."""
    name = row['name']
    out = []
    st, d = http.json('https://autocomplete.clearbit.com/v1/companies/suggest?query=' + urllib.parse.quote(name), tries=2)
    for h in d if isinstance(d, list) else []:
        dom = (h.get('domain') or '').lower() if isinstance(h, dict) else ''
        if dom and norm(h.get('name', '')) == norm(name) and not re.search(r'\.(edu|gov|ac|mil)(\.[a-z]{2})?$', dom):
            out.append((dom, 'lookup')); break
    if not out and row.get('category') in ('GCC', 'product'):
        st, d = http.json('https://www.wikidata.org/w/api.php?action=wbsearchentities&format=json&language=en'
                          '&type=item&limit=4&search=' + urllib.parse.quote(name), tries=2)
        hits = [h for h in (d or {}).get('search', []) if isinstance(h, dict)] if isinstance(d, dict) else []
        hits = [h for h in hits if COMPANY_DESC_RE.search(h.get('description') or '') and
                (name_matches(h.get('label', ''), name) or norm(h.get('label', '')).startswith(norm(name)))]
        if hits:
            ids = '|'.join(h['id'] for h in hits[:3])
            st, e = http.json(f'https://www.wikidata.org/w/api.php?action=wbgetentities&format=json&props=claims&ids={ids}', tries=2)
            ents = (e or {}).get('entities', {}) if isinstance(e, dict) else {}
            for h in hits[:3]:
                for c in (ents.get(h['id'], {}).get('claims', {}).get('P856') or []):
                    v = ((c.get('mainsnak') or {}).get('datavalue') or {}).get('value')
                    if isinstance(v, str) and v.startswith('http'):
                        out.append((bare_domain(v), 'wikidata')); break
                if out: break
    guesses = guessed_sites(name, ['.com', '.in', '.co.in', '.io', '.ai'], 1)
    out += [(g, True) for g in guesses if g not in {o[0] for o in out}]
    return out   # (domain, how): True = plain guess (page must name the company), 'lookup' = name
                 # lookup (page must name the company if it loads), 'wikidata' / False = trusted

def verify_probe(http, ats, slug, company):
    """Probe a candidate slug. Accept only when the board answers AND either its own
    name matches the company (Greenhouse) or it lists at least one India location."""
    ep = ep_for(ats, slug)
    if ats == 'greenhouse':
        st, meta = http.json(f"https://boards-api.greenhouse.io/v1/boards/{slug}", tries=2)
        if not meta or not name_matches(meta.get('name', ''), company): return None
        return ep
    jobs = FETCHERS[ats](http, ep)
    if not jobs: return None
    if any(INDIA_RE.search(j['location'] or '') for j in jobs): return ep
    return None

EXTRA_PROBES = ('keka', 'zoho', 'freshteam', 'recruitee', 'breezy')
def board_names_company(txt, company):
    """Stricter than name_on_page for boards found by name: the organisation in the page title
    ("Jobs at X", "Careers at X") must be the company, not merely contain its first letters."""
    m = re.search(r'<title[^>]*>(.*?)</title>', txt or '', re.I | re.S)
    org = re.sub(r'^\s*(jobs|careers|current\s+openings)\s+(at|in|with)\s+', '', html.unescape(m.group(1)) if m else '', flags=re.I)
    o, c = norm(re.sub(r'\s+careers?\s*$', '', org, flags=re.I)), norm(company)
    if len(o) < 4 or len(c) < 4: return False
    return o == c or o.startswith(c) or (c.startswith(o) and len(o) >= 0.6 * len(c))

def probe_board(http, ats, slug, company):
    """Boards common at Indian startups and services firms, found by company name. Keka and Zoho
    answer for any name, so their page must name the company and the job list must load; the
    others must list at least one India location. Returns the endpoint or None."""
    if ats == 'keka':
        ep = f"https://{slug}.keka.com/careers/"
        st, txt = http.get(ep, accept="text/html", timeout=10, tries=1)
        if st != 200 or f"{slug}.keka.com" not in http.final_url(ep) or not board_names_company(txt, company): return None
        return ep if fetch_keka(http, ep) is not None else None
    if ats == 'zoho':
        for dom in ('in', 'com'):
            ep = f"https://{slug}.zohorecruit.{dom}/jobs/Careers"
            st, txt = http.get(ep, accept="text/html", timeout=10, tries=1)
            if st != 200 or 'does not exist' in txt[:20000] or 'zohorecruit' not in http.final_url(ep): continue
            if board_names_company(txt, company) and fetch_zoho(http, ep) is not None: return ep
        return None
    ep = {'freshteam': f"https://{slug}.freshteam.com/hire/widgets/jobs.json",
          'recruitee': f"https://{slug}.recruitee.com/api/offers/",
          'breezy': f"https://{slug}.breezy.hr/json"}[ats]
    jobs = FETCHERS[ats](http, ep)
    return ep if jobs and any(INDIA_RE.search(j.get('location') or '') for j in jobs) else None

def cmd_probe_more(a, http, rows):
    """One-off, resumable: look for Keka / Zoho / Freshteam / Recruitee / Breezy boards for companies
    with no job system found and for plain careers pages (tested 1 Jan 2027 on a sample: about 3% of
    the first group and 7% of the second have one). Plain-page companies keep their page if none."""
    done_path = os.path.join(a.state_dir, 'probed_more.json')
    done = load_json(done_path, {})
    todo = [r for r in rows if r['company_id'] not in done and (not r['ats'] or r['ats'] == 'html')]
    todo.sort(key=detect_priority)
    if a.limit: todo = todo[:a.limit]
    print(f"detect[more-probes]: {len(todo)} companies to check")
    t0, n, found = time.time(), 0, Counter()
    deadline = t0 + a.max_minutes * 60 if a.max_minutes else None
    stamp = today_ist()
    def work(r):
        if deadline and time.time() > deadline: return r, None
        for slug in slug_candidates(r['name']):
            for ats in EXTRA_PROBES:
                try: ep = probe_board(http, ats, slug, r['name'])
                except Exception: ep = None
                if ep: return r, (ats, slug, ep)
        return r, ()
    with cf.ThreadPoolExecutor(a.workers) as ex:
        for r, hit in ex.map(work, todo):
            if hit is None: continue
            done[r['company_id']] = stamp; n += 1
            if hit:
                r.update(ats=hit[0], ats_slug=hit[1], ats_endpoint=hit[2], detect_status='probe_verified', detected_at=stamp)
                found[hit[0]] += 1
            if n % 200 == 0:
                write_companies(a.companies, rows); save_json(done_path, done)
                print(f"  {n}/{len(todo)}  {time.time() - t0:.0f}s  found={dict(found)}  requests={http.count}")
    write_companies(a.companies, rows); save_json(done_path, done)
    print(f"more-probes done in {time.time() - t0:.0f}s: {n} checked, found {dict(found)}, {http.count} requests")
    return 0

def load_directory(http, cache_path):
    """name -> [(ats, slug)] from the public ATS directory (cached locally)."""
    if not os.path.exists(cache_path):
        st, txt = http.get(ATS_DIRECTORY_URL, accept="text/csv", timeout=60)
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
    careers = row.get('careers_url', '')
    extra = {}
    # Rows queued again after an earlier full pass already went through the directory and the
    # slug probes: skip those and spend the time on finding the website instead.
    again = row.get('detect_status') == 'rediscover'
    # 1) careers page given by a source (or found earlier): the job system it links to or is
    if careers:
        r = detect_from_page(http, careers)
        if r and r[0] != 'html':
            return dict(ats=r[0], ats_slug=r[1], ats_endpoint=r[2], detect_status='detected_from_careers_page')
    # 2) company website (from a source, or discovered by name): careers link -> job system
    if row.get('website'):
        sites = [(row['website'], False)]
    elif 'aws_partner' in row.get('tags', '') and not again:
        sites = [(s, True) for s in guessed_sites(name)]
    else:
        sites = discover_sites(http, row)
    for site, guessed in sites:
        r, page = detect_from_website(http, site, name, guessed)
        if page is None: continue
        if r:
            return dict(ats=r[0], ats_slug=r[1], ats_endpoint=r[2], website=site,
                        careers_url=careers or page, detect_status='detected_from_website')
        if page:
            extra['website'] = site
            if not careers and page.rstrip('/') != ('https://' + site).rstrip('/'):
                careers = page
            break
        if guessed in ('lookup', 'wikidata'):    # known site that refused us: keep it for the record
            extra['website'] = site
            break
    if not again:
        # 3) public ATS directory match by name, verified live
        for ats, slug in directory.get(norm(name), []):
            ep = ep_for(ats, slug)
            st, _ = http.get(ep, tries=2)
            if st == 200:
                return dict(ats=ats, ats_slug=slug, ats_endpoint=ep, detect_status='directory_match_verified', **extra)
        # 4) probe likely slugs on the open ATS APIs, accept only verified boards
        if probe:
            for slug in slug_candidates(name):
                for ats in ('greenhouse', 'lever', 'ashby', 'smartrecruiters') + EXTRA_PROBES:
                    ep = verify_probe(http, ats, slug, name) if ats not in EXTRA_PROBES else probe_board(http, ats, slug, name)
                    if ep:
                        return dict(ats=ats, ats_slug=slug, ats_endpoint=ep, detect_status='probe_verified', **extra)
    # 5) careers page with no known job system: watch the page itself
    if careers:
        return dict(ats='html', ats_slug='', ats_endpoint=careers, careers_url=careers,
                    detect_status='careers_page_html', **extra)
    return dict(ats='', ats_slug='', ats_endpoint='', detect_status='no_endpoint_found', **extra)

def broken_ids(health):
    return {cid for cid, h in (health.get('companies') or {}).items() if h.get('broken')}

CATEGORY_ORDER = {'aws_partner': 1, 'GCC': 2, 'product': 3, 'startup': 4, 'services': 5}
def detect_priority(r):
    t = r.get('tags', '')
    return (0 if 'aws_shortlist' in t else 1 if 'aws_partner' in t else CATEGORY_ORDER.get(r.get('category'), 6))

def pick_detect_rows(rows, a, health):
    """What to (re)check tonight: pending rows first; otherwise maintenance on Sundays (IST)."""
    if a.redo: return list(rows), 'redo'
    pending = [r for r in rows if r.get('detect_status') in PENDING]
    if pending: return sorted(pending, key=detect_priority), 'pending'
    is_sunday = dt.datetime.now(IST).weekday() == 6
    if not (a.maintenance or (a.auto and is_sunday)): return [], 'idle'
    today = dt.datetime.now(IST).date()
    def age_days(r):
        try: return (today - dt.date.fromisoformat(r.get('detected_at') or '2000-01-01')).days
        except ValueError: return 9999
    hb = broken_ids(health)
    broken = [r for r in rows if r['company_id'] in hb and age_days(r) >= 6]
    stale = [r for r in rows if r['company_id'] not in hb and age_days(r) >= 28 and
             (r.get('detect_status') in ('no_endpoint_found', 'careers_page_html', 'endpoint_lost')
              or r.get('detect_status', '').startswith('error'))]
    stale.sort(key=lambda r: r.get('detected_at') or '')
    return broken + stale, 'maintenance'

def cmd_detect(a):
    http = Http(a.interval)
    rows = read_companies(a.companies)
    if a.more_probes: return cmd_probe_more(a, http, rows)
    health = load_json(os.path.join(a.state_dir, 'health.json'), {})
    todo, mode = pick_detect_rows(rows, a, health)
    if a.limit: todo = todo[:a.limit]
    if not todo:
        print(f"detect: nothing to do ({mode}); maintenance runs on Sundays (IST)")
        return 0
    directory = load_directory(http, os.path.join(a.state_dir, 'ats_directory.csv'))
    comps = health.get('companies') or {}
    print(f"detect[{mode}]: {len(todo)} companies to check, {len(directory)} directory names loaded")
    t0, done = time.time(), 0
    budget = a.maintenance_minutes if mode == 'maintenance' else a.max_minutes
    deadline = t0 + budget * 60 if budget else None
    stop = threading.Event()
    stamp = today_ist()
    def work(r):
        if deadline and time.time() > deadline:
            stop.set(); return r, None
        try: return r, detect_one(http, r, directory, not a.no_probe)
        except Exception as e: return r, dict(detect_status=f'error:{type(e).__name__}')
    with cf.ThreadPoolExecutor(a.workers) as ex:
        for r, res in ex.map(work, todo):
            if res is None: continue  # time budget reached; left as is for the next run
            if mode == 'maintenance' and r.get('ats_endpoint') and not res.get('ats_endpoint'):
                # Re-check found nothing. A board that keeps failing is dropped; one that still
                # answers (just empty for now) keeps its endpoint.
                if (comps.get(r['company_id']) or {}).get('broken_reason') == 'failing':
                    r.update(ats='', ats_slug='', ats_endpoint='', detect_status='endpoint_lost')
            else:
                r.update(res)
            r['detected_at'] = stamp
            done += 1
            if done % 100 == 0:
                write_companies(a.companies, rows)  # checkpoint, resumable
                print(f"  {done}/{len(todo)}  {time.time() - t0:.0f}s  requests={http.count}")
    write_companies(a.companies, rows)
    if stop.is_set(): print(f"  time budget of {budget} min reached; the next run continues")
    print(f"detect done in {time.time() - t0:.0f}s, {done} checked, {http.count} requests")
    print("  status:", dict(Counter(r['detect_status'] for r in rows)))
    print("  ats:", dict(Counter(r['ats'] or '-' for r in rows)))
    return 0

# ---------------------------------------------------------------- health
BROKEN_AFTER_FAILURES = 3      # consecutive failed runs
EMPTY_DAYS = 3                 # runs in a row with zero jobs ...
EMPTY_USUAL_MIN = 3            # ... at a company that earlier showed at least this many jobs
KEEP_COUNTS = 10

def update_health(health, rows, results, run_at):
    comps = health.setdefault('companies', {})
    prev_broken = {cid for cid, h in comps.items() if h.get('broken')}
    for r in rows:
        cid = r['company_id']
        res = results.get(cid)
        if res is None: continue                     # not checked (time limit)
        h = comps.setdefault(cid, {})
        h.update(name=r['name'], ats=r['ats'], endpoint_host=urllib.parse.urlsplit(r['ats_endpoint']).netloc)
        h['checks'] = h.get('checks', 0) + 1
        if res['ok']:
            h['last_success_utc'] = run_at
            h['consecutive_failures'] = 0
            h['last_error'] = ''
            h['counts'] = (h.get('counts') or [])[-(KEEP_COUNTS - 1):] + [res['count']]
        else:
            h['last_failure_utc'] = run_at
            h['consecutive_failures'] = h.get('consecutive_failures', 0) + 1
            h['last_error'] = res['error']
        counts = h.get('counts') or []
        reason = ''
        if h['consecutive_failures'] >= BROKEN_AFTER_FAILURES:
            reason = 'failing'
        elif (len(counts) >= EMPTY_DAYS + 2 and all(c == 0 for c in counts[-EMPTY_DAYS:])
              and max(counts[:-EMPTY_DAYS]) >= EMPTY_USUAL_MIN):
            reason = 'went_empty'
        h['broken'] = bool(reason)
        h['broken_reason'] = reason
        if reason and not h.get('broken_since'): h['broken_since'] = run_at
        if not reason: h.pop('broken_since', None)
    live = {r['company_id'] for r in rows}
    for cid in [c for c in comps if c not in live]: del comps[cid]
    now_broken = {cid for cid, h in comps.items() if h.get('broken')}
    return prev_broken, now_broken

def health_summary(health, all_rows, results, prev_broken, now_broken, meta):
    comps = health.get('companies', {})
    def item(cid):
        h = comps[cid]
        return dict(company=h.get('name'), company_id=cid, ats=h.get('ats'), host=h.get('endpoint_host'),
                    reason=h.get('broken_reason'), consecutive_failures=h.get('consecutive_failures', 0),
                    last_error=h.get('last_error', ''), last_success_utc=h.get('last_success_utc', ''),
                    broken_since=h.get('broken_since', ''), recent_job_counts=(h.get('counts') or [])[-5:])
    failed_today = [dict(company=comps[c]['name'], ats=comps[c].get('ats'), error=res['error'])
                    for c, res in results.items() if not res['ok'] and c in comps]
    fail_by_ats = Counter(f['ats'] for f in failed_today)
    checked_by_ats = Counter(comps[c].get('ats') for c in results if c in comps)
    alarms = []
    for ats, n in sorted(checked_by_ats.items()):
        if n >= 10 and fail_by_ats.get(ats, 0) / n > 0.5:
            alarms.append(f"{fail_by_ats[ats]} of {n} {ats} companies failed today: the {ats} reader may need a fix")
    if not meta['companies_with_endpoint']:
        alarms.append("no company has a job endpoint yet: the nightly detection has not finished its first pass")
    if meta['companies_checked'] and meta['successes'] == 0:
        alarms.append("every company failed: network or GitHub runner problem")
    if meta['skipped_time_limit']:
        alarms.append(f"{meta['skipped_time_limit']} companies were not checked: time limit reached")
    if meta.get('error'):
        alarms.append(f"run crashed: {meta['error']}")
    return dict(
        run_at_utc=meta['run_at_utc'], status=meta['status'], alarms=alarms,
        totals=dict(companies_in_list=len(all_rows), with_job_endpoint=meta['companies_with_endpoint'],
                    checked=meta['companies_checked'], ok=meta['successes'], failed=meta['failures'],
                    broken=len(now_broken), newly_broken=len(now_broken - prev_broken),
                    recovered=len(prev_broken - now_broken)),
        coverage=dict(by_detect_status=dict(Counter(r['detect_status'] or '-' for r in all_rows)),
                      by_ats=dict(Counter(r['ats'] or '-' for r in all_rows)),
                      aws_partners_with_endpoint=sum(1 for r in all_rows if 'aws_partner' in r['tags'] and r['ats_endpoint']),
                      aws_partners_total=sum(1 for r in all_rows if 'aws_partner' in r['tags'])),
        failures_by_ats=dict(fail_by_ats),
        newly_broken=[item(c) for c in sorted(now_broken - prev_broken)],
        recovered=[comps[c]['name'] for c in sorted(prev_broken - now_broken) if c in comps],
        broken=[item(c) for c in sorted(now_broken)],
        failed_today=failed_today[:300])

# ---------------------------------------------------------------- daily run
def priority(r):
    t = r.get('tags', '')
    return 0 if 'aws_shortlist' in t else 1 if 'aws_partner' in t else 2

FOREIGN_RE = re.compile(r'\b(usa?|united\s+states|canada|uk|united\s+kingdom|europe|emea|germany|france|spain|poland|'
                        r'netherlands|ireland|singapore|australia|brazil|mexico|philippines|japan|china|latam|apac|'
                        r'americas|dubai|uae|israel|romania|portugal)\b', re.I)
US_STATE_RE = re.compile(r',\s*(AL|AK|AZ|AR|CA|CO|CT|DE|FL|GA|ID|IL|IN|IA|KS|KY|LA|ME|MD|MA|MI|MN|MS|MO|MT|NE|NV|NH|'
                         r'NJ|NM|NY|NC|ND|OH|OK|OR|PA|RI|SC|SD|TN|TX|UT|VT|VA|WA|WV|WI|WY|DC)\b')
FOREIGN_PLACE_RE = re.compile(r'\b(london|new\s+york|san\s+francisco|seattle|austin|boston|chicago|toronto|vancouver|'
                              r'edmonton|alberta|ontario|berlin|munich|amsterdam|paris|madrid|warsaw|krakow|dublin|'
                              r'sydney|melbourne|tokyo|manila|lisbon|bucharest|prague|vilnius|lithuania|kaunas|'
                              r'united\s+arab|saudi|riyadh|qatar|doha|kuwait|bahrain|oman|nigeria|kenya|south\s+africa)\b', re.I)
def foreign_text(text):
    """True when a title or job-page address names a place outside India and nothing in India."""
    if INDIA_RE.search(text): return False
    return bool(FOREIGN_RE.search(text) or FOREIGN_PLACE_RE.search(text) or US_STATE_RE.search(text))

CLOSED_RE = re.compile(r'no\s+longer\s+(accepting|available|open)|position\s+(has\s+been\s+)?(filled|closed)|'
                       r'(job|posting|vacancy)\s+(is\s+|has\s+)?(closed|expired)|this\s+job\s+has\s+expired|'
                       r'applications?\s+(are\s+)?closed', re.I)
PAGE_MAX_AGE_DAYS = 21
VERIFY_MAX = 150        # job pages opened per run to check undated matches
def verify_job_page(http, url):
    """Open an undated match's own page. Job pages often carry schema.org JobPosting data with the
    posting date, closing date and country. Returns dict(ok, posted, valid_through, country, closed)."""
    info = dict(ok=False, posted=None, valid_through=None, country='', closed=False, location='')
    if not url.startswith('http'): return info
    st, txt = http.get(url, accept="text/html,application/xhtml+xml", timeout=15, tries=1)
    if st != 200 or not txt: return info
    info['ok'] = True
    for block in re.findall(r'<script[^>]+application/ld\+json[^>]*>(.*?)</script>', txt, re.S | re.I):
        try: data = json.loads(block.strip())
        except Exception: continue
        items = data if isinstance(data, list) else data.get('@graph', [data]) if isinstance(data, dict) else []
        for it in items:
            if not isinstance(it, dict) or it.get('@type') != 'JobPosting': continue
            info['posted'] = parse_date_any(it.get('datePosted'))
            info['valid_through'] = parse_date_any(it.get('validThrough'))
            locs = it.get('jobLocation') or []
            locs = locs if isinstance(locs, list) else [locs]
            countries, places = [], []
            for l in locs:
                addr = (l or {}).get('address') if isinstance(l, dict) else None
                if isinstance(addr, dict):
                    c = addr.get('addressCountry')
                    c = c.get('name', '') if isinstance(c, dict) else str(c or '')
                    countries.append(c)
                    places.append(', '.join(str(addr.get(k) or '') for k in ('addressLocality', 'addressRegion') if addr.get(k)))
            info['country'] = ';'.join(x for x in countries if x)
            info['location'] = '; '.join(x for x in places if x)
            if it.get('jobLocationType') == 'TELECOMMUTE': info['location'] = (info['location'] + ' remote').strip()
            break
    if not info['posted']:   # microdata or a WordPress post date on the job's own page
        m = (re.search(r'itemprop=["\']datePosted["\'][^>]*content=["\']([^"\']+)', txt) or
             re.search(r'"datePosted"\s*:\s*"([^"]+)"', txt) or
             re.search(r'property=["\']article:published_time["\'][^>]*content=["\']([^"\']+)', txt))
        if m: info['posted'] = parse_date_any(m.group(1)[:25])
    body = strip_html(txt[:300000])[:20000]
    info['closed'] = bool(CLOSED_RE.search(body))
    return info

def india_based(r):
    return (r.get('hq_country') or '').strip().lower() == 'india' or r.get('category') in ('startup', 'services', 'aws_partner')

def job_key(r, j):
    u = urllib.parse.urlsplit(j.get('url') or '')
    q = '&'.join(x for x in u.query.split('&') if x and not x.lower().startswith(('utm_', 'source=', 'src=', 'ref=')))
    return f"{r['company_id']}|{u.netloc.lower()}{u.path.rstrip('/')}{'?' + q if q else ''}|{norm_title(j.get('title'))}"

def norm_title(t):
    return re.sub(r'[^a-z0-9]+', ' ', (t or '').lower()).strip()

def evaluate_jobs(http, r, jobs, known, first_time, cutoff, a, stats, reported):
    hits = []
    for j in jobs:
        title = j.get('title') or ''
        if not TITLE_RE.search(title) or TITLE_EXCLUDE_RE.search(title): continue
        if not a.allow_senior and SENIOR_EXCLUDE_RE.search(title): continue
        loc = j.get('location') or ''
        if loc and not INDIA_RE.search(loc):
            # 'Remote' with no country counts only for companies based in India
            if not (REMOTE_RE.search(loc) and india_based(r) and not FOREIGN_RE.search(loc)): continue
        if not loc and r['ats'] in DATED_ATS: continue
        p = j.get('posted_at')
        confidence = 'high'
        if p is not None:
            take, why = p >= cutoff, 'posted_in_window'
        else:
            take, why = (j['id'] not in known and not first_time), 'new_since_last_run'
        if not take: continue
        if p is None:
            # Undated: no date from the job system, only "this link is new". Check the title, the
            # address and the job's own page before calling it a job.
            slug = urllib.parse.unquote(urllib.parse.urlsplit(j.get('url', '')).path).replace('-', ' ').replace('_', ' ')
            if foreign_text(title + ' ' + loc + ' ' + slug):
                stats['dropped_foreign'] += 1; continue
            confidence = 'low'
            if stats['pages_opened'] < VERIFY_MAX:
                stats['pages_opened'] += 1
                v = verify_job_page(http, j.get('url', ''))
                now = now_utc()
                if v['closed'] or (v['valid_through'] and v['valid_through'] < now):
                    stats['dropped_closed'] += 1; continue
                if v['posted'] and v['posted'] < now - dt.timedelta(days=PAGE_MAX_AGE_DAYS):
                    stats['dropped_old_page'] += 1; continue
                c = v['country'].lower()
                if c and not re.search(r'\bin\b|ind|india', c) and 'remote' not in v['location'].lower():
                    stats['dropped_foreign'] += 1; continue
                if v['posted']:
                    p, confidence = v['posted'], 'medium'
                if v['location'] and not loc: loc = v['location']
        key = job_key(r, j)
        if key in reported: stats['already_reported'] += 1; continue
        desc, sal = j.get('desc') or '', j.get('salary') or ''
        if not desc and r['ats'] in ('greenhouse', 'workday', 'smartrecruiters'):
            desc = detail_text(http, r['ats'], r['ats_endpoint'], j)
        exp_min, exp_max = parse_experience(title + ' . ' + desc)
        if exp_min is not None and exp_min > MAX_EXP_KEEP:
            stats['dropped_experience'] += 1; continue
        exp_fit = 'unknown' if exp_min is None else 'good' if exp_min <= 3 else 'stretch'
        sal_text, lpa_lo, lpa_hi = parse_salary(sal, desc)
        score, skills = fit_score(title, desc)
        fit, fit_why = likely_fit(title, exp_min)
        hits.append(dict(
            company=r['name'], category=r['category'], tags=r.get('tags', ''), title=title,
            location=loc or 'see posting', url=j.get('url', ''), ats=r['ats'],
            posted_at=p.isoformat() if p else '', reason=why, confidence=confidence, key=key,
            senior_flag='yes' if SENIOR_FLAG_RE.search(title) else '',
            fit_score=score, skills_matched=';'.join(skills), description_read='yes' if desc else 'no',
            exp_min='' if exp_min is None else exp_min, exp_max='' if exp_max is None else exp_max,
            experience_fit=exp_fit, salary_text=sal_text,
            salary_lpa_min='' if lpa_lo is None else lpa_lo, salary_lpa_max='' if lpa_hi is None else lpa_hi,
            salary_10lpa_plus=('yes' if (lpa_hi or 0) >= 10 else 'no' if lpa_hi else 'unknown'),
            likely_fit=fit, not_fit_reason=fit_why))
    return hits

OUT_FIELDS = ['company', 'category', 'tags', 'title', 'location', 'url', 'ats', 'posted_at', 'reason', 'confidence',
              'senior_flag', 'fit_score', 'skills_matched', 'description_read', 'exp_min', 'exp_max',
              'experience_fit', 'salary_text', 'salary_lpa_min', 'salary_lpa_max', 'salary_10lpa_plus', 'likely_fit', 'not_fit_reason', 'carried_from']

def job_to_raw(j):
    return {k: (v.isoformat() if isinstance(v, (dt.datetime, dt.date)) else v) for k, v in j.items()}

def job_from_raw(j):
    j = dict(j)
    j['posted_at'] = parse_iso(j.get('posted_at')) if j.get('posted_at') else None
    return j

def fetch_all(http, rows, a, deadline):
    """Fetch every company's job list. Returns {company_id: dict(ok, error, jobs)} and the number of
    companies skipped for time. Workday tenants refused with 429 get one slower second pass."""
    results, skipped = {}, 0
    def work(r):
        if deadline and time.time() > deadline: return r, 'skip', ''
        try:
            jobs = fetcher_for(r['ats'])(http, r['ats_endpoint'])
            return r, jobs, ('' if jobs is not None else http.last_error())
        except Exception as e:
            return r, None, f'exception:{type(e).__name__}'
    def collect(futs):
        nonlocal skipped
        for fu in cf.as_completed(futs):
            r, jobs, err = fu.result()
            if isinstance(jobs, str): skipped += 1; continue
            results[r['company_id']] = (dict(ok=False, error=err or 'no_data', jobs=None) if jobs is None
                                        else dict(ok=True, error='', jobs=[job_to_raw(j) for j in jobs]))
    with cf.ThreadPoolExecutor(a.workers) as ex:
        collect([ex.submit(work, r) for r in rows])
    retry = [r for r in rows if r['ats'] == 'workday' and not results.get(r['company_id'], {}).get('ok', True)
             and results[r['company_id']]['error'] == 'http_429']
    if retry and not (deadline and time.time() > deadline - 120):
        print(f"run: {len(retry)} Workday companies refused (429); waiting 60 s, then one slower pass")
        time.sleep(60)
        with cf.ThreadPoolExecutor(1) as ex:
            collect([ex.submit(work, r) for r in retry])
    return results, skipped

def run_due(a):
    """Scheduled runs: several cron times a night (GitHub starts scheduled runs hours late). Run
    only if no good run exists for the coming morning, or the last one is older than --min-gap-hours.
    Daytime starts (07:00-17:00 IST) are skipped."""
    prev = load_json(os.path.join(a.out_dir, 'latest.json'), {}).get('meta') or {}
    hour = dt.datetime.now(IST).hour
    if 7 <= hour < 17: return False, f"daytime in India ({hour}:00 IST): skipping the scheduled run"
    if prev.get('for_date') != morning_date() or prev.get('status') in ('crashed', 'failed', None):
        return True, f"no good run yet for the morning of {morning_date()}"
    age = (now_utc() - (parse_iso(prev.get('run_at_utc')) or now_utc())).total_seconds() / 3600
    if age >= a.min_gap_hours:
        return True, f"last run for {morning_date()} is {age:.1f} h old: refreshing"
    return False, f"run for {morning_date()} already done {age:.1f} h ago"

def cmd_due(a):
    due, why = run_due(a)
    print(why)
    out = os.environ.get('GITHUB_OUTPUT')
    if out:
        with open(out, 'a') as f: f.write(f"run={'true' if due else 'false'}\n")
    return 0

def cmd_run(a):
    t0 = time.time()
    run_at = now_utc().isoformat()
    http = Http(a.interval)
    all_rows = read_companies(a.companies)
    rows = [r for r in all_rows if r.get('ats') and r.get('ats_endpoint') and r['ats'] not in BLOCKED_ATS]
    blocked = [r for r in all_rows if r.get('ats') in BLOCKED_ATS]
    rows.sort(key=priority)           # AWS shortlist first, in case the time limit is reached
    if a.limit: rows = rows[:a.limit]
    deadline = t0 + a.max_minutes * 60 if a.max_minutes else None
    crashed, skipped = '', 0

    if a.shard:                       # fetch only one slice and hand it to the merge step
        k, n = (int(x) for x in a.shard.split('/'))
        # Workday companies all stay in slice 0, so Workday sees one machine reading at its own pace
        others = [r for r in rows if r['ats'] != 'workday']
        part = others[k::n] + ([r for r in rows if r['ats'] == 'workday'] if k == 0 else [])
        print(f"run: shard {k}/{n}: fetching {len(part)} companies")
        raw, skipped = fetch_all(http, part, a, deadline)
        os.makedirs(os.path.dirname(os.path.abspath(a.raw_out)), exist_ok=True)
        save_json(a.raw_out, dict(shard=a.shard, fetched_at=run_at, skipped=skipped, requests=http.count,
                                  duration_seconds=round(time.time() - t0), results=raw))
        ok = sum(1 for v in raw.values() if v['ok'])
        print(f"run: shard {k}/{n}: {ok} ok, {len(raw) - ok} failed, {skipped} skipped, {http.count} requests")
        return 0

    if a.raw_in:                      # merge step: results of the fetch shards
        raw, fetch_requests = {}, 0
        for fn in sorted(os.listdir(a.raw_in) if os.path.isdir(a.raw_in) else []):
            if not fn.endswith('.json'): continue
            d = load_json(os.path.join(a.raw_in, fn), {})
            raw.update(d.get('results') or {})
            skipped += d.get('skipped', 0); fetch_requests += d.get('requests', 0)
            run_at = min(run_at, d.get('fetched_at') or run_at)
        print(f"run: merged {len(raw)} company results from {a.raw_in}")
        if not raw:     # every fetch job failed: keep the last good results rather than an empty file
            print("run: no fetch results to merge; results left unchanged"); return 1
    else:
        print(f"run: checking {len(rows)} companies with a job endpoint (window {a.hours}h)")
        try:
            raw, skipped = fetch_all(http, rows, a, deadline)
        except BaseException as e:
            raw, crashed = {}, f"{type(e).__name__}: {e}"
            print("run crashed:", crashed)
        fetch_requests = 0

    seen_path = os.path.join(a.state_dir, 'seen_jobs.json')
    health_path = os.path.join(a.state_dir, 'health.json')
    reported_path = os.path.join(a.state_dir, 'reported.json')
    seen = load_json(seen_path, {})
    health = load_json(health_path, {})
    reported = load_json(reported_path, {})
    cutoff = now_utc() - dt.timedelta(hours=a.hours)
    stats = Counter()
    results, hits = {}, []
    by_id = {r['company_id']: r for r in rows}
    for cid, res in raw.items():
        r = by_id.get(cid)
        if not r: continue
        if not res['ok']:
            results[cid] = dict(ok=False, error=res['error'], count=0); continue
        jobs = [job_from_raw(j) for j in res['jobs']]
        results[cid] = dict(ok=True, error='', count=len(jobs))
        known = set(seen.get(cid, []))
        # First read of this board: nothing is "new" yet. That includes a company whose job system
        # just changed (e.g. a plain page that is now read through its Zoho board): none of the
        # ids it lists were seen before.
        first_time = cid not in seen or bool(jobs) and not known.intersection(j['id'] for j in jobs if j.get('id'))
        try:
            hits += evaluate_jobs(http, r, jobs, known, first_time, cutoff, a, stats, reported)
        except Exception as e:
            print(f"  evaluate failed for {r['name']}: {type(e).__name__}: {e}")
        seen[cid] = sorted(known | {j['id'] for j in jobs if j.get('id')})[-2000:]

    for_date = morning_date()
    uniq = {h['key']: h for h in hits}
    new_keys = set(uniq)
    # A second run for the same morning keeps what the first one found.
    prev = load_json(os.path.join(a.out_dir, 'latest.json'), {})
    carried = carried_yday = 0
    prev_for = (prev.get('meta') or {}).get('for_date')
    if prev_for == for_date:
        for h in prev.get('jobs') or []:
            k = h.get('key') or h.get('url')
            if k and k not in uniq: uniq[k] = h; carried += 1
    elif prev_for and prev_for == previous_day(for_date):
        # The morning search reads only latest.json. If yesterday's file landed after that search had
        # already run (GitHub starts scheduled runs hours late), its finds would never be seen, because
        # 'reported' keeps them out of later runs. So today's file repeats yesterday's own finds once,
        # marked carried_from; the morning search skips roles it already listed.
        for h in prev.get('jobs') or []:
            k = h.get('key') or h.get('url')
            if k and k not in uniq and not h.get('carried_from'):
                uniq[k] = dict(h, carried_from=prev_for); carried_yday += 1
    conf_rank = {'high': 0, 'medium': 1, 'low': 2}
    hits = sorted(uniq.values(), key=lambda h: h.get('posted_at') or '', reverse=True)
    hits.sort(key=lambda h: h.get('fit_score') or 0, reverse=True)
    hits.sort(key=lambda h: h.get('likely_fit') == 'no')              # plainly-not-his roles last
    hits.sort(key=lambda h: conf_rank.get(h.get('confidence'), 1))   # stable: confidence, likely fit, fit score, newest
    today = today_ist()
    for k in new_keys: reported.setdefault(k, today)
    old = (dt.datetime.now(IST) - dt.timedelta(days=60)).strftime('%Y-%m-%d')
    reported = {k: v for k, v in reported.items() if v >= old}

    ok = sum(1 for v in results.values() if v['ok'])
    status = ('crashed' if crashed else 'failed' if rows and not ok else
              'partial' if (len(results) - ok or skipped) else 'ok')
    meta = dict(version=VERSION, for_date=for_date, run_at_utc=run_at, run_finished_utc=now_utc().isoformat(),
                duration_seconds=round(time.time() - t0), window_hours=a.hours,
                companies_in_list=len(all_rows), companies_with_endpoint=len(rows),
                companies_checked=len(results), successes=ok, failures=len(results) - ok,
                skipped_time_limit=skipped, requests=http.count + fetch_requests, matches=len(hits),
                new_matches=len(new_keys), carried_from_earlier_run=carried, carried_from_yesterday=carried_yday,
                matches_by_confidence=dict(Counter(h.get('confidence') or '-' for h in hits)),
                dropped_for_experience=stats['dropped_experience'], dropped_foreign=stats['dropped_foreign'],
                dropped_closed_or_old=stats['dropped_closed'] + stats['dropped_old_page'],
                already_reported=stats['already_reported'], job_pages_opened=stats['pages_opened'],
                status=status, error=crashed)
    prev_broken, now_broken = update_health(health, rows, results, run_at)
    summary = health_summary(health, all_rows, results, prev_broken, now_broken, meta)
    summary['cannot_read'] = [dict(company=r['name'], ats=r['ats'], careers_url=r.get('careers_url') or r['ats_endpoint'],
                                   reason=BLOCKED_WHY.get(r['ats'], 'site blocks automated reads')) for r in blocked]
    summary['totals']['cannot_read'] = len(blocked)

    os.makedirs(a.out_dir, exist_ok=True)
    health_brief = dict(broken=summary['totals']['broken'],
                        newly_broken=[b['company'] for b in summary['newly_broken']], alarms=summary['alarms'])
    failed_names = [f['company'] for f in summary['failed_today']]
    for name in (f'{for_date}.json', 'latest.json'):
        save_json(os.path.join(a.out_dir, name),
                  dict(meta=meta, health=health_brief, jobs=hits, failed_companies=failed_names), indent=1)
    for name in (f'{for_date}.csv', 'latest.csv'):
        with open(os.path.join(a.out_dir, name), 'w', newline='', encoding='utf-8') as f:
            w = csv.DictWriter(f, fieldnames=OUT_FIELDS, extrasaction='ignore'); w.writeheader(); w.writerows(hits)
    save_json(os.path.join(a.out_dir, 'health.json'), summary, indent=1)
    save_json(seen_path, seen)
    save_json(health_path, health)
    save_json(reported_path, reported)
    print(json.dumps(meta))
    if summary['alarms']: print("ALARMS:", *summary['alarms'], sep='\n  ')
    # Non-zero only when the run as a whole failed, so GitHub marks it red and emails.
    return 1 if status in ('crashed', 'failed') else 0

def cmd_health(a):
    s = load_json(os.path.join(a.out_dir, 'health.json'), None)
    if not s: print("no health.json yet"); return 1
    print(json.dumps({k: s[k] for k in ('run_at_utc', 'status', 'alarms', 'totals', 'failures_by_ats')}, indent=1))
    for b in s['broken'][:50]:
        print(f"  BROKEN {b['company']} ({b['ats']}, {b['reason']}, last error {b['last_error'] or '-'})")
    return 0

def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--companies', default=os.path.join(HERE, 'companies.csv'))
    ap.add_argument('--state-dir', default=os.path.join(HERE, 'state'))
    ap.add_argument('--out-dir', default=os.path.join(HERE, 'results'))
    ap.add_argument('--workers', type=int, default=16)
    ap.add_argument('--interval', type=float, default=0.3, help='min seconds between requests to one host')
    ap.add_argument('--limit', type=int, default=0, help='only the first N companies (testing)')
    sub = ap.add_subparsers(dest='cmd', required=True)
    d = sub.add_parser('detect')
    d.add_argument('--redo', action='store_true', help='re-check every company (slow)')
    d.add_argument('--auto', action='store_true', help='pending first; maintenance on Sundays (IST)')
    d.add_argument('--maintenance', action='store_true', help='re-check broken and stale companies now')
    d.add_argument('--no-probe', action='store_true')
    d.add_argument('--more-probes', action='store_true', help='one-off: look for Keka/Zoho/Freshteam/Recruitee/Breezy boards by name')
    d.add_argument('--max-minutes', type=int, default=0, help='stop after N minutes; rerun continues')
    d.add_argument('--maintenance-minutes', type=int, default=40, help='time budget for Sunday maintenance')
    r = sub.add_parser('run')
    r.add_argument('--hours', type=int, default=24)
    r.add_argument('--allow-senior', action='store_true')
    r.add_argument('--max-minutes', type=int, default=45, help='stop starting new companies after N minutes')
    r.add_argument('--shard', default='', help='K/N: only fetch slice K of N and write it to --raw-out')
    r.add_argument('--raw-out', default='', help='with --shard: file for the raw fetch results')
    r.add_argument('--raw-in', default='', help='folder of shard files: evaluate these instead of fetching')
    u = sub.add_parser('due', help='should a scheduled run go ahead now? (writes run=true|false to GITHUB_OUTPUT)')
    u.add_argument('--min-gap-hours', type=float, default=4)
    sub.add_parser('health')
    a = ap.parse_args()
    os.makedirs(a.state_dir, exist_ok=True)
    sys.exit({'detect': cmd_detect, 'run': cmd_run, 'health': cmd_health, 'due': cmd_due}[a.cmd](a) or 0)

if __name__ == '__main__':
    main()
