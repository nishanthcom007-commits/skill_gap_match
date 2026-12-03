"""
SkillMatchAI — Main Flask Application (Project P30)
Skill-Gap Matching with Verified Evidence and Bias Audit
"""

from collections import OrderedDict
from functools import wraps
import json
import os
from pathlib import Path
import sqlite3
from flask import Flask, render_template, request, redirect, url_for, flash, session
from werkzeug.security import generate_password_hash, check_password_hash

from database.db import get_db_connection, init_db
from modules.document_parser import save_and_parse_upload
from modules.evidence_verifier import LIMITATION_DISCLAIMER, verify_certificate_evidence
from modules.fairness_audit import analyze_fairness, generate_fairness_chart
from modules.ml_matcher import compute_job_match
from modules.skill_extractor import SKILL_CATEGORIES, categorize_skill, extract_skills_from_text
from modules.skill_gap import build_skill_gap_roadmap

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "skillmatchai_development_secret")

BASE_DIR = Path(__file__).resolve().parent
UPLOAD_DIR = BASE_DIR / "uploads"
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)

# Initialize SQLite schema, migrate legacy candidate rows, and seed demo data
init_db()


# ---------------------------------------------------------------------------
# Access Control Decorators
# ---------------------------------------------------------------------------
def login_required(view_func):
    @wraps(view_func)
    def wrapped(*args, **kwargs):
        if "user_id" not in session:
            flash("Please login to continue.", "warning")
            return redirect(url_for("login"))
        return view_func(*args, **kwargs)
    return wrapped


def role_required(allowed_role):
    def decorator(view_func):
        @wraps(view_func)
        def wrapped(*args, **kwargs):
            if "user_id" not in session:
                flash("Please login to continue.", "warning")
                return redirect(url_for("login"))
            if session.get("user_role") != allowed_role:
                flash("Redirected to your assigned role dashboard.", "warning")
                return redirect(url_for("dashboard"))
            return view_func(*args, **kwargs)
        return wrapped
    return decorator


# ---------------------------------------------------------------------------
# Public Marketing & Info Pages
# ---------------------------------------------------------------------------
@app.route("/")
def home():
    return render_template("index.html")


@app.route("/about")
def about():
    return render_template("about.html")


@app.route("/features")
def features():
    return render_template("features.html")


@app.route("/contact", methods=["GET", "POST"])
def contact():
    if request.method == "POST":
        name = (request.form.get("name") or "").strip()
        email = (request.form.get("email") or "").strip()
        subject = (request.form.get("subject") or "").strip()
        message = (request.form.get("message") or "").strip()

        if not name or not email or not subject or not message:
            flash("Please complete all contact form fields.", "error")
            return redirect(url_for("contact"))

        conn = get_db_connection()
        conn.execute(
            """
            INSERT INTO contact_messages (name, email, subject, message)
            VALUES (?, ?, ?, ?)
            """,
            (name, email, subject, message),
        )
        conn.commit()
        conn.close()

        flash(f"Thank you, {name}! Your message has been saved.", "success")
        return redirect(url_for("contact"))

    return render_template("contact.html")


