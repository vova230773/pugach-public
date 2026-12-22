from datetime import date

import requests


BASE_URL = "https://russianwarship.rip/api/v2/statistics"

LOSS_LABELS = (
    ("personnel_units", "Особовий склад"),
    ("tanks", "Танки"),
    ("armoured_fighting_vehicles", "ББМ"),
    ("artillery_systems", "Артсистеми"),
    ("mlrs", "РСЗВ"),
    ("aa_warfare_systems", "ППО"),
    ("planes", "Літаки"),
    ("helicopters", "Гелікоптери"),
    ("vehicles_fuel_tanks", "Авто / цистерни"),
    ("warships_cutters", "Кораблі / катери"),
    ("cruise_missiles", "Крилаті ракети"),
    ("uav_systems", "БПЛА"),
    ("special_military_equip", "Спецтехніка"),
    ("submarines", "Підводні човни"),
)


def _parse_stat_date(stat_date):
    if isinstance(stat_date, date):
        return stat_date.isoformat()
    return str(stat_date or "").strip()


def _extract_payload(response_data):
    data = response_data.get("data", response_data)
    stats = data.get("stats") or {}
    increase = data.get("increase") or {}
    if not stats:
        return None
    return {
        "date": data.get("date") or "",
        "day": data.get("day") or "",
        "stats": stats,
        "increase": increase,
    }


def fetch_losses_for_date(stat_date):
    date_value = _parse_stat_date(stat_date)
    if not date_value:
        return None

    response = requests.get(f"{BASE_URL}/{date_value}", timeout=(5, 15))
    response.raise_for_status()
    return _extract_payload(response.json())


def formatted_loss_rows(payload):
    if not payload:
        return []

    stats = payload.get("stats") or {}
    increase = payload.get("increase") or {}
    rows = []
    for key, label in LOSS_LABELS:
        value = stats.get(key)
        if value in (None, ""):
            continue
        daily = increase.get(key)
        rows.append(
            {
                "label": label,
                "value": value,
                "increase": daily if daily not in (None, "", 0) else "",
            }
        )
    return rows
