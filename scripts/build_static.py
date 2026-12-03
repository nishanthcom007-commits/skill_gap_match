"""
Static build for Netlify.

Netlify can't run the Flask server, so this script loads the real app and
renders both the public pages and pre-populated Candidate/Recruiter demo pages
into dist/, injecting static_demo.js so login, signup, and navigation work
without a live backend or database during static hosting.
"""

from pathlib import Path
import shutil
import sys

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "dist"

sys.path.insert(0, str(ROOT))
from app import app  # noqa: E402
from database.db import get_db_connection  # noqa: E402

PUBLIC_PAGES = {
    "/": "index.html",
    "/about": "about.html",
    "/features": "features.html",
    "/contact": "contact.html",
    "/login": "login.html",
    "/register": "register.html",
}

CANDIDATE_PAGES = {
    "/candidate-dashboard": "candidate-dashboard.html",
    "/resume-analysis": "resume-analysis.html",
    "/evidence-verification": "evidence-verification.html",
    "/job-matching": "job-matching.html",
    "/skill-gap": "skill-gap.html",
}

RECRUITER_PAGES = {
    "/recruiter-dashboard": "recruiter-dashboard.html",
    "/fairness-audit": "fairness-audit.html",
}

DEMO_SCRIPT_TAG = '<script src="/static/js/static_demo.js" defer></script>'


def inject_demo_script(html_bytes: bytes) -> bytes:
    html = html_bytes.decode("utf-8")
    if DEMO_SCRIPT_TAG not in html:
        html = html.replace("</body>", f"    {DEMO_SCRIPT_TAG}\n</body>")
    return html.encode("utf-8")


def render_pages(client, pages: dict[str, str]):
    for path, filename in pages.items():
        response = client.get(path)
        if response.status_code != 200:
            sys.exit(f"Rendering {path} failed with HTTP {response.status_code}")
        (OUT / filename).write_bytes(inject_demo_script(response.data))
        print(f"Rendered {path} -> dist/{filename}")


def get_demo_user(role: str):
    conn = get_db_connection()
    row = conn.execute(
        "SELECT id, name, role FROM users WHERE role = ? ORDER BY id ASC LIMIT 1",
        (role,),
    ).fetchone()
    conn.close()
    if not row:
        sys.exit(f"No seeded demo user found for role={role}")
    return row


def main():
    if OUT.exists():
        shutil.rmtree(OUT)
    OUT.mkdir(parents=True)

    # 1. Public & Auth pages (logged-out view)
    public_client = app.test_client()
    render_pages(public_client, PUBLIC_PAGES)

    # 2. Candidate pages (seeded demo candidate session)
    candidate = get_demo_user("candidate")
    cand_client = app.test_client()
    with cand_client.session_transaction() as sess:
        sess["user_id"] = candidate["id"]
        sess["user_role"] = "candidate"
        sess["user_name"] = candidate["name"]
    render_pages(cand_client, CANDIDATE_PAGES)

    # 3. Recruiter pages (seeded demo recruiter session, also generates fairness chart)
    recruiter = get_demo_user("recruiter")
    rec_client = app.test_client()
    with rec_client.session_transaction() as sess:
        sess["user_id"] = recruiter["id"]
        sess["user_role"] = "recruiter"
        sess["user_name"] = recruiter["name"]
    render_pages(rec_client, RECRUITER_PAGES)

    # 4. /dashboard redirect helper for static hosting
    dashboard_redirect = (
        "<!DOCTYPE html><html><head><meta charset='utf-8'>"
        "<title>Redirecting...</title></head><body><script>"
        "const raw = localStorage.getItem('skillmatch_demo_user');"
        "const user = raw ? JSON.parse(raw) : null;"
        "window.location.replace(user ? (user.role === 'recruiter' ? '/recruiter-dashboard' : '/candidate-dashboard') : '/login');"
        "</script></body></html>"
    )
    (OUT / "dashboard.html").write_text(dashboard_redirect, encoding="utf-8")
    print("Created dist/dashboard.html")

    shutil.copytree(ROOT / "static", OUT / "static")
    print("Copied static/ -> dist/static")


if __name__ == "__main__":
    main()