# ---------------------------------------------------------------------------
# Authentication Routes (Candidate & Recruiter)
# ---------------------------------------------------------------------------
@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        name = (request.form.get("name") or "").strip()
        email = (request.form.get("email") or "").strip().lower()
        password = request.form.get("password") or ""
        role = (request.form.get("role") or "candidate").strip().lower()
        company_name = (request.form.get("company_name") or "").strip()

        if role not in ("candidate", "recruiter"):
            role = "candidate"

        if not name or not email or not password:
            flash("Please fill all required fields.", "error")
            return redirect(url_for("register"))

        if len(password) < 8:
            flash("Password must be at least 8 characters.", "error")
            return redirect(url_for("register"))

        hashed_password = generate_password_hash(password)
        conn = get_db_connection()

        try:
            cursor = conn.execute(
                """
                INSERT INTO users (name, email, password, role, company_name)
                VALUES (?, ?, ?, ?, ?)
                """,
                (name, email, hashed_password, role, company_name if role == "recruiter" else ""),
            )
            user_id = cursor.lastrowid

            if role == "candidate":
                conn.execute(
                    "INSERT OR IGNORE INTO candidate_profiles (user_id) VALUES (?)",
                    (user_id,),
                )

            conn.commit()
            flash(f"{role.capitalize()} account created! Please login.", "success")
            return redirect(url_for("login"))

        except sqlite3.IntegrityError:
            flash("An account with this email already exists.", "error")
            return redirect(url_for("register"))

        finally:
            conn.close()

    return render_template("register.html")


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        email = (request.form.get("email") or "").strip().lower()
        password = request.form.get("password") or ""

        conn = get_db_connection()
        user = conn.execute(
            "SELECT * FROM users WHERE LOWER(email) = ?",
            (email,),
        ).fetchone()
        conn.close()

        if user and check_password_hash(user["password"], password):
            session["user_id"] = user["id"]
            session["user_name"] = user["name"]
            session["user_email"] = user["email"]
            session["user_role"] = user["role"]
            flash(f"Welcome back, {user['name']}!", "success")
            return redirect(url_for("dashboard"))

        flash("Invalid email or password.", "error")
        return redirect(url_for("login"))

    return render_template("login.html")


@app.route("/logout")
def logout():
    session.clear()
    flash("You have been logged out.", "success")
    return redirect(url_for("login"))


# ---------------------------------------------------------------------------
# Role-Based Dashboards
# ---------------------------------------------------------------------------
@app.route("/dashboard")
@login_required
def dashboard():
    if session.get("user_role") == "recruiter":
        return redirect(url_for("recruiter_dashboard"))
    return redirect(url_for("candidate_dashboard"))


@app.route("/candidate-dashboard")
@role_required("candidate")
def candidate_dashboard():
    conn = get_db_connection()
    user_id = session["user_id"]

    user = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    profile = conn.execute(
        "SELECT * FROM candidate_profiles WHERE user_id = ?", (user_id,)
    ).fetchone()
    jobs = conn.execute(
        "SELECT * FROM job_descriptions ORDER BY id DESC"
    ).fetchall()
    skills = conn.execute(
        "SELECT * FROM extracted_skills WHERE user_id = ? ORDER BY is_confirmed DESC, id ASC",
        (user_id,),
    ).fetchall()

    stats = {
        "resumes": conn.execute(
            "SELECT COUNT(*) FROM resumes WHERE user_id = ?", (user_id,)
        ).fetchone()[0],
        "skills": len(skills),
        "verified_skills": sum(1 for s in skills if s["has_evidence"]),
        "certificates": conn.execute(
            "SELECT COUNT(*) FROM certificates WHERE user_id = ?", (user_id,)
        ).fetchone()[0],
        "jobs": len(jobs),
    }

    top_match = conn.execute(
        """
        SELECT m.*, j.title AS job_title, j.company
        FROM matching_results m
        JOIN job_descriptions j ON j.id = m.job_id
        WHERE m.candidate_id = ?
        ORDER BY m.match_score DESC
        LIMIT 1
        """,
        (user_id,),
    ).fetchone()

    top_missing_skills = []
    if top_match:
        try:
            top_missing_skills = json.loads(top_match["missing_skills"] or "[]")
        except Exception:
            top_missing_skills = []

    conn.close()

    return render_template(
        "candidate_dashboard.html",
        user=user,
        profile=profile,
        jobs=jobs,
        skills=skills,
        stats=stats,
        top_match=top_match,
        top_missing_skills=top_missing_skills,
    )


