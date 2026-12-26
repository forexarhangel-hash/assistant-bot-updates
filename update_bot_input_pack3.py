#!/usr/bin/env python3
"""Пакет 3: локальное распознавание голоса и сбор серии сообщений."""

import argparse
import os
import py_compile
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from datetime import datetime
from pathlib import Path

MARKER = "# BOT_INPUT_PACK3_BEGIN"
PREREQUISITE = "# BOT_TASKS_PACK2_BEGIN"
PACK3_CODE = r'''# BOT_INPUT_PACK3_BEGIN
VOICE_PREVIEW_TTL = 1800
BATCH_TTL = 3600
BATCH_MAX_MESSAGES = 12
_voice_model = None


def download_telegram_media(file_id, destination):
    info = tg_call("getFile", {"file_id": file_id})
    file_path = info.get("file_path")
    if not file_path:
        raise RuntimeError("Telegram не вернул путь к аудиофайлу.")
    url = f"https://api.telegram.org/file/bot{BOT_TOKEN}/{file_path}"
    with requests.get(url, stream=True, timeout=60) as response:
        if response.status_code >= 400:
            raise RuntimeError(f"Не удалось скачать аудио: HTTP {response.status_code}")
        with open(destination, "wb") as handle:
            for chunk in response.iter_content(65536):
                if chunk:
                    handle.write(chunk)


def transcribe_audio_file(path):
    global _voice_model
    if _voice_model is None:
        from faster_whisper import WhisperModel
        model_dir = os.path.join(DATA_DIR, "models")
        os.makedirs(model_dir, exist_ok=True)
        _voice_model = WhisperModel(
            os.environ.get("WHISPER_MODEL", "base"), device="cpu",
            compute_type="int8", download_root=model_dir, cpu_threads=2,
        )
    segments, _ = _voice_model.transcribe(path, language="ru", beam_size=1, vad_filter=True)
    return " ".join(segment.text.strip() for segment in segments if segment.text.strip()).strip()


def show_voice_preview(chat_id, text, message_id=None):
    text = (text or "").strip()
    if not text:
        send_msg(chat_id, "Речь не распозналась. Попробуйте записать короче и чётче или напишите текстом.")
        return
    pid = uuid.uuid4().hex[:8]
    pend = load_json(PENDING_FILE, {})
    pend[pid] = {"kind": "voice_text", "text": text[:3500], "ts": time.time()}
    save_json(PENDING_FILE, pend)
    preview = "<b>Распознанный текст</b>\n\n" + ux_escape(text[:3500]) + "\n\nПосле «Выполнить» текст пройдёт обычную проверку действия."
    rows = [[("Выполнить", f"voiceok:{pid}"), ("Изменить", f"voiceedit:{pid}")], [("Отмена", f"voiceno:{pid}")]]
    if message_id is None:
        send_buttons(chat_id, preview, rows, parse_mode="HTML")
    else:
        edit_buttons(chat_id, message_id, preview, rows, parse_mode="HTML")


def handle_voice_input(chat_id, media):
    duration = int(media.get("duration") or 0)
    size = int(media.get("file_size") or 0)
    if duration > 120:
        send_msg(chat_id, "Пока принимаю голосовые до 2 минут. Для длинной мысли разбейте её на несколько сообщений.")
        return
    if size > 10 * 1024 * 1024:
        send_msg(chat_id, "Аудиофайл слишком большой. Отправьте голосовое до 10 МБ.")
        return
    send_msg(chat_id, "Распознаю речь на сервере. При первом использовании потребуется загрузить модель — это может занять несколько минут…")
    workdir = os.path.join(DATA_DIR, "tmp", "voice")
    os.makedirs(workdir, exist_ok=True)
    path = os.path.join(workdir, uuid.uuid4().hex + ".audio")
    try:
        download_telegram_media(media["file_id"], path)
        text = transcribe_audio_file(path)
        show_voice_preview(chat_id, text)
    except Exception as e:
        traceback.print_exc()
        send_msg(chat_id, f"Не удалось распознать аудио: {str(e)[:220]}\nНичего не выполнял. Можно написать текстом.")
    finally:
        try:
            os.remove(path)
        except OSError:
            pass


def get_batch_capture():
    state = load_json(STATE_FILE, {})
    batch = state.get("batch_capture")
    if not isinstance(batch, dict):
        return None
    if time.time() - batch.get("ts", 0) > BATCH_TTL:
        clear_batch_capture()
        return None
    return batch


def clear_batch_capture():
    state = load_json(STATE_FILE, {})
    existed = bool(state.pop("batch_capture", None))
    if existed:
        save_json(STATE_FILE, state)
    return existed


def start_batch_capture(chat_id, message_id=None):
    clear_pending_input()
    state = load_json(STATE_FILE, {})
    batch = state.get("batch_capture")
    if not isinstance(batch, dict):
        batch = {"messages": [], "ts": time.time()}
        state["batch_capture"] = batch
        save_json(STATE_FILE, state)
    text = (
        f"<b>Серия сообщений</b>\n\nСобрано: {len(batch.get('messages', []))} из {BATCH_MAX_MESSAGES}."
        "\n\nОтправляйте сообщения по одному — я буду только сохранять их, без создания задач."
        " Когда закончите, нажмите «Разобрать серию» или введите /batch_done."
    )
    rows = [[("Разобрать серию", "batchfinish")], [("Отмена", "batchcancel")]]
    if message_id is None:
        send_buttons(chat_id, text, rows, parse_mode="HTML")
    else:
        edit_buttons(chat_id, message_id, text, rows, parse_mode="HTML")


def add_batch_message(chat_id, text, message_id=None):
    batch = get_batch_capture()
    if batch is None:
        return False
    messages = batch.get("messages", [])
    if len(messages) >= BATCH_MAX_MESSAGES:
        send_msg(chat_id, f"В серии уже {BATCH_MAX_MESSAGES} сообщений. Нажмите «Разобрать серию» или введите /batch_done.")
        return True
    messages.append((text or "").strip()[:3500])
    state = load_json(STATE_FILE, {})
    state["batch_capture"] = dict(batch, messages=messages, ts=time.time())
    save_json(STATE_FILE, state)
    reacted = False
    if message_id is not None:
        try:
            tg_call("setMessageReaction", {
                "chat_id": chat_id, "message_id": message_id,
                "reaction": [{"type": "emoji", "emoji": "👍"}],
            })
            reacted = True
        except Exception:
            pass
    if not reacted:
        send_msg(chat_id, f"Сохранено в серию: {len(messages)}. Задачи пока не создаю.")
    return True


def show_batch_choices(chat_id, message_id=None):
    batch = get_batch_capture()
    count = len(batch.get("messages", [])) if batch else 0
    if not count:
        send_msg(chat_id, "Серия пуста. Сначала отправьте одно или несколько сообщений после /batch.")
        return
    text = f"<b>Собрано сообщений: {count}</b>\n\nВыберите, что подготовить. До итогового подтверждения задачи не создаются."
    rows = [[("Одна общая задача", "batchone"), ("Отдельные задачи", "batchmany")], [("Отмена", "batchcancel")]]
    if message_id is None:
        send_buttons(chat_id, text, rows, parse_mode="HTML")
    else:
        edit_buttons(chat_id, message_id, text, rows, parse_mode="HTML")


def show_create_task_confirmation(chat_id, norm):
    pid = uuid.uuid4().hex[:8]
    pend = load_json(PENDING_FILE, {})
    pend[pid] = {"kind": "create_task", "task": norm, "ts": time.time()}
    save_json(PENDING_FILE, pend)
    send_buttons(
        chat_id, format_task_preview_html(norm),
        [[("✅ Создать задачу", f"ok:{pid}"), ("❌ Отмена", f"no:{pid}")]],
        parse_mode="HTML",
    )


def fallback_batch_tasks(messages):
    inbox_id = get_inbox_project_id()
    return [{
        "content": text[:240], "project_id": inbox_id, "project_name": "Inbox",
        "section_id": None, "section_name": None, "due_date": None, "due_time": None,
        "priority": 1, "labels": [], "description": "",
    } for text in messages if text.strip()]


def normalize_batch_ai_tasks(items):
    normalized = []
    for item in items[:BATCH_MAX_MESSAGES]:
        if not isinstance(item, dict) or not item.get("content"):
            continue
        project = find_project_by_name(item.get("project_name"))
        if not project:
            inbox_id = get_inbox_project_id()
            project = next((p for p in get_projects() if p["id"] == inbox_id), {"id": inbox_id, "name": "Inbox"})
        section = find_section(project["id"], item.get("section_name"))
        try:
            p_ui = int(item.get("priority_ui") or 3)
        except Exception:
            p_ui = 3
        if p_ui not in (1, 2, 3, 4):
            p_ui = 3
        due_date = None
        if item.get("due_date"):
            try:
                due_date = datetime.strptime(str(item["due_date"]), "%Y-%m-%d").strftime("%Y-%m-%d")
            except ValueError:
                pass
        due_time = item.get("due_time") if re.match(r"^\d{2}:\d{2}$", str(item.get("due_time") or "")) else None
        normalized.append({
            "content": str(item["content"]).strip()[:300], "project_id": project["id"],
            "project_name": project.get("name", "Inbox"),
            "section_id": section["id"] if section else None, "section_name": section.get("name") if section else None,
            "due_date": due_date, "due_time": due_time, "priority": 5 - p_ui,
            "labels": filter_known_labels(item.get("labels")), "description": str(item.get("description") or "")[:1500],
        })
    return normalized


def build_batch_many_tasks(messages):
    if not MOONSHOT_KEY:
        return fallback_batch_tasks(messages)
    projects = ", ".join(p.get("name", "") for p in get_projects() if p.get("name"))
    labels = ", ".join(existing_label_names()[:60])
    prompt = (
        f"Разбери каждую заметку в отдельную задачу. Сегодня {today_str()}, часовой пояс UTC+7. "
        "Не выдумывай даты. Верни только JSON {\"tasks\":[{\"content\":\"...\",\"project_name\":\"...\","
        "\"section_name\":null,\"due_date\":null,\"due_time\":null,\"priority_ui\":3,\"labels\":[],\"description\":\"\"}]}. "
        f"Существующие проекты: {projects}. Метки только из: {labels}. Приоритет 1–4, по умолчанию 3.\n\n"
        + "\n\n".join(f"Заметка {i}:\n{text}" for i, text in enumerate(messages, 1))
    )
    result = kimi_chat([{"role": "user", "content": prompt}], expect_json=True)
    tasks = normalize_batch_ai_tasks(result.get("tasks", []))
    if not tasks:
        raise RuntimeError("Kimi не вернул задачи из серии сообщений.")
    return tasks


def prepare_batch_many_confirmation(chat_id, tasks):
    pid = uuid.uuid4().hex[:8]
    pend = load_json(PENDING_FILE, {})
    pend[pid] = {"kind": "batch_create", "tasks": tasks, "ts": time.time()}
    save_json(PENDING_FILE, pend)
    lines = [f"<b>Создать задачи: {len(tasks)}</b>"]
    for i, t in enumerate(tasks, 1):
        due = fmt_dmy(t["due_date"]) + (f" {t['due_time']}" if t.get("due_time") else "") if t.get("due_date") else "без срока"
        lines.extend(["", f"<b>{i}. {ux_escape(t['content'][:110])}</b>", f"{ux_escape(t['project_name'])} · {ux_escape(due)} · P{5 - t['priority']}"])
    send_buttons(chat_id, "\n".join(lines), [[(f"✅ Создать {len(tasks)} задач", f"batchok:{pid}"), ("❌ Отмена", f"batchno:{pid}")]], parse_mode="HTML")


def process_batch_one(chat_id, messages):
    combined = "\n\n".join(f"— {text}" for text in messages)
    if not MOONSHOT_KEY:
        norm = fallback_batch_tasks(messages[:1])[0]
        norm["description"] = "\n".join(messages[1:])[:1500]
        show_create_task_confirmation(chat_id, norm)
        return
    norm, info = build_task_preview("Сформируй одну общую задачу из этих связанных заметок. Не выдумывай дату.\n\n" + combined)
    if not isinstance(norm, dict) or not norm.get("content"):
        raise RuntimeError(info or "Не удалось сформировать общую задачу.")
    show_create_task_confirmation(chat_id, norm)

# BOT_INPUT_PACK3_END
'''

