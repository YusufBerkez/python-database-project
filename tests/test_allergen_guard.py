"""Unit and integration tests for Allergen Guard.

Run from the project root:
    python -m unittest discover -s tests -v
"""

import io
import os
import tempfile
import unittest

from src.cli import main as cli_main
from src.graph_neo4j import (
    TWO_HOP_BY_ALLERGEN_CYPHER,
    TWO_HOP_BY_FOOD_AND_ALLERGEN_CYPHER,
    load_neo4j_config,
)
from src.models import (
    DECISION_BLOCKED,
    DECISION_CAUTION,
    DECISION_SAFE,
    FoodAllergenTag,
    FoodItem,
    Guest,
    GuestAllergy,
    GuestProfile,
    IngredientLink,
    now_utc_iso,
    validate_iso_date,
    validate_positive_id,
    validate_severity,
)
from src.notices import (
    ConsoleNotice,
    FileLogNotice,
    Notice,
    NtfyNotice,
    dispatch_notices,
)
from src.repository import (
    MemoryAllergenRepo,
    SqlAllergenRepo,
    initialize_database,
    open_existing_database,
)
from src.rules import evaluate_meal_safety, run_and_record_check
from src.web import create_app

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SEED_DB_PATH = os.path.join(PROJECT_ROOT, "allergen_seed.db")


class TestModelsAndValidation(unittest.TestCase):

    def test_validate_positive_id_rejects_bad_values(self):
        self.assertEqual(validate_positive_id(1, "guest_id"), 1)
        with self.assertRaises(ValueError):
            validate_positive_id(0, "guest_id")
        with self.assertRaises(ValueError):
            validate_positive_id(-5, "guest_id")
        with self.assertRaises(ValueError):
            validate_positive_id(True, "guest_id")

    def test_validate_severity_and_date(self):
        self.assertEqual(validate_severity("  SEVERE "), "severe")
        with self.assertRaises(ValueError):
            validate_severity("critical")
        self.assertEqual(validate_iso_date("2026-11-28"), "2026-11-28")
        with self.assertRaises(ValueError):
            validate_iso_date("2026-99-99")
        with self.assertRaises(ValueError):
            validate_iso_date("28/11/2026")

    def test_guest_profile_encapsulation(self):
        guest = Guest(1, "Ayse Demir", "Ward 3B", now_utc_iso())
        profile = GuestProfile(guest)
        allergy = GuestAllergy(1, 1, "tree_nuts", "Tree Nuts", "severe", "")
        profile.add_allergy(allergy)

        view = profile.allergies
        view.clear()
        self.assertEqual(len(profile.allergies), 1)

        with self.assertRaises(ValueError):
            profile.add_allergy(allergy)

        with self.assertRaises(AttributeError):
            profile.allergies = []


class TestRulesWithMemoryRepo(unittest.TestCase):

    def setUp(self):
        self.repo = MemoryAllergenRepo()

        guest = Guest(1, "Deniz Kaya", "Table 12", now_utc_iso())
        profile = GuestProfile(guest)
        profile.add_allergy(GuestAllergy(1, 1, "tree_nuts", "Tree Nuts", "severe", ""))
        profile.add_allergy(GuestAllergy(1, 9, "mustard", "Mustard", "mild", ""))
        self.repo.put_guest_profile(profile)

        guest2 = Guest(2, "Kerem Yilmaz", "ICU Room 4", now_utc_iso())
        profile2 = GuestProfile(guest2)
        profile2.add_allergy(GuestAllergy(2, 9, "mustard", "Mustard", "anaphylaxis", ""))
        self.repo.put_guest_profile(profile2)

        soup = FoodItem(104, "k104", "kaggle_dish", "Tomato Soup", "Kitchen", "dish", "Tomatoes, Salt")
        self.repo.put_food(soup)

        houmous = FoodItem(311, "off311", "openfoodfacts_product", "Houmous extra", "Labeyrie", "condiments", "Sesame")
        self.repo.put_food(
            houmous,
            direct_tags=[FoodAllergenTag(9, "mustard", "Mustard", "may_contain_trace")],
        )

        pesto_pizza = FoodItem(19, "k19", "kaggle_dish", "Pesto Pizza", "Kitchen", "dish", "Pesto sauce, Dough")
        self.repo.put_food(
            pesto_pizza,
            direct_tags=[],
            two_hop_links=[
                IngredientLink(19, "Pesto Pizza", 50, "Pesto sauce", 1, "tree_nuts", "Tree Nuts")
            ],
        )

    def test_safe_dish_approved(self):
        result = evaluate_meal_safety(self.repo, 1, 104)
        self.assertEqual(result.decision, DECISION_SAFE)
        self.assertEqual(len(result.findings), 0)

    def test_trace_caution_vs_anaphylaxis_blocked(self):
        mild_result = evaluate_meal_safety(self.repo, 1, 311, policy_name="standard")
        self.assertEqual(mild_result.decision, DECISION_CAUTION)

        severe_result = evaluate_meal_safety(self.repo, 2, 311, policy_name="standard")
        self.assertEqual(severe_result.decision, DECISION_BLOCKED)

        strict_result = evaluate_meal_safety(self.repo, 1, 311, policy_name="strict")
        self.assertEqual(strict_result.decision, DECISION_BLOCKED)

    def test_hidden_two_hop_allergen_blocked_with_alternative(self):
        result = evaluate_meal_safety(self.repo, 1, 19)
        self.assertEqual(result.decision, DECISION_BLOCKED)
        self.assertIn("Pesto sauce", result.reason)
        self.assertEqual(len(result.safe_alternatives), 1)
        self.assertEqual(result.safe_alternatives[0].id, 104)

    def test_missing_guest_or_food_raises_value_error(self):
        with self.assertRaises(ValueError):
            evaluate_meal_safety(self.repo, 999, 104)
        with self.assertRaises(ValueError):
            evaluate_meal_safety(self.repo, 1, 999)