@app.route("/resume-analysis", methods=["GET", "POST"])
@role_required("candidate")
def resume_analysis():
    user_id = session["user_id"]
    conn = get_db_connection()

    if request.method == "POST":
        uploaded = request.files.get("resume_file")
        try:
            parsed = save_and_parse_upload(uploaded, UPLOAD_DIR / "resumes", prefix=f"user{user_id}")
        except ValueError as err:
            conn.close()
            flash(str(err), "error")
            return redirect(url_for("resume_analysis"))

        cursor = conn.execute(
            """
            INSERT INTO resumes (user_id, filename, stored_path, file_type, file_size, extracted_text)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                user_id,
                parsed["filename"],
                parsed["stored_path"],
                parsed["file_type"],
                parsed["file_size"],
                parsed["extracted_text"],
            ),
        )
        resume_id = cursor.lastrowid

        extraction = extract_skills_from_text(parsed["extracted_text"])
        existing_rows = conn.execute(
            "SELECT LOWER(skill_name) FROM extracted_skills WHERE user_id = ?",
            (user_id,),
        ).fetchall()
        existing_lower = {row[0] for row in existing_rows}

        added_count = 0
        for item in extraction["flat"]:
            if item["skill_name"].lower() not in existing_lower:
                conn.execute(
                    """
                    INSERT INTO extracted_skills (user_id, resume_id, skill_name, category, is_confirmed)
                    VALUES (?, ?, ?, ?, 1)
                    """,
                    (user_id, resume_id, item["skill_name"], item["category"]),
                )
                existing_lower.add(item["skill_name"].lower())
                added_count += 1

        conn.commit()
        conn.close()
        flash(
            f"Resume '{parsed['filename']}' parsed ({parsed['word_count']} words). "
            f"Detected {len(extraction['flat'])} skills ({added_count} newly added).",
            "success",
        )
        return redirect(url_for("resume_analysis"))

    user = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    latest_resume = conn.execute(
        "SELECT * FROM resumes WHERE user_id = ? ORDER BY id DESC LIMIT 1",
        (user_id,),
    ).fetchone()
    skill_rows = conn.execute(
        "SELECT * FROM extracted_skills WHERE user_id = ? ORDER BY id ASC",
        (user_id,),
    ).fetchall()
    conn.close()

    grouped_skills = OrderedDict((cat, []) for cat in SKILL_CATEGORIES.keys())
    for row in skill_rows:
        cat = row["category"] if row["category"] in grouped_skills else "Databases & Tools"
        grouped_skills[cat].append(row)

    confirmed_count = sum(1 for r in skill_rows if r["is_confirmed"])

    return render_template(
        "resume_analysis.html",
        user=user,
        latest_resume=latest_resume,
        grouped_skills=grouped_skills,
        categories=list(SKILL_CATEGORIES.keys()),
        total_skills=len(skill_rows),
        confirmed_skills=confirmed_count,
    )


@app.route("/resume-analysis/skills/add", methods=["POST"])
@role_required("candidate")
def add_manual_skill():
    skill_name = (request.form.get("skill_name") or "").strip()
    category = (request.form.get("category") or "").strip()

    if not skill_name:
        flash("Please enter a skill name.", "error")
        return redirect(url_for("resume_analysis"))

    if category not in SKILL_CATEGORIES:
        category = categorize_skill(skill_name)

    user_id = session["user_id"]
    conn = get_db_connection()
    duplicate = conn.execute(
        "SELECT id FROM extracted_skills WHERE user_id = ? AND LOWER(skill_name) = ?",
        (user_id, skill_name.lower()),
    ).fetchone()

    if duplicate:
        conn.close()
        flash(f"'{skill_name}' is already in your skill list.", "warning")
        return redirect(url_for("resume_analysis"))

    conn.execute(
        """
        INSERT INTO extracted_skills (user_id, resume_id, skill_name, category, is_confirmed)
        VALUES (?, NULL, ?, ?, 1)
        """,
        (user_id, skill_name, category),
    )
    conn.commit()
    conn.close()

    flash(f"Added skill '{skill_name}' under {category}.", "success")
    return redirect(url_for("resume_analysis"))


@app.route("/resume-analysis/skills/<int:skill_id>/toggle", methods=["POST"])
@role_required("candidate")
def toggle_skill(skill_id):
    conn = get_db_connection()
    row = conn.execute(
        "SELECT id, is_confirmed FROM extracted_skills WHERE id = ? AND user_id = ?",
        (skill_id, session["user_id"]),
    ).fetchone()
    if row:
        new_state = 0 if row["is_confirmed"] else 1
        conn.execute(
            "UPDATE extracted_skills SET is_confirmed = ? WHERE id = ?",
            (new_state, skill_id),
        )
        conn.commit()
    conn.close()
    return redirect(url_for("resume_analysis"))


@app.route("/resume-analysis/skills/<int:skill_id>/delete", methods=["POST"])
@role_required("candidate")
def delete_skill(skill_id):
    conn = get_db_connection()
    conn.execute(
        "DELETE FROM extracted_skills WHERE id = ? AND user_id = ?",
        (skill_id, session["user_id"]),
    )
    conn.commit()
    conn.close()
    flash("Skill removed from your profile.", "success")
    return redirect(url_for("resume_analysis"))


@app.route("/evidence-verification", methods=["GET", "POST"])
@role_required("candidate")
def evidence_verification():
    user_id = session["user_id"]
    conn = get_db_connection()

    if request.method == "POST":
        title = (request.form.get("title") or "").strip() or "Uploaded Certificate"
        issuer = (request.form.get("issuer") or "").strip()
        uploaded = request.files.get("certificate_file")

        try:
            parsed = save_and_parse_upload(uploaded, UPLOAD_DIR / "certificates", prefix=f"cert_u{user_id}")
        except ValueError as err:
            conn.close()
            flash(str(err), "error")
            return redirect(url_for("evidence_verification"))

        skill_rows = conn.execute(
            "SELECT id, skill_name FROM extracted_skills WHERE user_id = ? AND is_confirmed = 1",
            (user_id,),
        ).fetchall()
        claimed_skills = [row["skill_name"] for row in skill_rows]

        result = verify_certificate_evidence(
            parsed["extracted_text"],
            claimed_skills,
            cert_title=title,
            issuer=issuer,
        )

        conn.execute(
            """
            INSERT INTO certificates (
                user_id, title, issuer, filename, stored_path, extracted_text,
                matched_skills, confidence_score, confidence_label
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                user_id,
                title,
                issuer,
                parsed["filename"],
                parsed["stored_path"],
                parsed["extracted_text"],
                json.dumps(result["matched_skills"]),
                result["confidence_score"],
                result["confidence_label"],
            ),
        )

        matched_lower = {m.lower() for m in result["matched_skills"]}
        for row in skill_rows:
            if row["skill_name"].lower() in matched_lower:
                conn.execute(
                    "UPDATE extracted_skills SET has_evidence = 1 WHERE id = ?",
                    (row["id"],),
                )

        conn.commit()
        conn.close()
        flash(
            f"Certificate '{title}' analyzed ({result['confidence_label']}: {result['confidence_score']}%).",
            "success",
        )
        return redirect(url_for("evidence_verification"))

    user = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    skills = conn.execute(
        "SELECT * FROM extracted_skills WHERE user_id = ? ORDER BY has_evidence DESC, id ASC",
        (user_id,),
    ).fetchall()
    cert_rows = conn.execute(
        "SELECT * FROM certificates WHERE user_id = ? ORDER BY id DESC",
        (user_id,),
    ).fetchall()
    conn.close()

    certificates = []
    for c_row in cert_rows:
        item = dict(c_row)
        try:
            item["matched_skills_list"] = json.loads(c_row["matched_skills"] or "[]")
        except Exception:
            item["matched_skills_list"] = []
        cert_skills = extract_skills_from_text(f"{c_row['title']} {c_row['extracted_text']}")["flat"]
        item["detected_skills_list"] = [s["skill_name"] for s in cert_skills]
        certificates.append(item)

    verified_count = sum(1 for s in skills if s["has_evidence"])

    return render_template(
        "evidence_verification.html",
        user=user,
        skills=skills,
        certificates=certificates,
        verified_count=verified_count,
        disclaimer=LIMITATION_DISCLAIMER,
    )


