"""Flask HTTP service and read-only Department View for P4."""
import logging
import os
from typing import Any

from flask import Flask, jsonify, render_template_string, request

from p4_department.rule_engine import check_all_schemes
from p4_department.schemes import SCHEMES, VALID_STATUSES
from p4_department.service import ApplicationNotFoundError, DepartmentService, InvalidTransitionError

log = logging.getLogger("p4_department.app")

DEPARTMENT_HTML = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Department Pre-Check &amp; Applications View (Read-Only)</title>
  <style>
    :root {
      --bg: #f6f8fb; --card: #ffffff; --text: #152232; --muted: #5a6878; --border: #dce3ec;
      --pass-bg: #e6f6ec; --pass-fg: #146c38;
      --warn-bg: #fff5df; --warn-fg: #946200;
      --fail-bg: #fdeaea; --fail-fg: #a12622;
      --info-bg: #e9f2ff; --info-fg: #1553b8;
    }
    * { box-sizing: border-box; }
    body { margin: 0; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; background: var(--bg); color: var(--text); }
    header { background: #102a43; color: #fff; padding: 18px 28px; display: flex; justify-content: space-between; align-items: center; }
    header h1 { margin: 0; font-size: 1.2rem; font-weight: 600; }
    header .badge { background: rgba(255,255,255,0.16); padding: 4px 10px; border-radius: 999px; font-size: 0.78rem; }
    main { max-width: 1280px; margin: 24px auto; padding: 0 20px 48px; }
    .stats { display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: 12px; margin-bottom: 20px; }
    .stat { background: var(--card); border: 1px solid var(--border); border-radius: 10px; padding: 14px 16px; }
    .stat .label { color: var(--muted); font-size: 0.78rem; text-transform: uppercase; letter-spacing: 0.04em; }
    .stat .val { font-size: 1.5rem; font-weight: 700; margin-top: 4px; }
    .filters { background: var(--card); border: 1px solid var(--border); border-radius: 10px; padding: 12px 16px; margin-bottom: 18px; display: flex; gap: 12px; align-items: center; flex-wrap: wrap; }
    .filters select, .filters button { padding: 6px 10px; border: 1px solid var(--border); border-radius: 6px; font-size: 0.9rem; background: #fff; }
    .filters button { background: #102a43; color: #fff; border-color: #102a43; cursor: pointer; }
    .card { background: var(--card); border: 1px solid var(--border); border-radius: 10px; overflow: hidden; margin-bottom: 24px; }
    .card h2 { margin: 0; padding: 14px 18px; font-size: 1rem; border-bottom: 1px solid var(--border); background: #fafbfd; }
    table { width: 100%; border-collapse: collapse; font-size: 0.88rem; }
    th, td { text-align: left; padding: 12px 14px; border-bottom: 1px solid var(--border); vertical-align: top; }
    th { font-size: 0.76rem; text-transform: uppercase; letter-spacing: 0.04em; color: var(--muted); background: #fafbfd; }
    tr:last-child td { border-bottom: none; }
    .pill { display: inline-block; padding: 2px 8px; border-radius: 999px; font-size: 0.75rem; font-weight: 600; margin: 2px 4px 2px 0; }
    .pill-pass, .st-approved { background: var(--pass-bg); color: var(--pass-fg); }
    .pill-discretion, .st-under_review, .st-query_raised { background: var(--warn-bg); color: var(--warn-fg); }
    .pill-fail, .st-rejected { background: var(--fail-bg); color: var(--fail-fg); }
    .st-submitted { background: var(--info-bg); color: var(--info-fg); }
    .mono { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 0.8rem; }
    .muted { color: var(--muted); font-size: 0.8rem; }
    details summary { cursor: pointer; color: #1553b8; font-size: 0.8rem; margin-top: 4px; }
    ul.checks { margin: 6px 0 0; padding-left: 16px; font-size: 0.8rem; }
  </style>
</head>
<body>
  <header>
    <h1>Kerala Citizen Scheme Portal &mdash; Department Pre-Check View</h1>
    <span class="badge">Read-Only Officer Dashboard</span>
  </header>
  <main>
    <section class="stats">
      <div class="stat"><div class="label">Total Applications</div><div class="val">{{ counts.total }}</div></div>
      <div class="stat"><div class="label">Submitted</div><div class="val">{{ counts.submitted }}</div></div>
      <div class="stat"><div class="label">Under Review</div><div class="val">{{ counts.under_review }}</div></div>
      <div class="stat"><div class="label">Approved</div><div class="val">{{ counts.approved }}</div></div>
      <div class="stat"><div class="label">Query Raised</div><div class="val">{{ counts.query_raised }}</div></div>
      <div class="stat"><div class="label">Audit Events</div><div class="val">{{ audit_events|length }}</div></div>
    </section>

    <form class="filters" method="get">
      <label>Status:
        <select name="status">
          <option value="">All</option>
          {% for s in valid_statuses %}
            <option value="{{ s }}" {% if filter_status == s %}selected{% endif %}>{{ s }}</option>
          {% endfor %}
        </select>
      </label>
      <label>Scheme:
        <select name="scheme_id">
          <option value="">All</option>
          {% for sid, info in schemes.items() %}
            <option value="{{ sid }}" {% if filter_scheme == sid %}selected{% endif %}>{{ sid }} &mdash; {{ info.name }}</option>
          {% endfor %}
        </select>
      </label>
      <button type="submit">Filter</button>
    </form>

    <section class="card">
      <h2>Applications ({{ apps|length }})</h2>
      <table>
        <thead>
          <tr>
            <th>Application</th>
            <th>Applicant</th>
            <th>Scheme</th>
            <th>Status</th>
            <th>Pre-Check Rules &amp; Verdict</th>
            <th>Documents &amp; Other Schemes</th>
            <th>Updated</th>
          </tr>
        </thead>
        <tbody>
          {% if not apps %}
            <tr><td colspan="7" class="muted">No applications submitted yet.</td></tr>
          {% endif %}
          {% for app in apps %}
            <tr>
              <td>
                <div class="mono"><strong>{{ app.application_id }}</strong></div>
                <div class="muted mono">trace: {{ app.trace_id }}</div>
              </td>
              <td>
                <div><strong>{{ app.applicant_details.get("name") or "Citizen" }}</strong></div>
                <div class="muted mono">{{ app.phone }}</div>
                {% if app.applicant_details.get("annual_income") is not none %}
                  <div class="muted">Income: ₹{{ "{:,}".format(app.applicant_details.get("annual_income")) }}</div>
                {% endif %}
              </td>
              <td>
                <div><strong>{{ app.scheme_id }}</strong></div>
                <div class="muted">{{ app.scheme_name }}</div>
              </td>
              <td>
                <span class="pill st-{{ app.status }}">{{ app.status }}</span>
                {% if app.status_reason %}
                  <div class="muted">{{ app.status_reason }}</div>
                {% endif %}
              </td>
              <td>
                {% if app.check_results.eligible is sameas true %}
                  <span class="pill pill-pass">Rule Engine: PASS</span>
                {% elif app.check_results.eligible is sameas false %}
                  <span class="pill pill-fail">Rule Engine: FAIL</span>
                {% else %}
                  <span class="pill pill-discretion">Manual Discretion</span>
                {% endif %}
                <div>
                  {% for r in app.check_results.get("rule_results", []) %}
                    <span class="pill pill-{{ r.status }}">{{ r.rule_id }}</span>
                  {% endfor %}
                </div>
                <details>
                  <summary>Rule details &amp; trace</summary>
                  <ul class="checks">
                    {% for r in app.check_results.get("rule_results", []) %}
                      <li><strong>{{ r.rule_id }}</strong> ({{ r.status }}): {{ r.reason }}</li>
                    {% endfor %}
                  </ul>
                </details>
              </td>
              <td>
                <div><strong>{{ app.documents|length }}</strong> verified docs</div>
                <div class="muted">{{ app.documents | map(attribute='doc_type') | join(', ') }}</div>
                {% if app.other_eligible_schemes %}
                  <div style="margin-top:4px;"><span class="pill pill-pass">Also qualifies: {{ app.other_eligible_schemes|join(', ') }}</span></div>
                {% endif %}
              </td>
              <td class="mono muted">{{ app.updated_at[:19].replace("T", " ") }}Z</td>
            </tr>
          {% endfor %}
        </tbody>
      </table>
    </section>

    <section class="card">
      <h2>Traceable Audit Trail (latest {{ audit_events|length }})</h2>
      <table>
        <thead>
          <tr>
            <th>Timestamp</th>
            <th>Event</th>
            <th>Application / Scheme</th>
            <th>Actor</th>
            <th>Decision</th>
            <th>Trace ID</th>
          </tr>
        </thead>
        <tbody>
          {% if not audit_events %}
            <tr><td colspan="6" class="muted">No audit events recorded yet.</td></tr>
          {% endif %}
          {% for ev in audit_events %}
            <tr>
              <td class="mono muted">{{ ev.timestamp[:19].replace("T", " ") }}Z</td>
              <td><strong>{{ ev.event_type }}</strong></td>
              <td class="mono">{{ ev.application_id or "-" }} / {{ ev.scheme_id or "-" }}</td>
              <td>{{ ev.actor }}</td>
              <td><span class="pill st-{{ ev.decision or 'submitted' }}">{{ ev.decision or "-" }}</span></td>
              <td class="mono muted">{{ ev.trace_id }}</td>
            </tr>
          {% endfor %}
        </tbody>
      </table>
    </section>
  </main>
</body>
</html>
"""


def create_app(*, service: DepartmentService | None = None, db_path: str | None = None) -> Flask:
    svc = service or DepartmentService(db_path=db_path)
    app = Flask(__name__)
    app.extensions["p4"] = {"service": svc}

    @app.get("/health")
    def health():
        return jsonify({"status": "ok", "service": "p4_department"}), 200

    @app.get("/")
    @app.get("/department")
    def department_view():
        status_filter = request.args.get("status") or None
        scheme_filter = request.args.get("scheme_id") or None
        all_apps = svc.list_applications()
        filtered = svc.list_applications(status=status_filter, scheme_id=scheme_filter)
        counts = {
            "total": len(all_apps),
            "submitted": sum(1 for a in all_apps if a["status"] == "submitted"),
            "under_review": sum(1 for a in all_apps if a["status"] == "under_review"),
            "approved": sum(1 for a in all_apps if a["status"] == "approved"),
            "query_raised": sum(1 for a in all_apps if a["status"] == "query_raised"),
        }
        audit_events = svc.get_audit_log(limit=50)
        return render_template_string(
            DEPARTMENT_HTML,
            apps=filtered,
            counts=counts,
            audit_events=audit_events,
            schemes=SCHEMES,
            valid_statuses=VALID_STATUSES,
            filter_status=status_filter or "",
            filter_scheme=scheme_filter or "",
        )

    @app.get("/api/schemes")
    def api_schemes():
        return jsonify({"schemes": SCHEMES}), 200

    @app.post("/api/eligibility")
    def api_eligibility():
        payload = request.get_json(silent=True) or {}
        scheme_id = payload.get("scheme_id")
        details = payload.get("applicant_details") or {}
        if not scheme_id:
            return jsonify({"error": "scheme_id is required"}), 400
        try:
            res = svc.check_eligibility(scheme_id, details, phone=payload.get("phone"))
            return jsonify(res), 200
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400

    @app.post("/api/check-all-schemes")
    def api_check_all_schemes():
        payload = request.get_json(silent=True) or {}
        details = payload.get("applicant_details") or {}
        exclude = payload.get("exclude_scheme_id")
        return jsonify(check_all_schemes(details, exclude_scheme_id=exclude)), 200

    @app.post("/api/applications")
    def api_submit_application():
        payload = request.get_json(silent=True) or {}
        try:
            res = svc.submit_application(payload)
            return jsonify(res), 201
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400

    @app.get("/api/applications")
    def api_list_applications():
        apps = svc.list_applications(
            status=request.args.get("status") or None,
            scheme_id=request.args.get("scheme_id") or None,
            phone=request.args.get("phone") or None,
        )
        return jsonify({"applications": apps}), 200

    @app.get("/api/applications/<application_id>")
    def api_get_application(application_id: str):
        try:
            return jsonify(svc.get_application(application_id)), 200
        except ApplicationNotFoundError as exc:
            return jsonify({"error": str(exc)}), 404

    @app.get("/api/applications/<application_id>/status")
    def api_get_status(application_id: str):
        try:
            return jsonify(svc.get_status(application_id)), 200
        except ApplicationNotFoundError as exc:
            return jsonify({"error": str(exc)}), 404

    @app.post("/api/applications/<application_id>/status")
    def api_transition_status(application_id: str):
        payload = request.get_json(silent=True) or {}
        new_status = payload.get("new_status") or payload.get("status")
        if not new_status:
            return jsonify({"error": "new_status is required"}), 400
        try:
            res = svc.transition_status(
                application_id,
                str(new_status),
                reason=payload.get("reason"),
                actor=str(payload.get("actor") or "officer"),
                notify_p1=bool(payload.get("notify_p1", True)),
            )
            return jsonify(res), 200
        except ApplicationNotFoundError as exc:
            return jsonify({"error": str(exc)}), 404
        except InvalidTransitionError as exc:
            return jsonify({"error": str(exc)}), 400

    @app.get("/api/audit")
    def api_audit():
        app_id = request.args.get("application_id") or None
        limit = int(request.args.get("limit") or 200)
        return jsonify({"audit_log": svc.get_audit_log(application_id=app_id, limit=limit)}), 200

    return app


if __name__ == "__main__":
    app = create_app()
    port = int(os.getenv("P4_PORT", "5004"))
    app.run(host="0.0.0.0", port=port, debug=False)
