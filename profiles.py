"""Профиль менеджера. Хранится закреплённым сообщением в личном чате пользователя с ботом.

Так профиль переживает перезапуск бота (а бот на GitHub Actions перезапускается каждые ~6 часов),
не требует базы данных и не попадает в публичный репозиторий.
"""

from __future__ import annotations

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError

HEADER = "👤 Профиль менеджера"
FOOTER = "Эти данные подставляются в КП. Изменить — в меню «👤 Мой профиль»."
FIELDS = [("name", "ФИО"), ("phone", "Телефон"), ("telegram", "Telegram"), ("showroom", "Шоу-рум")]
DEFAULT_SHOWROOM = "Флагманский шоу-рум Creatica · г. Москва, Ленинградский проспект, д. 23"

# Шоу-румы Creatica (названия — как в отчётах компании)
SHOWROOMS = ["Ленинградский проспект, 23", "Румянцево", "Румер", "Мебель сити", "B2B"]
_ALIASES = [("ленинград", "Ленинградский проспект, 23"), ("новодевич", "Ленинградский проспект, 23"), ("румянц", "Румянцево"), ("румер", "Румер"),
            ("мебель сити", "Мебель сити"), ("мебель-сити", "Мебель сити"), ("b2b", "B2B"), ("б2б", "B2B")]


def norm_showroom(text: str) -> str:
    """Приводит написанное как попало («ТЦ Румер», «Ленинградский проспект») к каноническому названию."""
    low = (text or "").lower()
    for key, name in _ALIASES:
        if key in low:
            return name
    return (text or "").strip()


def footer_text(value: str) -> str:
    """Как шоу-рум подписывается в подвале КП."""
    name = norm_showroom(value)
    if name == "Ленинградский проспект, 23":
        return DEFAULT_SHOWROOM
    return f"Creatica · {name}" if name else DEFAULT_SHOWROOM

_cache: dict[int, dict | None] = {}


def render(profile: dict) -> str:
    profile = dict(profile)
    profile["showroom"] = norm_showroom(profile.get("showroom", ""))
    lines = [HEADER] + [f"{label}: {profile.get(key) or '—'}" for key, label in FIELDS]
    return "\n".join(lines) + "\n\n" + FOOTER


def parse(text: str) -> dict | None:
    if not text or not text.startswith(HEADER):
        return None
    labels = {label: key for key, label in FIELDS}
    profile: dict = {}
    for line in text.splitlines()[1:]:
        label, sep, value = line.partition(": ")
        if sep and label in labels:
            value = value.strip()
            profile[labels[label]] = "" if value == "—" else value
    if profile.get("showroom"):
        profile["showroom"] = norm_showroom(profile["showroom"])
    return profile if profile.get("name") else None


# Резервная копия профилей (без msg_id): хранится в служебном журнале админ-бота (analytics).
# Нужна, если закреп потерялся: пользователь закрепил другое сообщение, открепил, очистил историю.
BACKUP: dict[str, dict] = {}
on_backup_change = None  # analytics подставляет сюда функцию сохранения журнала


def _backup(uid: int, profile: dict) -> None:
    clean = {k: profile.get(k) or "" for k, _ in FIELDS}
    if BACKUP.get(str(uid)) != clean:
        BACKUP[str(uid)] = clean
        if on_backup_change:
            on_backup_change()


def get(uid: int) -> dict | None:
    """Профиль из памяти (после load)."""
    return _cache.get(uid)


# --- ввод-вывод (отдельно, чтобы подменять в тестах) --------------------------------


async def _read(bot: Bot, uid: int) -> tuple[str, int] | None:
    chat = await bot.get_chat(uid)
    pinned = getattr(chat, "pinned_message", None)
    if pinned is not None and getattr(pinned, "text", None):
        return pinned.text, pinned.message_id
    return None


async def _write(bot: Bot, uid: int, text: str, message_id: int | None) -> int:
    if message_id:
        try:
            await bot.edit_message_text(text, chat_id=uid, message_id=message_id, parse_mode=None)
            return message_id
        except TelegramAPIError:
            pass  # сообщение удалено или не изменилось — создадим заново
    sent = await bot.send_message(uid, text, parse_mode=None)
    try:
        await bot.pin_chat_message(uid, sent.message_id, disable_notification=True)
    except TelegramAPIError:
        pass
    return sent.message_id


# --- API -----------------------------------------------------------------------------


async def load(bot: Bot, uid: int) -> dict | None:
    if uid in _cache:
        return _cache[uid]
    saved = BACKUP.get(str(uid))
    if saved:
        saved = dict(saved)
        saved["showroom"] = norm_showroom(saved.get("showroom", ""))
    try:
        found = await _read(bot, uid)
    except TelegramAPIError:
        # временная ошибка Telegram — не выкидываем человека на регистрацию (и не запоминаем)
        return dict(saved) if saved else {"_temp": True}
    profile = None
    if found:
        profile = parse(found[0])
        if profile:
            profile["msg_id"] = found[1]
            _backup(uid, profile)
    if profile is None and saved and saved.get("name"):
        profile = dict(saved)  # закреп потерялся — берём из резервной копии
    _cache[uid] = profile
    return profile


async def save(bot: Bot, uid: int, profile: dict) -> dict:
    old = _cache.get(uid) or {}
    profile = {k: (profile.get(k) or "") for k, _ in FIELDS}
    profile["showroom"] = norm_showroom(profile.get("showroom", ""))
    _backup(uid, profile)
    profile["msg_id"] = await _write(bot, uid, render(profile), old.get("msg_id"))
    _cache[uid] = profile
    return profile
