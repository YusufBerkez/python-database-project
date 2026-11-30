"""Command-line interface for Allergen Guard."""

import argparse
import sqlite3

from src.graph_neo4j import query_two_hop_neo4j, sync_sqlite_to_neo4j
from src.models import DECISION_SAFE, format_istanbul_time
from src.notices import build_notice_channels
from src.repository import (
    SqlAllergenRepo,
    initialize_database,
    open_existing_database,
    validate_file_path,
)
from src.rules import run_and_record_check
from src.web import create_app

DEFAULT_DB_PATH = "kitchen.db"
DEFAULT_SEED_PATH = "allergen_seed.db"


def parse_allergy_specs(raw_items, shared_note):
    """Parse --allergy 'slug:severity' options into tuples."""
    if raw_items is None or len(raw_items) == 0:
        raise ValueError(
            "Provide at least one --allergy option in 'slug:severity' format "
            "(for example: --allergy tree_nuts:severe)."
        )
    specs = []
    for raw in raw_items:
        parts = raw.split(":")
        if len(parts) != 2:
            raise ValueError(
                f"Invalid --allergy value '{raw}'. Use 'slug:severity' "
                "(for example: tree_nuts:severe)."
            )
        slug = parts[0].strip().lower()
        severity = parts[1].strip().lower()
        specs.append((slug, severity, shared_note))
    return specs


def cmd_init(args):
    created_new, counts = initialize_database(args.db, args.seed)
    if created_new:
        print(f"Initialized new database '{args.db}' from '{args.seed}'.")
    else:
        print(f"Database '{args.db}' already exists; preserved existing records.")
    print(
        f"Catalog ready: {counts['food_items']} food items, "
        f"{counts['ingredients']} ingredients, {counts['allergens']} allergens."
    )
    print(
        f"Operational records: {counts['guests']} guests, "
        f"{counts['safety_checks']} safety checks."
    )


def cmd_guest_add(args):
    specs = parse_allergy_specs(args.allergy, args.note)
    conn = open_existing_database(args.db)
    try:
        repo = SqlAllergenRepo(conn)
        profile = repo.create_guest_with_allergies(args.name, args.group, specs)
    finally:
        conn.close()

    guest = profile.guest
    print(f"Registered Guest #{guest.id}: {guest.full_name} ({guest.room_or_group})")
    for item in profile.allergies:
        print(f"  - {item.allergen_name} ({item.allergen_slug}): {item.severity}")


def cmd_guest_update(args):
    conn = open_existing_database(args.db)
    try:
        repo = SqlAllergenRepo(conn)
        action, profile = repo.add_or_update_guest_allergy(
            args.guest, args.allergen, args.severity, args.note
        )
    finally:
        conn.close()

    guest = profile.guest
    print(
        f"Allergy {action} for Guest #{guest.id} ({guest.full_name}): "
        f"{args.allergen} -> {args.severity}"
    )


def cmd_guest_list(args):
    conn = open_existing_database(args.db)
    try:
        repo = SqlAllergenRepo(conn)
        guests = repo.list_guests()
        if len(guests) == 0:
            print("No guests registered yet.")
            return
        for guest in guests:
            allergies = repo.get_guest_allergies(guest.id)
            labels = []
            for item in allergies:
                labels.append(f"{item.allergen_slug}:{item.severity}")
            joined = ", ".join(labels)
            if joined == "":
                joined = "none"
            print(f"#{guest.id:<3} {guest.full_name:24} [{guest.room_or_group}] -> {joined}")
    finally:
        conn.close()


def cmd_food_search(args):
    conn = open_existing_database(args.db)
    try:
        repo = SqlAllergenRepo(conn)
        foods = repo.search_foods(args.query, limit=args.limit)
    finally:
        conn.close()

    if len(foods) == 0:
        print(f"No food items matched '{args.query}'.")
        return
    print(f"{'ID':5} {'CATEGORY':16} NAME")
    print("-" * 72)
    for food in foods:
        print(f"{food.id:<5} {food.category:16} {food.name}")
        if args.verbose:
            print(f"      Ingredients: {food.ingredients_text}")


def cmd_check(args):
    checked_log = ""
    if args.log_file is not None and args.log_file.strip() != "":
        checked_log = validate_file_path(args.log_file, ".log", must_exist=False)

    conn = open_existing_database(args.db)
    try:
        repo = SqlAllergenRepo(conn)
        channels = build_notice_channels(ntfy_topic=args.ntfy_topic, log_path=checked_log)
        result, check_id, deliveries = run_and_record_check(
            repo,
            args.guest,
            args.food,
            channels=channels,
            policy_name=args.policy,
            dry_run=args.dry_run,
        )
    finally:
        conn.close()

    print(f"Decision : {result.decision}")
    print(f"Guest    : #{result.guest.id} {result.guest.full_name} ({result.guest.room_or_group})")
    print(f"Food     : #{result.food.id} {result.food.name}")
    print(f"Reason   : {result.reason}")
    print(f"Next step: {result.next_step}")
    if args.dry_run:
        print("Mode     : DRY RUN (not saved to database, no external alert sent)")
    else:
        print(f"Saved as : Safety Check #{check_id}")
        if result.decision != DECISION_SAFE and args.verbose:
            print("Alert delivery log:")
            for channel, status, ack, _ in deliveries:
                print(f"  - {channel} [{status}]: {ack}")


