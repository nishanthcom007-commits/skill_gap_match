/**
 * Static Presentation Demo Layer for Netlify
 * Only injected into dist/*.html by scripts/build_static.py.
 * Simulates login, registration, role-based dashboards, and form actions
 * using localStorage when no Python/SQLite backend is running.
 */
(function () {
    const STORAGE_KEY = "skillmatch_demo_user";

    function getDemoUser() {
        try {
            const raw = localStorage.getItem(STORAGE_KEY);
            return raw ? JSON.parse(raw) : null;
        } catch (err) {
            return null;
        }
    }

    function setDemoUser(user) {
        localStorage.setItem(STORAGE_KEY, JSON.stringify(user));
    }

    function clearDemoUser() {
        localStorage.removeItem(STORAGE_KEY);
    }

    function dashboardPathFor(role) {
        return role === "recruiter" ? "/recruiter-dashboard" : "/candidate-dashboard";
    }

    function showFlash(message, category) {
        let stack = document.querySelector(".flash-stack");
        if (!stack) {
            stack = document.createElement("div");
            stack.className = "flash-stack";
            stack.setAttribute("role", "status");
            stack.setAttribute("aria-live", "polite");
            const main = document.querySelector("main.main-content");
            if (main && main.parentNode) {
                main.parentNode.insertBefore(stack, main);
            } else {
                document.body.prepend(stack);
            }
        }
        const alert = document.createElement("div");
        alert.className = "flash-alert " + (category || "success");
        const span = document.createElement("span");
        span.textContent = message;
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "flash-close";
        btn.setAttribute("aria-label", "Dismiss");
        btn.innerHTML = "&times;";
        btn.addEventListener("click", () => alert.remove());
        alert.appendChild(span);
        alert.appendChild(btn);
        stack.appendChild(alert);
        setTimeout(() => {
            if (alert.parentNode) alert.remove();
        }, 5000);
    }

    function syncNavbar() {
        const user = getDemoUser();
        const navActions = document.querySelector(".nav-actions");
        if (!navActions) return;

        if (user) {
            navActions.innerHTML =
                '<a href="' + dashboardPathFor(user.role) + '" class="btn btn-outline btn-sm">Dashboard</a>' +
                '<a href="/logout" class="btn btn-ghost btn-sm" data-demo-logout="true">Logout</a>';
        } else {
            navActions.innerHTML =
                '<a href="/login" class="btn btn-outline btn-sm">Login</a>' +
                '<a href="/register" class="btn btn-primary btn-sm">Get Started</a>';
        }
    }

    function wireNavigationLinks() {
        document.addEventListener("click", function (e) {
            const link = e.target.closest("a");
            if (!link) return;
            const href = link.getAttribute("href") || "";

            if (href === "/logout" || link.dataset.demoLogout === "true") {
                e.preventDefault();
                clearDemoUser();
                window.location.href = "/";
                return;
            }

            if (href === "/dashboard") {
                e.preventDefault();
                const user = getDemoUser();
                window.location.href = user ? dashboardPathFor(user.role) : "/login";
            }
        });
    }

    function enhanceLoginPage() {
        if (!window.location.pathname.includes("login")) return;
        const form = document.querySelector('form[action="/login"]');
        if (!form) return;

        // Add one-click demo buttons for easy presentation switching
        const demoBox = document.createElement("div");
        demoBox.style.cssText =
            "margin-top: 12px; display: grid; grid-template-columns: 1fr 1fr; gap: 10px;";
        demoBox.innerHTML =
            '<button type="button" id="demoCandidateBtn" class="btn btn-outline btn-sm">Demo Candidate</button>' +
            '<button type="button" id="demoRecruiterBtn" class="btn btn-outline btn-sm">Demo Recruiter</button>';
        form.parentNode.insertBefore(demoBox, form.nextSibling);

        document.getElementById("demoCandidateBtn").addEventListener("click", function () {
            setDemoUser({ role: "candidate", name: "Aarav Sharma", email: "aarav.demo@skillmatchai.demo" });
            window.location.href = "/candidate-dashboard";
        });

        document.getElementById("demoRecruiterBtn").addEventListener("click", function () {
            setDemoUser({ role: "recruiter", name: "Recruiter Admin", email: "recruiter@skillmatchai.demo" });
            window.location.href = "/recruiter-dashboard";
        });

        form.addEventListener("submit", function (e) {
            e.preventDefault();
            const emailInput = form.querySelector('input[name="email"]');
            const email = (emailInput ? emailInput.value : "").trim().toLowerCase();
            const role = email.includes("recruiter") ? "recruiter" : "candidate";
            const name = role === "recruiter" ? "Recruiter Admin" : (email.split("@")[0] || "Candidate");
            setDemoUser({ role: role, name: name, email: email || "demo@skillmatchai.demo" });
            window.location.href = dashboardPathFor(role);
        });
    }

    function enhanceRegisterPage() {
        if (!window.location.pathname.includes("register")) return;
        const form = document.querySelector('form[action="/register"]');
        if (!form) return;

        form.addEventListener("submit", function (e) {
            e.preventDefault();
            const name = (form.querySelector('input[name="name"]')?.value || "Demo User").trim();
            const email = (form.querySelector('input[name="email"]')?.value || "user@skillmatchai.demo").trim();
            const roleField = form.querySelector('select[name="role"], input[name="role"]:checked, input[name="role"]');
            const role = roleField && roleField.value === "recruiter" ? "recruiter" : "candidate";
            setDemoUser({ role: role, name: name, email: email });
            window.location.href = dashboardPathFor(role);
        });
    }

    function enhanceDemoForms() {
        document.querySelectorAll("form").forEach(function (form) {
            const method = (form.getAttribute("method") || "GET").toUpperCase();
            const action = form.getAttribute("action") || "";
            if (method !== "POST") return;
            if (action === "/login" || action === "/register") return;

            form.addEventListener("submit", function (e) {
                e.preventDefault();

                if (action.includes("/contact")) {
                    form.reset();
                    showFlash("Thank you! Your message has been recorded.", "success");
                    return;
                }
                if (action.includes("/skills/add")) {
                    const input = form.querySelector('input[name="skill_name"]');
                    const skillName = input ? input.value.trim() : "";
                    if (skillName) {
                        const list = document.querySelector(".skills-grid, .skill-tags, .tag-list");
                        if (list) {
                            const badge = document.createElement("span");
                            badge.className = "skill-chip confirmed";
                            badge.textContent = skillName;
                            list.appendChild(badge);
                        }
                        if (input) input.value = "";
                        showFlash("Added skill '" + skillName + "' (Demo Mode).", "success");
                    }
                    return;
                }
                if (action.includes("/recruiter/jobs")) {
                    const title = form.querySelector('input[name="title"]')?.value.trim() || "New Role";
                    form.reset();
                    showFlash("Published job role '" + title + "' (Demo Mode).", "success");
                    return;
                }
                if (action.includes("/job-matching")) {
                    showFlash("TF-IDF & Cosine Similarity match refreshed (Demo Mode).", "success");
                    return;
                }
                if (action.includes("/evidence-verification")) {
                    showFlash("Certificate evidence verified (Demo Mode).", "success");
                    return;
                }
                if (action.includes("/resume-analysis")) {
                    showFlash("Resume parsed and skills extracted (Demo Mode).", "success");
                    return;
                }
                if (action.includes("/candidate/profile")) {
                    showFlash("Candidate profile saved (Demo Mode).", "success");
                    return;
                }
                showFlash("Action completed in Demo Mode.", "success");
            });
        });
    }

    document.addEventListener("DOMContentLoaded", function () {
        syncNavbar();
        wireNavigationLinks();
        enhanceLoginPage();
        enhanceRegisterPage();
        enhanceDemoForms();
    });
})();
