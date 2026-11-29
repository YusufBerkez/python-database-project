"""SQLite storage and in-memory test repository."""

import os
import sqlite3

from src.models import (
    AlertLogRecord,
    Allergen,
    FoodAllergenTag,
    FoodItem,
    Guest,
    GuestAllergy,
    GuestProfile,
    IngredientLink,
    SafetyCheckRecord,
    clean_optional_text,
    clean_text,
    now_utc_iso,
    validate_iso_date,
    validate_positive_id,
    validate_severity,
)

OPERATIONAL_SCHEMA_SQL = [
    """
    CREATE TABLE IF NOT EXISTS guests (
        id INTEGER PRIMARY KEY,
        full_name TEXT NOT NULL,
        room_or_group TEXT NOT NULL,
        created_at TEXT NOT NULL
    ) STRICT
    """,
    """
    CREATE TABLE IF NOT EXISTS guest_allergies (
        guest_id INTEGER NOT NULL,
        allergen_id INTEGER NOT NULL,
        severity TEXT NOT NULL CHECK (
            severity = 'mild' OR severity = 'severe' OR severity = 'anaphylaxis'
        ),
        note TEXT NOT NULL,
        PRIMARY KEY (guest_id, allergen_id),
        FOREIGN KEY (guest_id) REFERENCES guests(id),
        FOREIGN KEY (allergen_id) REFERENCES allergens(id)
    ) STRICT
    """,
    """
    CREATE TABLE IF NOT EXISTS safety_checks (
        id INTEGER PRIMARY KEY,
        guest_id INTEGER NOT NULL,
        food_item_id INTEGER NOT NULL,
        decision TEXT NOT NULL CHECK (
            decision = 'SAFE' OR decision = 'CAUTION' OR decision = 'BLOCKED'
        ),
        reason TEXT NOT NULL,
        checked_at TEXT NOT NULL,
        FOREIGN KEY (guest_id) REFERENCES guests(id),
        FOREIGN KEY (food_item_id) REFERENCES food_items(id)
    ) STRICT
    """,
    """
    CREATE TABLE IF NOT EXISTS alert_logs (
        id INTEGER PRIMARY KEY,
        check_id INTEGER NOT NULL,
        channel TEXT NOT NULL,
        status TEXT NOT NULL,
        response_text TEXT NOT NULL,
        sent_at TEXT NOT NULL,
        FOREIGN KEY (check_id) REFERENCES safety_checks(id)
    ) STRICT
    """,
    "CREATE INDEX IF NOT EXISTS idx_safety_checks_guest ON safety_checks(guest_id)",
    "CREATE INDEX IF NOT EXISTS idx_safety_checks_time ON safety_checks(checked_at)",
]

REQUIRED_TABLES = [
    "allergens",
    "ingredients",
    "food_items",
    "food_item_ingredients",
    "food_item_allergens",
    "ingredient_allergens",
    "guests",
    "guest_allergies",
    "safety_checks",
    "alert_logs",
]


def is_protected_system_path(path_text):
    """Block paths inside OS system directories."""
    normalized = os.path.abspath(path_text).lower().replace("\\", "/")
    if normalized.startswith("c:/windows/") or normalized.startswith("c:/program files"):
        return True
    if normalized.startswith("/etc/") or normalized.startswith("/usr/") or normalized.startswith("/bin/"):
        return True
    if normalized.startswith("/system/") or normalized.startswith("/windows/"):
        return True
    return False


def validate_file_path(file_path, expected_extension, must_exist):
    """Check extension, folder scope, and existence for a file path."""
    cleaned = clean_text(file_path, "file path")
    if cleaned == ":memory:":
        return cleaned
    if is_protected_system_path(cleaned):
        raise ValueError(f"Refused out-of-scope system path: {cleaned}")
    if os.path.isdir(cleaned):
        raise ValueError(f"Expected a file path, but got a folder: {cleaned}")
    extension = os.path.splitext(cleaned)[1].lower()
    if extension != expected_extension:
        raise ValueError(f"Path '{cleaned}' must end with '{expected_extension}'.")
    parent = os.path.dirname(cleaned)
    if parent != "" and not os.path.isdir(parent):
        raise FileNotFoundError(f"Target folder does not exist: {parent}")
    if must_exist and not os.path.isfile(cleaned):
        raise FileNotFoundError(f"File was not found: {cleaned}")
    return cleaned


