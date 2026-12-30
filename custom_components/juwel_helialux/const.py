# Define constants for the integration
DOMAIN = "juwel_helialux"

# Configuration keys
CONF_TANK_HOST = "tank_host"
CONF_TANK_NAME = "tank_name"
CONF_TANK_PROTOCOL = "tank_protocol"
CONF_UPDATE_INTERVAL = "update_interval"            # legacy, in minutes, unused
CONF_UPDATE_INTERVAL_SECONDS = "update_interval_seconds"

# The lamp reports no on/off state, only channel brightness, so the poll has to
# be frequent enough to notice the light being switched. 15s is what every
# install has been running since 785da59.
DEFAULT_UPDATE_INTERVAL_SECONDS = 15
MIN_UPDATE_INTERVAL_SECONDS = 10
MAX_UPDATE_INTERVAL_SECONDS = 3600