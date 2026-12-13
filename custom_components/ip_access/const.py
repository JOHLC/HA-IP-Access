"""Constants for IP Access."""

DOMAIN = "ip_access"
EVENT_NEW_IP = "ip_access_new_ip"
EVENT_DIAGNOSTIC = "ip_access_diagnostic"
SENSOR_OBJECT_ID = "last_successful_authentication"

OBSERVATIONS_KEY = f"{DOMAIN}.observations"
CONF_IMPORT_HISTORY = "import_history"
CONF_NOTIFY = "enable_notification"
CONF_EXCLUDE = "exclude"
CONF_EXCLUDE_CLIENTS = "exclude_clients"
CONF_PROVIDER = "provider"
CONF_EVENT_LOOKUPS = "event_lookups"
CONF_GEOLOCATION = "enable_geolocation"
CONF_RETENTION = "retention_days"
CONF_TRACKED_USERS = "tracked_users"
CONF_TRACKED_CLIENTS = "tracked_clients"
CONF_ACCOUNT_DIAGNOSTICS = "account_diagnostics"

DEFAULT_PROVIDER = "ipapi"
DEFAULT_RETENTION = 90
LEGACY_STORAGE_KEY = "authenticated"
LEGACY_OUTFILE = ".ip_authenticated.yaml"
