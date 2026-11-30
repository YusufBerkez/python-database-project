# Contribution - Zehra Nur Ak

* **Student ID:** 2409111031
* **GitHub:** zehranurak
* **Role:** Flask web interface and Neo4j two-hop graph module
* **Branch / Pull Request:**`feature/web-graph` -> https://github.com/YusufBerkez/python-database-project/pull/3

## Files I Wrote

* `src/web.py`
* `src/graph\_neo4j.py`

## Summary of Work

* Built the Flask web app (`create\_app`) using `html.escape` with `GET /`, `GET /check/<guest\_id>/<food\_id>`, and `POST /check` routes calling `src/rules.py` and returning HTTP `404` when a record is missing.
* Built the Neo4j graph module (`sync\_sqlite\_to\_neo4j`, `query\_two\_hop\_neo4j`) modeling `FoodItem -> Ingredient -> Allergen` and `Guest -> Allergen` links with two-hop Cypher queries and environment-variable credentials.