def _load_candidate_context(conn, user_id):
    """Helper to fetch candidate's latest resume text and confirmed skills."""
    latest_resume = conn.execute(
        "SELECT extracted_text FROM resumes WHERE user_id = ? ORDER BY id DESC LIMIT 1",
        (user_id,),
    ).fetchone()
    skill_rows = conn.execute(
        "SELECT skill_name FROM extracted_skills WHERE user_id = ? AND is_confirmed = 1",
        (user_id,),
    ).fetchall()
    resume_text = latest_resume["extracted_text"] if latest_resume else ""
    skills = [r["skill_name"] for r in skill_rows]
    return resume_text, skills


@app.route("/job-matching", methods=["GET", "POST"])
@role_required("candidate")
def job_matching():
    user_id = session["user_id"]
    conn = get_db_connection()

    user = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    jobs = conn.execute("SELECT * FROM job_descriptions ORDER BY id DESC").fetchall()
    resume_text, candidate_skills = _load_candidate_context(conn, user_id)

    reports = []
    if request.method == "POST":
        action = request.form.get("action") or "match_all"
        selected_job_id = request.form.get("job_id", type=int)

        target_jobs = (
            [j for j in jobs if j["id"] == selected_job_id]
            if action == "match_one" and selected_job_id
            else jobs
        )

        for job in target_jobs:
            try:
                req_skills = json.loads(job["required_skills"] or "[]")
            except Exception:
                req_skills = []

            res = compute_job_match(
                resume_text,
                candidate_skills,
                job["title"],
                job["description_text"],
                req_skills,
            )

            # Upsert latest match result for (candidate_id, job_id)
            conn.execute(
                "DELETE FROM matching_results WHERE candidate_id = ? AND job_id = ?",
                (user_id, job["id"]),
            )
            conn.execute(
                """
                INSERT INTO matching_results (
                    candidate_id, job_id, match_score, tfidf_score, skill_overlap_score,
                    matched_skills, missing_skills
                )
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    user_id,
                    job["id"],
                    res["match_score"],
                    res["tfidf_score"],
                    res["skill_overlap_score"],
                    json.dumps(res["matched_skills"]),
                    json.dumps(res["missing_skills"]),
                ),
            )
            reports.append({
                "job_id": job["id"],
                "job_title": job["title"],
                "company": job["company"],
                "location": job["location"],
                **res,
            })

        conn.commit()
        reports.sort(key=lambda r: r["match_score"], reverse=True)
        flash(f"Calculated Scikit-learn TF-IDF matches for {len(reports)} job role(s).", "success")
    else:
        # Load previously saved match results if available
        saved_rows = conn.execute(
            """
            SELECT m.*, j.title AS job_title, j.company, j.location, j.description_text, j.required_skills
            FROM matching_results m
            JOIN job_descriptions j ON j.id = m.job_id
            WHERE m.candidate_id = ?
            ORDER BY m.match_score DESC
            """,
            (user_id,),
        ).fetchall()

        for row in saved_rows:
            reports.append({
                "job_id": row["job_id"],
                "job_title": row["job_title"],
                "company": row["company"],
                "location": row["location"],
                "match_score": row["match_score"],
                "tfidf_score": row["tfidf_score"],
                "skill_overlap_score": row["skill_overlap_score"],
                "matched_skills": json.loads(row["matched_skills"] or "[]"),
                "missing_skills": json.loads(row["missing_skills"] or "[]"),
                "top_keywords": [],
            })

        # Auto-calculate on first visit if candidate has resume/skills but no saved rows yet
        if not reports and (resume_text or candidate_skills):
            for job in jobs:
                try:
                    req_skills = json.loads(job["required_skills"] or "[]")
                except Exception:
                    req_skills = []
                res = compute_job_match(
                    resume_text,
                    candidate_skills,
                    job["title"],
                    job["description_text"],
                    req_skills,
                )
                conn.execute(
                    """
                    INSERT INTO matching_results (
                        candidate_id, job_id, match_score, tfidf_score, skill_overlap_score,
                        matched_skills, missing_skills
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        user_id,
                        job["id"],
                        res["match_score"],
                        res["tfidf_score"],
                        res["skill_overlap_score"],
                        json.dumps(res["matched_skills"]),
                        json.dumps(res["missing_skills"]),
                    ),
                )
                reports.append({
                    "job_id": job["id"],
                    "job_title": job["title"],
                    "company": job["company"],
                    "location": job["location"],
                    **res,
                })
            conn.commit()
            reports.sort(key=lambda r: r["match_score"], reverse=True)

    conn.close()
    return render_template(
        "job_matching.html",
        user=user,
        jobs=jobs,
        reports=reports,
        has_resume=bool(resume_text),
        has_skills=bool(candidate_skills),
    )


