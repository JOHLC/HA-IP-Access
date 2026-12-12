"""Constants for IP Access."""

DOMAIN = "ip_access"
EVENT_NEW_IP = "ip_access_new_ip"
SENSOR_OBJECT_ID = "last_successful_authentication"

CONF_NOTIFY = "enable_notification"
CONF_EXCLUDE = "exclude"
CONF_EXCLUDE_CLIENTS = "exclude_clients"
CONF_PROVIDER = "provider"
CONF_GEOLOCATION = "enable_geolocation"
CONF_RETENTION = "retention_days"
CONF_TRACKED_USERS = "tracked_users"

DEFAULT_PROVIDER = "ipapi"
DEFAULT_RETENTION = 90
LEGACY_STORAGE_KEY = "authenticated"
LEGACY_OUTFILE = ".ip_authenticated.yaml"
