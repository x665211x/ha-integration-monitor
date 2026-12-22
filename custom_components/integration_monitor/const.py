"""集成状态监测 (Integration Monitor) 常量定义。"""

DOMAIN = "integration_monitor"
NAME = "集成状态监测"
VERSION = "1.3.0"

CONF_WEBHOOK = "webhook"
CONF_MSGTYPE = "msgtype"
CONF_MAX_RETRIES = "max_retries"
CONF_RETRY_INTERVAL = "retry_interval"
CONF_SCAN_INTERVAL = "scan_interval"
CONF_NOTIFY_RECOVERY = "notify_recovery"
CONF_MONITOR_NEVER_LOADED = "monitor_never_loaded"
CONF_EXCLUDE_DOMAINS = "exclude_domains"
CONF_STARTUP_DELAY = "startup_delay"

# 新增：集成 / 应用（附加组件）两个监测维度的总开关
CONF_MONITOR_ENTRIES = "monitor_entries"
CONF_MONITOR_ADDONS = "monitor_addons"
# 用户在选择界面中取消勾选的对象（白名单默认全选，未出现过的新装对象自动纳入）
CONF_EXCLUDED_ENTRIES = "excluded_entries"
CONF_EXCLUDED_ADDONS = "excluded_addons"
# 配置流选择界面临时使用的字段名（不落库，提交后换算成 excluded_*）
CONF_SELECTED_ENTRIES = "selected_entries"
CONF_SELECTED_ADDONS = "selected_addons"

DEFAULT_WEBHOOK = ""
DEFAULT_MSGTYPE = "text"
DEFAULT_MAX_RETRIES = 3
DEFAULT_RETRY_INTERVAL = 60
DEFAULT_SCAN_INTERVAL = 60
DEFAULT_NOTIFY_RECOVERY = True
DEFAULT_MONITOR_NEVER_LOADED = False
DEFAULT_EXCLUDE_DOMAINS = "integration_monitor"
DEFAULT_MONITOR_ENTRIES = True
DEFAULT_MONITOR_ADDONS = True
DEFAULT_STARTUP_DELAY = 60
DEFAULT_EXCLUDED_ENTRIES: list[str] = []
DEFAULT_EXCLUDED_ADDONS: list[str] = []

# 明确表示“加载失败”的配置条目状态
FAILURE_STATES = ("setup_error", "setup_retry", "migration_error", "failed_unload")
# 附加组件进行中、不判定为故障的状态
ADDON_BUSY_STATES = ("installing", "uninstalling", "starting", "stopping")

PLATFORMS = ["sensor", "binary_sensor"]

SERVICE_CHECK_NOW = "check_now"
SERVICE_RELOAD_FAILED = "reload_failed"
SERVICE_TEST_NOTIFICATION = "test_notification"
SERVICE_RESET = "reset"

ATTR_FAILED = "failed_integrations"
ATTR_TOTAL = "monitored_count"
ATTR_LAST_CHECK = "last_check"

KIND_ENTRY = "entry"
KIND_ADDON = "addon"

SIGNAL_UPDATE = f"{DOMAIN}_update"
