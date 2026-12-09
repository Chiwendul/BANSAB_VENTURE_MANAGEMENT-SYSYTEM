# Bansab Ventures Phone Inventory and Sales Management System

**Version 1.0 · Python Desktop Application**  
*Manage smarter. Grow stronger.*

A local phone inventory and sales application with equivalent command-line (CLI)
and Tkinter graphical (GUI) workflows. Each inventory record is one physical
phone, identified by its primary IMEI. Administrators and salespeople use the
same computer at different times.

## Start here

Download the source code as a ZIP file. Extract the downloaded file into a writable,  folder before running the application.

2. Install Python **3.10 or newer**, including **Tcl/Tk**. No third-party runtime
   packages or `pip install` step are required.
3. Open a terminal in that folder and check Python/Tk:

   ```powershell
   py --version
   py -m tkinter
   ```

4. Start either interface:

   ```powershell
   py main.py
   py gui.py
   ```

   If your installation uses `python` instead of the Windows `py` launcher:

   ```text
python main.py
python gui.py
   ```

   On Linux, use `python3`. A graphical display and your distribution's Tk
package are needed for the GUI.

5. On the first run, create your own Administrator account. There is no default
   username or password. In the GUI, choose **Get Started**; in the CLI, follow
   first-run setup. Existing valid state opens login instead of setup.

 Sign in, create salesperson accounts if required, and begin adding phones to the inventory. Administrators with existing compatible JSON inventory records can optionally use the legacy migration feature before adding new stock.

Only one CLI or GUI process can open a given dataset at a time. Close one before
opening the other. Logout changes the user within the same instance. The GUI
destroys the previous role-specific view; the CLI attempts to clear the screen
and scrollback after invalidating the session. External terminal transcripts
and unsupported terminal buffers are outside application control.

## Included functionality

- First-administrator setup, login/logout, own-password changes and salesperson
  creation, disable/reactivate and password reset.
- Phone-only inventory: brand, model, storage, colour, primary IMEI, purchase and
  selling prices, status, added timestamp and optional notes.
- Available-phone search, eligible edit/delete, exact-device sale confirmation,
  one atomic Available-to-Sold transition and permanent sale snapshots.
- Store stock counts and low-stock groups by brand, model and storage; default
  low-stock threshold **two** Available devices, including depleted groups.
- Daily/monthly reports for authorised sales; administrator yearly reports and
  optional seller filter. Revenue and realised gross profit use sale snapshots.
- A navy/gold welcome screen, login, dashboards, inventory, sale, reporting,
  account, migration, settings and backup views.
- A single validated JSON state file, previous-state backup, explicit manual
  backups, safe legacy import and validated offline recovery.

Release 1 excludes accessories, visible SKUs, device quantity fields, baskets,
reservations, discounts, customer management, payment/network integrations,
repairs, returns, refunds and replacements. All returns work is deferred to
Version 1.1; completed sales and Sold phones cannot be reversed here.

## Roles and financial visibility

| Operation | Administrator | Salesperson |
| --- | --- | --- |
| View/search Available phones | Yes, including purchase cost | Yes, no purchase cost |
| Store-wide Sold-phone list | Full details | IMEI, description, status, sale date |
| Add/edit/delete eligible Available phones and set prices | Yes | No |
| Record a sale at its configured price | Yes | Yes |
| Detailed transaction history | All, optional seller filter | Own sales only |
| Daily/monthly financial reports | All, optional seller filter | Own sales only |
| Yearly reports | Yes | No |
| Purchase cost and gross profit | Yes | No |
| Manage salesperson accounts, migration, settings and backups | Yes | No |
| Change own password and logout | Yes | Yes |

Permissions are enforced by the shared services. Salesperson-facing results
omit restricted fields; the interface does not merely hide columns.

**Gross profit = sales revenue − the purchase-price snapshots of sold phones.**
It excludes expenses and taxes and is not net profit. Unsold phones' potential
profit is not included. Administrators must confirm a warning before saving a
selling price below cost; completed below-cost sales produce negative gross
profit correctly.

## Input and account policies

- Primary IMEI: **exactly 15 ASCII digits**, stored as text. Leading zeroes are
  preserved; uniqueness includes both Available and Sold phones. This is format
  validation, not proof of device legitimacy. Dual-SIM secondary identifiers
  are outside this release.
- Brand/model: 1–80 characters; storage: 1–40; colour: 1–50; optional notes:
  up to 1,000. Surrounding whitespace is trimmed; control characters are rejected.
- Prices: finite, strictly positive, at most two decimal places and no more than
  **NGN 999,999,999.99**. Application calculations use `Decimal`; JSON stores
  canonical decimal strings. Normal entry does not accept binary floats.
- Username: 3–32 ASCII letters, digits, dots, underscores or hyphens; matched
  case-insensitively and stored in lowercase. Accounts retain an immutable ID.
- Passphrase: **12–1,024 characters**, at least one non-space character. Unicode
  and spaces are accepted without trimming or silent truncation. Choose a long,
  unique passphrase. GUI fields are masked; CLI input uses `getpass` and refuses
  a terminal's echoing fallback.
- Password storage: PBKDF2-HMAC-SHA256, **600,000 iterations**, a random 32-byte
  salt per password, stored algorithm/work-factor metadata and constant-time
  hash comparison. No plaintext password is stored in state.
- Three failed logins trigger a five-second process-local cooldown. Login errors
  do not distinguish nonexistent, incorrect-password or disabled accounts.
- New salesperson credentials and administrator resets require a change at next
  login. Password changes, resets and disabling invalidate relevant older
  sessions. The last active administrator cannot be disabled.

## Data location and time