@app.route("/skill-gap")
@role_required("candidate")
def skill_gap():
    user_id = session["user_id"]
    job_id = request.args.get("job_id", type=int)

    conn = get_db_connection()
    user = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    jobs = conn.execute("SELECT * FROM job_descriptions ORDER BY id DESC").fetchall()
    resume_text, candidate_skills = _load_candidate_context(conn, user_id)

    selected_job = None
    if job_id:
        selected_job = next((j for j in jobs if j["id"] == job_id), None)
    if not selected_job and jobs:
        selected_job = jobs[0]

    roadmap = build_skill_gap_roadmap([], [])
    if selected_job:
        try:
            req_skills = json.loads(selected_job["required_skills"] or "[]")
        except Exception:
            req_skills = []
        match_res = compute_job_match(
            resume_text,
            candidate_skills,
            selected_job["title"],
            selected_job["description_text"],
            req_skills,
        )
        roadmap = build_skill_gap_roadmap(
            match_res["matched_skills"],
            match_res["missing_skills"],
        )

    conn.close()
    return render_template(
        "skill_gap.html",
        user=user,
        jobs=jobs,
        selected_job=selected_job,
        roadmap=roadmap,
    )


@app.route("/candidate/profile", methods=["POST"])
@role_required("candidate")
def update_candidate_profile():
    headline = (request.form.get("headline") or "").strip()
    education = (request.form.get("education") or "").strip()
    target_role = (request.form.get("target_role") or "").strip()
    location = (request.form.get("location") or "").strip()

    conn = get_db_connection()
    conn.execute(
        """
        INSERT INTO candidate_profiles (user_id, headline, education, target_role, location)
        VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(user_id) DO UPDATE SET
            headline = excluded.headline,
            education = excluded.education,
            target_role = excluded.target_role,
            location = excluded.location,
            updated_at = CURRENT_TIMESTAMP
        """,
        (session["user_id"], headline, education, target_role, location),
    )
    conn.commit()
    conn.close()

    flash("Candidate profile updated successfully.", "success")
    return redirect(url_for("candidate_dashboard"))


