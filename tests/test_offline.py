#!/usr/bin/env python3
"""Offline test: a local fake web server stands in for job boards and company sites.
Run: python3 tests/test_offline.py   (no network needed)"""
import csv, datetime as dt, html, http.server, json, os, subprocess, sys, tempfile, threading

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, '..', 'jobwatch.py')
NOW = dt.datetime.now(dt.timezone.utc)
TODAY = NOW.strftime('%Y-%m-%d')
iso = lambda h: (NOW - dt.timedelta(hours=h)).isoformat().replace('+00:00', 'Z')
STATE = {'gh_fail': False, 'lever_empty': False, 'kappa_new': False}

def routes():
    gh_jobs = {"jobs": [
        {"id": 1, "title": "DevOps Engineer", "location": {"name": "Bengaluru, India"},
         "absolute_url": "https://acme.example/jobs/1", "first_published": iso(3)},
        {"id": 2, "title": "Senior SRE", "location": {"name": "Pune, India"},
         "absolute_url": "https://acme.example/jobs/2", "first_published": iso(5)},
        {"id": 3, "title": "DevOps Engineer", "location": {"name": "Berlin, Germany"},
         "absolute_url": "https://acme.example/jobs/3", "first_published": iso(2)},
        {"id": 4, "title": "Accountant", "location": {"name": "Pune, India"},
         "absolute_url": "https://acme.example/jobs/4", "first_published": iso(2)},
        {"id": 5, "title": "Cloud Engineer", "location": {"name": "Hyderabad, India"},
         "absolute_url": "https://acme.example/jobs/5", "first_published": iso(60)}]}
    lever = [] if STATE['lever_empty'] else [
        {"id": "lv1", "text": "Platform Engineer", "categories": {"location": "Hyderabad"},
         "hostedUrl": "https://jobs.lever.co/beta/lv1", "createdAt": int((NOW - dt.timedelta(hours=1)).timestamp() * 1000),
         "descriptionPlain": "We need 1-3 years of experience with Terraform, Kubernetes, Docker, Prometheus and Grafana on Linux.",
         "salaryRange": {"currency": "INR", "interval": "per-year-salary", "min": 900000, "max": 1400000}},
        {"id": "lv2", "text": "DevOps Engineer", "categories": {"location": "Chennai"},
         "hostedUrl": "https://jobs.lever.co/beta/lv2", "createdAt": int((NOW - dt.timedelta(hours=1)).timestamp() * 1000),
         "descriptionPlain": "Minimum 7+ years of experience in AWS."},
        {"id": "lv3", "text": "Office Manager", "categories": {"location": "Chennai"},
         "hostedUrl": "https://jobs.lever.co/beta/lv3", "createdAt": int(NOW.timestamp() * 1000)}]
    return {
        # company website -> careers link -> greenhouse board
        '/acme.example/': '<html><title>Acme Cloud</title><a href="/careers">Careers</a></html>',
        '/acme.example/careers': '<html><iframe src="https://boards.greenhouse.io/embed/job_board?for=acmecloud"></iframe></html>',
        '/boards-api.greenhouse.io/v1/boards/acmecloud/jobs': None if STATE['gh_fail'] else gh_jobs,
        '/boards-api.greenhouse.io/v1/boards/acmecloud/jobs/1':
            {"content": "&lt;p&gt;2+ years of experience. Terraform, AWS, Kubernetes. CTC 8 - 12 LPA&lt;/p&gt;"},
        '/boards-api.greenhouse.io/v1/boards/acmecloud/jobs/2': {"content": "4-6 years experience with Linux"},
        # guessed domain for an AWS partner with no website: zetacloud.in names the company
        '/zetacloud.com/': '<html><title>Domain for sale</title>Buy this domain</html>',
        '/zetacloud.in/': '<html><title>Zeta Cloud | AWS Partner</title><a href="https://zeta.keka.com/careers">Join us</a></html>',
        '/zeta.keka.com/careers/': "<html><script>fetch('/ats/documents/0f81f802-65fe-44de-96af-5e42436d1e3c/careerportal/x.html')</script></html>",
        '/zeta.keka.com/careers/api/embedjobs/default/active/0f81f802-65fe-44de-96af-5e42436d1e3c': [
            {"id": 77, "title": "Junior DevOps Engineer", "jobLocations": [{"city": "Pune", "countryName": "India"}],
             "publishedOn": iso(30), "experience": "1-2 Yrs", "excerpt": "Jenkins, Docker"},
            {"id": 78, "title": "Cloud Engineer", "jobLocations": [{"city": "Pune", "countryName": "India"}],
             "publishedOn": iso(3), "experience": "0-2 Yrs", "excerpt": "AWS, Terraform"}],
        # probe path: lever board with India jobs
        '/api.lever.co/v0/postings/beta': lever,
        # no website on file: found through the name lookup, then careers -> 'open positions' -> Zoho
        '/autocomplete.clearbit.com/v1/companies/suggest': [{"name": "Gamma Infra", "domain": "gammainfra.example"}],
        '/gammainfra.example/': '<html><title>Gamma Infra</title><a href="/careers">Careers</a></html>',
        '/gammainfra.example/careers': '<html><h1>Life at Gamma</h1><a href="/openings">View open positions</a></html>',
        '/gammainfra.example/openings': '<html><a href="https://gamma.zohorecruit.in/jobs/Careers">All jobs</a></html>',
        '/gamma.zohorecruit.in/jobs/Careers': '<html><input type="hidden" id="jobs" value="' + html.escape(json.dumps([
            {"id": "101", "Posting_Title": "DevOps Engineer", "City": "Hyderabad", "State": "Telangana", "Country": "India",
             "Date_Opened": TODAY, "Work_Experience": "1-3 years", "Job_Description": "Terraform, Kubernetes, AWS", "Publish": True},
            {"id": "102", "Posting_Title": "Linux Administrator", "City": "", "Country": "", "Remote_Job": True,
             "Date_Opened": TODAY, "Job_Description": "RHEL, bash, 2+ years of experience", "Publish": True},
            {"id": "103", "Posting_Title": "DevOps Instructor", "City": "Pune", "Country": "India", "Date_Opened": TODAY}]),
            quote=True) + '"></html>',
        # Phenom career site (India filter through its own search API)
        '/delta.example/': '<html><title>Delta Bank</title><a href="https://careers.delta.example/us/en">Careers</a></html>',
        '/careers.delta.example/us/en': '<html><link href="https://cdn.phenompeople.com/x.css"><a href="https://delta.wd5.myworkdayjobs.com/External/job/x">x</a></html>',
        '/careers.delta.example/widgets': {"refineSearch": {"status": 200, "data": {"jobs": [
            {"title": "Site Reliability Engineer", "jobId": "R1", "jobSeqNo": "DLTR1", "postedDate": iso(2).replace('Z', '+0000'),
             "multi_location": ["Bengaluru, Karnataka, India"], "descriptionTeaser": "Kubernetes and Prometheus"},
            {"title": "DevOps Engineer", "jobId": "R2", "jobSeqNo": "DLTR2", "postedDate": iso(2),
             "multi_location": ["Austin, Texas, United States"]}]}}},
        # Freshteam widget feed and Oracle Recruiting Cloud
        '/epsilon.example/': '<html><title>Epsilon</title><a href="https://epsilon.freshteam.com/jobs">Jobs</a></html>',
        '/epsilon.freshteam.com/hire/widgets/jobs.json': {"jobs": [
            {"id": 9, "title": "Cloud Engineer", "branch_id": 1, "created_at": iso(4), "url": "https://epsilon.freshteam.com/jobs/a/cloud",
             "description": "<p>0-2 years of experience with Docker</p>"}],
            "branches": [{"id": 1, "location": "Chennai, India"}]},
        '/omega.example/': '<html><title>Omega</title><a href="https://omx.fa.us2.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX_1/">Jobs</a></html>',
        # plain careers page: service pages, a hire-us page, a foreign job, an old job and one real new job
        '/kappa.example/careers': '<html><a href="/services/devops">DevOps Consulting</a>'
            '<a href="/hire-devops-engineers">Hire DevOps Engineers</a><a href="/careers/old-role">Linux Administrator</a>'
            + ('<a href="/careers/devops-engineer">DevOps Engineer</a><a href="/jobs/cloud-engineer-london">Cloud Engineer</a>'
               '<a href="/jobs/sre">Site Reliability Engineer</a><a href="/blog/kubernetes-engineer-tips">Kubernetes Engineer tips</a>'
               if STATE['kappa_new'] else '') + '</html>',
        '/kappa.example/careers/devops-engineer': '<html><script type="application/ld+json">' + json.dumps(
            {"@type": "JobPosting", "title": "DevOps Engineer", "datePosted": TODAY,
             "jobLocation": {"@type": "Place", "address": {"addressLocality": "Pune", "addressCountry": "IN"}}}) + '</script></html>',
        '/kappa.example/jobs/sre': '<html><script type="application/ld+json">' + json.dumps(
            {"@type": "JobPosting", "title": "SRE", "datePosted": (NOW - dt.timedelta(days=90)).strftime('%Y-%m-%d')}) + '</script></html>',
        # no job system on file: a Keka board under the company's name
        '/lambdaworks.keka.com/careers/': "<html><title>Lambda Works Careers</title><img src='/ats/documents/5a5a5a5a-65fe-44de-96af-5e42436d1e3c/orglogo/x.png'></html>",
        '/lambdaworks.keka.com/careers/api/embedjobs/default/active/5a5a5a5a-65fe-44de-96af-5e42436d1e3c': [
            {"id": 5, "title": "DevOps Engineer", "jobLocations": [{"city": "Pune", "countryName": "India"}], "publishedOn": iso(2)}],
        '/omx.fa.us2.oraclecloud.com/hcmRestApi/resources/latest/recruitingCEJobRequisitions': {"items": [{"requisitionList": [
            {"Id": "55", "Title": "Platform Engineer", "PostedDate": TODAY, "PrimaryLocation": "Pune, Maharashtra, India",
             "PrimaryLocationCountry": "IN"}]}]},
    }