def cmd_history(args):
    conn = open_existing_database(args.db)
    try:
        repo = SqlAllergenRepo(conn)
        records = repo.list_safety_checks(
            guest_id=args.guest, since_date=args.since, limit=args.limit
        )
        if len(records) == 0:
            print("No matching safety checks found.")
            return
        for rec in records:
            local_time = format_istanbul_time(rec.checked_at)
            print(
                f"#{rec.id:<3} [{rec.decision:7}] {local_time} | "
                f"Guest #{rec.guest_id} {rec.guest_name} | "
                f"Food #{rec.food_item_id} {rec.food_name}"
            )
            if args.verbose:
                print(f"     Reason: {rec.reason}")
                for log in repo.get_alert_logs(rec.id):
                    print(f"     Alert [{log.channel} / {log.status}]: {log.response_text}")
    finally:
        conn.close()


def cmd_explain(args):
    if args.engine == "neo4j":
        rows = query_two_hop_neo4j(args.allergen, food_name=args.food, limit=args.limit)
        engine_label = "Neo4j Cypher (two-hop MATCH)"
    else:
        conn = open_existing_database(args.db)
        try:
            repo = SqlAllergenRepo(conn)
            allergen = repo.get_allergen_by_slug(args.allergen)
            if allergen is None:
                raise ValueError(f"Allergen '{args.allergen}' was not found.")
            links = repo.find_two_hop_by_allergen(
                allergen.slug, food_name=args.food, limit=args.limit
            )
        finally:
            conn.close()
        rows = []
        for link in links:
            rows.append((link.food_name, link.ingredient_name, link.allergen_name))
        engine_label = "SQLite JOIN (two-hop equivalent)"

    print(f"Engine: {engine_label}")
    print(f"{'FOOD':36} | {'EVIDENCE (INGREDIENT)':26} | ALLERGEN")
    print("-" * 82)
    if len(rows) == 0:
        print("No two-hop ingredient paths matched.")
        return
    for food_name, ingredient_name, allergen_name in rows:
        print(f"{food_name[:36]:36} | {ingredient_name[:26]:26} | {allergen_name}")


def cmd_graph_sync(args):
    conn = open_existing_database(args.db)
    try:
        repo = SqlAllergenRepo(conn)
        summary = sync_sqlite_to_neo4j(repo)
    finally:
        conn.close()

    print("Synced SQLite records to Neo4j:")
    print(
        f"  Nodes: {summary['foods']} FoodItem, {summary['ingredients']} Ingredient, "
        f"{summary['allergens']} Allergen, {summary['guests']} Guest"
    )
    print(
        f"  Edges: {summary['uses_ingredient_edges']} USES_INGREDIENT, "
        f"{summary['contains_allergen_edges']} CONTAINS_ALLERGEN"
    )


def cmd_web(args):
    conn = open_existing_database(args.db)
    conn.close()

    checked_log = ""
    if args.log_file is not None and args.log_file.strip() != "":
        checked_log = validate_file_path(args.log_file, ".log", must_exist=False)

    app = create_app(args.db, ntfy_topic=args.ntfy_topic, log_path=checked_log)
    print(f"Starting Allergen Guard web desk at http://{args.host}:{args.port}")
    app.run(host=args.host, port=args.port, debug=False)


ACTIONS = {
    "init": cmd_init,
    "guest-add": cmd_guest_add,
    "guest-update": cmd_guest_update,
    "guest-list": cmd_guest_list,
    "food-search": cmd_food_search,
    "check": cmd_check,
    "history": cmd_history,
    "explain": cmd_explain,
    "graph-sync": cmd_graph_sync,
    "web": cmd_web,
}