def open_database(db_path):
    """Open SQLite with autocommit enabled and foreign keys turned on."""
    conn = sqlite3.connect(db_path, autocommit=True)
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def verify_schema_ready(conn):
    """Check that all catalog and app tables exist."""
    rows = conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
    existing = set()
    for row in rows:
        existing.add(row[0])
    missing = []
    for table_name in REQUIRED_TABLES:
        if table_name not in existing:
            missing.append(table_name)
    if len(missing) > 0:
        names = ", ".join(missing)
        raise ValueError(
            f"Database is not initialized (missing tables: {names}). Run 'init' first."
        )


def open_existing_database(db_path):
    """Open an already-initialized database file."""
    checked_path = validate_file_path(db_path, ".db", must_exist=True)
    conn = open_database(checked_path)
    try:
        verify_schema_ready(conn)
    except Exception:
        conn.close()
        raise
    return conn


def initialize_database(db_path, seed_path):
    """Copy the seed catalog on first run and create app tables if missing."""
    checked_seed = validate_file_path(seed_path, ".db", must_exist=True)
    checked_db = validate_file_path(db_path, ".db", must_exist=False)

    if checked_db != ":memory:":
        if os.path.abspath(checked_db) == os.path.abspath(checked_seed):
            raise ValueError(
                "Working --db path cannot overwrite the read-only seed file. "
                "Choose a different filename such as 'kitchen.db'."
            )

    created_new = checked_db == ":memory:" or not os.path.exists(checked_db)
    work_conn = open_database(checked_db)
    try:
        if created_new:
            seed_conn = sqlite3.connect(checked_seed, autocommit=True)
            try:
                seed_conn.backup(work_conn)
            finally:
                seed_conn.close()

        work_conn.execute("PRAGMA foreign_keys = ON")
        for statement in OPERATIONAL_SCHEMA_SQL:
            work_conn.execute(statement)

        verify_schema_ready(work_conn)
        counts = {
            "food_items": work_conn.execute("SELECT COUNT(*) FROM food_items").fetchone()[0],
            "ingredients": work_conn.execute("SELECT COUNT(*) FROM ingredients").fetchone()[0],
            "allergens": work_conn.execute("SELECT COUNT(*) FROM allergens").fetchone()[0],
            "guests": work_conn.execute("SELECT COUNT(*) FROM guests").fetchone()[0],
            "safety_checks": work_conn.execute("SELECT COUNT(*) FROM safety_checks").fetchone()[0],
        }
    finally:
        if checked_db != ":memory:":
            work_conn.close()

    return created_new, counts