@app.route("/recruiter-dashboard")
@role_required("recruiter")
def recruiter_dashboard():
    conn = get_db_connection()
    user_id = session["user_id"]
    selected_job_id = request.args.get("job_id", type=int)

    user = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    jobs = conn.execute(
        "SELECT * FROM job_descriptions ORDER BY id DESC"
    ).fetchall()

    selected_job = None
    if selected_job_id:
        selected_job = next((j for j in jobs if j["id"] == selected_job_id), None)
    if not selected_job and jobs:
        selected_job = jobs[0]

    candidate_rows = conn.execute(
        """
        SELECT u.id, u.name, u.email, p.headline, p.education, p.target_role
        FROM users u
        LEFT JOIN candidate_profiles p ON p.user_id = u.id
        WHERE u.role = 'candidate'
        ORDER BY u.id DESC
        """
    ).fetchall()

    candidates_data = []
    for cand in candidate_rows:
        cid = cand["id"]
        resume_text, cand_skills = _load_candidate_context(conn, cid)
        ev_count = conn.execute(
            "SELECT COUNT(*) FROM extracted_skills WHERE user_id = ? AND is_confirmed = 1 AND has_evidence = 1",
            (cid,),
        ).fetchone()[0]
        cert_count = conn.execute(
            "SELECT COUNT(*) FROM certificates WHERE user_id = ?",
            (cid,),
        ).fetchone()[0]

        match_report = {
            "match_score": 0.0,
            "tfidf_score": 0.0,
            "skill_overlap_score": 0.0,
            "matched_skills": [],
            "missing_skills": [],
        }
        if selected_job and (resume_text or cand_skills):
            try:
                req_skills = json.loads(selected_job["required_skills"] or "[]")
            except Exception:
                req_skills = []
            match_report = compute_job_match(
                resume_text,
                cand_skills,
                selected_job["title"],
                selected_job["description_text"],
                req_skills,
            )

        candidates_data.append({
            "id": cid,
            "name": cand["name"],
            "email": cand["email"],
            "headline": cand["headline"] or "Candidate",
            "education": cand["education"] or "Not specified",
            "skills": cand_skills,
            "skill_count": len(cand_skills),
            "verified_skill_count": ev_count,
            "cert_count": cert_count,
            "has_resume": bool(resume_text),
            "match_score": match_report["match_score"],
            "matched_skills": match_report["matched_skills"],
            "missing_skills": match_report["missing_skills"],
        })

    candidates_data.sort(key=lambda c: c["match_score"], reverse=True)

    evidence_reports = conn.execute(
        """
        SELECT c.*, u.name AS candidate_name, u.email AS candidate_email
        FROM certificates c
        JOIN users u ON u.id = c.user_id
        ORDER BY c.id DESC
        """
    ).fetchall()

    evidence_list = []
    for row in evidence_reports:
        item = dict(row)
        try:
            item["matched_skills_list"] = json.loads(row["matched_skills"] or "[]")
        except Exception:
            item["matched_skills_list"] = []
        evidence_list.append(item)

    stats = {
        "candidates": len(candidates_data),
        "jobs": len(jobs),
        "matches": conn.execute(
            "SELECT COUNT(*) FROM matching_results"
        ).fetchone()[0],
        "fairness_records": conn.execute(
            "SELECT COUNT(*) FROM fairness_records"
        ).fetchone()[0],
    }
    conn.close()

    return render_template(
        "recruiter_dashboard.html",
        user=user,
        jobs=jobs,
        selected_job=selected_job,
        candidates_data=candidates_data,
        evidence_list=evidence_list,
        stats=stats,
    )


