"""Текущий адрес и совместимость со старыми приватными данными."""

ADDRESS = "г. Москва, Ленинградский проспект, д. 23"


def current_addresses(value):
    """Заменяет прежний адрес, сохраняя остальные реквизиты."""
    if isinstance(value, str):
        return ADDRESS if "новодевич" in value.lower() else value
    if isinstance(value, dict):
        return {key: current_addresses(item) for key, item in value.items()}
    if isinstance(value, list):
        return [current_addresses(item) for item in value]
    if isinstance(value, tuple):
        return tuple(current_addresses(item) for item in value)
    return value