PACK3_CALLBACKS = r'''    if data.startswith("voiceok:") or data.startswith("voiceno:") or data.startswith("voiceedit:"):
        voice_action, pid = data.split(":", 1)
        pend = load_json(PENDING_FILE, {})
        item = pend.pop(pid, None)
        if item:
            save_json(PENDING_FILE, pend)
        if not item or item.get("kind") != "voice_text" or time.time() - item.get("ts", 0) > VOICE_PREVIEW_TTL:
            edit_msg(chat_id, mid, "Распознанный текст устарел или уже обработан. Ничего не выполнено.")
            return
        if voice_action == "voiceno":
            edit_msg(chat_id, mid, "Голосовое сообщение отменено — ничего не выполнено.")
            return
        if voice_action == "voiceedit":
            set_pending_input("voice_edit")
            edit_buttons(chat_id, mid, "Напишите исправленный текст. Я снова покажу его перед выполнением.", [[("Главное меню", "menu:home")]])
            return
        edit_msg(chat_id, mid, "Текст подтверждён. Передаю его обычному обработчику команд…")
        handle_message({"from": {"id": OWNER_ID}, "chat": {"id": chat_id}, "text": item["text"]})
        return

    if data == "batchfinish":
        show_batch_choices(chat_id, message_id=mid)
        return

    if data == "batchcancel":
        clear_batch_capture()
        edit_msg(chat_id, mid, "Серия сообщений отменена — задачи не созданы.")
        return

    if data in ("batchone", "batchmany"):
        batch = get_batch_capture()
        messages = list(batch.get("messages", [])) if batch else []
        if not messages:
            edit_msg(chat_id, mid, "Серия пуста или устарела — задачи не созданы.")
            return
        clear_batch_capture()
        edit_msg(chat_id, mid, "Готовлю предварительный список задач…")
        try:
            if data == "batchone":
                process_batch_one(chat_id, messages)
            else:
                prepare_batch_many_confirmation(chat_id, build_batch_many_tasks(messages))
        except Exception as e:
            traceback.print_exc()
            send_msg(chat_id, f"Не удалось разобрать серию: {str(e)[:250]}\nЗадачи не созданы. Можно повторить /batch.")
        return

    if data.startswith("batchok:") or data.startswith("batchno:"):
        batch_action, pid = data.split(":", 1)
        pend = load_json(PENDING_FILE, {})
        item = pend.pop(pid, None)
        if item:
            save_json(PENDING_FILE, pend)
        if not item or item.get("kind") != "batch_create" or time.time() - item.get("ts", 0) > 86400:
            edit_msg(chat_id, mid, "Этот список задач уже обработан или устарел.")
            return
        if batch_action == "batchno":
            edit_msg(chat_id, mid, "Отменено — задачи из серии не созданы.")
            return
        created, failed = 0, 0
        for task in item.get("tasks", []):
            try:
                create_todoist_task(task)
                created += 1
            except Exception:
                failed += 1
                traceback.print_exc()
        edit_msg(chat_id, mid, f"✅ Создано задач: {created}" + (f", ошибок: {failed}. Проверьте список перед повтором." if failed else "") + ".")
        return

'''


