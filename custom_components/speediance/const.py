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

MOBILE_DEVICES = (
    '{"brand":"google","device":"emulator64","deviceType":"sdk_gphone64",'
    '"os":"","os_version":"31","manufacturer":"Google"}'
)
