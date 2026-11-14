"""End-to-end walkthrough of the web app for all four roles, in a headless browser.

Needs: pip install playwright requests && playwright install chromium
Run against a fresh database with a superuser root@example.com / correct-horse-battery,
seed_reference_data loaded, and the server on port 8791. Run it from backend/.
Screenshots are written to /tmp/shots.
"""
import io, subprocess, sys, os, requests, docx
from playwright.sync_api import sync_playwright
B = "http://127.0.0.1:8791"; A = B + "/api/v1"; PW = "correct-horse-battery"
os.makedirs("/tmp/shots", exist_ok=True)
# A real worker runs alongside the server for the whole walkthrough, exactly as in normal use.
WORKER = subprocess.Popen([sys.executable, "manage.py", "agent_worker", "--interval", "1"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env={**os.environ, "LOG_LEVEL": "ERROR"})
import atexit; atexit.register(WORKER.kill)
def worker(): pass
def s(email):
    r = requests.post(f"{A}/auth/login/", json={"email": email, "password": PW}); r.raise_for_status()
    x = requests.Session(); x.headers["Authorization"] = "Bearer " + r.json()["access"]; return x
problems = []
with sync_playwright() as p:
    browser = p.chromium.launch()
    def ctx(width=1280, height=900):
        c = browser.new_context(viewport={"width": width, "height": height}); pg = c.new_page()
        pg.on("console", lambda m: problems.append(("console", pg.url, m.text)) if m.type == "error" and "fonts.g" not in m.text and "ERR_" not in m.text else None)
        pg.on("pageerror", lambda e: problems.append(("pageerror", pg.url, str(e))))
        pg.on("response", lambda r: problems.append(("http", r.url, r.status)) if r.status >= 400 and "/api/" in r.url and r.status != 401 else None)
        return pg
    def shot(pg, name): pg.wait_for_timeout(700); pg.screenshot(path=f"/tmp/shots/{name}.png", full_page=True)
    def signin(pg, email):
        pg.goto(B + "/login"); pg.fill("input[type=email]", email); pg.fill("input[type=password]", PW); pg.click("button[type=submit]"); pg.wait_for_selector(".shell")

    # employer through the UI
    e = ctx(); e.goto(B + "/"); shot(e, "01-landing"); e.goto(B + "/login"); shot(e, "01b-login")
    e.goto(B + "/register?role=EMPLOYER"); e.fill("input[name=full_name]", "Hauwa Bello"); e.fill("input[name=email]", "hr@gmail.com"); e.fill("input[name=password]", PW); e.check("input[name=accept_terms]"); e.click("button[type=submit]")
    e.wait_for_selector("text=Register your organisation"); e.fill("input[name=name]", "Lagos Fintech Ltd"); e.fill("input[name=website]", "https://lagosfintech.example"); e.fill("input[name=industry]", "Technology"); e.select_option("select[name=state]", "Lagos")
    e.click("text=Register organisation >> nth=-1"); e.wait_for_selector("text=Awaiting verification")
    e.click("text=Manage postings"); e.click("text=New posting"); e.fill("dialog input[name=title]", "SIWES Backend Intern"); e.select_option("dialog select[name=state]", "Lagos")
    e.fill("dialog input[name=duration_months_min]", "3"); e.fill("dialog input[name=duration_months_max]", "6"); e.fill("dialog input[name=eligible_courses]", "Computer Science"); e.fill("dialog input[name=skills]", "Python*, Git")
    e.fill("dialog textarea[name=description]", "Work with our payments backend team."); e.click("dialog button[type=submit]"); e.wait_for_selector("text=SIWES Backend Intern"); shot(e, "02-employer-postings")

    # admin verifies through the UI
    a = ctx(); signin(a, "root@example.com"); shot(a, "03-console"); a.click("text=Verification"); a.wait_for_selector("text=Lagos Fintech Ltd")
    a.on("dialog", lambda d: d.accept("CAC checked")); a.click("button:has-text('Verify')"); a.wait_for_selector("text=None waiting"); shot(a, "04-verification")
    e.reload(); e.click("button:has-text('Publish')"); e.wait_for_selector(".tag:has-text('Open')")

    # student through the UI
    st = ctx(); st.goto(B + "/register"); st.fill("input[name=full_name]", "Tunde Bello"); st.fill("input[name=email]", "tunde@example.com"); st.fill("input[name=phone]", "08030000000"); st.fill("input[name=password]", PW); st.check("input[name=accept_terms]"); st.click("button[type=submit]")
    st.wait_for_selector("text=Finish setting up"); shot(st, "05-student-overview-new")
    st.click("text=Complete your profile"); st.wait_for_selector("text=Studies and placement")
    st.fill("input[type=search]", "unimed"); st.click("button:has-text('University of Medical Sciences, Ondo')"); st.wait_for_selector(".chosen")
    st.fill("input[name=course_of_study]", "Computer Science"); st.fill("input[name=academic_level]", "300"); st.select_option("select[name=state_of_residence]", "Ondo")
    st.click(".chip:text-is('Lagos')"); st.click(".chip:text-is('Ondo')"); st.fill("input[name=duration_months]", "6"); st.fill("input[name=expected_start_date]", "2027-03-01"); st.fill("input[name=preferred_industries]", "Technology")
    st.click("text=Save profile"); st.wait_for_selector("text=Profile saved")
    d = docx.Document(); d.add_paragraph("Tunde Bello. Skills: Python, Django, Git."); buf = io.BytesIO(); d.save(buf); open("/tmp/cv.docx", "wb").write(buf.getvalue())
    st.click("nav >> text=Documents"); st.wait_for_selector("text=Upload a document"); st.set_input_files("input[type=file]", "/tmp/cv.docx"); st.click("button:has-text('Upload')"); st.wait_for_selector("text=Being read")
    worker(); st.wait_for_selector(".tag:has-text('Read')", timeout=15000); shot(st, "06-documents")
    st.click("nav >> text=Profile"); st.wait_for_selector("text=Studies and placement")
    for _ in range(20):
        if st.locator("text=Found in your CV").count(): break
        st.wait_for_timeout(1000); st.reload(); st.wait_for_selector("text=Studies and placement")
    st.wait_for_selector("text=Found in your CV"); shot(st, "07-profile")
    for name in ("Python", "Django", "Git"): st.click(f"button:has-text('✓ {name}')"); st.wait_for_timeout(500)
    st.wait_for_selector("text=has everything the placement assistant needs")
    st.click("nav >> text=Overview"); st.wait_for_selector(".lead-panel"); shot(st, "07b-overview-ready")
    st.click("nav >> text=Matches"); st.wait_for_selector(".score"); shot(st, "08-matches")
    st.click("nav >> text=Opportunities"); st.wait_for_selector("text=SIWES Backend Intern"); shot(st, "09-opportunities")
    st.click("nav >> text=Placement assistant"); st.fill("textarea[name=request_text]", "Six-month SIWES in Lagos"); st.click("text=Start the search"); st.wait_for_selector("text=Placement search")
    worker(); worker(); st.wait_for_selector("text=waiting for your approval", timeout=15000); shot(st, "10-assistant")
    st.click("nav >> text=Overview"); st.wait_for_selector("text=waiting for your decision"); shot(st, "11-overview-approval")
    st.click("text=Read and decide"); st.wait_for_selector("text=Review before it is sent"); shot(st, "12-approval")
    m = ctx(390, 800); signin(m, "tunde@example.com"); m.goto(st.url); m.wait_for_selector("text=Review before it is sent"); shot(m, "13-approval-mobile")
    st.click("text=Approve and send"); st.wait_for_timeout(800); worker(); st.wait_for_selector("text=Proof of sending", timeout=15000); shot(st, "14-application-sent")
    st.click("nav >> text=Applications"); st.wait_for_selector(".board"); shot(st, "15-pipeline")

    # employer handles the applicant
    e.click("nav >> text=Applicants"); e.wait_for_selector("text=Tunde Bello"); e.click("text=Tunde Bello"); e.wait_for_selector("text=Applied for"); shot(e, "16-applicant")
    with e.expect_download() as dl: e.click("button:has-text('Download CV')")
    assert dl.value.suggested_filename.endswith(".docx"), dl.value.suggested_filename
    e.click("text=Offer a placement"); e.fill("dialog input[name=start_date]", "2027-03-01"); e.fill("dialog textarea[name=note]", "Welcome"); e.click("dialog button[type=submit]"); e.wait_for_selector("text=waiting for the student")
    st.click("nav >> text=Notifications"); st.wait_for_selector("text=has offered you a placement"); shot(st, "17-notifications")
    st.click("text=has offered you a placement"); st.wait_for_selector("text=Accept offer"); st.click("text=Accept offer"); st.wait_for_selector("text=Offer accepted"); shot(st, "18-offer-accepted")
    st.click("nav >> text=SIWES workspace"); st.wait_for_selector("text=Checklist"); st.fill("textarea[name=activities]", "Set up the Django project. Wrote my first API endpoint."); st.fill("input[name=skills_learned]", "Django REST Framework, Git branching")
    st.click("text=Add entry"); st.wait_for_selector("text=Week 1"); shot(st, "19-siwes")
    st.click("nav >> text=Settings"); st.wait_for_selector("text=Your data"); shot(st, "20-settings")
    with st.expect_download() as dl: st.click("text=Download my data")
    st.click("text=Connect Gmail"); st.wait_for_selector("text=not switched on")

    # institution admin: created via the console UI, then signs in
    a.goto(B + "/console/verification"); a.wait_for_selector("text=Create an account for an institution"); a.fill("input[name=full_name]", "Dr Ade"); a.fill("input[name=email]", "siwes@unimed.example")
    a.select_option("select[name=university]", label="University of Medical Sciences, Ondo"); a.click("text=Create account >> nth=-1"); a.wait_for_selector("text=siwes@unimed.example")
    subprocess.run([sys.executable, "manage.py", "shell", "-c", "from apps.accounts.models import User; u=User.objects.get(email='siwes@unimed.example'); u.set_password('%s'); u.save()" % PW], capture_output=True)
    u = ctx(); signin(u, "siwes@unimed.example"); shot(u, "21-school"); u.click("nav >> text=Students"); u.wait_for_selector("text=Tunde Bello"); shot(u, "22-school-students")
    with u.expect_download() as dl: u.click("text=Export CSV")
    a.goto(B + "/console/tasks"); a.wait_for_selector("text=Agent tasks"); shot(a, "23-tasks"); a.goto(B + "/console/audit"); a.wait_for_selector("table"); shot(a, "24-audit")
    a.goto(B + "/console/companies"); a.wait_for_selector("text=Lagos Fintech Ltd"); shot(a, "25-companies")
    # guards: a student cannot open the console; signed-out users go to login
    st.goto(B + "/console"); st.wait_for_selector(".shell"); assert "/app" in st.url, st.url
    g = ctx(); g.goto(B + "/app/applications"); g.wait_for_selector("text=Sign in"); assert g.url.endswith("/login")
    browser.close()
print("problems:", len(problems))
for x in problems[:25]: print("  ", x)
