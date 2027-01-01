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
| `detect-job-systems` | ~13:00 daily | Works through companies waiting for detection (most valuable first: AWS shortlist, AWS partners, GCCs, product, startups, services; resumable, stops after 170 min, continues the next night). With none waiting it exits in seconds, except **Sundays**, when it spends up to 40 min re-checking broken companies and companies with no job page found in the last 4 weeks. | 2–3 h when a pass is queued, then ~1 min (Sun ~40 min) |
| `daily-devops-jobs` | scheduled 21:53, 23:53, 01:23, 02:53 and 04:23 | The first start of the night checks every company with a known job endpoint, in six parallel fetch jobs (one GitHub machine each), then one merge job writes jobs and health. Later starts exit in seconds unless that run failed or is over 4 h old. | ~10 min |
| `tests` | on code changes | Offline test with fake job boards on localhost. | ~1 min |

Why five start times: GitHub starts scheduled runs late. In Dec 2026 the single 04:30 run started
between 07:45 and 10:03 IST, so the 05:31 routine always read the previous day's file. Detection
moved to midday so it never holds up the night run.

### GitHub Actions minutes

The repository is public, and GitHub does not count Actions minutes for public repositories on
its standard runners. The figures below only matter if it is made private again (the free plan
then includes 2,000 min/month):

| | per month |
|---|---|
| daily check, 30 × ~15 min | ~450 |
| nightly detect when idle, ~26 × 1 min | ~26 |
| Sunday maintenance, 4–5 × ~40 min | ~180 |
| tests on code changes | ~5 |
| **steady state** | **~650** |
| first pass of detection (one time, Dec 2026) | +~340 |
| second pass with website lookup (one time, Dec 2026) | +~350 |

Check real usage at GitHub > Settings > Billing and plans > Usage (Actions minutes).

## Where results go

- `results/latest.json` and `results/latest.csv`: jobs from the newest run
- `results/health.json`: what worked and what broke in the newest run
- `results/run_status.json`: the workflow's own outcome (`success` / `failure`) and a link to the run
- `results/YYYY-MM-DD.json` / `.csv`: a copy per morning (`meta.for_date`: a run after noon IST counts for the next morning)
- `state/seen_jobs.json`: job ids already seen per company (for pages without dates)
- `state/health.json`: per-company history used to work out health
- `state/reported.json`: jobs already listed (kept 60 days), so a job is listed once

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

- `reason`: `posted_in_window` when the job system gives a posting date inside the window
  (48 h in the daily workflow); `new_since_last_run` for pages with no dates (a job id not seen
  before; the first time a page is read its jobs are only recorded, not listed).
- `confidence`: `high` = the job system itself gave a recent posting date; `medium` = no date
  from the job system, but the job's own page gives a posting date in the last 21 days;
  `low` = a new link on a careers page that nothing else confirms (check it by hand). Jobs are
  sorted by confidence, then fit, then newest.
- Plain careers pages: a link counts as a job only if its text reads like a job title (has
  engineer, administrator, architect, …, and no "consulting", "services", "hire", …) and its
  address looks like a job page (not /blog/, /services/, /case-studies/, /hire-…). Undated
  matches are dropped when the title or address names a place outside India, and their job page
  is opened (up to 150 a run): dropped if it says closed, is past `validThrough`, is older than
  21 days, or its schema.org address is outside India.
- `meta` also has `for_date`, `new_matches`, `carried_from_earlier_run`, `matches_by_confidence`,
  `dropped_foreign`, `dropped_closed_or_old`, `already_reported`, `job_pages_opened`.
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
- Titles kept: DevOps, DevSecOps, SRE / site reliability, platform, cloud (engineer, ops,
  admin, …), infrastructure (engineer, specialist, administrator, …), Kubernetes / OpenShift /
  EKS / AKS, Linux / Unix / system administrator, build and release, observability, MLOps.
  Titles with sales, account manager, recruiter, marketing, intern, trainer, instructor or
  faculty are left out. Location must be in India; "Remote" with no country counts only for
  companies based in India (startups, services firms, AWS partners, or HQ India).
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
- `cannot_read`: companies whose job site refuses automated reads (Darwinbox), with their
  careers link, to check by hand; `totals.cannot_read` counts them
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

Version 2.1 (Dec 2026) added a website lookup, more job systems and a second detection pass for
every company that had no job system (`detect_status=rediscover`).

`companies.csv` columns: `company_id, name, category, tags, hq_country, india_cities, website,
careers_url, ats, ats_slug, ats_endpoint, detect_status, detected_at, sources`.

`detect` tries, in order, and keeps only what it can confirm live:

