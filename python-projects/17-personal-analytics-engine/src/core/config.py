"""Settings: where the local database lives, which time zone "local time" means, and where your activity rules are."""
import os
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def system_timezone_name() -> str:
    """The IANA name of this computer's time zone (from /etc/localtime), or UTC when it cannot be told."""
    try:
        target = os.path.realpath("/etc/localtime")
        marker = "zoneinfo/"
        if marker in target:
            return target.split(marker, 1)[1]
    except OSError:
        pass
    return os.environ.get("TZ") or "UTC"


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    db_path: Path
    tz: str
    classes_path: Path       # your activity rules (which domain is work, leisure...); used only if the file exists
    sources_path: Path       # the sources you connected with 'setup' (paths and choices only, never data)
    inbox_dir: Path          # files dropped here (.ics, .mbox, a notes folder) are read by 'refresh' without any setup


def get_settings() -> Settings:
    data_dir = Path(os.environ.get("PA_DATA_DIR") or ROOT / "data").expanduser()
    db_path = Path(os.environ.get("PA_DB_PATH") or data_dir / "analytics.db").expanduser()
    classes_path = Path(os.environ.get("PA_CLASSES") or data_dir / "classes.json").expanduser()
    sources_path = Path(os.environ.get("PA_SOURCES") or data_dir / "sources.json").expanduser()
    inbox_dir = Path(os.environ.get("PA_INBOX") or data_dir / "inbox").expanduser()
    return Settings(data_dir=data_dir, db_path=db_path, tz=os.environ.get("PA_TZ") or system_timezone_name(),
                    classes_path=classes_path, sources_path=sources_path, inbox_dir=inbox_dir)
