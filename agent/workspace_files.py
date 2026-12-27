import os
import hashlib
import shutil
import tempfile
import threading
from datetime import datetime

import svod_crc

XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


class WorkspaceError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


class SvodWorkspace:
    def __init__(self, data_dir):
        self.data_dir = data_dir
        self.master_path = os.path.join(data_dir, "svod_master.xlsx")
        self.reestr_path = os.path.join(data_dir, "reestr_latest.xlsx")
        self.backup_dir = os.path.join(data_dir, "svod_backups")
        self.lock = threading.RLock()
        os.makedirs(self.backup_dir, exist_ok=True)

    def _file_meta(self, path, kind):
        if not os.path.exists(path):
            return None
        st = os.stat(path)
        return {
            "kind": kind,
            "name": os.path.basename(path),
            "size": st.st_size,
            "sha256": sha256_file(path),
            "modified_iso": datetime.fromtimestamp(st.st_mtime).isoformat(timespec="seconds"),
        }

    def info(self):
        with self.lock:
            master = self._file_meta(self.master_path, "master")
            projects = None
            valid = None
            message = ""
            if master:
                valid, message, projects = svod_crc.validate_book(self.master_path)
            reestr = self._file_meta(self.reestr_path, "reestr")
            if master and (not reestr or os.path.getmtime(self.reestr_path) < os.path.getmtime(self.master_path)):
                reestr_state = "reestr_needs_rebuild"
            else:
                reestr_state = "ok" if reestr else "missing_master"
            return {
                "master": master,
                "reestr": reestr,
                "projects": projects,
                "valid": valid,
                "validation_message": message,
                "reestr_state": reestr_state,
            }

    def master_bytes(self):
        with self.lock:
            if not os.path.exists(self.master_path):
                raise WorkspaceError("Рабочая книга на сервере ещё не сохранена", 404)
            with open(self.master_path, "rb") as f:
                return f.read()

    def save_reestr_bytes(self, data):
        tmp = self.reestr_path + ".tmp"
        with open(tmp, "wb") as f:
            f.write(data)
        os.replace(tmp, self.reestr_path)

    def reestr_bytes(self):
        with self.lock:
            if not os.path.exists(self.master_path):
                raise WorkspaceError("Рабочая книга на сервере ещё не сохранена", 404)
            need = (not os.path.exists(self.reestr_path)
                    or os.path.getmtime(self.reestr_path) < os.path.getmtime(self.master_path))
            if need:
                with tempfile.TemporaryDirectory(prefix="reestr_api_") as td:
                    data = svod_crc.build_reestr_bytes(self.master_path, td)
                self.save_reestr_bytes(data)
            with open(self.reestr_path, "rb") as f:
                return f.read()

    def replace_master(self, data, expected_sha256, allow_fewer=False, note="", memory_add=None):
        if not data or len(data) < 1000:
            raise WorkspaceError("Пустой или слишком маленький xlsx-файл")
        if len(data) > 30 * 1024 * 1024:
            raise WorkspaceError("Файл больше 30 МБ")
        if not expected_sha256:
            raise WorkspaceError("Обязателен expected_sha256 текущей серверной версии", 428)

        tmp_path = os.path.join(self.data_dir, f"api_master_{os.getpid()}_{datetime.now().strftime('%H%M%S%f')}.xlsx")
        try:
            with open(tmp_path, "wb") as f:
                f.write(data)
            ok, msg, count = svod_crc.validate_book(tmp_path)
            if not ok:
                raise WorkspaceError(f"Файл не прошёл проверку книги свода: {msg}", 400)

            with self.lock:
                cur = self.info()
                cur_sha = (cur["master"] or {}).get("sha256", "")
                if cur_sha != expected_sha256:
                    raise WorkspaceError(
                        "Серверная книга уже изменилась, пока вы работали. Скачайте её заново; мой файл её НЕ перезаписал.",
                        409,
                    )
                cur_count = cur.get("projects") or 0
                if count < cur_count and not allow_fewer:
                    raise WorkspaceError(
                        f"В новой книге {count} проектов, на сервере {cur_count}. Автоматическое уменьшение запрещено.",
                        409,
                    )

            # Пересчёт выполняем над временной копией — рабочая книга до конца проверки не меняется.
            recalc_ok, recalc_msg = svod_crc.recalc_with_libreoffice(tmp_path)
            if not recalc_ok:
                raise WorkspaceError(f"Пересчёт LibreOffice не прошёл: {recalc_msg}", 422)
            ok, msg, count_after = svod_crc.validate_book(tmp_path)
            if not ok:
                raise WorkspaceError(f"После пересчёта книга не прошла проверку: {msg}", 422)
            with tempfile.TemporaryDirectory(prefix="reestr_api_") as td:
                rbytes = svod_crc.build_reestr_bytes(tmp_path, td)

            stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            backup_name = f"master_before_kimi_{stamp}.xlsx"
            backup_path = os.path.join(self.backup_dir, backup_name)
            new_sha = sha256_file(tmp_path)
            with self.lock:
                # Повторная проверка после долгого пересчёта — защита от гонки с ботом.
                if os.path.exists(self.master_path) and sha256_file(self.master_path) != expected_sha256:
                    raise WorkspaceError(
                        "Серверная книга изменилась во время пересчёта. Мой файл её НЕ перезаписал; скачайте актуальную версию.",
                        409,
                    )
                shutil.copy2(self.master_path, backup_path)
                os.replace(tmp_path, self.master_path)
                self.save_reestr_bytes(rbytes)

            note_text = (note or "").strip()[:1500]
            if memory_add:
                try:
                    content = (
                        f"Рабочая книга на VPS обновлена через Kimi API. Время: {datetime.now().strftime('%d.%m.%Y %H:%M')}. "
                        f"Проектов на листе «Проекты ЦКР 2026»: {count_after}. Пересчёт: {recalc_msg}. "
                        f"Прежняя версия сохранена в резервную копию {backup_name}. "
                        f"sha256 новой книги: {new_sha}."
                    )
                    if note_text:
                        content += " Примечание пользователя/Kimi: " + note_text
                    memory_add(project="svod", content=content, title=f"Обновление книги на VPS ({count_after} проектов)",
                               tags="авто,файл на VPS,обновление книги,состояние", source="API файла VPS, автоматическая запись")
                except Exception:
                    pass

            return {
                "ok": True,
                "projects": count_after,
                "recalc": recalc_msg,
                "backup": backup_name,
                "note": note_text,
                "info": self.info(),
                "reestr": self._file_meta(self.reestr_path, "reestr"),
            }
        finally:
            if os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except OSError:
                    pass
