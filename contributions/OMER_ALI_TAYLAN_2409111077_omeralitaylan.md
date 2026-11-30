# Contribution - Ömer Ali Taylan

- **Student ID:** 2409111077
- **GitHub:** omeralitaylan
- **Role:** Seed database, domain models, GuestProfile validation, and SQLite repository
- **Branch / Pull Request:** `feature/models-repo`

## Files I Wrote
- `allergen_seed.db`
- `src/__init__.py`
- `src/models.py`
- `src/repository.py`

## Summary of Work
- Integrated the read-only `allergen_seed.db` catalog (518 food items, 966 ingredients, 24 allergens, 568 direct allergen tags, and 224 ingredient-allergen links).
- Wrote dataclasses (`Allergen`, `FoodItem`, `Guest`, `GuestAllergy`, `IngredientLink`, `SafetyCheckRecord`, `SafetyDecision`), input validators, and UTC/Istanbul time helpers in `src/models.py`.
- Added `GuestProfile` with private attributes, read-only `@property` views, and `ValueError` checks for duplicate or invalid allergies.
- Built `SqlAllergenRepo` using SQLite `autocommit=True`, `PRAGMA foreign_keys = ON`, `conn.backup()` database setup, `STRICT` tables, explicit `BEGIN`/`COMMIT`/`ROLLBACK` transactions, and parameterized `?` queries.
- Added `MemoryAllergenRepo` so the safety rules can be tested without a SQLite file.