def replace_exact(src, old, new, count=1, label=""):
    actual = src.count(old)
    if actual != count:
        raise RuntimeError(f"Блок {label or old[:50]!r}: ожидалось {count}, найдено {actual}. Файл не изменён.")
    return src.replace(old, new)


def patch_source(src):
    if MARKER in src:
        return src, False
    if PREREQUISITE not in src:
        raise RuntimeError("Сначала установите пакет 2 BOT_TASKS_PACK2. Файл не изменён.")
    src = replace_exact(src, "# BOT_TASKS_PACK2_END\n", "# BOT_TASKS_PACK2_END\n" + PACK3_CODE, label="модуль пакета 3")
    src = replace_exact(
        src,
        '''    if msg.get("document"):
''',
        '''    if msg.get("voice") or msg.get("audio"):
        try:
            handle_voice_input(chat_id, msg.get("voice") or msg.get("audio"))
        except Exception as e:
            traceback.print_exc()
            send_msg(chat_id, f"Ошибка обработки голосового: {str(e)[:200]}")
        return
    if msg.get("document"):
''', label="голосовые сообщения")
    src = replace_exact(
        src,
        '''        elif cmd == "/find":
''',
        '''        elif cmd == "/batch":
            start_batch_capture(chat_id)
        elif cmd == "/batch_done":
            show_batch_choices(chat_id)
        elif cmd == "/find":
''', label="команды серии")
    src = replace_exact(
        src,
        '''    kind = item.get("kind")
    if kind == "search":
''',
        '''    kind = item.get("kind")
    if kind == "voice_edit":
        show_voice_preview(chat_id, text)
    elif kind == "search":
''', label="исправление голоса")
    src = replace_exact(
        src,
        '''    # Быстрые русские команды без обращения к ИИ
''',
        '''    if add_batch_message(chat_id, text, msg.get("message_id")):
        return

    # Быстрые русские команды без обращения к ИИ
''', label="сбор сообщений серии")
    # Основной обработчик создания переводим на общий предпросмотр.
    src = replace_exact(
        src,
        '''            pid = uuid.uuid4().hex[:8]
            pend = load_json(PENDING_FILE, {})
            pend[pid] = {"kind": "create_task", "task": norm, "ts": time.time()}
            save_json(PENDING_FILE, pend)
            send_buttons(chat_id, format_task_preview_html(norm),
                         [[("✅ Создать задачу", f"ok:{pid}"), ("❌ Отмена", f"no:{pid}")]],
                         parse_mode="HTML")
''',
        '''            show_create_task_confirmation(chat_id, norm)
''', label="общий предпросмотр создания")
    src = replace_exact(
        src,
        '''    [("Сегодня", "menu:today"), ("Добавить задачу", "menu:add")],
    [("Найти задачу", "menu:find"), ("Закрыть задачу", "menu:done")],
    [("Комментарии", "menu:comments"), ("Свод", "menu:svod")],
''',
        '''    [("Сегодня", "menu:today"), ("Добавить задачу", "menu:add")],
    [("Серия сообщений", "menu:batch"), ("Найти задачу", "menu:find")],
    [("Закрыть задачу", "menu:done"), ("Комментарии", "menu:comments")],
    [("Свод", "menu:svod"), ("Память", "menu:memory")],
''', label="меню серии")
    src = replace_exact(
        src,
        '''            elif action == "find":
''',
        '''            elif action == "batch":
                start_batch_capture(chat_id, message_id=mid)
            elif action == "find":
''', label="меню batch")
    src = replace_exact(
        src,
        '''def cancel_all_pending(chat_id):
    input_cancelled = clear_pending_input()
    pend = load_json(PENDING_FILE, {})
    count = len(pend) + (1 if input_cancelled else 0)
''',
        '''def cancel_all_pending(chat_id):
    input_cancelled = clear_pending_input()
    batch_cancelled = clear_batch_capture()
    pend = load_json(PENDING_FILE, {})
    count = len(pend) + (1 if input_cancelled else 0) + (1 if batch_cancelled else 0)
''', label="отмена серии")
    src = replace_exact(
        src,
        '        ("find", "Поиск по всем задачам"),\n',
        '        ("find", "Поиск по всем задачам"),\n        ("batch", "Собрать серию сообщений"),\n',
        label="команда /batch в Telegram",
    )
    src = replace_exact(src, '    if data.startswith("tdet:"):\n', PACK3_CALLBACKS + '    if data.startswith("tdet:"):\n', label="callback пакета 3")
    src = replace_exact(
        src,
        '    "• /find запрос или «Найди задачу …» — поиск по названиям, проектам, меткам, описаниям и комментариям. В карточке доступны перенос, приоритет и комментарий.\\n"\n',
        '    "• /find запрос или «Найди задачу …» — поиск по названиям, проектам, меткам, описаниям и комментариям. В карточке доступны перенос, приоритет и комментарий.\\n"\n'
        '    "• Голосовое сообщение — распознаю на VPS, покажу текст и выполню только после кнопки.\\n"\n'
        '    "• /batch — собрать серию сообщений, затем подготовить одну общую или отдельные задачи; /batch_done — закончить ввод.\\n"\n',
        label="справка пакета 3",
    )
    compile(src, "app.py", "exec")
    return src, True


