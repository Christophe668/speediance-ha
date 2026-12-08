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

UNIT_KG = "kg"
UNIT_LB = "lb"
UNITS = (UNIT_KG, UNIT_LB)

REGIONS = (REGION_AUTO, REGION_EU, REGION_GLOBAL)

DEFAULT_APP_TYPE = "NANO"
DEFAULT_UNIT = UNIT_KG
DEFAULT_SCAN_MINUTES = 15
MIN_SCAN_MINUTES = 5

# trainingPartId2 -> muscle group name. Mapping not yet known; unknown ids are
# reported as their id.
MUSCLE_GROUPS: dict[int, str] = {}
