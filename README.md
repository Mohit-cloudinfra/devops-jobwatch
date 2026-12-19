# devops-jobwatch

Watches the career pages and job systems of about 7,500 tech companies in India
(GCCs, product companies, startups, small and mid IT firms) and lists new
DevOps / SRE / cloud / platform / infrastructure roles in India every morning.

It runs on GitHub Actions because job sites must be reached from a normal
internet connection. Nothing is applied to and nobody is contacted; it only
reads public job lists.

## What runs when

| Workflow | When (IST) | What it does |
|---|---|---|
| `detect-job-systems` | 01:00 nightly | One-time, resumable: finds each company's job system and saves it into `companies.csv`. Stops after 170 min and continues the next night. Once all companies are checked it finishes in seconds. |
| `daily-devops-jobs` | 04:30 daily | Checks every company with a known endpoint and writes the results. Takes about 10–20 min. |

Both share a concurrency group, so the daily run waits if detection is still going.
GitHub can start scheduled runs 5–30 min late; 04:30 leaves room before 05:30.

## Where results go

- `results/latest.json` and `results/latest.csv`: the newest run
- `results/YYYY-MM-DD.json` / `.csv`: a copy per day (IST date)
- `state/seen_jobs.json`: job ids already seen per company (for pages without dates)

`latest.json` looks like:

```json
{"meta": {"run_at_utc": "...", "companies_checked": 1234, "failed": 12,
          "requests": 1500, "seconds": 640, "window_hours": 24, "matches": 9},
 "jobs": [{"company": "...", "category": "GCC", "title": "DevOps Engineer",
           "location": "Bengaluru, India", "url": "https://...", "ats": "greenhouse",
           "posted_at": "2026-12-20T03:10:00+00:00", "reason": "posted_in_window",
           "senior_flag": ""}],
 "failed_companies": ["..."]}
```

`reason` is `posted_in_window` when the job system gives a posting date inside the last
24 h, or `new_since_last_run` for pages with no dates (a job id not seen before).
`senior_flag` is `yes` for titles with Senior / Lead / Architect. Principal, Staff,
Director, Head, VP and Manager titles are left out (use `--allow-senior` to keep them).

### Reading results from a Claude cloud session

Attach the repo (read access), then:

```bash
gh api repos/Mohit-cloudinfra/devops-jobwatch/contents/results/latest.json \
  -H "Accept: application/vnd.github.raw"
```

Check `meta.run_at_utc` is from today before using it.

## Running by hand (any machine with internet)

```bash
python3 jobwatch.py detect --max-minutes 60   # find job systems (resumable)
python3 jobwatch.py run                       # list new roles from the last 24 h
python3 jobwatch.py --limit 50 run            # quick test on 50 companies
python3 jobwatch.py run --hours 72            # wider window
```

Python 3.9+, standard library only. Options: `--workers` (default 16),
`--interval` (minimum seconds between requests to one host, default 0.3).

## How companies are matched to a job system

`companies.csv` columns: `company_id, name, category, hq_country, india_cities,
careers_url, ats, ats_slug, ats_endpoint, detect_status, sources`.

`detect` tries, in order, and keeps only what it can confirm live:

1. **careers page** from a source list: reads it and looks for links to Greenhouse,
   Lever, Ashby, SmartRecruiters, Workday, Darwinbox, Keka, Zoho Recruit, Freshteam,
   iCIMS, SuccessFactors or Workable (`detected_from_careers_page`);
2. **public ATS directory** (LastRound AI ATS Company Directory, CC BY 4.0, ~10k
   Greenhouse/Lever/Ashby boards) matched by company name and checked live
   (`directory_match_verified`);
3. **slug probes** on Greenhouse, Lever, Ashby and SmartRecruiters using the company
   name; accepted only if Greenhouse's board name matches the company, or the board
   lists at least one job in India (`probe_verified`);
4. a careers page with no known system is watched as a plain page
   (`careers_page_html`); otherwise `no_endpoint_found`.

Daily endpoints used:

| ATS | Endpoint | Date field |
|---|---|---|
| Greenhouse | `boards-api.greenhouse.io/v1/boards/<slug>/jobs` | `first_published` |
| Lever | `api.lever.co/v0/postings/<slug>?mode=json` | `createdAt` |
| Ashby | `api.ashbyhq.com/posting-api/job-board/<slug>` | `publishedAt` |
| SmartRecruiters | `api.smartrecruiters.com/v1/companies/<id>/postings?country=in` | `releasedDate` |
| Workday | `POST <tenant>.wdN.myworkdayjobs.com/wday/cxs/<tenant>/<site>/jobs` (searches devops, SRE, cloud, …) | "Posted Today/Yesterday" |
| Others / plain pages | the careers page HTML (JSON-LD JobPosting + link texts) | none → seen-jobs file |

## Known limits

- Many Indian companies post only on Naukri, LinkedIn or Instahyre. Those stay
  `no_endpoint_found` here and are covered by the daily job-board search instead.
- Darwinbox, Keka, Zoho Recruit and similar pages are often built with JavaScript;
  the plain-page reader may see no jobs there.
- The company list was built from public lists (Cutshort directory, GCC directories
  and reports, Inc42/YC/startup lists). Cutshort rows have no HQ country; their
  `category` (startup/services) was guessed from the name.

## Sources for companies.csv

GCCs: gccexplorer.com A–Z index, D&B "Rethinking the Future of GCC" reports, Flexiple
city GCC directories, ANSR GCC landscape report, businessofgcc.com, gccjournal.in,
AIM, People Matters, KPMG/Deloitte GCC reports. Startups/product: Inc42 trackers and
city/sector lists, YC India pages, officechai/failory/startuptalky unicorn lists,
GitHub company lists (code1511/companies-to-apply, beyondfaangm, moreThanFAANGM),
builtin.com, beststartup.in. Small/mid firms: Cutshort company directory (21 of 35
pages), Wellfound DevOps-in-India listings.