class SqlAllergenRepo:
    """SQLite repository for food catalog lookups and guest/check storage."""

    def __init__(self, db):
        self.db = db

    def get_allergen_by_slug(self, slug):
        cleaned = clean_text(slug, "allergen slug").lower()
        sql = "SELECT id, slug, name, category FROM allergens WHERE slug = ?"
        row = self.db.execute(sql, (cleaned,)).fetchone()
        if row is None:
            return None
        return Allergen(*row)

    def get_food(self, food_id):
        validate_positive_id(food_id, "food_id")
        sql = (
            "SELECT id, external_id, source, name, brand, category, ingredients_text "
            "FROM food_items WHERE id = ?"
        )
        row = self.db.execute(sql, (food_id,)).fetchone()
        if row is None:
            return None
        return FoodItem(*row)

    def search_foods(self, query, limit=15):
        cleaned = clean_text(query, "query")
        validate_positive_id(limit, "limit")
        pattern = f"%{cleaned}%"
        sql = (
            "SELECT id, external_id, source, name, brand, category, ingredients_text "
            "FROM food_items "
            "WHERE name LIKE ? OR brand LIKE ? OR ingredients_text LIKE ? "
            "ORDER BY id ASC LIMIT ?"
        )
        rows = self.db.execute(sql, (pattern, pattern, pattern, limit)).fetchall()
        results = []
        for row in rows:
            results.append(FoodItem(*row))
        return results

    def list_foods(self, limit=50):
        validate_positive_id(limit, "limit")
        sql = (
            "SELECT id, external_id, source, name, brand, category, ingredients_text "
            "FROM food_items ORDER BY id ASC LIMIT ?"
        )
        rows = self.db.execute(sql, (limit,)).fetchall()
        results = []
        for row in rows:
            results.append(FoodItem(*row))
        return results

    def get_food_direct_allergens(self, food_id):
        validate_positive_id(food_id, "food_id")
        sql = (
            "SELECT a.id, a.slug, a.name, fa.relation_type "
            "FROM food_item_allergens AS fa "
            "INNER JOIN allergens AS a ON a.id = fa.allergen_id "
            "WHERE fa.food_item_id = ? "
            "ORDER BY a.slug ASC, fa.relation_type ASC"
        )
        rows = self.db.execute(sql, (food_id,)).fetchall()
        tags = []
        for row in rows:
            tags.append(FoodAllergenTag(*row))
        return tags

    def get_food_two_hop_allergens(self, food_id):
        """Follow food -> ingredient -> allergen links for one food item."""
        validate_positive_id(food_id, "food_id")
        sql = (
            "SELECT f.id, f.name, i.id, i.name, a.id, a.slug, a.name "
            "FROM food_items AS f "
            "INNER JOIN food_item_ingredients AS fi ON fi.food_item_id = f.id "
            "INNER JOIN ingredients AS i ON i.id = fi.ingredient_id "
            "INNER JOIN ingredient_allergens AS ia ON ia.ingredient_id = i.id "
            "INNER JOIN allergens AS a ON a.id = ia.allergen_id "
            "WHERE f.id = ? "
            "ORDER BY a.slug ASC, i.name ASC"
        )
        rows = self.db.execute(sql, (food_id,)).fetchall()
        links = []
        for row in rows:
            links.append(IngredientLink(*row))
        return links

    def find_two_hop_by_allergen(self, allergen_slug, food_name=None, limit=25):
        """Find food -> ingredient -> allergen paths for an allergen slug."""
        cleaned_slug = clean_text(allergen_slug, "allergen slug").lower()
        validate_positive_id(limit, "limit")
        name_pattern = None
        if food_name is not None and food_name.strip() != "":
            name_pattern = f"%{food_name.strip()}%"
        sql = (
            "SELECT f.id, f.name, i.id, i.name, a.id, a.slug, a.name "
            "FROM food_items AS f "
            "INNER JOIN food_item_ingredients AS fi ON fi.food_item_id = f.id "
            "INNER JOIN ingredients AS i ON i.id = fi.ingredient_id "
            "INNER JOIN ingredient_allergens AS ia ON ia.ingredient_id = i.id "
            "INNER JOIN allergens AS a ON a.id = ia.allergen_id "
            "WHERE a.slug = ? AND (? IS NULL OR f.name LIKE ?) "
            "ORDER BY f.name ASC, i.name ASC LIMIT ?"
        )
        rows = self.db.execute(sql, (cleaned_slug, name_pattern, name_pattern, limit)).fetchall()
        links = []
        for row in rows:
            links.append(IngredientLink(*row))
        return links

    def find_safe_foods_for_allergens(self, blocked_slugs, limit=3):
        """Return dishes that do not match any of the guest's allergens."""
        validate_positive_id(limit, "limit")
        blocked_set = set()
        for slug in blocked_slugs:
            blocked_set.add(slug.strip().lower())

        unsafe_ids = set()
        if len(blocked_set) > 0:
            direct_rows = self.db.execute(
                "SELECT fa.food_item_id, a.slug "
                "FROM food_item_allergens AS fa "
                "INNER JOIN allergens AS a ON a.id = fa.allergen_id"
            ).fetchall()
            for food_id, slug in direct_rows:
                if slug in blocked_set:
                    unsafe_ids.add(food_id)

            two_hop_rows = self.db.execute(
                "SELECT fi.food_item_id, a.slug "
                "FROM food_item_ingredients AS fi "
                "INNER JOIN ingredient_allergens AS ia ON ia.ingredient_id = fi.ingredient_id "
                "INNER JOIN allergens AS a ON a.id = ia.allergen_id"
            ).fetchall()
            for food_id, slug in two_hop_rows:
                if slug in blocked_set:
                    unsafe_ids.add(food_id)

        rows = self.db.execute(
            "SELECT id, external_id, source, name, brand, category, ingredients_text "
            "FROM food_items WHERE category = 'dish' ORDER BY id ASC"
        ).fetchall()
        safe_foods = []
        for row in rows:
            if row[0] not in unsafe_ids:
                safe_foods.append(FoodItem(*row))
                if len(safe_foods) >= limit:
                    break
        return safe_foods

    def get_guest(self, guest_id):
        validate_positive_id(guest_id, "guest_id")
        sql = "SELECT id, full_name, room_or_group, created_at FROM guests WHERE id = ?"
        row = self.db.execute(sql, (guest_id,)).fetchone()
        if row is None:
            return None
        return Guest(*row)

    def list_guests(self):
        sql = "SELECT id, full_name, room_or_group, created_at FROM guests ORDER BY id ASC"
        rows = self.db.execute(sql).fetchall()
        guests = []
        for row in rows:
            guests.append(Guest(*row))
        return guests

    def get_guest_allergies(self, guest_id):
        validate_positive_id(guest_id, "guest_id")
        sql = (
            "SELECT ga.guest_id, a.id, a.slug, a.name, ga.severity, ga.note "
            "FROM guest_allergies AS ga "
            "INNER JOIN allergens AS a ON a.id = ga.allergen_id "
            "WHERE ga.guest_id = ? ORDER BY a.slug ASC"
        )
        rows = self.db.execute(sql, (guest_id,)).fetchall()
        items = []
        for row in rows:
            items.append(GuestAllergy(*row))
        return items

    def get_guest_profile(self, guest_id):
        guest = self.get_guest(guest_id)
        if guest is None:
            return None
        profile = GuestProfile(guest)
        for allergy in self.get_guest_allergies(guest_id):
            profile.add_allergy(allergy)
        return profile

    def create_guest_with_allergies(self, full_name, room_or_group, allergy_specs):
        """Insert a guest and all their allergies in one transaction."""
        clean_name = clean_text(full_name, "guest name")
        clean_group = clean_text(room_or_group, "room or group")

        resolved_rows = []
        seen_slugs = set()
        for spec in allergy_specs:
            slug_raw, severity_raw, note_raw = spec
            allergen = self.get_allergen_by_slug(slug_raw)
            if allergen is None:
                raise ValueError(f"Allergen '{slug_raw}' was not found.")
            if allergen.slug in seen_slugs:
                raise ValueError(f"Duplicate allergen '{allergen.slug}' in request.")
            seen_slugs.add(allergen.slug)
            severity = validate_severity(severity_raw)
            note = clean_optional_text(note_raw)
            resolved_rows.append((allergen.id, severity, note))

        created_at = now_utc_iso()
        self.db.execute("BEGIN")
        try:
            cursor = self.db.execute(
                "INSERT INTO guests (full_name, room_or_group, created_at) VALUES (?, ?, ?)",
                (clean_name, clean_group, created_at),
            )
            guest_id = cursor.lastrowid
            for allergen_id, severity, note in resolved_rows:
                self.db.execute(
                    "INSERT INTO guest_allergies (guest_id, allergen_id, severity, note) "
                    "VALUES (?, ?, ?, ?)",
                    (guest_id, allergen_id, severity, note),
                )
            self.db.execute("COMMIT")
        except Exception:
            self.db.execute("ROLLBACK")
            raise

        return self.get_guest_profile(guest_id)

    def add_or_update_guest_allergy(self, guest_id, allergen_slug, severity, note=""):
        """Add or update an allergy severity for an existing guest."""
        validate_positive_id(guest_id, "guest_id")
        if self.get_guest(guest_id) is None:
            raise ValueError(f"Guest #{guest_id} was not found.")
        allergen = self.get_allergen_by_slug(allergen_slug)
        if allergen is None:
            raise ValueError(f"Allergen '{allergen_slug}' was not found.")
        clean_severity = validate_severity(severity)
        clean_note = clean_optional_text(note)

        self.db.execute("BEGIN")
        try:
            existing = self.db.execute(
                "SELECT 1 FROM guest_allergies WHERE guest_id = ? AND allergen_id = ?",
                (guest_id, allergen.id),
            ).fetchone()
            if existing is not None:
                self.db.execute(
                    "UPDATE guest_allergies SET severity = ?, note = ? "
                    "WHERE guest_id = ? AND allergen_id = ?",
                    (clean_severity, clean_note, guest_id, allergen.id),
                )
                action = "updated"
            else:
                self.db.execute(
                    "INSERT INTO guest_allergies (guest_id, allergen_id, severity, note) "
                    "VALUES (?, ?, ?, ?)",
                    (guest_id, allergen.id, clean_severity, clean_note),
                )
                action = "added"
            self.db.execute("COMMIT")
        except Exception:
            self.db.execute("ROLLBACK")
            raise

        return action, self.get_guest_profile(guest_id)

    def save_safety_check(self, guest_id, food_item_id, decision, reason, checked_at):
        validate_positive_id(guest_id, "guest_id")
        validate_positive_id(food_item_id, "food_item_id")
        self.db.execute("BEGIN")
        try:
            cursor = self.db.execute(
                "INSERT INTO safety_checks "
                "(guest_id, food_item_id, decision, reason, checked_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (guest_id, food_item_id, decision, reason, checked_at),
            )
            check_id = cursor.lastrowid
            self.db.execute("COMMIT")
        except Exception:
            self.db.execute("ROLLBACK")
            raise
        return check_id

    def save_alert_logs(self, check_id, entries):
        validate_positive_id(check_id, "check_id")
        if len(entries) == 0:
            return
        self.db.execute("BEGIN")
        try:
            rows = []
            for channel, status, response_text, sent_at in entries:
                rows.append((check_id, channel, status, response_text, sent_at))
            self.db.executemany(
                "INSERT INTO alert_logs "
                "(check_id, channel, status, response_text, sent_at) "
                "VALUES (?, ?, ?, ?, ?)",
                rows,
            )
            self.db.execute("COMMIT")
        except Exception:
            self.db.execute("ROLLBACK")
            raise

    def list_safety_checks(self, guest_id=None, since_date=None, limit=20):
        validate_positive_id(limit, "limit")
        checked_guest_id = None
        if guest_id is not None:
            checked_guest_id = validate_positive_id(guest_id, "guest_id")

        valid_date = None
        if since_date is not None and since_date.strip() != "":
            valid_date = validate_iso_date(since_date)

        sql = (
            "SELECT sc.id, sc.guest_id, g.full_name, sc.food_item_id, f.name, "
            "sc.decision, sc.reason, sc.checked_at "
            "FROM safety_checks AS sc "
            "INNER JOIN guests AS g ON g.id = sc.guest_id "
            "INNER JOIN food_items AS f ON f.id = sc.food_item_id "
            "WHERE (? IS NULL OR sc.guest_id = ?) "
            "AND (? IS NULL OR substr(sc.checked_at, 1, 10) >= ?) "
            "ORDER BY sc.id DESC LIMIT ?"
        )
        params = (checked_guest_id, checked_guest_id, valid_date, valid_date, limit)
        rows = self.db.execute(sql, params).fetchall()
        records = []
        for row in rows:
            records.append(SafetyCheckRecord(*row))
        return records

    def get_alert_logs(self, check_id):
        validate_positive_id(check_id, "check_id")
        sql = (
            "SELECT id, check_id, channel, status, response_text, sent_at "
            "FROM alert_logs WHERE check_id = ? ORDER BY id ASC"
        )
        rows = self.db.execute(sql, (check_id,)).fetchall()
        logs = []
        for row in rows:
            logs.append(AlertLogRecord(*row))
        return logs

    def export_graph_data(self):
        """Read nodes and edges from SQLite for Neo4j sync."""
        return {
            "allergens": self.db.execute(
                "SELECT id, slug, name, category FROM allergens ORDER BY id ASC"
            ).fetchall(),
            "ingredients": self.db.execute(
                "SELECT id, slug, name FROM ingredients ORDER BY id ASC"
            ).fetchall(),
            "foods": self.db.execute(
                "SELECT id, name, category, source FROM food_items ORDER BY id ASC"
            ).fetchall(),
            "food_ingredients": self.db.execute(
                "SELECT food_item_id, ingredient_id FROM food_item_ingredients "
                "ORDER BY food_item_id, ingredient_id"
            ).fetchall(),
            "ingredient_allergens": self.db.execute(
                "SELECT ingredient_id, allergen_id FROM ingredient_allergens "
                "ORDER BY ingredient_id, allergen_id"
            ).fetchall(),
            "guests": self.db.execute(
                "SELECT id, full_name, room_or_group FROM guests ORDER BY id ASC"
            ).fetchall(),
            "guest_allergies": self.db.execute(
                "SELECT guest_id, allergen_id, severity FROM guest_allergies "
                "ORDER BY guest_id, allergen_id"
            ).fetchall(),
        }