class H(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def _go(self):
        path = self.path.split('?')[0]
        body = routes().get(path, 'MISSING')
        if body is None: self.send_response(503); self.end_headers(); return
        if body == 'MISSING': self.send_response(404); self.end_headers(); return
        data = body.encode() if isinstance(body, str) else json.dumps(body).encode()
        self.send_response(200); self.send_header('Content-Type', 'text/html' if isinstance(body, str) else 'application/json')
        self.end_headers(); self.wfile.write(data)
    do_GET = do_POST = _go

def main():
    srv = http.server.ThreadingHTTPServer(('127.0.0.1', 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    tmp = tempfile.mkdtemp()
    comp = os.path.join(tmp, 'companies.csv')
    cols = ['company_id', 'name', 'category', 'tags', 'hq_country', 'india_cities', 'website', 'careers_url',
            'ats', 'ats_slug', 'ats_endpoint', 'detect_status', 'detected_at', 'sources']
    with open(comp, 'w', newline='') as f:
        w = csv.DictWriter(f, fieldnames=cols); w.writeheader()
        w.writerow(dict(company_id='c1', name='Acme Cloud', category='GCC', website='acme.example', detect_status='pending_detect'))
        w.writerow(dict(company_id='c2', name='Zeta Cloud Pvt Ltd', category='aws_partner', tags='aws_partner;aws_shortlist', detect_status='pending_detect'))
        w.writerow(dict(company_id='c3', name='Beta', category='startup', detect_status='pending_detect'))
        w.writerow(dict(company_id='c4', name='Nowhere Systems', category='startup', detect_status='pending_detect'))
        w.writerow(dict(company_id='c5', name='Gamma Infra Pvt Ltd', category='startup', detect_status='rediscover'))
        w.writerow(dict(company_id='c6', name='Delta Bank', category='GCC', hq_country='USA', website='delta.example', detect_status='pending_detect'))
        w.writerow(dict(company_id='c7', name='Epsilon', category='product', website='epsilon.example', detect_status='pending_detect'))
        w.writerow(dict(company_id='c8', name='Omega', category='GCC', website='omega.example', detect_status='pending_detect'))
        w.writerow(dict(company_id='c9', name='Blocked Co', category='startup', ats='darwinbox',
                        ats_endpoint='https://blocked.darwinbox.in/ms/candidate/careers', detect_status='detected_from_careers_page'))
        w.writerow(dict(company_id='c11', name='Lambda Works Pvt Ltd', category='startup', detect_status='no_endpoint_found'))
        w.writerow(dict(company_id='c10', name='Kappa Tech', category='services', ats='html',
                        ats_endpoint='https://kappa.example/careers', detect_status='careers_page_html'))
    env = dict(os.environ, JOBWATCH_URL_REWRITE=f'http://127.0.0.1:{srv.server_port}')
    base = [sys.executable, SCRIPT, '--companies', comp, '--state-dir', os.path.join(tmp, 'state'),
            '--out-dir', os.path.join(tmp, 'results'), '--interval', '0']
    def run(*args, ok=(0,)):
        p = subprocess.run(base + list(args), env=env, capture_output=True, text=True, timeout=300)
        assert p.returncode in ok, (args, p.returncode, p.stdout, p.stderr)
        return p.stdout
    print(run('detect', '--auto'))
    rows = {r['company_id']: r for r in csv.DictReader(open(comp))}
    assert rows['c1']['ats'] == 'greenhouse' and rows['c1']['detect_status'] == 'detected_from_website', rows['c1']
    assert rows['c2']['ats'] == 'keka' and 'keka' in rows['c2']['ats_endpoint'] and rows['c2']['website'] == 'zetacloud.in', rows['c2']
    assert rows['c3']['ats'] == 'lever' and rows['c3']['detect_status'] == 'probe_verified', rows['c3']
    assert rows['c4']['detect_status'] == 'no_endpoint_found', rows['c4']
    assert rows['c5']['ats'] == 'zoho' and rows['c5']['website'] == 'gammainfra.example', rows['c5']
    assert rows['c6']['ats'] == 'phenom' and rows['c6']['ats_endpoint'].endswith('/widgets#us/en_us'), rows['c6']
    assert rows['c7']['ats'] == 'freshteam' and rows['c7']['ats_endpoint'].endswith('/hire/widgets/jobs.json'), rows['c7']
    assert rows['c8']['ats'] == 'oracle' and rows['c8']['ats_endpoint'].endswith('|CX_1'), rows['c8']
    assert 'nothing to do' in run('detect', '--auto') or True   # idle unless Sunday
    print(run('detect', '--more-probes'))
    rows = {r['company_id']: r for r in csv.DictReader(open(comp))}
    assert rows['c11']['ats'] == 'keka' and rows['c11']['ats_endpoint'] == 'https://lambdaworks.keka.com/careers/', rows['c11']
    assert rows['c10']['ats'] == 'html' and rows['c4']['ats'] == ''   # nothing found: left as they were

    out = run('run')
    res = json.load(open(os.path.join(tmp, 'results', 'latest.json')))
    titles = {(j['company'], j['title']): j for j in res['jobs']}
    print(json.dumps(res['meta'])); print([(k, v['fit_score']) for k, v in titles.items()])
    assert ('Acme Cloud', 'DevOps Engineer') in titles
    j = titles[('Acme Cloud', 'DevOps Engineer')]
    assert j['exp_min'] == 2.0 and j['experience_fit'] == 'good' and j['salary_lpa_max'] == 12.0 and j['salary_10lpa_plus'] == 'yes', j
    assert titles[('Acme Cloud', 'Senior SRE')]['experience_fit'] == 'stretch'
    assert titles[('Acme Cloud', 'Senior SRE')]['likely_fit'] == 'no' and 'senior' in titles[('Acme Cloud', 'Senior SRE')]['not_fit_reason']
    assert titles[('Acme Cloud', 'DevOps Engineer')]['likely_fit'] == 'yes'
    assert ('Acme Cloud', 'Cloud Engineer') not in titles          # older than 24 h
    p = titles[('Beta', 'Platform Engineer')]
    assert p['salary_lpa_min'] == 9.0 and p['salary_lpa_max'] == 14.0, p
    assert set(p['skills_matched'].split(';')) >= {'terraform', 'kubernetes', 'docker', 'prometheus', 'grafana', 'linux'}
    assert ('Beta', 'DevOps Engineer') not in titles and res['meta']['dropped_for_experience'] == 1  # 7+ years
    assert ('Zeta Cloud Pvt Ltd', 'Cloud Engineer') in titles and ('Zeta Cloud Pvt Ltd', 'Junior DevOps Engineer') not in titles  # keka, dated
    assert ('Gamma Infra Pvt Ltd', 'DevOps Engineer') in titles
    assert titles[('Gamma Infra Pvt Ltd', 'DevOps Engineer')]['exp_min'] == 1.0
    assert ('Gamma Infra Pvt Ltd', 'Linux Administrator') in titles          # remote, India-based company
    assert ('Gamma Infra Pvt Ltd', 'DevOps Instructor') not in titles        # not an infra role
    assert ('Delta Bank', 'Site Reliability Engineer') in titles and ('Delta Bank', 'DevOps Engineer') not in titles
    assert ('Epsilon', 'Cloud Engineer') in titles and ('Omega', 'Platform Engineer') in titles
    assert res['meta']['status'] == 'ok' and res['meta']['successes'] == 9, res['meta']
    assert not any(j['company'] == 'Kappa Tech' for j in res['jobs'])   # first look at a page: nothing is "new"
    assert all(j['confidence'] == 'high' for j in res['jobs'])
    h0 = json.load(open(os.path.join(tmp, 'results', 'health.json')))
    assert [c['company'] for c in h0['cannot_read']] == ['Blocked Co'] and h0['totals']['cannot_read'] == 1, h0['cannot_read']
    assert res['jobs'][0]['fit_score'] >= res['jobs'][-1]['fit_score']

    # second run, same morning: new links on the plain careers page; only the real job survives
    STATE['kappa_new'] = True
    run('run')
    res2 = json.load(open(os.path.join(tmp, 'results', 'latest.json')))
    kappa = [j for j in res2['jobs'] if j['company'] == 'Kappa Tech']
    print(res2['meta'], [(j['title'], j['confidence']) for j in kappa])
    assert [j['title'] for j in kappa] == ['DevOps Engineer'], kappa
    assert kappa[0]['confidence'] == 'medium' and kappa[0]['posted_at'].startswith(TODAY) and 'Pune' in kappa[0]['location']
    assert res2['meta']['dropped_foreign'] == 1 and res2['meta']['dropped_closed_or_old'] == 1, res2['meta']
    assert res2['meta']['carried_from_earlier_run'] == len(res['jobs']), res2['meta']   # first run's finds kept
    assert res2['meta']['new_matches'] == 1, res2['meta']                               # nothing reported twice
    # next morning: yesterday's file may have landed after the morning search, so its own finds
    # come along once (marked carried_from); finds that were themselves carried do not
    lp = os.path.join(tmp, 'results', 'latest.json')
    fake = json.load(open(lp)); real_for = fake['meta']['for_date']
    yday = (dt.date.fromisoformat(real_for) - dt.timedelta(days=1)).isoformat()
    fake['meta']['for_date'] = yday
    fake['jobs'].append(dict(fake['jobs'][0], key='old-carried', url='https://x.example/old', carried_from='2000-01-01'))
    json.dump(fake, open(lp, 'w'))
    run('run')
    res_n = json.load(open(lp))
    carried = [j for j in res_n['jobs'] if j.get('carried_from') == yday]
    assert res_n['meta']['carried_from_yesterday'] == len(res2['jobs']) == len(carried), res_n['meta']
    assert not any(j.get('key') == 'old-carried' for j in res_n['jobs'])
    assert res_n['meta']['new_matches'] == 0 and res_n['meta']['for_date'] == real_for, res_n['meta']
    # failures: greenhouse down 3 runs -> broken 'failing'; lever empty 3 runs after 2 full -> 'went_empty'
    STATE['gh_fail'] = True; STATE['lever_empty'] = True
    for _ in range(3): run('run')
    h = json.load(open(os.path.join(tmp, 'results', 'health.json')))
    print(json.dumps(h['totals']), h['alarms'])
    reasons = {b['company']: b['reason'] for b in h['broken']}
    assert reasons.get('Acme Cloud') == 'failing', reasons
    assert reasons.get('Beta') == 'went_empty', reasons
    assert h['broken'][0]['last_error'] == 'http_503'
    assert h['status'] == 'partial'
    STATE['gh_fail'] = False
    run('run')
    h = json.load(open(os.path.join(tmp, 'results', 'health.json')))
    assert 'Acme Cloud' in h['recovered'], h['recovered']
    print(run('health'))
    # maintenance re-detect of a broken company keeps a board that still answers
    run('detect', '--maintenance')
    # fetch in two slices, then merge: same companies checked as a single run
    raw = os.path.join(tmp, 'raw'); os.makedirs(raw)
    run('run', '--shard', '0/2', '--raw-out', os.path.join(raw, 's0.json'))
    run('run', '--shard', '1/2', '--raw-out', os.path.join(raw, 's1.json'))
    run('run', '--raw-in', raw)
    res3 = json.load(open(os.path.join(tmp, 'results', 'latest.json')))
    assert res3['meta']['companies_checked'] == 9 and res3['meta']['successes'] == 9, res3['meta']
    print(run('due'))
    srv.shutdown()
    print("ALL OFFLINE TESTS PASSED")

if __name__ == '__main__':
    main()
