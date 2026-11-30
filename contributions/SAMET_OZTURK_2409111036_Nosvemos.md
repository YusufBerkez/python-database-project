# Contribution - Samet Öztürk

- **Student ID:** 2409111036
- **GitHub:** Nosvemos
- **Role:** Meal safety business rules, test suite, and live Neo4j verification
- **Branch / Pull Request:** `feature/rules-tests`

## Files I Wrote
- `src/rules.py`
- `tests/test_allergen_guard.py`

## Summary of Work
- Implemented `evaluate_meal_safety` separated from SQLite via the repository interface.
- Combined direct allergen labels (`contains`, `may_contain_trace`) with two-hop hidden links (`FoodItem -> Ingredient -> Allergen`) to decide `SAFE`, `CAUTION`, or `BLOCKED`.
- Added `standard` and `strict` trace policies plus safe alternative dish suggestions.
- Wrote `tests/test_allergen_guard.py` covering models, in-memory rules, SQLite persistence, `Notice` delivery, Flask `200`/`400`/`404` routes, Neo4j config, and CLI error cases.
- Verified Neo4j AuraDB configuration, two-hop Cypher query templates, and post-merge live testing workflow (`graph-sync` and `explain --engine neo4j`).