class TestNotices(unittest.TestCase):

    def test_notice_is_abstract(self):
        with self.assertRaises(TypeError):
            Notice()

    def test_dispatch_with_stream_and_log_file(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            log_path = os.path.join(tmpdir, "alerts.log")
            preview = io.StringIO()
            channels = [
                ConsoleNotice(stream=preview),
                FileLogNotice(log_path),
                NtfyNotice(topic="", server_url="http://127.0.0.1:9"),
            ]
            results = dispatch_notices(channels, "  BLOCKED Pesto Pizza  ")

            self.assertEqual(len(results), 3)
            self.assertEqual(results[0][0], "console")
            self.assertEqual(results[0][1], "SENT")
            self.assertIn("BLOCKED Pesto Pizza", preview.getvalue())

            self.assertEqual(results[1][0], "file_log")
            self.assertEqual(results[1][1], "SENT")
            with open(log_path, "r", encoding="utf-8") as handle:
                self.assertIn("BLOCKED Pesto Pizza", handle.read())

            self.assertEqual(results[2][0], "ntfy")
            self.assertEqual(results[2][1], "FAILED")


class TestSQLiteFlaskAndCLI(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.temp_dir.name, "test_kitchen.db")
        initialize_database(self.db_path, SEED_DB_PATH)

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_init_preserves_existing_data_and_protects_seed(self):
        conn = open_existing_database(self.db_path)
        try:
            repo = SqlAllergenRepo(conn)
            repo.create_guest_with_allergies("Selin Ak", "Ward 2A", [("tree_nuts", "severe", "")])
        finally:
            conn.close()

        created_new, counts = initialize_database(self.db_path, SEED_DB_PATH)
        self.assertFalse(created_new)
        self.assertEqual(counts["guests"], 1)

        with self.assertRaises(ValueError):
            initialize_database(SEED_DB_PATH, SEED_DB_PATH)

    def test_persistence_hidden_two_hop_and_severity_change(self):
        conn = open_existing_database(self.db_path)
        try:
            repo = SqlAllergenRepo(conn)
            profile = repo.create_guest_with_allergies(
                "Mert Yilmaz",
                "Room 204",
                [("tree_nuts", "severe", "Verified"), ("mustard", "mild", "")],
            )
            guest_id = profile.guest.id

            preview = io.StringIO()
            result, check_id, deliveries = run_and_record_check(
                repo,
                guest_id,
                19,
                channels=[ConsoleNotice(stream=preview)],
            )
            self.assertEqual(result.decision, DECISION_BLOCKED)
            self.assertIsNotNone(check_id)
            self.assertEqual(len(deliveries), 1)
            self.assertIn("Pesto sauce", preview.getvalue())

            trace_res = evaluate_meal_safety(repo, guest_id, 311)
            self.assertEqual(trace_res.decision, DECISION_CAUTION)

            action, _ = repo.add_or_update_guest_allergy(guest_id, "mustard", "anaphylaxis", "Escalated")
            self.assertEqual(action, "updated")
            trace_res_after = evaluate_meal_safety(repo, guest_id, 311)
            self.assertEqual(trace_res_after.decision, DECISION_BLOCKED)
        finally:
            conn.close()

        reopened = open_existing_database(self.db_path)
        try:
            repo2 = SqlAllergenRepo(reopened)
            checks = repo2.list_safety_checks(guest_id=guest_id)
            self.assertEqual(len(checks), 1)
            self.assertEqual(checks[0].food_item_id, 19)
            self.assertEqual(checks[0].decision, DECISION_BLOCKED)
            logs = repo2.get_alert_logs(checks[0].id)
            self.assertEqual(len(logs), 1)
            self.assertEqual(logs[0].status, "SENT")
        finally:
            reopened.close()

    def test_flask_web_routes_200_400_and_404(self):
        conn = open_existing_database(self.db_path)
        try:
            repo = SqlAllergenRepo(conn)
            profile = repo.create_guest_with_allergies(
                "Ece Aydin",
                "Table 5",
                [("tree_nuts", "severe", "")],
            )
            guest_id = profile.guest.id
        finally:
            conn.close()

        app = create_app(self.db_path)
        client = app.test_client()

        home_resp = client.get("/")
        self.assertEqual(home_resp.status_code, 200)
        self.assertIn(b"Ece Aydin", home_resp.data)

        ok_resp = client.get(f"/check/{guest_id}/19")
        self.assertEqual(ok_resp.status_code, 200)
        self.assertIn(b"BLOCKED", ok_resp.data)
        self.assertIn(b"Pesto sauce", ok_resp.data)

        bad_policy = client.get(f"/check/{guest_id}/19?policy=invalid")
        self.assertEqual(bad_policy.status_code, 400)

        missing_guest = client.get("/check/999/19")
        self.assertEqual(missing_guest.status_code, 404)

        missing_food = client.get(f"/check/{guest_id}/99999")
        self.assertEqual(missing_food.status_code, 404)

        post_resp = client.post(
            "/check",
            data={"guest_id": str(guest_id), "food_id": "104", "policy": "standard"},
        )
        self.assertEqual(post_resp.status_code, 200)
        self.assertIn(b"SAFE", post_resp.data)

        post_missing = client.post(
            "/check",
            data={"guest_id": "999", "food_id": "104", "policy": "standard"},
        )
        self.assertEqual(post_missing.status_code, 404)

    def test_neo4j_config_and_cypher_templates(self):
        old_uri = os.environ.pop("NEO4J_URI", None)
        old_pw = os.environ.pop("NEO4J_PASSWORD", None)
        old_un = os.environ.pop("NEO4J_USERNAME", None)
        try:
            with self.assertRaises(RuntimeError):
                load_neo4j_config()

            os.environ["NEO4J_URI"] = "neo4j+s://example.databases.neo4j.io"
            os.environ["NEO4J_USERNAME"] = "neo4j"
            os.environ["NEO4J_PASSWORD"] = "test-secret"
            cfg = load_neo4j_config()
            self.assertEqual(cfg["user"], "neo4j")
            self.assertEqual(cfg["uri"], "neo4j+s://example.databases.neo4j.io")
        finally:
            if old_uri is not None:
                os.environ["NEO4J_URI"] = old_uri
            else:
                os.environ.pop("NEO4J_URI", None)
            if old_pw is not None:
                os.environ["NEO4J_PASSWORD"] = old_pw
            else:
                os.environ.pop("NEO4J_PASSWORD", None)
            if old_un is not None:
                os.environ["NEO4J_USERNAME"] = old_un
            else:
                os.environ.pop("NEO4J_USERNAME", None)

        self.assertIn("[:USES_INGREDIENT]", TWO_HOP_BY_ALLERGEN_CYPHER)
        self.assertIn("[:CONTAINS_ALLERGEN]", TWO_HOP_BY_ALLERGEN_CYPHER)
        self.assertIn("[:CONTAINS_ALLERGEN]", TWO_HOP_BY_FOOD_AND_ALLERGEN_CYPHER)

    def test_cli_edge_cases_return_clean_nonzero(self):
        missing_db = os.path.join(self.temp_dir.name, "does_not_exist.db")
        self.assertEqual(cli_main(["--db", missing_db, "guest-list"]), 1)

        self.assertEqual(cli_main(["--db", self.db_path, "check", "--guest", "-3", "--food", "19"]), 1)

        self.assertEqual(cli_main(["--db", self.db_path, "history", "--since", "2026-99-99"]), 1)

        self.assertEqual(
            cli_main(["--db", "C:\\Windows\\System32\\forbidden.db", "--seed", SEED_DB_PATH, "init"]),
            1,
        )

        self.assertEqual(
            cli_main([
                "--db", self.db_path,
                "guest-add", "--name", "Test", "--group", "G1", "--allergy", "broken_format",
            ]),
            1,
        )


if __name__ == "__main__":
    unittest.main()