1. **careers page** from a source list or an earlier pass: looks for links to Greenhouse, Lever,
   Ashby, SmartRecruiters, Freshteam, Zoho Recruit, Keka, Breezy, Recruitee, Oracle Recruiting
   Cloud, Workday, Darwinbox, iCIMS, SuccessFactors or Workable, or recognises a Phenom or
   Radancy career site from the page itself. If the page has none, it follows up to 3
   "search jobs / open positions / current openings" links one click further
   (`detected_from_careers_page`);
2. **company website**: reads the homepage, follows its Careers / Jobs / Join us links, and also
   tries `careers.<domain>`, `jobs.<domain>` and `<domain>/careers` (`detected_from_website`).
   Companies with no website on file get one looked up by name:
   - Clearbit's public company-name autocomplete, used only when the returned name is exactly
     the company's name, and only if the site (when it loads) names the company;
   - Wikidata's "official website" for GCCs and product companies, used only when the entry is
     described as a company and its label matches;
   - plain guesses (`name.com`, `.in`, `.co.in`, `.io`, `.ai`), accepted only if the page names
     the company and is not a parked domain;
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
| Workday | `POST <tenant>.wdN.myworkdayjobs.com/wday/cxs/<tenant>/<site>/jobs` (one OR search: devops OR sre OR "site reliability" OR …, up to 3 pages) | "Posted Today/Yesterday" | detail call for matches |
| SuccessFactors career sites ("RMK", on the company's own domain) | `<careers host>/search/?q=<keyword>&sortColumn=referencedate&sortDirection=desc` | row date | none |
| Phenom | `POST <careers host>/widgets` (site search, country = India; devops, SRE, cloud, …) | `postedDate` | teaser in list |
| Oracle Recruiting Cloud | `<pod>.fa.<dc>.oraclecloud.com/hcmRestApi/resources/latest/recruitingCEJobRequisitions` (keyword searches) | `PostedDate` | short description |
| Keka | `<slug>.keka.com/careers/api/embedjobs/default/active/<portal id>` (id from the page shell or its logo path) | `publishedOn` | in list; experience |
| Zoho Recruit | the careers page's embedded job list (`<input id="jobs">`); tries .com and .eu when .in says "does not exist" | `Date_Opened` | in list; experience |
| Freshteam | `<slug>.freshteam.com/hire/widgets/jobs.json` | `created_at` | in list |
| Breezy | `<slug>.breezy.hr/json` | `published_date` | salary |
| Recruitee | `<slug>.recruitee.com/api/offers/` | `published_at` | in list |
| BambooHR | `<slug>.bamboohr.com/careers/list` | detail call `datePosted` for matching titles | none |
| Radancy (TalentBrew) | `<careers host>/<lang>/search-jobs?k=<keyword>` (job links) | none → seen-jobs file | none |
| Workable, plain pages | the page HTML (JSON-LD JobPosting + job-like links) | none → seen-jobs file, then the job's own page | JSON-LD only |
| Darwinbox, iCIMS, SuccessFactors login pages | **not read** (Darwinbox: Cloudflare answers 403; iCIMS: job-site names give no address to GitHub's machines; bare `career{N}.successfactors.com`: no job list without a browser). Listed in `results/health.json` under `cannot_read`. | | |

### Extra board lookup (Jan 2027)

`python3 jobwatch.py detect --more-probes` (Actions > detect-job-systems > Run workflow > tick
*more_probes*) looks for Keka, Zoho Recruit, Freshteam, Recruitee and Breezy boards under the
names of companies with no job system found and of plain careers-page companies. Keka and Zoho
answer for any name, so a board counts only if its page names the company and its job list loads;
the others must list an India location. Resumable (`state/probed_more.json`). New companies going
through detection get the same lookups. Tested on a sample first: about 3% of companies with no
job system and 7% of plain careers pages had such a board. Sitemaps were tested too (17% list job
pages, almost none with fresh dates) and are not used.

## Known limits

- Many Indian companies post only on Naukri, LinkedIn or Instahyre. Those stay
  `no_endpoint_found` here and are covered by the daily job-board search instead.
- Darwinbox career sites block automated reads (see above). Eightfold career sites (e.g.
  Qualcomm, Amgen) keep their job API closed ("Not authorized"), so they stay as plain pages.
- Workday sits behind Cloudflare, which refuses (429) most requests from GitHub's machines
  whatever the pacing (tested 1 Jan 2027: 3 s, 6 s and 10 s gaps all mostly refused). jobwatch
  respects that: one search per tenant from one machine, one retry after a pause, and the rest
  wait for the next run. Expect most Workday companies to be missing on any night; their roles
  usually also appear on LinkedIn and Naukri, which the daily job-board search covers.
- Plain-page companies (`html`) only show jobs whose title appears as a link on the page;
  pages built with JavaScript may show none.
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
