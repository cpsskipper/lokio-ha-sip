"""Opt-in standard Companion App notifications, independent of native VoIP."""

import re
from urllib.parse import unquote, urlsplit

PUSH_ENABLED = "push_enabled"
PUSH_SERVICE = "push_notify_service"
PUSH_PAGE = "push_answer_page"
DEFAULT_PAGE = "/lovelace"
_SERVICE = re.compile(r"notify\.mobile_app_[a-z0-9_]+\Z")


def valid_service(value):
    return isinstance(value, str) and bool(_SERVICE.fullmatch(value))


def valid_page(value):
    """Only allow navigation inside the current HA instance."""
    if not isinstance(value, str) or not value.startswith("/") or len(value) > 1024:
        return False
    decoded = unquote(value)
    if decoded.startswith("//") or "\\" in decoded or any(ord(c) < 32 or ord(c) == 127 for c in decoded):
        return False
    try:
        split = urlsplit(decoded)
        return not split.scheme and not split.netloc
    except ValueError:
        return False


def notify_services(hass):
    return sorted("notify." + service for service in hass.services.async_services().get("notify", {})
                  if valid_service("notify." + service))


def push_config(data):
    service, page = data.get(PUSH_SERVICE), data.get(PUSH_PAGE, DEFAULT_PAGE)
    if data.get(PUSH_ENABLED) is True and valid_service(service) and valid_page(page):
        return service, page
    return None


def service_available(hass, config):
    return bool(config and hass.services.has_service("notify", config[0].split(".", 1)[1]))