class MemoryAllergenRepo:
    """Dictionary-backed repository for running rule tests without SQLite."""

    def __init__(self):
        self.guests = {}
        self.foods = {}
        self.direct_allergens = {}
        self.two_hop_allergens = {}
        self.saved_checks = []
        self.saved_alerts = []
        self._next_check_id = 1

    def put_guest_profile(self, profile):
        self.guests[profile.guest.id] = profile

    def put_food(self, food, direct_tags=None, two_hop_links=None):
        self.foods[food.id] = food
        if direct_tags is None:
            self.direct_allergens[food.id] = []
        else:
            self.direct_allergens[food.id] = list(direct_tags)
        if two_hop_links is None:
            self.two_hop_allergens[food.id] = []
        else:
            self.two_hop_allergens[food.id] = list(two_hop_links)

    def get_guest_profile(self, guest_id):
        validate_positive_id(guest_id, "guest_id")
        return self.guests.get(guest_id)

    def get_food(self, food_id):
        validate_positive_id(food_id, "food_id")
        return self.foods.get(food_id)

    def get_food_direct_allergens(self, food_id):
        validate_positive_id(food_id, "food_id")
        return list(self.direct_allergens.get(food_id, []))

    def get_food_two_hop_allergens(self, food_id):
        validate_positive_id(food_id, "food_id")
        return list(self.two_hop_allergens.get(food_id, []))

    def find_safe_foods_for_allergens(self, blocked_slugs, limit=3):
        blocked = set()
        for slug in blocked_slugs:
            blocked.add(slug.strip().lower())
        safe = []
        for food_id in sorted(self.foods.keys()):
            food = self.foods[food_id]
            if food.category != "dish":
                continue
            conflict = False
            for tag in self.direct_allergens.get(food_id, []):
                if tag.slug in blocked:
                    conflict = True
            for link in self.two_hop_allergens.get(food_id, []):
                if link.allergen_slug in blocked:
                    conflict = True
            if not conflict:
                safe.append(food)
                if len(safe) >= limit:
                    break
        return safe

    def save_safety_check(self, guest_id, food_item_id, decision, reason, checked_at):
        check_id = self._next_check_id
        self._next_check_id = self._next_check_id + 1
        guest = self.guests[guest_id].guest
        food = self.foods[food_item_id]
        record = SafetyCheckRecord(
            id=check_id,
            guest_id=guest_id,
            guest_name=guest.full_name,
            food_item_id=food_item_id,
            food_name=food.name,
            decision=decision,
            reason=reason,
            checked_at=checked_at,
        )
        self.saved_checks.append(record)
        return check_id

    def save_alert_logs(self, check_id, entries):
        for channel, status, response_text, sent_at in entries:
            log_id = len(self.saved_alerts) + 1
            self.saved_alerts.append(
                AlertLogRecord(
                    id=log_id,
                    check_id=check_id,
                    channel=channel,
                    status=status,
                    response_text=response_text,
                    sent_at=sent_at,
                )
            )
