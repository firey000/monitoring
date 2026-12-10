"""Резервное копирование (пункт 2.7 REC): полные и дифференциальные копии по расписанию, проверка восстановления.

Полная копия — pg_dump в формате custom. Все таблицы и счётчики берутся из одного снимка базы
(pg_export_snapshot + pg_dump --snapshot), поэтому манифест совпадает с дампом.
Дифференциальная копия — ZIP: новые строки price_observation (loaded_at после базовой полной копии,
с запасом 5 минут; дубликаты по price_id безопасно отбрасываются при восстановлении) и полные таблицы
остальных сущностей (справочники и журналы малы). PostgreSQL не умеет дифференциальный pg_dump,
поэтому так; это описано в docs/backup.md.
Проверка восстановления: дамп разворачивается в отдельную схему внутри транзакции, счётчики сверяются
с манифестом, транзакция откатывается — в базе ничего не остаётся.
Планировщик: полная копия раз в сутки в заданное время, дифференциальная — каждые N часов,
хранятся последние KEEP полных копий (с их дифференциальными).
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import subprocess
import threading
import time
import zipfile
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import psycopg
from psycopg.conninfo import conninfo_to_dict
from psycopg.types.json import Jsonb

from .paths import project_root

logger = logging.getLogger("komi_prices.backup")
OVERLAP = timedelta(minutes=5)


def default_directory() -> Path:
    configured = os.environ.get("KOMI_BACKUP_DIR", "").strip()
    return Path(configured) if configured else project_root() / "backups"


def _pg_binary(name: str) -> str:
    base = os.environ.get("KOMI_PG_BIN", "").strip()
    return str(Path(base) / name) if base else name


def _connection_args(dsn: str) -> tuple[list[str], dict[str, str]]:
    info = conninfo_to_dict(dsn)
    args = []
    for key, flag in (("host", "-h"), ("port", "-p"), ("user", "-U"), ("dbname", "-d")):
        if info.get(key):
            args += [flag, str(info[key])]
    env = dict(os.environ)
    if info.get("password"):
        env["PGPASSWORD"] = str(info["password"])  # не в командной строке: не видно в списке процессов
    return args, env


def _tables(connection) -> list[str]:
    rows = connection.execute(
        "SELECT table_name FROM information_schema.tables WHERE table_schema = 'public' "
        "AND table_type = 'BASE TABLE' ORDER BY table_name"
    ).fetchall()
    return [row[0] for row in rows]


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _stamp() -> str:
    return datetime.now().strftime("%Y%m%d_%H%M%S")


def _seal_file(path: Path) -> Path:
    """Шифрует готовую копию и удаляет открытую версию (SRS 5.2 REC). Возвращает путь к .enc."""
    from .secret_box import encrypt_bytes

    sealed = path.with_name(path.name + ".enc")
    sealed.write_bytes(encrypt_bytes(path.read_bytes()))
    path.unlink()
    return sealed


def full_backup(dsn: str, directory: Path | None = None) -> dict[str, Any]:
    """Полная копия: pg_dump -Fc по общему снимку. Возвращает манифест (он же сохраняется рядом .json)."""
    directory = Path(directory or default_directory())
    directory.mkdir(parents=True, exist_ok=True)
    name = f"full_{_stamp()}"
    dump_path = directory / f"{name}.dump"
    args, env = _connection_args(dsn)
    with psycopg.connect(dsn) as connection:
        connection.isolation_level = psycopg.IsolationLevel.REPEATABLE_READ
        with connection.transaction():
            snapshot = connection.execute("SELECT pg_export_snapshot()").fetchone()[0]
            base_at = connection.execute("SELECT CURRENT_TIMESTAMP").fetchone()[0].replace(tzinfo=None)
            counts = {t: connection.execute(f'SELECT count(*) FROM "{t}"').fetchone()[0] for t in _tables(connection)}
            command = [_pg_binary("pg_dump"), *args, "--format=custom", "--no-owner", "--no-privileges",
                       f"--snapshot={snapshot}", "--file", str(dump_path)]
            result = subprocess.run(command, env=env, capture_output=True, text=True, timeout=1800)
            if result.returncode != 0:
                raise RuntimeError("pg_dump завершился с ошибкой: " + result.stderr.strip()[-400:])
    dump_path = _seal_file(dump_path)
    manifest = {
        "type": "full",
        "file": dump_path.name,
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "base_at": base_at.isoformat(timespec="seconds"),
        "sha256": _sha256(dump_path),
        "size": dump_path.stat().st_size,
        "tables": counts,
    }
    (directory / f"{name}.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
    return manifest


def differential_backup(dsn: str, base_manifest: dict[str, Any], directory: Path | None = None) -> dict[str, Any]:
    """Дифференциальная копия относительно полной: ZIP с новыми наблюдениями и полными малыми таблицами."""
    directory = Path(directory or default_directory())
    name = f"diff_{_stamp()}"
    target = directory / f"{name}.zip"
    since = datetime.fromisoformat(base_manifest["base_at"]) - OVERLAP
    counts: dict[str, int] = {}
    with psycopg.connect(dsn) as connection, zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
        connection.isolation_level = psycopg.IsolationLevel.REPEATABLE_READ
        with connection.transaction():
            for table in _tables(connection):
                if table == "price_observation":
                    query = "SELECT * FROM price_observation WHERE loaded_at > %s ORDER BY price_id"
                    params: tuple = (since,)
                else:
                    query = f'SELECT * FROM "{table}"'
                    params = ()
                with connection.cursor() as cursor:
                    rows = cursor.execute(query, params).fetchall()
                    header = [column.name for column in cursor.description]
                lines = [";".join(header)]
                for row in rows:
                    lines.append(";".join("" if v is None else str(v).replace(";", ",") for v in row))
                archive.writestr(f"{table}.csv", "\r\n".join(lines) + "\r\n")
                counts[table] = len(rows)
    target = _seal_file(target)
    manifest = {
        "type": "diff",
        "file": target.name,
        "base": base_manifest["file"],
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "base_at": base_manifest["base_at"],
        "sha256": _sha256(target),
        "size": target.stat().st_size,
        "tables": counts,
    }
    (directory / f"{name}.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
    return manifest


_COPY_START = re.compile(r"^COPY\s")


_SCHEMA_STATEMENT = re.compile(r"\bSCHEMA public\b")


def _rewrite_plain_sql(sql: str, schema: str) -> str:
    """Переводит имена public.* в проверочную схему; строки данных COPY не трогает.

    Операторы над самой схемой public (CREATE/COMMENT SCHEMA public) пропускаются: её не создаём.
    """
    out, in_copy = [], False
    for line in sql.splitlines(keepends=True):
        if not in_copy and (_SCHEMA_STATEMENT.search(line) or line.startswith("\\")):
            # строки \restrict/\unrestrict и прочие метакоманды psql не являются SQL
            continue
        if in_copy:
            out.append(line)
            if line.rstrip("\r\n") == "\\.":
                in_copy = False
            continue
        if _COPY_START.match(line):
            in_copy = True
        out.append(re.sub(r"\bpublic\.", f"{schema}.", line))
    return "".join(out)


def verify_full(dsn: str, manifest: dict[str, Any], directory: Path | None = None) -> dict[str, Any]:
    """Проверка полной копии. Зашифрованный файл (.enc) расшифровывается во временный файл и удаляется."""
    from .secret_box import decrypt_bytes

    directory = Path(directory or default_directory())
    sealed = directory / manifest["file"]
    if not sealed.name.endswith(".enc"):
        return _verify_plain_dump(dsn, manifest, sealed)
    if not sealed.exists():
        return {"ok": False, "problems": ["файл копии не найден"]}
    if _sha256(sealed) != manifest["sha256"]:
        return {"ok": False, "problems": ["контрольная сумма не совпадает"]}
    plain = sealed.with_name(sealed.name[:-len(".enc")] + ".verify.tmp")
    try:
        plain.write_bytes(decrypt_bytes(sealed.read_bytes()))
        return _verify_plain_dump(dsn, {**manifest, "sha256": _sha256(plain)}, plain)
    finally:
        plain.unlink(missing_ok=True)


def _verify_plain_dump(dsn: str, manifest: dict[str, Any], dump_path: Path) -> dict[str, Any]:
    """Проверяет полную копию: контрольная сумма, чтение оглавления и восстановление во временную схему.

    Восстановление выполняется внутри транзакции, которая откатывается: в базе ничего не остаётся.
    """
    problems: list[str] = []
    if not dump_path.exists():
        return {"ok": False, "problems": ["файл копии не найден"]}
    if _sha256(dump_path) != manifest["sha256"]:
        # Испорченный файл дальше не читаем: вывод pg_restore из него недостоверен.
        problems.append("контрольная сумма не совпадает")
        return {"ok": False, "problems": problems}
    args, env = _connection_args(dsn)
    listing = subprocess.run([_pg_binary("pg_restore"), "--list", str(dump_path)], env=env,
                             capture_output=True, text=True, timeout=300)
    if listing.returncode != 0:
        problems.append("оглавление копии не читается: " + listing.stderr.strip()[-200:])
        return {"ok": False, "problems": problems}
    try:
        plain = subprocess.run([_pg_binary("pg_restore"), "-f", "-", "--no-owner", "--no-privileges", str(dump_path)],
                               env=env, capture_output=True, text=True, timeout=600)
    except UnicodeDecodeError:
        problems.append("копия содержит некорректные символы и не разворачивается как текст")
        return {"ok": False, "problems": problems}
    if plain.returncode != 0:
        problems.append("копия не разворачивается: " + plain.stderr.strip()[-200:])
        return {"ok": False, "problems": problems}
    schema = f"restore_check_{int(time.time())}"
    # psql выполняет блоки COPY с данными; всё идёт в одной транзакции, которая откатывается.
    script = [f'CREATE SCHEMA "{schema}";', _rewrite_plain_sql(plain.stdout, schema)]
    script += [f"SELECT '{table}|' || count(*) FROM \"{schema}\".\"{table}\";" for table in manifest["tables"]]
    script_text = "BEGIN;\n" + "\n".join(script) + "\nROLLBACK;\n"
    psql_args, psql_env = _psql_args(dsn)
    run = subprocess.run([_pg_binary("psql"), *psql_args, "-q", "-At", "-v", "ON_ERROR_STOP=1"],
                         input=script_text, env=psql_env, capture_output=True, text=True, timeout=900)
    checked: dict[str, int] = {}
    for line in run.stdout.splitlines():
        if "|" in line:
            table, _, value = line.partition("|")
            if table in manifest["tables"] and value.strip().isdigit():
                checked[table] = int(value)
    if run.returncode != 0:
        problems.append("ошибка при восстановлении: " + run.stderr.strip()[-300:])
    for table, expected in manifest["tables"].items():
        if table not in checked:
            problems.append(f"{table}: счётчик не получен")
        elif checked[table] != expected:
            problems.append(f"{table}: в копии {checked[table]}, ожидалось {expected}")
    return {"ok": not problems, "problems": problems, "tables": checked}


def _psql_args(dsn: str) -> tuple[list[str], dict[str, str]]:
    args, env = _connection_args(dsn)
    return args, env


def list_backups(directory: Path | None = None) -> list[dict[str, Any]]:
    directory = Path(directory or default_directory())
    if not directory.exists():
        return []
    items = []
    for path in sorted(directory.glob("*.json")):
        try:
            items.append(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            continue
    return sorted(items, key=lambda item: item["created_at"])


def apply_retention(directory: Path, keep_full: int) -> list[str]:
    """Оставляет последние keep_full полных копий; их дифференциальные копии и манифесты удаляются вместе с ними."""
    history = list_backups(directory)
    fulls = [m for m in history if m["type"] == "full"]
    if keep_full <= 0 or len(fulls) <= keep_full:
        return []
    old_names = {m["file"] for m in fulls[:-keep_full]}
    removed: list[str] = []
    for item in history:
        if item["file"] in old_names or (item["type"] == "diff" and item["base"] in old_names):
            (directory / item["file"]).unlink(missing_ok=True)
            (directory / (re.sub(r"\.(dump|zip)(\.enc)?$", "", item["file"]) + ".json")).unlink(missing_ok=True)
            removed.append(item["file"])
    return removed


class Scheduler:
    """Фоновый планировщик: полная копия ежедневно в full_at, дифференциальная каждые diff_hours часов."""

    def __init__(self, dsn: str, directory: Path, full_at: str = "03:00", diff_hours: int = 6, keep_full: int = 7):
        self.dsn = dsn
        self.directory = directory
        self.hour, self.minute = (int(part) for part in full_at.split(":"))
        self.diff_hours = diff_hours
        self.keep_full = keep_full
        self.stop_event = threading.Event()
        self.thread = threading.Thread(target=self._loop, name="backup-scheduler", daemon=True)

    def start(self) -> None:
        self.thread.start()

    def stop(self) -> None:
        self.stop_event.set()

    def _loop(self) -> None:
        while not self.stop_event.is_set():
            try:
                self.tick(datetime.now())
            except Exception:
                logger.exception("Backup scheduler step failed")
            self.stop_event.wait(60)

    def tick(self, now: datetime) -> str | None:
        """Одно решение планировщика; возвращает тип выполненной копии или None (удобно для проверки)."""
        history = list_backups(self.directory)
        fulls = [m for m in history if m["type"] == "full"]
        last_full = fulls[-1] if fulls else None
        today_full_time = now.replace(hour=self.hour, minute=self.minute, second=0, microsecond=0)
        if now >= today_full_time and (
            last_full is None or datetime.fromisoformat(last_full["created_at"]) < today_full_time
        ):
            manifest = full_backup(self.dsn, self.directory)
            apply_retention(self.directory, self.keep_full)
            self._record("full", manifest)
            return "full"
        if last_full is not None:
            diffs = [m for m in history if m["type"] == "diff" and m["base"] == last_full["file"]]
            last_at = datetime.fromisoformat((diffs[-1] if diffs else last_full)["created_at"])
            if now - last_at >= timedelta(hours=self.diff_hours):
                manifest = differential_backup(self.dsn, last_full, self.directory)
                self._record("diff", manifest)
                return "diff"
        return None

    def _record(self, kind: str, manifest: dict[str, Any]) -> None:
        """Пишет результат последней копии в app_setting (2.1 REC: настройки в БД)."""
        value = {"type": kind, "file": manifest["file"], "created_at": manifest["created_at"],
                 "size": manifest["size"]}
        try:
            with psycopg.connect(self.dsn) as connection, connection.transaction():
                connection.execute(
                    """INSERT INTO app_setting (key, value) VALUES ('backup.last', %s)
                       ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = CURRENT_TIMESTAMP""",
                    (Jsonb(value),),
                )
        except psycopg.Error:
            logger.exception("Не удалось записать сведения о копии в app_setting")


def scheduler_from_env(dsn: str) -> Scheduler | None:
    """Планировщик включается переменной KOMI_BACKUP_DIR. Расписание: KOMI_BACKUP_FULL_AT, KOMI_BACKUP_DIFF_HOURS, KOMI_BACKUP_KEEP."""
    if not os.environ.get("KOMI_BACKUP_DIR", "").strip():
        return None
    return Scheduler(
        dsn,
        default_directory(),
        full_at=os.environ.get("KOMI_BACKUP_FULL_AT", "03:00"),
        diff_hours=int(os.environ.get("KOMI_BACKUP_DIFF_HOURS", "6")),
        keep_full=int(os.environ.get("KOMI_BACKUP_KEEP", "7")),
    )