@app.route("/fairness-audit")
@role_required("recruiter")
def fairness_audit():
    """Show selection-rate parity metrics for the selected role's audit records."""
    conn = get_db_connection()
    jobs = conn.execute("SELECT * FROM job_descriptions ORDER BY id DESC").fetchall()
    selected_job_id = request.args.get("job_id", type=int)
    selected_job = next((job for job in jobs if job["id"] == selected_job_id), None)

    if selected_job:
        rows = conn.execute(
            """SELECT candidate_group, selected, match_score, is_synthetic
               FROM fairness_records WHERE job_id = ? ORDER BY id""",
            (selected_job["id"],),
        ).fetchall()
    else:
        rows = conn.execute(
            """SELECT candidate_group, selected, match_score, is_synthetic
               FROM fairness_records ORDER BY id"""
        ).fetchall()
    conn.close()

    records = [dict(row) for row in rows]
    audit = analyze_fairness(records)
    chart_url = None
    if audit["groups"]:
        chart_name = f"fairness-audit-{selected_job['id'] if selected_job else 'all'}.png"
        chart_path = BASE_DIR / "static" / "generated" / chart_name
        if generate_fairness_chart(audit["groups"], chart_path):
            chart_url = url_for("static", filename=f"generated/{chart_name}")
            chart_url += f"?v={chart_path.stat().st_mtime_ns}"

    return render_template(
        "fairness_audit.html",
        jobs=jobs,
        selected_job=selected_job,
        selected_job_id=selected_job["id"] if selected_job else None,
        audit=audit,
        chart_url=chart_url,
        synthetic_records=bool(records) and all(row["is_synthetic"] for row in records),
    )


@app.route("/recruiter/jobs", methods=["POST"])
@role_required("recruiter")
def create_job():
    title = (request.form.get("title") or "").strip()
    location = (request.form.get("location") or "").strip() or "Remote"
    raw_skills = (request.form.get("required_skills") or "").strip()
    description_text = (request.form.get("description_text") or "").strip()

    if not title or not description_text:
        flash("Please provide both a job title and description.", "error")
        return redirect(url_for("recruiter_dashboard"))

    skills_list = [s.strip() for s in raw_skills.split(",") if s.strip()]

    conn = get_db_connection()
    user = conn.execute("SELECT company_name FROM users WHERE id = ?", (session["user_id"],)).fetchone()
    company = (user["company_name"] if user and user["company_name"] else "Partner Organization")

    conn.execute(
        """
        INSERT INTO job_descriptions (recruiter_id, title, company, location, description_text, required_skills)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (session["user_id"], title, company, location, description_text, json.dumps(skills_list)),
    )
    conn.commit()
    conn.close()

    flash(f"Job role '{title}' published!", "success")
    return redirect(url_for("recruiter_dashboard"))


if __name__ == "__main__":
    init_db()
    print("✅ SkillMatchAI Database Ready")
    app.run(debug=True)
