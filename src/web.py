"""Flask web interface sharing the same safety rules as the CLI."""

import html

from flask import Flask, request

from src.models import format_istanbul_time
from src.notices import build_notice_channels
from src.repository import SqlAllergenRepo, open_existing_database
from src.rules import evaluate_meal_safety, run_and_record_check


def status_for_value_error(error):
    """Return 404 when a record is missing and 400 for invalid inputs."""
    message = str(error)
    if message.endswith("was not found."):
        return message, 404
    return message, 400


def create_app(db_path, ntfy_topic="", log_path=""):
    """Create the Flask app connected to db_path."""
    app = Flask(__name__)

    @app.get("/")
    def home():
        conn = open_existing_database(db_path)
        try:
            repo = SqlAllergenRepo(conn)
            guests = repo.list_guests()
            foods = repo.list_foods(limit=50)
            history = repo.list_safety_checks(limit=10)
        finally:
            conn.close()

        guest_opts = []
        for g in guests:
            label = html.escape(f"#{g.id} {g.full_name} ({g.room_or_group})")
            guest_opts.append(f"<option value='{g.id}'>{label}</option>")
        food_opts = []
        for f in foods:
            food_opts.append(f"<option value='{f.id}'>{html.escape(f'#{f.id} {f.name}')}</option>")
        rows = []
        for rec in history:
            when = html.escape(format_istanbul_time(rec.checked_at))
            line = html.escape(f"#{rec.id} [{rec.decision}] {rec.guest_name} -> {rec.food_name}")
            rows.append(f"<li>{line} ({when})</li>")

        if len(guest_opts) == 0:
            form_html = "<p>No guests yet. Run <code>python main.py guest-add ...</code> first.</p>"
        else:
            form_html = (
                f"<form method='post' action='/check'>Guest: <select name='guest_id'>{''.join(guest_opts)}</select> "
                f"Food: <select name='food_id'>{''.join(food_opts)}</select> "
                "Policy: <select name='policy'><option value='standard'>standard</option>"
                "<option value='strict'>strict</option></select> <button type='submit'>Check</button></form>"
            )

        history_html = "<ul>" + "".join(rows) + "</ul>"
        if len(rows) == 0:
            history_html = "<p>No safety checks recorded yet.</p>"

        return (
            "<!doctype html><html><head><meta charset='utf-8'><title>Allergen Guard</title></head>"
            f"<body><h1>Allergen Guard</h1>{form_html}<h2>Recent Checks</h2>{history_html}</body></html>"
        )

    @app.get("/check/<int:guest_id>/<int:food_id>")
    def check_status(guest_id, food_id):
        policy = request.args.get("policy", "standard")
        conn = open_existing_database(db_path)
        try:
            repo = SqlAllergenRepo(conn)
            result = evaluate_meal_safety(repo, guest_id, food_id, policy_name=policy)
        except ValueError as error:
            return status_for_value_error(error)
        finally:
            conn.close()

        return (
            f"Decision: {result.decision}\n"
            f"Guest: #{result.guest.id} {result.guest.full_name}\n"
            f"Food: #{result.food.id} {result.food.name}\n"
            f"Reason: {result.reason}\n"
            f"Next step: {result.next_step}"
        ), 200

    @app.post("/check")
    def submit_check():
        try:
            guest_id = int(request.form.get("guest_id", "").strip())
            food_id = int(request.form.get("food_id", "").strip())
        except ValueError:
            return "Invalid guest_id or food_id.", 400

        policy = request.form.get("policy", "standard").strip()
        conn = open_existing_database(db_path)
        try:
            repo = SqlAllergenRepo(conn)
            channels = build_notice_channels(ntfy_topic=ntfy_topic, log_path=log_path)
            result, check_id, _ = run_and_record_check(
                repo, guest_id, food_id, channels=channels, policy_name=policy
            )
        except ValueError as error:
            return status_for_value_error(error)
        finally:
            conn.close()

        body = (
            f"<h1>Check #{check_id}: {html.escape(result.decision)}</h1>"
            f"<p><b>Guest:</b> {html.escape(result.guest.full_name)} | "
            f"<b>Food:</b> {html.escape(result.food.name)}</p>"
            f"<p><b>Reason:</b> {html.escape(result.reason)}</p>"
            f"<p><b>Next step:</b> {html.escape(result.next_step)}</p><p><a href='/'>Back</a></p>"
        )
        return f"<!doctype html><html><head><meta charset='utf-8'></head><body>{body}</body></html>"

    return app