Both launchers default to **`data/bansab_state.json` beside the source**, regardless
of the terminal's current working directory. This versioned file holds settings,
users, phones, sales and migration metadata. Keep the application in a writable,
private folder; do not run it directly inside a ZIP or a read-only location.

An override is a **file path**, not a directory:

```powershell
py main.py --data "C:\BansabDemo\state.json"
py gui.py --data "C:\BansabDemo\state.json"
```

Use the same override for both interfaces and close one before opening the other.
Relative override paths are resolved against the invoking terminal's directory.
Use a separate folder for demonstrations; no fictional stock is seeded into
production automatically.

All timestamps are stored in **UTC**. Reports use a saved fixed business-timezone
offset, initially **UTC+01:00**. The development computer's timezone does not
change reporting boundaries. Administrators can edit the offset and low-stock
threshold in Settings. Reports show their scope, selected boundaries and timezone;
the end boundary is exclusive. Changing the offset changes how existing UTC
sales are grouped, not their recorded timestamps.

## CLI navigation

| Choice | Action |
| --- | --- |
| 1 | Role-specific dashboard |
| 2 / 3 | Available / Sold-phone search and details |
| 4 | Record a sale, with exact-device and price confirmation |
| 5 / 6 | Detailed history / period reports |
| 7 | Stock groups and low-stock visibility |
| 8 / 9 / 10 | Administrator add / edit / delete |
| 11 | Administrator salesperson-account management |
| 12 | Administrator migration preview and explicit apply |
| 13 | Administrator settings and backup administration |
| P / L / 0 | Own password / logout / exit |

Report inputs are `YYYY-MM-DD`, `YYYY-MM` and, for administrators, `YYYY`.
GUI navigation exposes the corresponding workflows. Inventory and history tables
have scrollbars; the primary identifier shown to operators is IMEI. Sale IDs are
shown on successful completion and in history.

## Tests and current evidence

Run the automated test suite:

```powershell
py -m unittest discover -s tests -v
```

The application was tested on Windows with the following results:

| Test category | Passed | Skipped |
| --- | --- | --- |
| CLI | 16 | 0 |
| GUI | 11 | 0 |
| Business services | 34 | 0 |
| Storage and recovery | 23 | 1 |
| Total | 84 | 1 |

- Total tests: 85
- Passed: 84
- Failures: 0
- Errors: 0
- Skipped: 1
- Execution time: 103.468 seconds

One storage test was skipped because the Windows environment
did not permit symbolic link creation.

All executed tests passed successfully. The separate parity
and migration test suites were not included in this run.

Tests use temporary datasets and fictional accounts rather
than live business records.

## Project structure

| File/module | Purpose |
| --- | --- |
| `main.py` | Command-line inventory and sales application |
| `gui.py` | Tkinter graphical application |
| `bansab/__init__.py` | Package initialisation |
| `bansab/errors.py` | Application error handling |
| `bansab/models.py` | Data models and validation |
| `bansab/auth.py` | Password hashing and authentication |
| `bansab/storage.py` | JSON storage, locking and backups |
| `bansab/core.py` | Shared business logic and permissions used by both the CLI and GUI |
| `bansab/reports.py` | Sales reports and stock calculations |
| `bansab/migration.py` | Legacy inventory migration |
| `bansab/theme.py` | Navy and gold GUI styling |
| `tests/` | Automated application tests |
| `fixtures/` | Fictional legacy inventory data |
| `tools/` | Offline backup recovery |
| `docs/` | Testing evidence and development documentation |
| `.gitignore` | Excludes private data and generated files |
| `README.md` | Project documentation |

## Limitations and operating responsibilities

This is a single-computer, single-open-instance desktop application. Application
permissions do **not** protect local JSON files from someone with unrestricted
operating-system access. Costs and password hashes are local data; backups contain
them too. Use appropriate OS accounts, folder permissions, device protection and
separate backup storage. This is not an encrypted database or a network service.

Atomic replacement and synchronised temporary writes reduce partial-save risk;
no guarantee is made against every filesystem, hardware failure or power loss.
Before each mutation the previous valid state is backed up. Corrupt, incompatible
or incomplete state is refused, never silently replaced with empty inventory.
Recovery is explicit and can roll accounts and sales back to a prior snapshot.
The offline recovery tool is available at `tools/recover_backup.py`. Close both application interfaces before performing recovery. Run `py tools/recover_backup.py --help` to view the available recovery options.

The application targets Python 3.10 or newer and has been
tested on Windows through manual and automated testing.
Of the 85 automated tests, 84 passed and one was skipped
because symbolic link creation was unavailable.

Native macOS testing and real hardware power-loss testing
have not been performed. Further acceptance testing is
recommended before entering live business records.

## Development and Testing

The Bansab Ventures Inventory and Sales Management System is a Python-based desktop application designed to support efficient inventory management, sales processing and financial reporting.

The application has undergone manual and automated testing on Windows to evaluate functionality, reliability, data integrity and access control.

Development contributions and AI acknowledgements are documented in [PROVENANCE.md](docs/PROVENANCE.md). Detailed testing results and limitations are available in [TEST_EVIDENCE.md](docs/TEST_EVIDENCE.md).

## Further documentation

- [Testing evidence](docs/TEST_EVIDENCE.md)
- [Development history and AI acknowledgements](docs/PROVENANCE.md)

## Primary implementation references

- [Python PBKDF2-HMAC documentation](https://docs.python.org/3/library/hashlib.html#hashlib.pbkdf2_hmac)
- [OWASP Password Storage Cheat Sheet](https://cheatsheetseries.owasp.org/cheatsheets/Password_Storage_Cheat_Sheet.html)
- [Python os.replace documentation](https://docs.python.org/3/library/os.html#os.replace)
