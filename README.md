# devops-jobwatch

Watches the career pages and job systems of about 7,600 tech companies in India
(GCCs, product companies, startups, small and mid IT firms, and 129 AWS consulting
partners headquartered in India) and lists new DevOps / SRE / cloud / platform /
infrastructure roles in India every morning, scored against Sai's skills.

It runs on GitHub Actions because job sites must be reached from a normal internet
connection. Nothing is applied to and nobody is contacted; it only reads public job lists.

## What runs when

| Workflow | When (IST) | What it does | Usual time |
|---|---|---|---|
| `detect-job-systems` | 01:00 nightly | First pass: finds each company's job system (resumable, stops after 170 min, continues the next night). After that: exits in seconds, except **Sundays**, when it spends up to 40 min re-checking broken companies and companies with no job page found in the last 4 weeks. | 2–3 h once, then ~1 min (Sun ~40 min) |
| `daily-devops-jobs` | 04:30 daily | Checks every company with a known job endpoint (AWS shortlist first), writes jobs and health. Stops starting new companies after 45 min. | 10–20 min |
| `tests` | on code changes | Offline test with fake job boards on localhost. | ~1 min |

Both main workflows share a concurrency group, so the daily run waits if detection is still going.
GitHub can start scheduled runs 5–30 min late; 04:30 leaves room before 05:30.

### GitHub Actions minutes (private repo, free plan includes 2,000 min/month)

| | per month |
|---|---|
| daily check, 30 × ~15 min | ~450 |
| nightly detect when idle, ~26 × 1 min | ~26 |
| Sunday maintenance, 4–5 × ~40 min | ~180 |
| tests on code changes | ~5 |
| **steady state** | **~650** |
| first pass of detection (one time, Dec 2026) | +~340 |

Check real usage at GitHub > Settings > Billing and plans > Usage (Actions minutes).

## Where results go

- `results/latest.json` and `results/latest.csv`: jobs from the newest run
- `results/health.json`: what worked and what broke in the newest run
- `results/run_status.json`: the workflow's own outcome (`success` / `failure`) and a link to the run
- `results/YYYY-MM-DD.json` / `.csv`: a copy per day (IST date)
- `state/seen_jobs.json`: job ids already seen per company (for pages without dates)
- `state/health.json`: per-company history used to work out health

`latest.json`:

```json
{"meta": {"version": "2.0", "run_at_utc": "...", "run_finished_utc": "...", "duration_seconds": 640,
          "companies_with_endpoint": 2900, "companies_checked": 2900, "successes": 2860, "failures": 40,
          "skipped_time_limit": 0, "requests": 6100, "matches": 9, "dropped_for_experience": 3,
          "status": "partial", "window_hours": 24},
 "health": {"broken": 12, "newly_broken": ["..."], "alarms": []},
 "jobs": [{"company": "...", "category": "aws_partner", "tags": "aws_partner;aws_shortlist",
           "title": "DevOps Engineer", "location": "Pune, India", "url": "https://...", "ats": "lever",
           "posted_at": "2026-12-20T03:10:00+00:00", "reason": "posted_in_window", "senior_flag": "",
           "fit_score": 87, "skills_matched": "terraform;kubernetes;docker;linux;prometheus;grafana",
           "description_read": "yes", "exp_min": 1.0, "exp_max": 3.0, "experience_fit": "good",
           "salary_text": "INR 900000-1400000 per-year-salary", "salary_lpa_min": 9.0,
           "salary_lpa_max": 14.0, "salary_10lpa_plus": "yes"}],
 "failed_companies": ["..."]}
```

`meta.status`: `ok` (everything checked), `partial` (some companies failed or the time limit
was reached), `failed` (every company failed: the workflow turns red), `crashed` (the script
broke; whatever was collected is still saved and the workflow turns red).

### Job fields

- `reason`: `posted_in_window` when the job system gives a posting date inside the last 24 h;
  `new_since_last_run` for pages with no dates (a job id not seen before; the first time a page
  is read its jobs are only recorded, not listed).
