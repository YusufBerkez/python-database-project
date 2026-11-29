"""Neo4j sync and two-hop Cypher explanation queries."""

import os

from src.models import clean_text, validate_positive_id

TWO_HOP_BY_ALLERGEN_CYPHER = (
    "MATCH (f:FoodItem)-[:USES_INGREDIENT]->(i:Ingredient)"
    "-[:CONTAINS_ALLERGEN]->(a:Allergen {slug: $slug}) "
    "RETURN f.name AS food, i.name AS evidence, a.name AS allergen "
    "ORDER BY food, evidence "
    "LIMIT $limit"
)

TWO_HOP_BY_FOOD_AND_ALLERGEN_CYPHER = (
    "MATCH (f:FoodItem)-[:USES_INGREDIENT]->(i:Ingredient)"
    "-[:CONTAINS_ALLERGEN]->(a:Allergen {slug: $slug}) "
    "WHERE toLower(f.name) CONTAINS toLower($food_name) "
    "RETURN f.name AS food, i.name AS evidence, a.name AS allergen "
    "ORDER BY food, evidence "
    "LIMIT $limit"
)


def load_neo4j_config():
    """Read Neo4j connection settings from environment variables."""
    uri = os.environ.get("NEO4J_URI", "").strip()
    user = os.environ.get("NEO4J_USERNAME", "").strip()
    if user == "":
        user = os.environ.get("NEO4J_USER", "neo4j").strip()
    password = os.environ.get("NEO4J_PASSWORD", "").strip()
    database = os.environ.get("NEO4J_DATABASE", "neo4j").strip()

    if uri == "" or password == "":
        raise RuntimeError(
            "Neo4j connection is not configured. Set NEO4J_URI and NEO4J_PASSWORD "
            "(and optional NEO4J_USERNAME / NEO4J_DATABASE) in your environment, "
            "or run with '--engine sqlite'."
        )
    return {
        "uri": uri,
        "user": user,
        "password": password,
        "database": database,
    }


def open_neo4j_driver(config):
    """Connect to Neo4j and check connectivity."""
    try:
        from neo4j import GraphDatabase
    except ImportError:
        raise RuntimeError(
            "The 'neo4j' Python package is not installed. Run: pip install neo4j"
        )

    try:
        driver = GraphDatabase.driver(
            config["uri"],
            auth=(config["user"], config["password"]),
        )
        driver.verify_connectivity()
    except Exception as error:
        raise RuntimeError(f"Could not connect to Neo4j at {config['uri']}: {error}")

    return driver


def sync_sqlite_to_neo4j(repo):
    """Copy SQLite food, ingredient, allergen, and guest data into Neo4j."""
    config = load_neo4j_config()
    data = repo.export_graph_data()

    allergen_rows = []
    for row in data["allergens"]:
        allergen_rows.append(
            {"id": row[0], "slug": row[1], "name": row[2], "category": row[3]}
        )

    ingredient_rows = []
    for row in data["ingredients"]:
        ingredient_rows.append({"id": row[0], "slug": row[1], "name": row[2]})

    food_rows = []
    for row in data["foods"]:
        food_rows.append(
            {"id": row[0], "name": row[1], "category": row[2], "source": row[3]}
        )

    food_ing_rows = []
    for row in data["food_ingredients"]:
        food_ing_rows.append({"food_id": row[0], "ingredient_id": row[1]})

    ing_all_rows = []
    for row in data["ingredient_allergens"]:
        ing_all_rows.append({"ingredient_id": row[0], "allergen_id": row[1]})

    guest_rows = []
    for row in data["guests"]:
        guest_rows.append({"id": row[0], "full_name": row[1], "room_or_group": row[2]})

    guest_all_rows = []
    for row in data["guest_allergies"]:
        guest_all_rows.append(
            {"guest_id": row[0], "allergen_id": row[1], "severity": row[2]}
        )

    driver = open_neo4j_driver(config)
    try:
        with driver.session(database=config["database"]) as session:
            session.run(
                "UNWIND $rows AS row "
                "MERGE (a:Allergen {id: row.id}) "
                "SET a.slug = row.slug, a.name = row.name, a.category = row.category",
                rows=allergen_rows,
            )
            session.run(
                "UNWIND $rows AS row "
                "MERGE (i:Ingredient {id: row.id}) "
                "SET i.slug = row.slug, i.name = row.name",
                rows=ingredient_rows,
            )
            session.run(
                "UNWIND $rows AS row "
                "MERGE (f:FoodItem {id: row.id}) "
                "SET f.name = row.name, f.category = row.category, f.source = row.source",
                rows=food_rows,
            )
            session.run(
                "UNWIND $rows AS row "
                "MATCH (f:FoodItem {id: row.food_id}) "
                "MATCH (i:Ingredient {id: row.ingredient_id}) "
                "MERGE (f)-[:USES_INGREDIENT]->(i)",
                rows=food_ing_rows,
            )
            session.run(
                "UNWIND $rows AS row "
                "MATCH (i:Ingredient {id: row.ingredient_id}) "
                "MATCH (a:Allergen {id: row.allergen_id}) "
                "MERGE (i)-[:CONTAINS_ALLERGEN]->(a)",
                rows=ing_all_rows,
            )
            if len(guest_rows) > 0:
                session.run(
                    "UNWIND $rows AS row "
                    "MERGE (g:Guest {id: row.id}) "
                    "SET g.full_name = row.full_name, g.room_or_group = row.room_or_group",
                    rows=guest_rows,
                )
            if len(guest_all_rows) > 0:
                session.run(
                    "UNWIND $rows AS row "
                    "MATCH (g:Guest {id: row.guest_id}) "
                    "MATCH (a:Allergen {id: row.allergen_id}) "
                    "MERGE (g)-[r:ALLERGIC_TO]->(a) "
                    "SET r.severity = row.severity",
                    rows=guest_all_rows,
                )
    finally:
        driver.close()

    return {
        "allergens": len(allergen_rows),
        "ingredients": len(ingredient_rows),
        "foods": len(food_rows),
        "uses_ingredient_edges": len(food_ing_rows),
        "contains_allergen_edges": len(ing_all_rows),
        "guests": len(guest_rows),
    }


def query_two_hop_neo4j(allergen_slug, food_name=None, limit=25):
    """Run the two-hop food -> ingredient -> allergen query in Neo4j."""
    cleaned_slug = clean_text(allergen_slug, "allergen slug").lower()
    validate_positive_id(limit, "limit")
    config = load_neo4j_config()

    driver = open_neo4j_driver(config)
    rows = []
    try:
        with driver.session(database=config["database"]) as session:
            if food_name is not None and food_name.strip() != "":
                result = session.run(
                    TWO_HOP_BY_FOOD_AND_ALLERGEN_CYPHER,
                    slug=cleaned_slug,
                    food_name=food_name.strip(),
                    limit=limit,
                )
            else:
                result = session.run(
                    TWO_HOP_BY_ALLERGEN_CYPHER,
                    slug=cleaned_slug,
                    limit=limit,
                )
            for record in result:
                rows.append((record["food"], record["evidence"], record["allergen"]))
    finally:
        driver.close()

    return rows
