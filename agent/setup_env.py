import os
import secrets
import getpass

print("\n=== Настройка ключей бота ===")
print("Вставляйте каждый ключ и нажимайте Enter.")
print("Символы при вставке НЕ отображаются на экране — это защита, просто вставьте и нажмите Enter.\n")

fields = [
    ("TELEGRAM_BOT_TOKEN", "1) Токен Telegram-бота (от @BotFather)"),
    ("TELEGRAM_OWNER_ID", "2) Ваш числовой ID в Telegram (от @userinfobot, только цифры)"),
    ("TODOIST_API_TOKEN", "3) API-токен Todoist"),
    ("MOONSHOT_API_KEY", "4) Ключ Kimi API (sk-...; если его пока нет — просто нажмите Enter)"),
]

vals = {}
for key, label in fields:
    while True:
        v = getpass.getpass(label + ": ").strip()
        if key == "TELEGRAM_OWNER_ID" and (not v.isdigit()):
            print("  ID должен состоять только из цифр. Попробуйте ещё раз.")
            continue
        if key != "MOONSHOT_API_KEY" and not v:
            print("  Значение не должно быть пустым. Попробуйте ещё раз.")
            continue
        vals[key] = v
        break

vals["AGENT_KEY"] = secrets.token_hex(24)

lines = [f"{k}={v}" for k, v in vals.items()]
env_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")
with open(env_path, "w", encoding="utf-8") as f:
    f.write("\n".join(lines) + "\n")
os.chmod(env_path, 0o600)
print("\nКлючи записаны в .env (права доступа — только для root).")