- `fit_score` (0–100): Terraform 15, Kubernetes/EKS/Helm 15, AWS 13, Docker 12, Linux 12,
  Prometheus 10, Grafana 8, plus 15 when the title itself is DevOps/SRE/platform/cloud/infra.
  Lambda and DynamoDB are not boosted. Jobs are sorted best fit first, newest within.
  `description_read=no` means only the title was scored.
- Experience: read from the description ("2+ years of experience", "3-5 yrs"). `experience_fit`
  is `good` (0–3 years), `stretch` (4) or `unknown`. Jobs asking more than 4 years are dropped and
  counted in `meta.dropped_for_experience`.
- Salary: Lever's salary range, Ashby's compensation summary, or text such as "8-12 LPA",
  "₹8,00,000 - ₹12,00,000", "₹1.2M – ₹2M". `salary_lpa_*` are filled only for INR yearly
  figures; `salary_10lpa_plus` is `yes`, `no` or `unknown`.
- `senior_flag`: `yes` for Senior / Lead / Architect titles. Principal, Staff, Director, Head,
  VP and Manager titles are left out (`--allow-senior` keeps them).
- `tags`: `aws_partner` for AWS consulting partners, `aws_shortlist` for the 23 picked for
  direct outreach.

## Health: how broken pages are caught

Every run records, per company: last success, consecutive failures, last error
(`http_404`, `http_403`, `timeout`, `bad_json`, …) and the job count of the last 10 runs.

A company is **broken** when:
- `failing`: it failed 3 runs in a row, or
- `went_empty`: it showed 0 jobs for 3 runs in a row after earlier showing at least 3.

`results/health.json` has:
- `alarms`: plain sentences for things that need a look, e.g. "31 of 40 workday companies
  failed today: the workday reader may need a fix", "every company failed", "time limit
  reached", "run crashed".
- `totals`: companies in list, with an endpoint, checked, ok, failed, broken, newly broken, recovered
- `coverage`: companies by detection result and by job system, AWS partners with an endpoint
- `newly_broken`, `recovered`, `broken` (with reason, last error, last success, recent job counts)
- `failures_by_ats`, `failed_today`

**Self-repair:** on Sundays the detection pass re-checks broken companies (at most once a week
each). If a failing company's job system has moved, the new one is saved; if nothing is found,
the endpoint is dropped (`endpoint_lost`) so it stops failing every day. A company that still
answers but is empty keeps its endpoint. Companies with no job page found are re-tried every
4 weeks.

**Whole-run failure:** if the check crashes or every company fails, the workflow turns red and
GitHub emails the repo owner. `results/run_status.json` and `meta.status` say the same for
anything reading the results. If `meta.run_at_utc` is not from today, the run did not happen.

Quick look from any machine with the repo:

```bash
python3 jobwatch.py health
```

### Reading results from a Claude cloud session

Attach the repo (read access), then:

```bash
gh api repos/Mohit-cloudinfra/devops-jobwatch/contents/results/latest.json -H "Accept: application/vnd.github.raw"
gh api repos/Mohit-cloudinfra/devops-jobwatch/contents/results/health.json -H "Accept: application/vnd.github.raw"
```

Check `meta.run_at_utc` is from today before using it.

## Running by hand (any machine with internet)

```bash
python3 jobwatch.py detect --auto --max-minutes 60   # finish the first pass (resumable)
python3 jobwatch.py detect --maintenance             # re-check broken / stale companies now
python3 jobwatch.py run                              # list new roles from the last 24 h
python3 jobwatch.py --limit 50 run                   # quick test on 50 companies
python3 jobwatch.py run --hours 72                   # wider window
python3 tests/test_offline.py                        # offline test, no network needed
```

Python 3.9+, standard library only. Options: `--workers` (default 16),
`--interval` (minimum seconds between requests to one host, default 0.3).

## Politeness and robustness

- One request at a time per host every 0.3 s at most; 16 companies in parallel.
- Timeouts of 20 s per request (10 s for guessed domains).
- Retries with exponential backoff and jitter on 408/429/5xx and network errors; `Retry-After`
  is respected and slows every request to that host.
- One company's failure never stops a run; results and state are written even after a crash.
- Generic User-Agent with no personal details.
- Both workflows commit their files even when the main step fails, with up to 5 push retries.

## How companies are matched to a job system

