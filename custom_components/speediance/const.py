"""Constants for the Speediance integration."""

from __future__ import annotations

DOMAIN = "speediance"

REGION_AUTO = "Auto"
REGION_EU = "EU"
REGION_GLOBAL = "Global"

BASE_URLS = {
    REGION_GLOBAL: "https://api2.speediance.com/api",
    REGION_EU: "https://euapi.speediance.com/api",
}

# Only device slots that do not displace a real device session. SOFTWARE and
# HARDWARE are deliberately excluded: using them would log the user out of the
# phone app / machine.
APP_TYPES = ("NANO", "BIKE")

CODE_OK = 0
CODE_SESSION_TAKEN = 90
CODE_EXPIRED = 91
CODE_BAD_CREDENTIALS = 1  # byPass: wrong email/password

MOBILE_DEVICES = (
    '{"brand":"google","device":"emulator64","deviceType":"sdk_gphone64",'
    '"os":"","os_version":"31","manufacturer":"Google"}'
)

CONF_REGION = "region"
CONF_UNIT = "unit"
CONF_APP_TYPE = "app_type"
CONF_SCAN_MINUTES = "scan_minutes"
CONF_OPENGYM_URL = "opengym_url"
CONF_OPENGYM_TOKEN = "opengym_token"

UNIT_KG = "kg"
UNIT_LB = "lb"
UNITS = (UNIT_KG, UNIT_LB)

REGIONS = (REGION_AUTO, REGION_EU, REGION_GLOBAL)

DEFAULT_APP_TYPE = "NANO"
DEFAULT_UNIT = UNIT_KG
DEFAULT_SCAN_MINUTES = 15
MIN_SCAN_MINUTES = 5

# trainingPartId2 -> muscle group key (translated in strings.json). Ids from
# the Speediance exercise library, as also used by
# github.com/labatt/speediance-smartgym-workout-manager. Unmapped ids are
# reported by their number.
MUSCLE_GROUPS: dict[int, str] = {
    11: "chest",
    12: "shoulders",
    13: "back",
    14: "glutes",
    15: "legs",
    16: "arms",
    17: "core",
    18: "full_body",
}
MUSCLE_OTHER = "other"
