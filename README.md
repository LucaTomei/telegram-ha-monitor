# 🤖 Multi-Server Service Monitor Bot

<div align="center">

**Enterprise-grade monitoring bot with high availability, multi-user support, and GitHub Gist logging**

[![Python](https://img.shields.io/badge/Python-3.10+-blue.svg)](https://www.python.org/downloads/)
[![Telegram Bot API](https://img.shields.io/badge/Telegram%20Bot%20API-Latest-blue.svg)](https://core.telegram.org/bots/api)
[![License](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)

[Features](#-features) • [Architecture](#-architecture) • [Installation](#-installation) • [Configuration](#-configuration) • [Usage](#-usage) • [API Reference](#-api-reference)

</div>

---

## 📋 Overview

A production-ready Telegram bot designed for **multi-server High Availability environments** with comprehensive monitoring capabilities. Monitor services, websites, REST APIs, and control smart switches - all from Telegram with enterprise-grade reliability.

### 🎯 Key Highlights

- **🔄 High Availability**: Multiple bot instances with automatic leader election and failover
- **👥 Multi-User**: Role-based access control (Admin/User) with permission management
- **📊 GitHub Gist Logging**: Automatic log upload with CSV format for easy analysis
- **🔌 Smart Switch Control**: Tuya integration for automated service recovery
- **🔐 Encrypted Storage**: SQLite with optional encryption for sensitive data
- **🌐 Network Share Support**: Distributed state management across servers

---

## ✨ Features

### 🖥️ Service Monitoring

Monitor any network service with multiple protocols:

- **HTTP/HTTPS** - Web applications with TLS auto-detection
- **TCP** - Custom services on any port
- **PING** - Network connectivity checks
- **Configurable thresholds** - Stability checks before status changes
- **Auto-restart** - Trigger Tuya smart switch on failures
- **Conditional reboots** - Reboot only when multiple services are down

### 🌐 Website Monitoring

Track website content changes with:

- **Full page monitoring** - Detect any change
- **CSS Selector targeting** - Monitor specific elements
- **Change notifications** - Get alerted on content updates
- **Hash-based comparison** - Efficient change detection

### 🔌 REST API Monitoring

Monitor REST endpoints with advanced features:

- **All HTTP methods** - GET, POST, PUT, PATCH, DELETE
- **Custom headers & body** - Full request customization
- **Expected status codes** - Define success criteria
- **Response change detection** - Monitor entire response or specific JSON keys
- **Nested key monitoring** - Track `data.temperature` type paths
- **Response time tracking** - Performance monitoring

### 👥 Multi-User Management

Enterprise access control:

- **Role-based permissions** - Admin vs User capabilities
- **Approval workflow** - New user access requests
- **Resource quotas** - Per-user limits (configurable)
- **User isolation** - Each user manages their own resources
- **Audit trail** - All actions logged

### 🔄 High Availability

Built for production environments:

- **Leader election** - Automatic failover between servers
- **Heartbeat monitoring** - Detect dead instances
- **Distributed locks** - Prevent split-brain scenarios
- **Network share sync** - Shared state across cluster
- **Graceful failover** - Zero downtime during leadership changes
- **Manual override** - Admin-controlled leadership switching

### 📋 GitHub Gist Logging

Professional logging infrastructure:

- **Automatic uploads** - Configurable intervals (1min - 1hr)
- **CSV format** - Easy analysis with Excel/scripts
- **Daily rotation** - New file per day
- **Configurable retention** - Auto-delete old logs (1-90 days)
- **Log levels** - DEBUG, INFO, WARNING, ERROR, CRITICAL
- **Multi-server support** - Separate logs per instance
- **Three log types**:
  - `monitor_log_YYYYMMDD.csv` - System logs
  - `reboot_history.csv` - Tuya reboot events
  - `monitor_state.csv` - Current monitoring state

### 🔐 Security Features

- **Encrypted database** - AES encryption for sensitive data
- **Key management** - Import/export encryption keys
- **Access control** - User authorization required
- **Rate limiting** - Prevent abuse
- **Input validation** - SQL injection protection
- **Secure callbacks** - Cache for long data to prevent tampering

### 📊 Monitoring Dashboard

Rich Telegram interface:

- **Service status** - Real-time health overview
- **Uptime tracking** - Historical availability
- **Performance metrics** - System resource usage
- **Cluster view** - All server instances
- **Interactive controls** - Enable/disable monitoring
- **Quick actions** - Manual checks, reboots

---

## 🏗️ Architecture

### High Availability Design

```
┌─────────────────────────────────────────────────────┐
│                   Network Share                     │
│         (SQLite DB + Encryption Key + Logs)        │
└─────────────────┬───────────────────────────────────┘
                  │
        ┌─────────┴─────────┐
        │                   │
┌───────▼──────┐    ┌──────▼────────┐
│  Server 1    │    │   Server 2    │
│  (LEADER)    │    │  (STANDBY)    │
├──────────────┤    ├───────────────┤
│ ✅ Polling   │    │ 💤 Monitoring │
│ ✅ Checks    │    │ 💤 Heartbeat  │
│ ✅ Notif.    │    │ ⏰ Ready      │
└──────────────┘    └───────────────┘
        │
        ├─── Telegram API
        ├─── Tuya Smart Switch
        └─── GitHub Gist API
```

### Component Overview

- **HAManager**: Handles leader election and failover
- **MonitoringLoop**: Executes service/website/API checks
- **ServiceMonitor**: Manages configuration and state
- **SharedStorage**: Distributed SQLite with encryption
- **GistLogger**: Log aggregation and upload
- **TuyaController**: Smart switch integration
- **Watchdog**: Self-healing and crash recovery

---

## 🚀 Installation

### Prerequisites

- **Python 3.10+**
- **Windows/Linux** (tested on Windows Server 2019, Ubuntu 22.04)
- **Network share** (optional, for HA mode)
- **Telegram Bot Token** ([Get from @BotFather](https://t.me/botfather))
- **Tuya Device** (optional, for auto-reboot)
- **GitHub Token** (optional, for Gist logging)

### Step 1: Clone Repository

```bash
git clone https://github.com/yourusername/multi-server-monitor-bot.git
cd multi-server-monitor-bot
```

### Step 2: Install Dependencies

```bash
pip install -r requirements.txt
```

### Step 3: Configuration

Create/edit configuration in `main.py`:

```python
# Telegram Configuration
TELEGRAM_BOT_TOKEN = "YOUR_BOT_TOKEN"
CHAT_ID = "YOUR_ADMIN_USER_ID"  # Get from @userinfobot

# Network Share (for HA)
NETWORK_SHARE_PATH = r"\\server\share\monitoring"  # Windows
# NETWORK_SHARE_PATH = "/mnt/share/monitoring"     # Linux

# Tuya Smart Switch (optional)
TUYA_DEVICE_ID = 'your_device_id'
TUYA_ADDRESS = 'your_device_ip'
TUYA_LOCAL_KEY = 'your_local_key'
TUYA_SWITCH_NUMBER = 4  # Switch number to control

# GitHub Gist (optional)
GIST_ID = "your_gist_id"
GIST_TOKEN = "ghp_your_github_token"
GIST_ENABLED = True
```

### Step 4: Run

**Single Server Mode:**
```bash
python main.py
```

**Multi-Server HA Mode:**

On Server 1:
```bash
python main.py
```

On Server 2:
```bash
python main.py
```

The bot automatically elects a leader and handles failover.

---

## ⚙️ Configuration

### Default Settings

```python
DEFAULT_SETTINGS = {
    'auto_reboot_enabled': True,
    'failures_before_reboot': 5,
    'reboot_delay': 30,
    'check_interval': 30,              # Service check interval (seconds)
    'website_check_interval': 300,     # Website check interval (seconds)
    'rest_api_check_interval': 300,    # REST API check interval (seconds)
    'service_timeout': 20,              # Service check timeout (seconds)
    'notification_cooldown': 300,       # Notification cooldown (seconds)
    'status_stability_checks': 4,       # Checks before status change
    'max_services_user': 10,            # Max services per user
    'max_websites_user': 5,             # Max websites per user
    'max_rest_apis_user': 5,            # Max REST APIs per user
    'rate_limit_per_minute': 20,        # Max messages per user/minute
    'gist_upload_interval': 300,        # Gist upload interval (seconds)
    'gist_retention_days': 7,           # Keep logs for N days
    'gist_log_level': 'INFO',           # Minimum log level for Gist
}
```

### High Availability Settings

```python
HEARTBEAT_INTERVAL = 10      # Heartbeat frequency (seconds)
FAILOVER_TIMEOUT = 60        # Time before failover (seconds)
HEALTH_CHECK_INTERVAL = 120  # Health check frequency (seconds)
```

All settings can be changed at runtime via `/config` command.

---

## 📱 Usage

### Initial Setup

1. **Start bot**: `/start`
2. **Request access**: (if not admin)
3. **Admin approves**: New users via `/pending`
4. **Open menu**: `/menu`

### Adding Services

**Method 1: Quick Add (Presets)**
```
/menu → 📊 My Services → ➕ Add Service → Select Protocol
→ Enter: name|host|port
```

**Method 2: Manual Configuration**
```
Service Details:
- Name: My Web App
- Host: myapp.example.com
- Port: 443
- Protocol: HTTPS
- Auto-restart: ✅ (if admin)
```

### Service Protocols

#### HTTP/HTTPS
- Monitors web applications
- Checks HTTP status codes
- Auto-detects TLS version
- Example: `webapp|example.com|443`

#### TCP
- Monitors any TCP service
- Tests port connectivity
- Example: `database|db.example.com|5432`

#### PING
- Network connectivity check
- ICMP echo requests
- Example: `router|192.168.1.1` (no port needed)

### Adding Websites

```
/menu → 🌐 My Websites → ➕ Add Website
→ Enter URL: https://example.com
→ Enter Name: Example Site
→ Monitor: Full page OR CSS selector
```

**CSS Selector Examples:**
- `.content` - Monitor content div
- `#price` - Monitor price element
- `article h1` - Monitor article titles

### Adding REST APIs

```
/menu → 🔌 My REST APIs → ➕ Add API
→ Enter URL: https://api.example.com/status
→ Enter Name: Status API
→ Select Method: GET/POST/PUT/DELETE/PATCH
→ Headers: (optional) Key: Value
→ Body: (optional) {"key": "value"}
→ Monitor Key: (optional) status OR data.temperature
```

**Monitor Key Examples:**
- `status` - Monitor root key
- `data.temperature` - Monitor nested key
- Skip - Monitor entire response (includes timestamps)

### Conditional Reboots

Configure services to reboot only when multiple dependencies are down:

```
Service Details → ⚙️ Reboot Conditions
→ Select Mode: Single OR Multiple (AND)
→ If Multiple: Select dependent services
```

**Example:** Reboot server only when BOTH database AND cache are down.

### Admin Commands

```
/menu              - Main menu
/status            - Server cluster status
/metrics           - System metrics
/healthcheck       - Health check
/config            - System configuration
/logs              - GitHub Gist logs
/encryption        - Encryption key management
/pending           - Approve/reject users
/sync              - Force config reload
/export            - Export user data (GDPR)
/switch_leader     - Manual failover
/watchdog          - Watchdog status
```

### User Commands

```
/start             - Request access
/menu              - Open menu
/myid              - Show your user ID
/cancel            - Cancel current operation
/help              - Help guide
```

---

## 📊 API Reference

### Service Monitor Singleton

```python
from service_monitor_singleton import service_monitor

# Get all services
services = service_monitor.get_services()

# Add service
service_id = service_monitor.add_service(
    name="My Service",
    host="example.com",
    service_type="https",
    port=443,
    owner_id=123456789,
    auto_restart=True
)

# Check service
is_up = await service_monitor.check_service(service_id)

# Update service
service_monitor.update_service(service_id, {'enabled': False})

# Delete service
service_monitor.delete_service(service_id)
```

### Website Monitor

```python
# Add website
website_id = service_monitor.add_website(
    url="https://example.com",
    name="Example Site",
    owner_id=123456789,
    selector=".content"  # Optional CSS selector
)

# Check website
content_hash = await service_monitor.check_website(website_id)
```

### REST API Monitor

```python
# Add REST API
api_id = service_monitor.add_rest_api(
    url="https://api.example.com/status",
    name="Status API",
    owner_id=123456789,
    method="GET",
    headers={"Authorization": "Bearer token"},
    body={"key": "value"},
    expected_status_codes=[200, 201],
    monitor_key="data.temperature"  # Optional nested key
)

# Check REST API
result = await rest_api_monitor.check_rest_api(api_id)
comparison = rest_api_monitor.compare_responses(api_id, result)
```

### High Availability Manager

```python
from main import ha_manager

# Get cluster status
cluster = ha_manager.get_cluster_status()

# Force leadership change
result = ha_manager.force_leadership_change(target_server_id="SERVER2")

# Check if leader
if ha_manager.is_leader:
    # Execute leader-only tasks
    pass
```

### Shared Storage

```python
from main import storage

# Save data
storage.save_pickle("my_data", {"key": "value"})

# Load data
data = storage.load_pickle("my_data", default={})

# Acquire distributed lock
if storage.acquire_lock("my_operation", timeout=10):
    try:
        # Critical section
        pass
    finally:
        storage.release_lock("my_operation")
```

### Gist Logger

```python
from main import gist_logger

# Get stats
stats = gist_logger.get_stats()

# Change upload interval (60-3600 seconds)
gist_logger.set_upload_interval(600)  # 10 minutes

# Change retention (1-90 days)
gist_logger.set_retention_days(14)

# Change log level
gist_logger.set_log_level('DEBUG')  # DEBUG, INFO, WARNING, ERROR, CRITICAL

# Force upload now
await gist_logger._upload_to_gist()
```

---

## 📂 File Structure

```
multi-server-monitor-bot/
├── main.py                      # Main bot logic & HA manager
├── callback_handlers.py         # Telegram callback handlers
├── service_monitor_singleton.py # Service monitor singleton
├── utils.py                     # Utility functions
├── watchdog.py                  # Self-healing watchdog
├── requirements.txt             # Python dependencies
├── README.md                    # This file
│
├── monitor_bot_SERVER1.log      # Local logs (per server)
├── monitor_errors_SERVER1.log   # Error logs (per server)
├── monitor_config.pkl           # Configuration (encrypted)
├── users.pkl                    # User database (encrypted)
├── encryption.key               # Encryption key (secure!)
│
└── Network Share (\\server\share\monitoring)
    ├── monitor_data.db          # Shared SQLite database
    ├── encryption.key           # Shared encryption key
    └── Logging/            # Log directory
```

---

## 🔧 Troubleshooting

### Bot not responding

1. Check if bot is leader: `/status`
2. Check logs: `monitor_bot_SERVERNAME.log`
3. Verify network share is accessible
4. Restart bot: `Ctrl+C` then `python main.py`

### Database locked errors

- **Cause**: Multiple servers accessing DB simultaneously
- **Fix**: Already handled via circuit breaker
- **Manual fix**: Delete `monitor_data.db` (data loss!)

### Encryption errors

- **Cause**: Key mismatch between servers
- **Fix**: Export key from working server, import on others
- **Command**: `/encryption` → Export/Import

### Leadership issues

- **Cause**: Network delays or crashed instances
- **Fix**: Use `/switch_leader` to force change
- **Or**: Wait for automatic failover (60 seconds)

### Telegram rate limits

- **Cause**: Too many notifications
- **Fix**: Increase `notification_cooldown` in `/config`
- **Or**: Reduce `rate_limit_per_minute`

### Gist upload failures

- **Cause**: Invalid token or network issues
- **Fix**: 
  1. Check token permissions (gist scope)
  2. Verify GIST_ID is correct
  3. Check logs: `monitor_errors_SERVERNAME.log`

---

## 🔒 Security Considerations

### Encryption Key

⚠️ **CRITICAL**: Store `encryption.key` securely!

- Used for database encryption
- Required for all servers in cluster
- Loss = permanent data loss

**Backup procedure:**
```
/encryption → 📤 Export Key → Save file securely
```

### Network Share Permissions

- Read/Write access required for bot user
- Shared between all server instances
- Contains sensitive data (encryption key, database)

### Telegram Bot Token

- Never commit to Git
- Use environment variables in production:
  ```python
  TELEGRAM_BOT_TOKEN = os.getenv('BOT_TOKEN')
  ```

### User Access Control

- Admin approval required for new users
- Configurable resource quotas
- Rate limiting prevents abuse

---

## 🤝 Contributing

Contributions welcome! Please:

1. Fork the repository
2. Create feature branch (`git checkout -b feature/AmazingFeature`)
3. Commit changes (`git commit -m 'Add AmazingFeature'`)
4. Push to branch (`git push origin feature/AmazingFeature`)
5. Open Pull Request

---

## 📄 License

This project is licensed under the MIT License - see the [LICENSE](LICENSE) file for details.

---

## 🙏 Acknowledgments

- [python-telegram-bot](https://github.com/python-telegram-bot/python-telegram-bot) - Telegram Bot API wrapper
- [tinytuya](https://github.com/jasonacox/tinytuya) - Tuya smart device control
- [aiohttp](https://github.com/aio-libs/aiohttp) - Async HTTP client
- [BeautifulSoup](https://www.crummy.com/software/BeautifulSoup/) - HTML parsing
- [cryptography](https://github.com/pyca/cryptography) - Encryption library

---

## 📞 Support

- **Issues**: [GitHub Issues](https://github.com/yourusername/multi-server-monitor-bot/issues)
- **Documentation**: [Wiki](https://github.com/yourusername/multi-server-monitor-bot/wiki)
- **Telegram**: [@yourusername](https://t.me/yourusername)

---

<div align="center">

**⭐ Star this repo if you find it useful!**

Made with ❤️ by Luca Tomei for the DevOps community

</div>