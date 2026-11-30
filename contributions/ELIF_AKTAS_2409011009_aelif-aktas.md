# Contribution - Elif Aktaş

- **Student ID:** 2409011009
- **GitHub:** aelif-aktas
- **Role:** Abstract Notice classes and ntfy push notifications
- **Branch / Pull Request:** `feature/notices` 

## Files I Wrote
- `src/notices.py`

## Summary of Work
- Built the abstract `Notice(ABC)` base class with a shared `clean()` helper and abstract `send(text)` method.
- Implemented `ConsoleNotice` (supporting custom streams like `io.StringIO`), `FileLogNotice`, and `NtfyNotice` (`requests.post` with `timeout=10`, optional Bearer token from `NTFY_TOKEN`, and `raise_for_status()`).
- Added `dispatch_notices` to run all channels through one loop and record failed sends honestly as `FAILED`.