def patch_requirements(text):
    lines = text.splitlines()
    if "faster-whisper==1.2.1" not in lines:
        lines = [x for x in lines if not x.startswith("faster-whisper")]
        lines.append("faster-whisper==1.2.1")
    return "\n".join(lines) + "\n"


def run_compose(agent_dir):
    subprocess.run(["docker", "compose", "up", "-d", "--build"], cwd=agent_dir, check=True)


def wait_health(timeout=90):
    deadline = time.time() + timeout
    last_error = None
    while time.time() < deadline:
        try:
            with urllib.request.urlopen("http://127.0.0.1:8000/health", timeout=4) as response:
                if response.status == 200 and b'"status":"ok"' in response.read().replace(b" ", b""):
                    return
        except Exception as exc:
            last_error = exc
        time.sleep(2)
    raise RuntimeError(f"Контейнер не прошёл проверку /health: {last_error}")


def main():
    parser = argparse.ArgumentParser(description="Пакет 3: голос и серия сообщений")
    parser.add_argument("--agent-dir", default="/root/agent")
    parser.add_argument("--no-deploy", action="store_true")
    args = parser.parse_args()
    agent_dir = Path(args.agent_dir).resolve()
    app_path = agent_dir / "app.py"
    req_path = agent_dir / "requirements.txt"
    if not app_path.is_file() or not req_path.is_file():
        raise RuntimeError("Не найден app.py или requirements.txt. Ничего не изменено.")
    original = app_path.read_text(encoding="utf-8")
    original_req = req_path.read_text(encoding="utf-8")
    patched, changed = patch_source(original)
    patched_req = patch_requirements(original_req)
    if not changed and patched_req == original_req:
        print("Пакет 3 уже установлен. Повторно файлы не менял.")
        return

    backup_dir = agent_dir / "backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    app_backup = backup_dir / f"app_before_input_pack3_{stamp}.py"
    req_backup = backup_dir / f"requirements_before_input_pack3_{stamp}.txt"
    shutil.copy2(app_path, app_backup)
    shutil.copy2(req_path, req_backup)
    fd, tmp_name = tempfile.mkstemp(prefix="app_input_pack3_", suffix=".py", dir=agent_dir)
    pyc_name = tmp_name + ".pyc"
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(patched)
        shutil.copymode(app_path, tmp_name)
        py_compile.compile(tmp_name, cfile=pyc_name, doraise=True)
        os.replace(tmp_name, app_path)
        req_path.write_text(patched_req, encoding="utf-8")
    finally:
        for path in (tmp_name, pyc_name):
            if os.path.exists(path):
                os.unlink(path)
    print(f"Резервные копии: {app_backup}, {req_backup}")
    if args.no_deploy:
        print("Синтаксис проверен. Docker не запускался (--no-deploy).")
        return
    try:
        run_compose(str(agent_dir))
        wait_health()
    except Exception as exc:
        print(f"Запуск не удался: {exc}", file=sys.stderr)
        print("Возвращаю прежние app.py и requirements.txt…", file=sys.stderr)
        shutil.copy2(app_backup, app_path)
        shutil.copy2(req_backup, req_path)
        try:
            run_compose(str(agent_dir))
            wait_health(timeout=45)
        except Exception as rollback_exc:
            print(f"Перезапуск после отката не прошёл: {rollback_exc}", file=sys.stderr)
        raise
    print("Готово: пакет 3 установлен, контейнер пересобран, /health отвечает.")
    print("Первое голосовое загрузит модель распознавания; проверьте /batch и голосовое до 2 минут.")


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print(f"ОШИБКА: {error}", file=sys.stderr)
        sys.exit(1)
