# Allergen Guard

Kitchen and dietitian meal allergen safety checker built for COE203 Project 3.

## 1. Problem

Hospital kitchens, school cafeterias, and catering staff need to check dishes and packaged products against guest allergy profiles before serving. Checking only direct dish labels misses cross-contact warnings (`may_contain_trace`) and hidden two-hop ingredient links. For example, `Pesto Pizza` (#19) is not tagged with `tree_nuts` on its direct food label, yet contains `Pesto sauce`, which contains `Tree Nuts`.

Allergen Guard handles this with:
- Persistent SQLite storage (`STRICT` tables, foreign keys, explicit transactions, and `conn.backup()` initialization)
- Separate business logic (`src/rules.py`) behind a repository (`SqlAllergenRepo` and `MemoryAllergenRepo`) returning `SAFE`, `CAUTION`, or `BLOCKED`
- Abstract `Notice` notification classes (`ConsoleNotice`, `FileLogNotice`, `NtfyNotice`) that send clear alerts with next steps and safe dish alternatives
- A Flask web interface (`src/web.py`) using the same safety rules as the CLI
- A Neo4j knowledge graph module (`src/graph_neo4j.py`) for two-hop `FoodItem -> Ingredient -> Allergen` explanation queries (with a SQLite JOIN option when no Neo4j server is running)

## 2. Project Structure

```text
python-database-project/
├── contributions/
│   └── <NAME>_<STUDENTID>_<GITHUBUSERNAME>.md   # One contribution file per team member (5 files)
├── src/
│   ├── __init__.py
│   ├── models.py        # Dataclasses, validation, UTC/Istanbul time, GuestProfile
│   ├── repository.py    # SQLite STRICT schema, backup init, CRUD queries, MemoryAllergenRepo
│   ├── rules.py         # Meal safety rules (SAFE / CAUTION / BLOCKED) and alert builder
│   ├── notices.py       # Notice(ABC) with ConsoleNotice, FileLogNotice, and NtfyNotice
│   ├── graph_neo4j.py   # Neo4j sync and two-hop Cypher explanation query
│   ├── web.py           # Flask web routes using src/rules.py (200 / 404)
│   └── cli.py           # argparse CLI with 10 subcommands and error handling
├── tests/
│   └── test_allergen_guard.py  # Unit, SQLite, Notice, Flask, and CLI tests
├── allergen_seed.db     # Read-only seed catalog (518 foods, 966 ingredients, 24 allergens)
├── main.py              # CLI entry point
├── requirements.txt
├── .gitignore
└── README.md
```

`allergen_seed.db` (405 KB) is a read-only seed catalog with 518 dishes and OpenFoodFacts products, 966 ingredients, and 24 allergens. Running `init` clones it into a separate working database (`kitchen.db`, listed in `.gitignore`) via `sqlite3.Connection.backup()` and adds 4 `STRICT` tables (`guests`, `guest_allergies`, `safety_checks`, `alert_logs`).

## 3. Setup

Requires Python 3.12+.

```bash
pip install -r requirements.txt
python main.py --help
```

## 4. CLI Walkthrough

### Step 1 - Initialize the working database

```bash
python main.py --db kitchen.db init
```

Running `init` a second time keeps existing guests and safety checks intact.

### Step 2 - Register and list guests

```bash
python main.py --db kitchen.db guest-add --name "Ayse Demir" --group "Ward 3B" --allergy tree_nuts:severe --allergy mustard:mild --note "Verified by dietitian"
python main.py --db kitchen.db guest-list
```

### Step 3 - Search foods in the catalog

```bash
python main.py --db kitchen.db --verbose food-search --query "pesto"
```

### Step 4 - Check meal safety (main action)

1. `SAFE` (approved, no alert):
   ```bash
   python main.py --db kitchen.db check --guest 1 --food 104
   ```
2. `CAUTION` (trace warning for `mild` mustard allergy on `Houmous extra` #311):
   ```bash
   python main.py --db kitchen.db check --guest 1 --food 311
   ```
3. `BLOCKED` (same food #311 after updating mustard severity to `anaphylaxis`):
   ```bash
   python main.py --db kitchen.db guest-update --guest 1 --allergen mustard --severity anaphylaxis
   python main.py --db kitchen.db check --guest 1 --food 311
   ```
4. `BLOCKED` (hidden two-hop allergen: `Pesto Pizza` #19 -> `Pesto sauce` -> `Tree Nuts`):
   ```bash
   python main.py --db kitchen.db --verbose check --guest 1 --food 19 --log-file alerts.log
   ```
5. Mobile push notification via `ntfy` (optional):
   ```bash
   python main.py --db kitchen.db --verbose check --guest 1 --food 19 --ntfy-topic your-private-topic
   ```
   If your ntfy topic needs authentication, set `NTFY_TOKEN` in your environment. Do not put tokens in code or files.
6. Dry-run preview (does not write to SQLite or send external alerts):
   ```bash
   python main.py --db kitchen.db check --guest 1 --food 19 --dry-run
   ```

### Step 5 - Check persisted history

```bash
python main.py --db kitchen.db --verbose history --guest 1
```

## 5. Web Interface (Flask)

Start the local web server using the same rules as the CLI:

```bash
python main.py --db kitchen.db web --port 5000
```

Routes:
- `GET /` - Safety check form and recent check history
- `GET /check/<guest_id>/<food_id>` - Text decision (`200 OK`, or `404 Not Found` if guest or food does not exist)
- `POST /check` - Saves the check and triggers `Notice` alerts when needed

## 6. Knowledge Graph (Neo4j Two-Hop Explanation)

Graph schema:

```cypher
(:FoodItem)-[:USES_INGREDIENT]->(:Ingredient)-[:CONTAINS_ALLERGEN]->(:Allergen)
(:Guest)-[:ALLERGIC_TO {severity}]->(:Allergen)
```

Two-hop query using SQLite JOIN (works with no external server):

```bash
python main.py --db kitchen.db explain --allergen tree_nuts --food "Pesto Pizza" --engine sqlite
```

To run against Neo4j (for example Neo4j AuraDB Free or local Neo4j), set `NEO4J_URI`, `NEO4J_USERNAME`, and `NEO4J_PASSWORD` in your environment:

```bash
python main.py --db kitchen.db graph-sync
python main.py --db kitchen.db explain --allergen tree_nuts --food "Pesto Pizza" --engine neo4j
```

## 7. Running Tests

```bash
python -m unittest discover -s tests -v
```

`tests/test_allergen_guard.py` covers `GuestProfile` validation, `MemoryAllergenRepo` safety rules, `Notice` delivery and `StringIO` testing, SQLite init and persistence, Flask `200`/`400`/`404` responses, Neo4j environment checks, and CLI error handling.
