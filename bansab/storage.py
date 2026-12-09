# AI Acknowledgement:
# ChatGPT was used to assist
# review indentaions errors, explanation of python concepts
# testing guidance, learning Git commands.

"""Single-document JSON transactions, validation, backups and process locking.

The successful os.replace of the authoritative file is the commit point. The
last-valid backup is prepared before it; post-commit directory-sync warnings
never turn a completed sale into a reported failure. Filesystem guarantees still
depend on the OS, filesystem and storage hardware.
"""

from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import tempfile
from typing import Optional
import uuid

from .errors import DataError, LockError, PersistenceError
from .models import validate_state

DEFAULT_DATA_PATH = Path(__file__).resolve().parent.parent / "data" / "bansab_state.json"


def _unique_object(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise ValueError("Duplicate JSON key")
        value[key] = item
    return value


def decode_state(payload: bytes) -> dict:
    try:
        state = json.loads(payload.decode("utf-8"), object_pairs_hook=_unique_object,
                           parse_constant=lambda _: (_ for _ in ()).throw(ValueError()))
    except (UnicodeError, ValueError, RecursionError):
        raise DataError("State JSON cannot be read safely. Preserve the file and use validated recovery; it was not replaced.") from None
    validate_state(state)
    return state


def encode_state(state: dict) -> bytes:
    validate_state(state)
    return (json.dumps(state, indent=2, ensure_ascii=False, allow_nan=False) + "\n").encode("utf-8")


class DatasetLock:
    """OS advisory lock held for the whole application lifetime.

    Keep the lock inode on disk after unlock: unlinking it could let another
    process lock a different inode while a contender still owns the old one.
    """

    def __init__(self, path: Path):
        self.path = path
        self._file = None

    def acquire(self):
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self._file = open(self.path, "a+b")
            if os.name == "nt":
                import msvcrt
                self._file.seek(0, os.SEEK_END)
                if self._file.tell() == 0:
                    self._file.write(b"\0")
                    self._file.flush()
                self._file.seek(0)
                msvcrt.locking(self._file.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self._file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            if self._file is not None:
                self._file.close()
                self._file = None
            raise LockError("This dataset is open in another application or cannot be locked. Close the other CLI/GUI instance and retry; do not remove an active lock file.") from None
        return self

    def close(self):
        if self._file is not None:
            try:
                if os.name == "nt":
                    import msvcrt
                    self._file.seek(0)
                    msvcrt.locking(self._file.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(self._file.fileno(), fcntl.LOCK_UN)
            finally:
                self._file.close()
                self._file = None

    def __enter__(self):
        return self.acquire()

    def __exit__(self, *_):
        self.close()


def _prepare_temp(path: Path, payload: bytes) -> Path:
    descriptor, filename = tempfile.mkstemp(prefix="." + path.name + ".", suffix=".tmp", dir=str(path.parent))
    temp = Path(filename)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
    except BaseException:
        try:
            temp.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    return temp


def _atomic_aux(path: Path, payload: bytes) -> None:
    """Write a mandatory backup/evidence artifact before the main commit."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = _prepare_temp(path, payload)
    try:
        os.replace(temp, path)
    finally:
        try:
            temp.unlink(missing_ok=True)
        except OSError:
            pass


def _sync_directory(path: Path) -> None:
    if os.name == "nt":
        return  # No portable directory fsync API on Windows.
    descriptor = os.open(str(path), os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


class StateStore:
    def __init__(self, path: Optional[Path] = None):
        self.path = Path(path if path is not None else DEFAULT_DATA_PATH).expanduser().resolve()
        if self.path.is_dir():
            raise DataError("--data must name a JSON state file, not a directory.")
        self.backup_path = self.path.with_name(self.path.stem + ".last-valid.json")
        self.backup_dir = self.path.parent / (self.path.stem + "_backups")
        self.evidence_dir = self.path.parent / (self.path.stem + "_migration")
        self._lock = DatasetLock(self.path.with_name("." + self.path.name + ".lock"))
        self._closed = False
        self._state = None
        self._payload = None
        self.warnings = []
        self._lock.acquire()
        try:
            if self.path.exists():
                self._payload = self.path.read_bytes()
                self._state = decode_state(self._payload)
            elif self.backup_path.exists() or self.backup_dir.exists() or self.evidence_dir.exists():
                raise DataError("The state file is missing but prior-data evidence exists. First-admin setup is blocked; use explicit validated recovery.")
            elif any((self.path.parent / name).exists() for name in ("users.json", "user.json")):
                raise DataError("Existing legacy user files need reconciliation. Use a new, separate Release 1 dataset and preserve the original account files; no automatic administrator setup was allowed here.")
        except OSError:
            self.close()
            raise DataError("The existing state file could not be read. Check file access; no new administrator or inventory was created.") from None
        except BaseException:
            self.close()
            raise

    @property
    def needs_setup(self) -> bool:
        self.ensure_open()
        return self._state is None

    def ensure_open(self):
        if self._closed:
            raise PersistenceError("This dataset is closed.")

    def snapshot(self) -> Optional[dict]:
        self.ensure_open()
        return deepcopy(self._state)

    def assert_unchanged(self):
        self.ensure_open()
        try:
            if self._payload is None:
                if self.path.exists():
                    raise ConflictErrorForStore()
            elif self.path.read_bytes() != self._payload:
                raise ConflictErrorForStore()
        except (OSError, ConflictErrorForStore):
            raise PersistenceError("The state file changed outside this application or is unavailable. Close the application and review it before continuing; nothing was overwritten.") from None

    def commit(self, candidate: dict):
        self.ensure_open()
        # Allocate our independent live snapshot before the commit point.
        # A copy/allocation failure must never occur after a successful replace.
        prepared_state = deepcopy(candidate)
        payload = encode_state(prepared_state)
        self.assert_unchanged()
        self.warnings.clear()
        temp = None
        try:
            # A first commit also has a complete, validated recovery copy.
            baseline = self._payload if self._payload is not None else payload
            decode_state(baseline)
            _atomic_aux(self.backup_path, baseline)
            # Mandatory backup is read/validated before touching the live file.
            if self.backup_path.read_bytes() != baseline:
                raise OSError("Backup verification failed")
            decode_state(self.backup_path.read_bytes())
            temp = _prepare_temp(self.path, payload)
            self.assert_unchanged()
            os.replace(temp, self.path)  # COMMIT POINT
        except (OSError, DataError, PersistenceError):
            if temp is not None:
                try:
                    temp.unlink(missing_ok=True)
                except OSError:
                    pass
            raise PersistenceError("The change was not committed. The previous inventory and sales remain unchanged; check disk access and available space.") from None
        # Do this before every optional action, so disk and live memory agree.
        self._payload = payload
        self._state = prepared_state
        try:
            _sync_directory(self.path.parent)
        except OSError:
            self.warnings.append("Saved successfully; directory synchronisation was unavailable. Power-loss durability depends on this system.")

    def create_backup(self) -> Path:
        self.assert_unchanged()
        if self._payload is None:
            raise DataError("Set up an administrator before creating a backup.")
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        path = self.backup_dir / f"backup-{stamp}-{uuid.uuid4().hex[:8]}.json"
        try:
            decode_state(self._payload)
            _atomic_aux(path, self._payload)
            if path.read_bytes() != self._payload:
                raise OSError
            decode_state(path.read_bytes())
        except OSError:
            raise PersistenceError("The backup could not be created and verified. No application data changed.") from None
        return path

    def close(self):
        if not self._closed:
            self._closed = True
            self._lock.close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()


class ConflictErrorForStore(Exception):
    """Internal sentinel; never exposes raw on-disk material."""


def inspect_backup(path) -> dict:
    try:
        data = decode_state(Path(path).expanduser().resolve().read_bytes())
    except OSError:
        raise DataError("The selected backup could not be read.") from None
    return {"valid": True, "phones": len(data["phones"]), "sales": len(data["sales"]),
            "users": len(data["users"]), "schema_version": data["schema_version"]}


def recover_backup(data_path, backup_path, *, confirmed=False) -> dict:
    """Offline OS-operator recovery, deliberately outside account services.

    CLI and GUI backup administration require admin authentication. If current
    state is corrupt, account authentication is impossible; this explicit tool
    requires operating-system file access and a typed confirmation instead.
    """
    target = Path(data_path).expanduser().resolve()
    source = Path(backup_path).expanduser().resolve()
    if source == target:
        raise DataError("Select a separate validated backup.")
    with DatasetLock(target.with_name("." + target.name + ".lock")):
        try:
            payload = source.read_bytes()
            restored = decode_state(payload)
            result = {"valid": True, "phones": len(restored["phones"]), "sales": len(restored["sales"]),
                      "users": len(restored["users"]), "applied": False}
            if not confirmed:
                return result
            old = target.read_bytes() if target.exists() else None
            if old is not None:
                stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
                preserved = target.with_name(target.name + ".before-recovery-" + stamp + ".bak")
                _atomic_aux(preserved, old)
                if preserved.read_bytes() != old:
                    raise OSError
                result["preserved_path"] = str(preserved)
            recovery_copy = target.with_name(target.stem + ".last-valid.json")
            _atomic_aux(recovery_copy, payload)
            if recovery_copy.read_bytes() != payload:
                raise OSError("Recovery backup verification failed")
            decode_state(recovery_copy.read_bytes())
            temp = _prepare_temp(target, payload)
            try:
                os.replace(temp, target)
            except OSError:
                temp.unlink(missing_ok=True)
                raise
            result["applied"] = True
            try:
                _sync_directory(target.parent)
            except OSError:
                result["warning"] = "Recovery committed; directory synchronisation unavailable."
            return result
        except OSError:
            raise PersistenceError("Recovery could not be committed. Preserved originals have not been deleted.") from None
