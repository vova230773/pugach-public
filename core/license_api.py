import requests


LICENSE_API_BASE_URL = "https://example.invalid/licenses"


def normalize_license_auth_code(auth_code):
    return str(auth_code or "").strip().lower()


def license_auth_code_matches(guid, auth_code):
    normalized_guid = str(guid or "").lower()
    normalized_auth_code = normalize_license_auth_code(auth_code)
    return bool(normalized_auth_code and normalized_auth_code in normalized_guid)


def fetch_license_by_okpo(okpo):
    okpo = str(okpo or "").strip()
    if not okpo:
        return None
    response = requests.get(f"{LICENSE_API_BASE_URL}/okpo/{okpo}", timeout=10)
    if response.status_code == 404:
        return None
    response.raise_for_status()
    return response.json()


def fetch_license_by_auth_code(auth_code):
    auth_code = normalize_license_auth_code(auth_code)
    if not auth_code:
        return None
    response = requests.get(f"{LICENSE_API_BASE_URL}/auth/{auth_code}", timeout=10)
    if response.status_code == 404:
        return None
    response.raise_for_status()
    return response.json()