def build_parser():
    parser = argparse.ArgumentParser(
        prog="allergen-guard",
        description=(
            "Allergen Guard: kitchen and dietitian meal safety verification "
            "with SQLite persistence, alert notifications, Flask web UI, and Neo4j queries."
        ),
    )
    parser.add_argument(
        "--db",
        default=DEFAULT_DB_PATH,
        help="Path to the working SQLite database file (default: kitchen.db)",
    )
    parser.add_argument(
        "--seed",
        default=DEFAULT_SEED_PATH,
        help="Path to the read-only catalog seed database (default: allergen_seed.db)",
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="Print additional evidence and alert delivery details",
    )

    subparsers = parser.add_subparsers(dest="command", required=True)

    subparsers.add_parser(
        "init",
        help="Create or verify the working SQLite database from allergen_seed.db",
    )

    p_add = subparsers.add_parser(
        "guest-add",
        help="Register a guest/patient with one or more allergies",
    )
    p_add.add_argument("--name", required=True, help="Guest full name")
    p_add.add_argument("--group", required=True, help="Room, ward, table, or class")
    p_add.add_argument(
        "--allergy",
        action="append",
        required=True,
        help="Allergy in 'slug:severity' format (repeatable), e.g. tree_nuts:severe",
    )
    p_add.add_argument("--note", default="", help="Optional kitchen or dietitian note")

    p_upd = subparsers.add_parser(
        "guest-update",
        help="Add or update an allergen severity on an existing guest",
    )
    p_upd.add_argument("--guest", type=int, required=True, help="Guest ID")
    p_upd.add_argument("--allergen", required=True, help="Allergen slug")
    p_upd.add_argument(
        "--severity",
        required=True,
        choices=["mild", "severe", "anaphylaxis"],
        help="Updated severity level",
    )
    p_upd.add_argument("--note", default="", help="Optional note")

    subparsers.add_parser("guest-list", help="List registered guests and their allergies")

    p_fsearch = subparsers.add_parser(
        "food-search",
        help="Search food items by dish name, brand, or ingredient text",
    )
    p_fsearch.add_argument("--query", required=True, help="Search keyword")
    p_fsearch.add_argument("--limit", type=int, default=15, help="Maximum rows to show")

    p_check = subparsers.add_parser(
        "check",
        help="Check whether a food item is SAFE, CAUTION, or BLOCKED for a guest",
    )
    p_check.add_argument("--guest", type=int, required=True, help="Guest ID")
    p_check.add_argument("--food", type=int, required=True, help="Food item ID")
    p_check.add_argument(
        "--policy",
        default="standard",
        choices=["standard", "strict"],
        help="Cross-contact trace policy (default: standard)",
    )
    p_check.add_argument(
        "--dry-run",
        action="store_true",
        help="Preview the decision without saving to SQLite or sending external alerts",
    )
    p_check.add_argument(
        "--ntfy-topic",
        default="",
        help="Optional ntfy topic for mobile push notifications",
    )
    p_check.add_argument(
        "--log-file",
        default="",
        help="Optional .log file path to append alert audit lines",
    )

    p_hist = subparsers.add_parser("history", help="Display saved safety check history")
    p_hist.add_argument("--guest", type=int, default=None, help="Filter by Guest ID")
    p_hist.add_argument("--since", default=None, help="Filter checks on or after YYYY-MM-DD")
    p_hist.add_argument("--limit", type=int, default=20, help="Maximum rows to show")

    p_exp = subparsers.add_parser(
        "explain",
        help="Show two-hop FoodItem -> Ingredient -> Allergen evidence",
    )
    p_exp.add_argument("--allergen", required=True, help="Allergen slug, e.g. tree_nuts")
    p_exp.add_argument("--food", default=None, help="Optional food name filter")
    p_exp.add_argument(
        "--engine",
        default="sqlite",
        choices=["sqlite", "neo4j"],
        help="Query engine: sqlite JOIN (default) or neo4j Cypher",
    )
    p_exp.add_argument("--limit", type=int, default=25, help="Maximum paths to show")

    subparsers.add_parser(
        "graph-sync",
        help="Sync SQLite catalog and guests to Neo4j (requires NEO4J_URI and NEO4J_PASSWORD)",
    )

    p_web = subparsers.add_parser(
        "web",
        help="Start the Flask web interface sharing the same business rules",
    )
    p_web.add_argument("--host", default="127.0.0.1", help="Host address (default: 127.0.0.1)")
    p_web.add_argument("--port", type=int, default=5000, help="Port number (default: 5000)")
    p_web.add_argument("--ntfy-topic", default="", help="Optional ntfy topic for alerts")
    p_web.add_argument("--log-file", default="", help="Optional .log file path for alerts")

    return parser


def main(argv=None):
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
        handler = ACTIONS[args.command]
        handler(args)
        return 0
    except ValueError as error:
        print(f"Error: {error}")
        return 1
    except FileNotFoundError as error:
        print(f"Error: {error}")
        return 1
    except PermissionError as error:
        print(f"Error: Permission denied ({error})")
        return 1
    except sqlite3.Error as error:
        print(f"Database error: {error}")
        return 1
    except OSError as error:
        print(f"File error: {error}")
        return 1
    except RuntimeError as error:
        print(f"Error: {error}")
        return 1
    except KeyboardInterrupt:
        print("\nOperation cancelled by user.")
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