`companies.csv` columns: `company_id, name, category, tags, hq_country, india_cities, website,
careers_url, ats, ats_slug, ats_endpoint, detect_status, detected_at, sources`.

`detect` tries, in order, and keeps only what it can confirm live:

1. **careers page** from a source list: looks for links to Greenhouse, Lever, Ashby,
   SmartRecruiters, Workday, Darwinbox, Keka, Zoho Recruit, Freshteam, iCIMS, SuccessFactors
   or Workable (`detected_from_careers_page`);
2. **company website**: reads the homepage, follows its Careers / Jobs / Join us link and looks
   for a job system there (`detected_from_website`). AWS partners with no known website get
   their likely domains tried (`name.com`, `.in`, `.co.in`, `.io`, `.ai`, `.cloud`, `.tech`);
   a guessed site is accepted only if its title or opening text names the company and it is
   not a parked domain;
3. **public ATS directory** (LastRound AI ATS Company Directory, CC BY 4.0, ~10k
   Greenhouse/Lever/Ashby boards) matched by name and checked live (`directory_match_verified`);
4. **slug probes** on Greenhouse, Lever, Ashby and SmartRecruiters using the company name;
   accepted only if Greenhouse's board name matches the company, or the board lists at least
   one job in India (`probe_verified`);
5. a careers page with no known system is watched as a plain page (`careers_page_html`);
   otherwise `no_endpoint_found`.

Daily endpoints used:

| ATS | Endpoint | Date field | Description / salary |
|---|---|---|---|
| Greenhouse | `boards-api.greenhouse.io/v1/boards/<slug>/jobs` | `first_published` | job detail call for matches |
| Lever | `api.lever.co/v0/postings/<slug>?mode=json` | `createdAt` | in list; `salaryRange` |
| Ashby | `api.ashbyhq.com/posting-api/job-board/<slug>?includeCompensation=true` | `publishedAt` | in list; compensation |
| SmartRecruiters | `api.smartrecruiters.com/v1/companies/<id>/postings?country=in` | `releasedDate` | detail call for matches |
| Workday | `POST <tenant>.wdN.myworkdayjobs.com/wday/cxs/<tenant>/<site>/jobs` (searches devops, SRE, cloud, …) | "Posted Today/Yesterday" | detail call for matches |
| Keka, Darwinbox, Zoho Recruit, Freshteam, iCIMS, Workable, SuccessFactors, plain pages | the page HTML (JSON-LD JobPosting + link texts) | none → seen-jobs file | JSON-LD only |

## Known limits

- Many Indian companies post only on Naukri, LinkedIn or Instahyre. Those stay
  `no_endpoint_found` here and are covered by the daily job-board search instead.
- Darwinbox, Keka, Zoho Recruit and similar pages are often built with JavaScript; the plain
  page reader may see no jobs there. They show in health with a job count of 0 but are not
  flagged unless they earlier showed jobs.
- Experience and salary come from free text and can be missed or misread; check the posting.
- GitHub can switch off a schedule on a repository it sees as idle for 60 days. If the daily
  run ever stops appearing, re-enable it in the Actions tab.
- The company list was built from public lists (Cutshort directory, GCC directories and
  reports, Inc42/YC/startup lists, AWS Partner Solutions Finder). Cutshort rows have no HQ
  country; their `category` (startup/services) was guessed from the name. 30 AWS partner
  websites were filled from well-known company domains and are confirmed live by `detect`.

## Sources for companies.csv

GCCs: gccexplorer.com A–Z index, D&B "Rethinking the Future of GCC" reports, Flexiple city GCC
directories, ANSR GCC landscape report, businessofgcc.com, gccjournal.in, AIM, People Matters,
KPMG/Deloitte GCC reports. Startups/product: Inc42 trackers and city/sector lists, YC India
pages, officechai/failory/startuptalky unicorn lists, GitHub company lists
(code1511/companies-to-apply, beyondfaangm, moreThanFAANGM), builtin.com, beststartup.in.
Small/mid firms: Cutshort company directory (21 of 35 pages), Wellfound DevOps-in-India
listings. AWS partners: AWS Partner Solutions Finder, Consulting Service partners with HQ in
India (126, collected 2026-12-19), plus Minfy, TO THE NEW and CloudKeeper.
