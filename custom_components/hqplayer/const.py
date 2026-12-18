"""Constants for the HQPlayer integration."""

from homeassistant.const import Platform

DOMAIN = "hqplayer"

DEFAULT_PORT = 4321
DEFAULT_METER_PORT_OFFSET = 1
DEFAULT_WEB_PORT = 8088
DEFAULT_HQPTUNER_PORT = 8092
DEFAULT_TIMEOUT = 5.0  # seconds

CONF_ALLOWED_FILTERS = "allowed_filters"
CONF_ALLOWED_SHAPERS = "allowed_shapers"
CONF_WEB_PORT = "web_port"
CONF_WEB_USERNAME = "web_username"
CONF_WEB_PASSWORD = "web_password"
CONF_HQPTUNER_URL = "hqptuner_url"
CONF_HQPTUNER_PORT = "hqptuner_port"
CONF_HQPTUNER_USERNAME = "hqptuner_username"
CONF_HQPTUNER_PASSWORD = "hqptuner_password"

DEFAULT_CONFIG_PROFILE = "[default]"

PLATFORMS: list[Platform] = [
    Platform.SELECT,
    Platform.NUMBER,
    Platform.SENSOR,
    Platform.BUTTON,
]

# Volume limits (dB)
MIN_VOLUME_DB = -60.0
MAX_VOLUME_DB = 0.0
VOLUME_STEP_DB = 0.5
