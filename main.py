import ssl
import sys
import io
import os
import asyncio
import warnings
import socket
import pickle
import hashlib
import logging
from logging.handlers import RotatingFileHandler
from datetime import datetime, timedelta
from pathlib import Path
from typing import Dict, List, Optional, Any
import time
import threading
from functools import wraps
import signal
import re
import urllib.parse
import ipaddress
import csv

try:
    import psutil
    PSUTIL_AVAILABLE = True
except ImportError:
    PSUTIL_AVAILABLE = False

from watchdog import watchdog



# ===== ENCRYPTION =====
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

import base64

ENCRYPTION_KEY_FILE = "encryption.key"
ENCRYPTION_ENABLED = True

# ===== FIX ENCODING E ASYNCIO WINDOWS =====
if sys.platform == "win32":
    # CRITICO: Imposta PRIMA di qualsiasi import asyncio
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    
    # Fix encoding
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')
    sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding='utf-8')
    
    # Sopprimi warnings
    warnings.filterwarnings("ignore", category=ResourceWarning)
    warnings.filterwarnings("ignore", message=".*SSL.*", category=Warning)

    try:
        import ssl
        ssl._create_default_https_context = ssl._create_unverified_context
        ssl.PROTOCOL_TLS = ssl.PROTOCOL_TLSv1_2
    except Exception as e:
        print(f"⚠️ Warning SSL config: {e}")

# Import esterni
import aiohttp
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    Application,
    CommandHandler,
    CallbackQueryHandler,
    MessageHandler,
    filters,  # ✅ CORRETTO
    ContextTypes,
    ConversationHandler,
)
from telegram import error as telegram_error
from bs4 import BeautifulSoup
import tinytuya

# Import utilities (NO circular import!)
from utils import safe_answer_callback, safe_edit_message, safe_send_message

# ===== CONFIGURAZIONE =====
TELEGRAM_BOT_TOKEN = "YOUR_BOT_TOKEN_HERE"  # Get from @BotFather
CHAT_ID = "YOUR_ADMIN_USER_ID"  # Get from @userinfobot
ADMIN_USER_ID = CHAT_ID

# Network Share Path (for High Availability)
# Windows: r"\\server\share\monitoring"
# Linux: "/mnt/share/monitoring"
NETWORK_SHARE_PATH = r"\\your-server\your-share\monitoring"
LOCAL_BACKUP_PATH = "local_backup"

# Database Files
CONFIG_FILE = "monitor_config.pkl"
SHARED_STATE_FILE = "shared_state.pkl"
USERS_FILE = "users.pkl"

SERVER_ID = None  # Will use hostname if None

# Tuya Smart Switch (Optional - for auto-reboot)
TUYA_DEVICE_ID = 'your_device_id'
TUYA_ADDRESS = 'your_device_ip_or_hostname'
TUYA_LOCAL_KEY = 'your_local_key'
TUYA_VERSION = 3.1
TUYA_SWITCH_NUMBER = 4  # Switch number to control

# GitHub Gist (Optional - for logging)
GIST_ID = "your_gist_id_here"
GIST_TOKEN = "ghp_your_github_personal_access_token"
GIST_UPLOAD_INTERVAL = 300  # seconds
GIST_ENABLED = True

# ✅ IMPOSTAZIONI OTTIMIZZATE (anti-flapping, meno falsi positivi)
DEFAULT_SETTINGS = {
    'auto_reboot_enabled': True,
    'failures_before_reboot': 5,
    'reboot_delay': 30,
    'check_interval': 30,
    'service_timeout': 20,
    'notification_cooldown': 300,
    'website_check_interval': 300,
    'rest_api_check_interval': 300,  # ← VERIFICA PRESENTE
    'max_services_user': 10,
    'max_websites_user': 5,
    'max_rest_apis_user': 5,  # ← VERIFICA PRESENTE
    'heartbeat_interval': 3,
    'failover_timeout': 12,
    'rate_limit_per_minute': 20,
    'status_stability_checks': 4,
    'max_notifications_per_service_hour': 12,  # ← VERIFICA PRESENTE

    'gist_log_level': 'INFO',  # DEBUG, INFO, WARNING, ERROR, CRITICAL
    'gist_upload_interval': 300,  # secondi
    'gist_retention_days': 7,
}

# ✅ HA Configuration OTTIMIZZATA
HEARTBEAT_INTERVAL = 10  # ← Era 5, ora 10 secondi
FAILOVER_TIMEOUT = 60    # ← Era 30, ora 60 secondi
LOCK_FILE = "leader.lock"
HEALTH_CHECK_INTERVAL = 120  # ← Era 60, ora 2 minuti

COMMAND_TIMEOUT = 30
LOG_LEVEL = os.getenv('LOG_LEVEL', 'INFO')

# ===== SETUP LOGGING OTTIMIZZATO =====
def setup_logging():
    """Setup logging con log separati per server"""
    logger = logging.getLogger('MonitorBot')
    
    # ✅ Pulisci handler esistenti
    if logger.hasHandlers():
        logger.handlers.clear()
    
    logger.setLevel(getattr(logging, LOG_LEVEL))
    
    formatter = logging.Formatter(
        '%(asctime)s | %(levelname)-8s | [%(name)s] %(funcName)s:%(lineno)d | %(message)s',
        datefmt='%Y-%m-%d %H:%M:%S'
    )
    
    try:
        # ✅ LOG FILE separati per server
        file_handler = RotatingFileHandler(
            f'monitor_bot_{SERVER_ID}.log',
            maxBytes=10*1024*1024,
            backupCount=5,
            encoding='utf-8'
        )
        file_handler.setLevel(logging.INFO)
        file_handler.setFormatter(formatter)
        logger.addHandler(file_handler)
        
        error_handler = RotatingFileHandler(
            f'monitor_errors_{SERVER_ID}.log',
            maxBytes=5*1024*1024,
            backupCount=3,
            encoding='utf-8'
        )
        error_handler.setLevel(logging.ERROR)
        error_handler.setFormatter(formatter)
        logger.addHandler(error_handler)
    except Exception as e:
        print(f"⚠️ Errore creazione file log: {e}")

    # ✅ GIST HANDLER SEMPLIFICATO - NESSUN BUFFER INTERNO
    class GistHandler(logging.Handler):
        def emit(self, record):
            try:
                # ✅ FIX: Passa DIRETTAMENTE a gist_logger, NESSUN buffer
                if record.levelno >= logging.INFO:
                    if 'gist_logger' in globals() and hasattr(gist_logger, 'add_log'):
                        gist_logger.add_log(record)
            except Exception as e:
                # Non propagare errori
                pass

    if GIST_ENABLED:
        # ✅ CHECK: Handler già esistente?
        has_gist_handler = any(
            h.__class__.__name__ == 'GistHandler'
            for h in logger.handlers
        )
        
        if not has_gist_handler:
            gist_handler = GistHandler()
            gist_handler.setLevel(logging.DEBUG)
            logger.addHandler(gist_handler)
            logger.info(f"✅ GistHandler registrato")
        else:
            logger.debug("⚠️ GistHandler già esistente, skip")

    # ✅ CONSOLE HANDLER con gestione errori robusta
    try:
        console_handler = logging.StreamHandler(sys.stdout)
        console_handler.setLevel(logging.INFO)
        console_handler.setFormatter(formatter)
        
        class SafeStreamFilter(logging.Filter):
            def filter(self, record):
                try:
                    return sys.stdout and not sys.stdout.closed
                except:
                    return False
        
        console_handler.addFilter(SafeStreamFilter())
        logger.addHandler(console_handler)
        
    except Exception as e:
        print(f"⚠️ Console handler non disponibile: {e}")
    
    return logger
    
logger = setup_logging()

# ===== GRACEFUL SHUTDOWN =====
class GracefulShutdown:
    def __init__(self):
        self.shutdown_requested = False
        self._initialized = False
    
    def initialize(self):
        """Inizializza i signal handler (solo nel main thread)"""
        if self._initialized:
            return
        
        try:
            # ✅ REGISTRA HANDLER PER CTRL+C
            signal.signal(signal.SIGINT, self._signal_handler)
            signal.signal(signal.SIGTERM, self._signal_handler)
            
            # ✅ WINDOWS: Registra anche CTRL_BREAK
            if sys.platform == "win32":
                try:
                    import win32api
                    win32api.SetConsoleCtrlHandler(self._console_handler, True)
                except ImportError:
                    logger.debug("⚠️ win32api non disponibile, uso solo SIGINT")
            
            self._initialized = True
            logger.info("✅ Signal handlers registrati")
        except ValueError as e:
            logger.warning(f"⚠️ Signal handlers non disponibili: {e}")
    
    def _signal_handler(self, signum, frame):
        """Handler per SIGINT/SIGTERM"""
        signal_name = "SIGINT" if signum == signal.SIGINT else "SIGTERM"
        logger.info(f"\n🛑 Ricevuto {signal_name}, arresto graceful...")
        self.shutdown_requested = True
        
        # ✅ Solleva KeyboardInterrupt per uscire dal loop
        if signum == signal.SIGINT:
            raise KeyboardInterrupt
    
    def _console_handler(self, event):
        """Handler per CTRL+C/CTRL+BREAK su Windows"""
        if event == 0:  # CTRL+C
            logger.info("\n🛑 Ricevuto CTRL+C (Windows), arresto graceful...")
            self.shutdown_requested = True
            return True
        elif event == 1:  # CTRL+BREAK
            logger.info("\n🛑 Ricevuto CTRL+BREAK (Windows), arresto graceful...")
            self.shutdown_requested = True
            return True
        return False

shutdown_handler = GracefulShutdown()

# ===== METRICHE SISTEMA =====
class Metrics:
    def __init__(self):
        self.checks_total = 0
        self.checks_failed = 0
        self.notifications_sent = 0
        self.reboots_triggered = 0
        self.leadership_changes = 0
        self.start_time = time.time()
        self.last_error = None
        
        if PSUTIL_AVAILABLE:
            self.process = psutil.Process(os.getpid())
            self.process.cpu_percent(interval=None)
        else:
            self.process = None
    
    def record_check(self, success: bool):
        self.checks_total += 1
        if not success:
            self.checks_failed += 1
    
    def record_notification(self):
        self.notifications_sent += 1
    
    def record_reboot(self):
        self.reboots_triggered += 1
    
    def record_leadership_change(self):
        self.leadership_changes += 1
    
    def record_error(self, error: str):
        self.last_error = f"{datetime.now().strftime('%H:%M:%S')} - {error}"
    
    def get_system_stats(self) -> str:
        if not self.process:
            return "💻 Sistema: N/A"
        
        try:
            cpu_percent = self.process.cpu_percent(interval=0.1)
            memory_info = self.process.memory_info()
            memory_mb = memory_info.rss / 1024 / 1024
            
            if cpu_percent == 0.0:
                cpu_percent = psutil.cpu_percent(interval=0.1)
            
            disk_usage = ""
            try:
                disk = psutil.disk_usage('.')
                disk_usage = f"\n💾 Disco: {disk.percent}%"
            except:
                pass
            
            return (
                f"💻 <b>Sistema</b>\n"
                f"🖥️ CPU: {cpu_percent:.1f}%\n"
                f"🧠 RAM: {memory_mb:.1f} MB\n"
                f"🧵 Threads: {self.process.num_threads()}"
                f"{disk_usage}"
            )
        except Exception as e:
            return "💻 Sistema: Errore lettura"
    
    def get_stats(self) -> str:
        uptime = int(time.time() - self.start_time)
        hours = uptime // 3600
        minutes = (uptime % 3600) // 60
        
        success_rate = 0
        if self.checks_total > 0:
            success_rate = ((self.checks_total - self.checks_failed) / self.checks_total) * 100
        
        stats = (
            f"📊 <b>METRICHE SISTEMA</b>\n\n"
            f"⏱️ Uptime: {hours}h {minutes}m\n"
            f"🔍 Check totali: {self.checks_total}\n"
            f"❌ Check falliti: {self.checks_failed}\n"
            f"✅ Success rate: {success_rate:.1f}%\n"
            f"📨 Notifiche: {self.notifications_sent}\n"
            f"🔄 Riavvii: {self.reboots_triggered}\n"
            f"👑 Cambi leadership: {self.leadership_changes}\n\n"
        )
        
        stats += self.get_system_stats()
        
        if self.last_error:
            stats += f"\n\n⚠️ <b>Ultimo errore:</b>\n<code>{self.last_error}</code>"
        
        return stats

metrics = Metrics()

# ===== ENCRYPTION MANAGER =====
class EncryptionManager:
    """Gestisce encryption/decryption del database"""
    
    def __init__(self):
        self.key = None
        self.cipher = None
        self._initialized = False
    
    def initialize(self, shared_key_path: Path = None):
        """
        Inizializza encryption con chiave condivisa tra server
        
        Args:
            shared_key_path: Path alla chiave condivisa (es. su network share)
        """
        if self._initialized:
            return
        
        # ✅ CHIAVE CONDIVISA su network share
        if shared_key_path:
            key_file = shared_key_path
        else:
            # Fallback a chiave locale
            key_file = Path(ENCRYPTION_KEY_FILE)
        
        if key_file.exists():
            try:
                with open(key_file, 'rb') as f:
                    self.key = f.read()
                logger.info(f"🔐 Chiave encryption caricata da: {key_file}")
            except Exception as e:
                logger.error(f"❌ Errore lettura chiave: {e}")
                self._generate_new_key(key_file)
        else:
            logger.warning(f"⚠️ Chiave non trovata, genero nuova chiave")
            self._generate_new_key(key_file)
        
        try:
            self.cipher = Fernet(self.key)
            # Test encryption
            test_data = b"test_encryption"
            encrypted = self.cipher.encrypt(test_data)
            decrypted = self.cipher.decrypt(encrypted)
            
            if decrypted != test_data:
                raise ValueError("Test encryption fallito")
            
            logger.info("✅ Encryption funzionante")
            self._initialized = True
            
        except Exception as e:
            logger.error(f"❌ Errore inizializzazione cipher: {e}")
            self._generate_new_key(key_file)
            self.cipher = Fernet(self.key)
            self._initialized = True
    
    def _generate_new_key(self, key_file: Path):
        """Genera nuova chiave e salva"""
        try:
            self.key = Fernet.generate_key()
            
            # Crea directory se non esiste
            key_file.parent.mkdir(parents=True, exist_ok=True)
            
            with open(key_file, 'wb') as f:
                f.write(self.key)
            
            logger.info(f"🔐 Nuova chiave generata: {key_file}")
            
        except Exception as e:
            logger.error(f"❌ Errore generazione chiave: {e}")
            raise
    
    def encrypt(self, data: bytes) -> bytes:
        """Cripta dati"""
        if not ENCRYPTION_ENABLED or not self._initialized:
            return data
        
        try:
            # ✅ AGGIUNGI MARKER per identificare dati criptati
            encrypted = self.cipher.encrypt(data)
            return b"ENCRYPTED:" + encrypted
        except Exception as e:
            logger.error(f"❌ Errore encryption: {e}")
            raise
    
    def decrypt(self, data: bytes) -> bytes:
        """Decripta dati con detection automatica"""
        if not ENCRYPTION_ENABLED or not self._initialized:
            return data
        
        # ✅ CHECK MARKER
        if data.startswith(b"ENCRYPTED:"):
            # Dati criptati
            try:
                encrypted_data = data[10:]  # Rimuovi marker
                return self.cipher.decrypt(encrypted_data)
            except Exception as e:
                logger.error(f"❌ Errore decryption: {e}")
                raise ValueError("Impossibile decriptare dati (chiave errata?)")
        else:
            # ✅ DATI NON CRIPTATI (compatibilità legacy)
            logger.debug("⚠️ Dati non criptati rilevati, ritorno raw")
            return data
    
    def is_encrypted(self, data: bytes) -> bool:
        """Verifica se i dati sono criptati"""
        return data.startswith(b"ENCRYPTED:")
    
    def get_key_info(self) -> dict:
        """Ottieni info chiave (per admin)"""
        if not self.key:
            return {'initialized': False}
        
        key_b64 = base64.b64encode(self.key).decode()
        
        return {
            'initialized': self._initialized,
            'key_preview': key_b64[:20] + "...",
            'key_full': key_b64,
            'enabled': ENCRYPTION_ENABLED,
            'key_file': str(Path(ENCRYPTION_KEY_FILE).absolute())
        }
    
    def export_key_backup(self) -> str:
        """Esporta chiave per backup"""
        import json
        
        if not self.key:
            raise ValueError("Chiave non inizializzata")
        
        backup = {
            'key': base64.b64encode(self.key).decode(),
            'created_at': datetime.now().isoformat(),
            'server_id': SERVER_ID,
            'version': '1.0'
        }
        
        return json.dumps(backup, indent=2)
    
    def import_key_backup(self, backup_json: str) -> bool:
        """Importa chiave da backup"""
        try:
            import json
            backup = json.loads(backup_json)
            
            key_bytes = base64.b64decode(backup['key'])
            
            # Test chiave
            test_cipher = Fernet(key_bytes)
            test_cipher.encrypt(b"test")
            
            # Salva chiave
            self.key = key_bytes
            self.cipher = Fernet(self.key)
            self._initialized = True
            
            key_file = Path(ENCRYPTION_KEY_FILE)
            with open(key_file, 'wb') as f:
                f.write(self.key)
            
            logger.info("✅ Chiave importata da backup")
            return True
            
        except Exception as e:
            logger.error(f"❌ Errore import chiave: {e}")
            return False

# ✅ NON INIZIALIZZARE SUBITO
encryption_manager = EncryptionManager()

# ===== VALIDAZIONE INPUT =====
def validate_host(host: str) -> bool:
    """Valida host (IPv4, IPv6 o hostname)"""
    import ipaddress
    
    # Prova IPv4
    ip_pattern = r'^(\d{1,3}\.){3}\d{1,3}$'
    if re.match(ip_pattern, host):
        try:
            parts = host.split('.')
            return all(0 <= int(p) <= 255 for p in parts)
        except:
            return False
    
    # Prova IPv6
    try:
        ipaddress.IPv6Address(host)
        return True
    except:
        pass
    
    # Prova hostname
    hostname_pattern = r'^[a-zA-Z0-9]([a-zA-Z0-9\-]{0,61}[a-zA-Z0-9])?(\.[a-zA-Z0-9]([a-zA-Z0-9\-]{0,61}[a-zA-Z0-9])?)*$'
    return bool(re.match(hostname_pattern, host))

def validate_url(url: str) -> bool:
    url_pattern = r'^https?://[^\s/$.?#].[^\s]*$'
    return bool(re.match(url_pattern, url))

def validate_rest_api_url(url: str) -> tuple[bool, str]:
    """Validazione URL REST API con controlli aggiuntivi"""
    # Check base
    if not validate_url(url):
        return False, "URL non valido"
    
    # Blocca localhost per sicurezza (a meno che non in debug)
    if 'localhost' in url.lower() or '127.0.0.1' in url:
        if not os.getenv('ALLOW_LOCALHOST', False):
            return False, "Localhost non permesso in produzione"
    
    # Blocca IP privati
    import ipaddress
    import urllib.parse
    
    try:
        parsed = urllib.parse.urlparse(url)
        host = parsed.hostname
        
        if host:
            try:
                ip = ipaddress.ip_address(host)
                if ip.is_private and not os.getenv('ALLOW_PRIVATE_IP', False):
                    return False, "IP privati non permessi"
            except ValueError:
                # Non è un IP, è un hostname - OK
                pass
    except:
        pass
    
    return True, "OK"

def sanitize_string(text: str, max_length: int = 100) -> str:
    """Sanitizza stringa con rimozione caratteri pericolosi"""
    if not text:
        return ""
    
    # Rimuovi caratteri pericolosi per SQL/CSV/HTML
    dangerous_chars = ['<', '>', '"', "'", ';', '%', '(', ')', '&', '+', '\\', '/', '\x00']
    
    for char in dangerous_chars:
        text = text.replace(char, '')
    
    # Rimuovi caratteri di controllo
    text = ''.join(char for char in text if ord(char) >= 32 or char in ['\n', '\t'])
    
    # Trim e limita lunghezza
    text = text.strip()[:max_length]
    
    return text

def safe_callback_data(data: str, max_length: int = 64) -> str:
    """Assicura che callback_data non superi il limite Telegram"""
    if len(data) <= max_length:
        return data
    
    # Se troppo lungo, usa cache
    logger.warning(f"⚠️ Callback data troppo lungo ({len(data)} char), uso cache")
    cached_id = callback_cache.store({'raw': data})
    return f"cached:{cached_id}"

# ===== SHARED STORAGE CON SQLITE =====
class SharedStorage:
    """Storage condiviso con CIRCUITBREAKER per prevenire deadlock"""
    
    def __init__(self):
        self.network_path = Path(NETWORK_SHARE_PATH)
        self.local_path = Path(LOCAL_BACKUP_PATH)
        self.local_path.mkdir(exist_ok=True)
        self.use_network = self._test_network_share()
        self.last_health_check = time.time()
        
        # CIRCUITBREAKER
        self.circuit_open = False
        self.circuit_failures = 0
        self.circuit_success = 0
        self.circuit_threshold = 10  # ← Era 5, ora 10
        self.circuit_timeout = 600  # ← Era 300, ora 10 minuti
        self.circuit_opened_at = 0
        
        # Inizializza encryption
        if self.use_network:
            shared_key_file = self.network_path / "encryption.key"
            encryption_manager.initialize(shared_key_file)
        else:
            encryption_manager.initialize()
        
        self.db_path = self._get_db_path()
        self._init_db()
        
        # Cache
        self._cache = {}
        self._cache_timestamps = {}
        self._cache_ttl = 10
        
        # LOCK LOCALI
        self._local_locks = {}
        self._locks_lock = threading.Lock()

        
    
    def _get_db_path(self) -> Path:
        """Determina path del database"""
        if self.use_network:
            return self.network_path / "monitor_data.db"
        else:
            return self.local_path / "monitor_data.db"
    
    def _test_network_share(self) -> bool:
        """Testa se network share è accessibile"""
        try:
            if not self.network_path.exists():
                logger.warning(f"⚠️ Network share non accessibile: {self.network_path}")
                return False
            
            test_file = self.network_path / f".test_{SERVER_ID}_{int(time.time())}"
            try:
                test_file.write_text("test")
                test_file.unlink()
                logger.info(f"✅ Network share disponibile: {self.network_path}")
                return True
            except Exception as e:
                logger.warning(f"⚠️ Network share non scrivibile: {e}")
                return False
                
        except Exception as e:
            logger.error(f"❌ Errore test network share: {e}")
            return False
    
    def _check_network_health(self):
        """Controlla periodicamente salute network share"""
        now = time.time()
        if now - self.last_health_check < 300:
            return
        
        self.last_health_check = now
        
        if self.use_network:
            is_available = self._test_network_share()
            if not is_available:
                logger.error("🚨 Network share PERSO, switch a locale")
                self.use_network = False
                self.db_path = self.local_path / "monitor_data.db"
        else:
            is_available = self._test_network_share()
            if is_available:
                logger.info("✅ Network share RIPRISTINATO")
                self.use_network = True
                self.db_path = self.network_path / "monitor_data.db"
    
    def _init_db(self):
        """Inizializza database SQLite con RETRY e VERIFICA"""
        import sqlite3
        
        max_attempts = 3
        
        for attempt in range(max_attempts):
            try:
                self.db_path.parent.mkdir(parents=True, exist_ok=True)
                
                # ✅ FIX 1: Usa URI mode per handle migliori
                db_uri = f"file:{self.db_path}?mode=rwc"
                
                conn = sqlite3.connect(
                    db_uri,
                    uri=True,
                    timeout=30.0,  # ← Aumentato da 120
                    isolation_level='DEFERRED',
                    check_same_thread=False
                )
                
                cursor = conn.cursor()
                
                # ✅ FIX 2: PRAGMA OTTIMIZZATI per network share
                cursor.execute('PRAGMA journal_mode=WAL')  # ← WAL invece di TRUNCATE
                cursor.execute('PRAGMA synchronous=NORMAL')
                cursor.execute('PRAGMA cache_size=-128000')  # ← Doppia cache
                cursor.execute('PRAGMA temp_store=MEMORY')
                cursor.execute('PRAGMA locking_mode=NORMAL')
                cursor.execute('PRAGMA busy_timeout=30000')  # ← 30s
                cursor.execute('PRAGMA wal_autocheckpoint=1000')  # ← WAL checkpoint
                
                # ✅ FIX 3: CREATE TABLE con IF NOT EXISTS
                cursor.execute('''
                    CREATE TABLE IF NOT EXISTS storage (
                        key TEXT PRIMARY KEY,
                        value BLOB NOT NULL,
                        updated_at REAL NOT NULL
                    )
                ''')
                
                cursor.execute('CREATE INDEX IF NOT EXISTS idx_updated ON storage(updated_at)')
                cursor.execute('CREATE INDEX IF NOT EXISTS idx_key ON storage(key)')  # ← Nuovo indice
                
                # ✅ FIX 4: VERIFICA che tabella esista REALMENTE
                cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='storage'")
                if not cursor.fetchone():
                    raise ValueError("Tabella storage non creata correttamente")
                
                # ✅ FIX 5: Test write
                test_key = f"_test_{int(time.time())}"
                cursor.execute('INSERT OR REPLACE INTO storage (key, value, updated_at) VALUES (?, ?, ?)',
                            (test_key, b'test', time.time()))
                cursor.execute('DELETE FROM storage WHERE key = ?', (test_key,))
                
                conn.commit()
                conn.close()
                
                logger.info(f"✅ Database inizializzato: {self.db_path} (attempt {attempt+1})")
                return  # ← Successo, esci
                
            except Exception as e:
                logger.error(f"❌ Errore init DB (attempt {attempt+1}/{max_attempts}): {e}")
                
                if attempt < max_attempts - 1:
                    # ✅ Elimina DB corrotto e riprova
                    try:
                        if self.db_path.exists():
                            self.db_path.unlink()
                            logger.warning(f"🗑️ DB corrotto eliminato, riprovo...")
                    except:
                        pass
                    
                    time.sleep(2)
                    continue
                
                # ✅ FIX 6: FALLBACK A LOCALE se network fallisce
                if self.use_network:
                    logger.error("🚨 Fallback permanente a DB locale")
                    self.use_network = False
                    self.db_path = self.local_path / "monitor_data.db"
                    self._init_db()  # ← Ricorsione con locale
                else:
                    raise ValueError(f"Impossibile inizializzare database dopo {max_attempts} tentativi")

    def _check_circuit(self) -> bool:
        """Verifica circuit breaker con AUTO-RIPRISTINO"""
        if not self.circuit_open:
            return True
        
        elapsed = time.time() - self.circuit_opened_at
        
        # ✅ Dopo timeout, prova a riaprire GRADUALMENTE
        if elapsed > self.circuit_timeout:
            logger.info("🔄 Circuit breaker: RIPROVO (half-open)")
            
            # ✅ TEST CONNECTION prima di riaprire
            try:
                import sqlite3
                conn = sqlite3.connect(str(self.db_path), timeout=5.0)
                cursor = conn.cursor()
                cursor.execute('SELECT 1')
                cursor.fetchone()
                conn.close()
                
                # ✅ SUCCESSO: Riapri circuit
                logger.info("✅ Circuit breaker: DB OK, RIAPERTO")
                self.circuit_open = False
                self.circuit_failures = 0
                self.circuit_success = 0
                return True
                
            except Exception as e:
                # ✅ FALLITO: Mantieni chiuso
                logger.warning(f"⚠️ Circuit breaker: test fallito, rimane CHIUSO ({e})")
                self.circuit_opened_at = time.time()  # Reset timeout
                return False
        
        logger.debug(f"⚠️ Circuit breaker APERTO (riprovo tra {self.circuit_timeout - elapsed:.0f}s)")
        return False
    
    def _record_success(self):
        """Registra successo"""
        self.circuit_success += 1
        if self.circuit_success > 3:
            self.circuit_failures = 0
            self.circuit_success = 0
    
    def _record_failure(self):
        """Registra fallimento"""
        self.circuit_failures += 1
        self.circuit_success = 0
        
        if self.circuit_failures >= self.circuit_threshold:
            logger.error(f"🚨 Circuit breaker APERTO dopo {self.circuit_failures} fallimenti")
            self.circuit_open = True
            self.circuit_opened_at = time.time()
            
            if self.use_network:
                logger.warning("⚠️ FALLBACK: Switch a DB locale")
                self.use_network = False
                self.db_path = self.local_path / "monitor_data.db"

    def save_pickle_atomic(self, filename: str, data: Any) -> bool:
        """
        Salva con operazione atomica (stesso comportamento di save_pickle)
        Alias per compatibilità
        """
        return self.save_pickle(filename, data)

    def save_pickle(self, filename: str, data: Any) -> bool:
        """Salva con circuitbreaker e TIMEOUT AUMENTATI"""
        if not self._check_circuit():
            self._cache[filename] = data
            self._cache_timestamps[filename] = time.time()
            return True
        
        import sqlite3
        
        max_wait = 30.0 if self.use_network else 10.0  # ✅ Aumentato da 15/5
        
        try:
            serialized = pickle.dumps(data)
            encrypted = encryption_manager.encrypt(serialized)
            
            conn = sqlite3.connect(
                str(self.db_path), 
                timeout=max_wait,
                check_same_thread=False
            )
            cursor = conn.cursor()
            
            cursor.execute('''
                INSERT OR REPLACE INTO storage (key, value, updated_at)
                VALUES (?, ?, ?)
            ''', (filename, encrypted, time.time()))
            
            conn.commit()
            conn.close()
            
            if filename in self._cache:
                del self._cache[filename]
            
            self._record_success()
            logger.debug(f"💾 Salvato: {filename}")
            return True
            
        except sqlite3.OperationalError as e:
            if 'locked' in str(e).lower():
                logger.warning(f"⚠️ DB locked durante save {filename}, uso cache")
                watchdog.report_error('database')
            else:
                logger.error(f"❌ Errore DB save {filename}: {e}")
            
            self._record_failure()
            self._cache[filename] = data
            self._cache_timestamps[filename] = time.time()
            return False
            
        except Exception as e:
            logger.error(f"❌ Errore salvataggio {filename}: {e}")
            self._record_failure()
            return False
            
    def load_pickle(self, filename: str, default: Any = None, timeout: float = None) -> Any:
        """Carica con circuitbreaker"""
        now = time.time()
        if filename in self._cache:
            if now - self._cache_timestamps.get(filename, 0) < self._cache_ttl:
                return self._cache[filename]
        
        if not self._check_circuit():
            if filename in self._cache:
                logger.debug(f"📂 Caricato da cache (circuit open): {filename}")
                return self._cache[filename]
            return default if default is not None else {}
        
        import sqlite3
        
        db_timeout = timeout if timeout is not None else (15.0 if self.use_network else 5.0)
        
        try:
            conn = sqlite3.connect(
                str(self.db_path), 
                timeout=db_timeout,
                check_same_thread=False
            )
            cursor = conn.cursor()
            
            cursor.execute('SELECT value FROM storage WHERE key = ?', (filename,))
            row = cursor.fetchone()
            
            conn.close()
            
            if row:
                try:
                    decrypted = encryption_manager.decrypt(row[0])
                    data = pickle.loads(decrypted)
                    
                    self._cache[filename] = data
                    self._cache_timestamps[filename] = now
                    
                    self._record_success()
                    logger.debug(f"📂 Caricato: {filename}")
                    return data
                    
                except Exception as e:
                    logger.error(f"❌ Errore deserializzazione {filename}: {e}")
                    self._record_failure()
                    return default if default is not None else {}
            else:
                result = default if default is not None else {}
                self._cache[filename] = result
                self._cache_timestamps[filename] = now
                return result
                
        except sqlite3.OperationalError as e:
            if 'locked' in str(e).lower():
                logger.warning(f"⚠️ DB locked durante load {filename}")
                if filename in self._cache:
                    return self._cache[filename]
            
            logger.error(f"❌ Errore DB load {filename}: {e}")
            self._record_failure()
            
            if filename in self._cache:
                return self._cache[filename]
            return default if default is not None else {}
        
        except Exception as e:
            logger.error(f"❌ Errore caricamento {filename}: {e}")
            self._record_failure()
            return default if default is not None else {}
    
    def acquire_lock(self, lock_name: str, timeout: int = 10) -> bool:
        """Lock con protezione deadlock"""
        with self._locks_lock:
            if lock_name not in self._local_locks:
                self._local_locks[lock_name] = threading.Lock()
        
        local_lock = self._local_locks[lock_name]
        if not local_lock.acquire(blocking=False):
            logger.debug(f"⚠️ Lock locale già acquisito: {lock_name}")
            return False
        
        try:
            return self._acquire_db_lock(lock_name, timeout)
        finally:
            try:
                local_lock.release()
            except:
                pass
    
    def _acquire_db_lock(self, lock_name: str, timeout: int) -> bool:
        """Lock su database"""
        import sqlite3
        
        if not self._check_circuit():
            logger.debug(f"⚠️ Circuit open, skip lock: {lock_name}")
            return True
        
        lock_key = f"lock_{lock_name}"
        start_time = time.time()
        max_attempts = 10
        attempt = 0
        
        while time.time() - start_time < timeout and attempt < max_attempts:
            attempt += 1
            
            try:
                db_timeout = min(2.0 + (attempt * 0.5), 10.0)
                
                conn = sqlite3.connect(
                    str(self.db_path),
                    timeout=db_timeout,
                    check_same_thread=False
                )
                cursor = conn.cursor()
                
                cursor.execute('SELECT value FROM storage WHERE key = ?', (lock_key,))
                row = cursor.fetchone()
                
                if row:
                    try:
                        lock_data = pickle.loads(row[0])
                        age = time.time() - lock_data.get('timestamp', 0)
                        
                        if age < FAILOVER_TIMEOUT and lock_data.get('server_id') != SERVER_ID:
                            conn.close()
                            time.sleep(0.3)
                            continue
                    except:
                        pass
                
                lock_data = {
                    'server_id': SERVER_ID,
                    'timestamp': time.time(),
                    'pid': os.getpid(),
                    'attempt': attempt
                }
                
                serialized = pickle.dumps(lock_data)
                
                cursor.execute('''
                    INSERT OR REPLACE INTO storage (key, value, updated_at)
                    VALUES (?, ?, ?)
                ''', (lock_key, serialized, time.time()))
                
                conn.commit()
                conn.close()
                
                self._record_success()
                logger.debug(f"🔒 Lock acquisito: {lock_name}")
                return True
                
            except sqlite3.OperationalError as e:
                if 'locked' in str(e).lower():
                    logger.debug(f"⚠️ DB locked, attempt {attempt}/{max_attempts}")
                    time.sleep(0.3)
                    continue
                else:
                    logger.error(f"❌ Errore lock {lock_name}: {e}")
                    self._record_failure()
                    return False
                    
            except Exception as e:
                logger.error(f"❌ Errore lock {lock_name}: {e}")
                self._record_failure()
                return False
        
        logger.warning(f"⏱️ Timeout lock: {lock_name}")
        self._record_failure()
        return False
    
    def release_lock(self, lock_name: str):
        """Rilascia lock"""
        import sqlite3
        
        lock_key = f"lock_{lock_name}"
        
        try:
            conn = sqlite3.connect(str(self.db_path), timeout=5.0)
            cursor = conn.cursor()
            
            cursor.execute('DELETE FROM storage WHERE key = ?', (lock_key,))
            
            conn.commit()
            conn.close()
            
            logger.debug(f"🔓 Lock rilasciato: {lock_name}")
            
        except Exception as e:
            logger.error(f"❌ Errore release lock: {e}")
    
    def get_lock_owner(self, lock_name: str) -> Optional[str]:
        """Ottieni owner del lock"""
        import sqlite3
        
        lock_key = f"lock_{lock_name}"
        
        try:
            conn = sqlite3.connect(str(self.db_path), timeout=5.0)
            cursor = conn.cursor()
            
            cursor.execute('SELECT value FROM storage WHERE key = ?', (lock_key,))
            row = cursor.fetchone()
            
            conn.close()
            
            if row:
                try:
                    lock_data = pickle.loads(row[0])
                    return lock_data.get('server_id', 'unknown')
                except:
                    return None
            
            return None
            
        except Exception as e:
            logger.error(f"❌ Errore get_lock_owner: {e}")
            return None

# ✅ Istanza globale
storage = SharedStorage()

# ===== RATE LIMITER =====
class PersistentRateLimiter:
    def __init__(self):
        self.state_file = "rate_limiter.pkl"
    
    def get_max_per_minute(self) -> int:
        from service_monitor_singleton import service_monitor
        settings = service_monitor.get_settings()
        return settings.get('rate_limit_per_minute', 20)
    
    def can_send(self, user_id: int) -> bool:
        if not storage.acquire_lock(f"{self.state_file}.lock", timeout=2):
            return True
        
        try:
            now = time.time()
            state = storage.load_pickle(self.state_file, {})
            
            user_notifications = state.get(user_id, [])
            user_notifications = [ts for ts in user_notifications if now - ts < 60]
            
            max_per_minute = self.get_max_per_minute()
            
            if len(user_notifications) >= max_per_minute:
                return False
            
            user_notifications.append(now)
            state[user_id] = user_notifications
            
            cutoff = now - 300
            state = {uid: notifs for uid, notifs in state.items() 
                    if any(ts > cutoff for ts in notifs)}
            
            storage.save_pickle(self.state_file, state)
            return True
            
        except:
            return True
        finally:
            storage.release_lock(f"{self.state_file}.lock")
    
    def get_remaining(self, user_id: int) -> int:
        try:
            now = time.time()
            state = storage.load_pickle(self.state_file, {})
            user_notifications = state.get(user_id, [])
            recent = [ts for ts in user_notifications if now - ts < 60]
            max_per_minute = self.get_max_per_minute()
            return max(0, max_per_minute - len(recent))
        except:
            return self.get_max_per_minute()

rate_limiter = PersistentRateLimiter()

# ===== PENDING REBOOTS =====
class PersistentPendingReboots:
    def __init__(self):
        self.state_file = "pending_reboots.pkl"
    
    def add(self, reboot_id: str, info: Dict) -> bool:
        if not storage.acquire_lock(f"{self.state_file}.lock", timeout=5):
            return False
        
        try:
            state = storage.load_pickle(self.state_file, {})
            state[reboot_id] = info
            storage.save_pickle(self.state_file, state)
            return True
        finally:
            storage.release_lock(f"{self.state_file}.lock")
    
    def remove(self, reboot_id: str) -> bool:
        if not storage.acquire_lock(f"{self.state_file}.lock", timeout=5):
            return False
        
        try:
            state = storage.load_pickle(self.state_file, {})
            removed = state.pop(reboot_id, None)
            storage.save_pickle(self.state_file, state)
            return removed is not None
        finally:
            storage.release_lock(f"{self.state_file}.lock")
    
    def get(self, reboot_id: str) -> Optional[Dict]:
        state = storage.load_pickle(self.state_file, {})
        return state.get(reboot_id)
    
    def get_all(self) -> Dict:
        return storage.load_pickle(self.state_file, {})
    
    def cleanup_expired(self, max_age: int = 300):
        if not storage.acquire_lock(f"{self.state_file}.lock", timeout=5):
            return
        
        try:
            state = storage.load_pickle(self.state_file, {})
            now = time.time()
            
            expired = [rid for rid, info in state.items() 
                      if now - info.get('start_time', 0) > max_age]
            
            for reboot_id in expired:
                state.pop(reboot_id, None)
            
            if expired:
                storage.save_pickle(self.state_file, state)
        finally:
            storage.release_lock(f"{self.state_file}.lock")

pending_reboots = PersistentPendingReboots()

# ===== CONVERSAZIONI PERSISTENTI =====
class PersistentConversationHandler:
    def __init__(self):
        self.state_file = "conversation_states.pkl"
    
    def save_state(self, user_id: int, conv_type: str, data: Dict):
        if not storage.acquire_lock(f"{self.state_file}.lock", timeout=5):
            return False
        
        try:
            states = storage.load_pickle(self.state_file, {})
            states[user_id] = {
                'type': conv_type,
                'data': data,
                'timestamp': time.time(),
                'server_id': SERVER_ID
            }
            storage.save_pickle(self.state_file, states)
            return True
        finally:
            storage.release_lock(f"{self.state_file}.lock")
    
    def load_state(self, user_id: int) -> Optional[Dict]:
        states = storage.load_pickle(self.state_file, {})
        state_data = states.get(user_id)
        
        if not state_data:
            return None
        
        if time.time() - state_data.get('timestamp', 0) > 300:
            self.clear_state(user_id)
            return None
        
        return state_data
    
    def clear_state(self, user_id: int):
        if not storage.acquire_lock(f"{self.state_file}.lock", timeout=5):
            return
        
        try:
            states = storage.load_pickle(self.state_file, {})
            states.pop(user_id, None)
            storage.save_pickle(self.state_file, states)
        finally:
            storage.release_lock(f"{self.state_file}.lock")

    def cleanup_expired_states(self, max_age: int = 600):
        """Pulisci stati conversazione scaduti (evita memory leak)"""
        if not storage.acquire_lock(f"{self.state_file}.lock", timeout=5):
            return
        
        try:
            states = storage.load_pickle(self.state_file, {})
            now = time.time()
            
            expired = [
                uid for uid, state_data in states.items()
                if now - state_data.get('timestamp', 0) > max_age
            ]
            
            for user_id in expired:
                states.pop(user_id, None)
            
            if expired:
                storage.save_pickle(self.state_file, states)
                logger.info(f"🧹 Puliti {len(expired)} stati conversazione scaduti")
        
        finally:
            storage.release_lock(f"{self.state_file}.lock")

persistent_conv = PersistentConversationHandler()

# ===== CACHE TEMPORANEA PER CALLBACK DATA =====
class CallbackDataCache:
    """Cache per dati callback troppo lunghi per Telegram (max 64 char)"""
    
    def __init__(self):
        self.state_file = "callback_cache.pkl"
        self.max_age = 600  # 10 minuti
    
    def store(self, data: Dict) -> str:
        """Salva dati e restituisce un ID breve"""
        if not storage.acquire_lock(f"{self.state_file}.lock", timeout=2):
            # Fallback: usa hash dei dati
            import hashlib
            import json
            data_str = json.dumps(data, sort_keys=True)
            return hashlib.md5(data_str.encode()).hexdigest()[:12]
        
        try:
            cache = storage.load_pickle(self.state_file, {})
            
            # Pulisci vecchie entry
            now = time.time()
            cache = {k: v for k, v in cache.items() 
                    if now - v.get('timestamp', 0) < self.max_age}
            
            # Genera ID univoco
            cache_id = f"{int(time.time())}_{len(cache)}"
            
            cache[cache_id] = {
                'data': data,
                'timestamp': now
            }
            
            storage.save_pickle(self.state_file, cache)
            return cache_id
            
        finally:
            storage.release_lock(f"{self.state_file}.lock")
    
    def retrieve(self, cache_id: str) -> Optional[Dict]:
        """Recupera dati da ID"""
        cache = storage.load_pickle(self.state_file, {})
        entry = cache.get(cache_id)
        
        if not entry:
            return None
        
        # Verifica età
        if time.time() - entry.get('timestamp', 0) > self.max_age:
            return None
        
        return entry.get('data')
    
    def cleanup(self):
        """Pulisce cache vecchia"""
        if not storage.acquire_lock(f"{self.state_file}.lock", timeout=2):
            return
        
        try:
            cache = storage.load_pickle(self.state_file, {})
            now = time.time()
            cache = {k: v for k, v in cache.items() 
                    if now - v.get('timestamp', 0) < self.max_age}
            storage.save_pickle(self.state_file, cache)
        finally:
            storage.release_lock(f"{self.state_file}.lock")

callback_cache = CallbackDataCache()

# ===== STATE EXPORTER =====
class StateExporter:
    """Esporta stato completo monitoraggio su Gist"""
    
    def __init__(self):
        self.last_export = 0
        self.export_interval = GIST_UPLOAD_INTERVAL  # Stesso intervallo di gist_logger
    
    def set_export_interval(self, seconds: int):
        """Imposta intervallo export"""
        if seconds < 60:
            raise ValueError("Intervallo minimo: 60 secondi")
        if seconds > 3600:
            raise ValueError("Intervallo massimo: 3600 secondi (1 ora)")
        
        self.export_interval = seconds
        logger.info(f"⏱️ Intervallo export stato: {seconds}s ({seconds//60}m)")
    
    def generate_state_csv(self) -> str:
        """
        Genera CSV con stato completo di tutti i servizi/siti/API monitorati
        
        Formato:
        type,id,name,host,port,protocol,status,last_check,last_status_change,consecutive_failures,total_checks,uptime_pct,auto_reboot_enabled,owner_id,owner_name,created_at,notes
        """
        from service_monitor_singleton import service_monitor
        
        csv_lines = []
        
        # Header
        csv_header = "type,id,name,host,port,protocol,status,last_check,last_status_change,consecutive_failures,total_checks,uptime_pct,auto_reboot_enabled,owner_id,owner_name,created_at,notes"
        csv_lines.append(csv_header)
        
        try:
            # ===== SERVIZI =====
            services = service_monitor.get_services()
            for svc_id, svc in services.items():
                svc_type = "SERVICE"
                name = svc.get('name', '').replace(',', ';')
                host = svc.get('host', '')
                port = svc.get('port', '')
                protocol = svc.get('type', '').upper()
                
                # Stato
                status = svc.get('status', 'unknown').upper()
                last_check = svc.get('last_check', '')
                if last_check and last_check != 'Mai':
                    try:
                        last_check = datetime.fromisoformat(last_check).strftime('%Y-%m-%d %H:%M:%S')
                    except:
                        pass
                
                last_change = ''
                down_since = svc.get('down_since', '')
                if down_since:
                    try:
                        last_change = datetime.fromisoformat(down_since).strftime('%Y-%m-%d %H:%M:%S')
                    except:
                        pass
                
                failures = svc.get('consecutive_failures', 0)
                total_checks = svc.get('check_count', 0)
                
                # Calcola uptime %
                uptime_pct = 0.0
                total_downtime = svc.get('total_downtime', 0)
                if total_checks > 0:
                    # Stima: ogni check ogni 30s
                    total_time = total_checks * 30
                    uptime_time = total_time - total_downtime
                    uptime_pct = (uptime_time / total_time) * 100 if total_time > 0 else 100.0
                
                auto_reboot = "YES" if svc.get('auto_restart') else "NO"
                owner_id = svc.get('owner_id', '')
                owner_name = UserManager.get_user(owner_id).get('username', 'unknown') if owner_id else ''
                created = svc.get('created_at', '')
                if created:
                    try:
                        created = datetime.fromisoformat(created).strftime('%Y-%m-%d %H:%M:%S')
                    except:
                        pass
                
                notes = ''
                
                csv_line = f"{svc_type},{svc_id},{name},{host},{port},{protocol},{status},{last_check},{last_change},{failures},{total_checks},{uptime_pct:.2f},{auto_reboot},{owner_id},{owner_name},{created},{notes}"
                csv_lines.append(csv_line)
            
            # ===== SITI WEB =====
            websites = service_monitor.get_websites()
            for web_id, web in websites.items():
                web_type = "WEBSITE"
                name = web.get('name', '').replace(',', ';')
                url = web.get('url', '').replace(',', ';')
                host = url  # URL completo nel campo host
                port = ""
                protocol = "HTTPS" if url.startswith('https') else "HTTP"
                
                # Stato
                status = "MONITORED"
                last_check = web.get('last_check', '')
                if last_check:
                    try:
                        last_check = datetime.fromisoformat(last_check).strftime('%Y-%m-%d %H:%M:%S')
                    except:
                        pass
                
                last_change = ""
                failures = 0
                total_checks = web.get('check_count', 0)
                uptime_pct = 100.0
                
                auto_reboot = "NO"
                owner_id = web.get('owner_id', '')
                owner_name = UserManager.get_user(owner_id).get('username', 'unknown') if owner_id else ''
                created = web.get('created_at', '')
                if created:
                    try:
                        created = datetime.fromisoformat(created).strftime('%Y-%m-%d %H:%M:%S')
                    except:
                        pass
                
                selector = web.get('selector', '')
                notes = f"Selector: {selector}" if selector else ""
                notes = notes.replace(',', ';')
                
                csv_line = f"{web_type},{web_id},{name},{host},{port},{protocol},{status},{last_check},{last_change},{failures},{total_checks},{uptime_pct:.2f},{auto_reboot},{owner_id},{owner_name},{created},{notes}"
                csv_lines.append(csv_line)
            
            # ===== REST API =====
            apis = service_monitor.get_rest_apis()
            for api_id, api in apis.items():
                api_type = "REST_API"
                name = api.get('name', '').replace(',', ';')
                url = api.get('url', '').replace(',', ';')
                host = url
                port = ""
                method = api.get('method', 'GET')
                protocol = f"{method}"
                
                # Stato
                last_status = api.get('last_status', 0)
                expected = api.get('expected_status_codes', [200])
                status = "OK" if last_status in expected else "ERROR" if last_status else "UNKNOWN"
                
                last_check = api.get('last_check', '')
                if last_check:
                    try:
                        last_check = datetime.fromisoformat(last_check).strftime('%Y-%m-%d %H:%M:%S')
                    except:
                        pass
                
                last_change = ""
                failures = 0
                total_checks = api.get('check_count', 0)
                uptime_pct = 100.0
                
                auto_reboot = "NO"
                owner_id = api.get('owner_id', '')
                owner_name = UserManager.get_user(owner_id).get('username', 'unknown') if owner_id else ''
                created = api.get('created_at', '')
                if created:
                    try:
                        created = datetime.fromisoformat(created).strftime('%Y-%m-%d %H:%M:%S')
                    except:
                        pass
                
                notes = f"Expected: {expected}"
                notes = notes.replace(',', ';')
                
                csv_line = f"{api_type},{api_id},{name},{host},{port},{protocol},{status},{last_check},{last_change},{failures},{total_checks},{uptime_pct:.2f},{auto_reboot},{owner_id},{owner_name},{created},{notes}"
                csv_lines.append(csv_line)
            
            logger.debug(f"📊 State export: {len(csv_lines)-1} items")
            return "\n".join(csv_lines)
            
        except Exception as e:
            logger.error(f"❌ Errore generazione state CSV: {e}", exc_info=True)
            return csv_header  # Almeno header
    
    async def upload_to_gist(self):
        """Upload stato su Gist"""
        if not GIST_ENABLED:
            return
        
        try:
            # Genera CSV
            csv_content = self.generate_state_csv()
            
            if not csv_content or csv_content.count('\n') < 2:
                logger.debug("📊 Nessun dato da esportare")
                return
            
            # Nome file
            filename = "monitor_state.csv"
            
            # Upload su Gist
            url = f"https://api.github.com/gists/{GIST_ID}"
            headers = {
                "Authorization": f"token {GIST_TOKEN}",
                "Accept": "application/vnd.github.v3+json"
            }
            
            payload = {
                "files": {
                    filename: {
                        "content": csv_content
                    }
                },
                "description": f"Service Monitor State - Updated: {datetime.now().isoformat()}"
            }
            
            ssl_context = ssl.create_default_context()
            ssl_context.check_hostname = False
            ssl_context.verify_mode = ssl.CERT_NONE
            
            connector = aiohttp.TCPConnector(ssl=ssl_context)
            timeout = aiohttp.ClientTimeout(total=30)
            
            async with aiohttp.ClientSession(connector=connector, timeout=timeout) as session:
                async with session.patch(url, headers=headers, json=payload, ssl=False) as resp:
                    if resp.status == 200:
                        lines_count = csv_content.count('\n')
                        logger.info(f"✅ State uploaded: {lines_count} righe → {filename}")
                        self.last_export = time.time()
                    else:
                        error_text = await resp.text()
                        logger.error(f"❌ Errore upload state (status {resp.status}): {error_text[:200]}")
            
        except Exception as e:
            logger.error(f"❌ Errore upload state: {e}", exc_info=True)
    
    def get_stats(self) -> dict:
        """Statistiche export"""
        return {
            'enabled': GIST_ENABLED,
            'last_export': self.last_export,
            'export_interval': self.export_interval,
        }

# ✅ Istanza globale
state_exporter = StateExporter()

class GistLogger:
    """Upload periodico log su GitHub Gist con formato esteso"""
    
    def __init__(self):
        self.upload_task = None
        self.running = False
        self.log_buffer = []
        self.max_buffer_size = 5000
        self.last_upload = 0
        self.upload_interval = GIST_UPLOAD_INTERVAL  # ✅ Configurabile
        self.retention_days = 7  # ✅ Default 7 giorni

        self.upload_interval = self._get_upload_interval()
        self.retention_days = self._get_retention_days()

    def _get_upload_interval(self) -> int:
        """Ottieni intervallo da settings"""
        try:
            from service_monitor_singleton import service_monitor
            settings = service_monitor.get_settings()
            return settings.get('gist_upload_interval', 300)
        except:
            return 300  # Fallback
    
    def _get_retention_days(self) -> int:
        """Ottieni retention da settings"""
        try:
            from service_monitor_singleton import service_monitor
            settings = service_monitor.get_settings()
            return settings.get('gist_retention_days', 7)
        except:
            return 7  # Fallback
    
    def _get_log_level(self) -> str:
        """Ottieni log level da settings"""
        try:
            from service_monitor_singleton import service_monitor
            settings = service_monitor.get_settings()
            return settings.get('gist_log_level', 'INFO')
        except:
            return 'INFO'  # Fallback    

    def add_log(self, record: logging.LogRecord):
        """Aggiungi log al buffer con formato esteso"""
        if not GIST_ENABLED:
            return
        
        current_log_level = self._get_log_level()

        # Filtra per livello
        level_priority = {'DEBUG': 0, 'INFO': 1, 'WARNING': 2, 'ERROR': 3, 'CRITICAL': 4}
        if level_priority.get(record.levelname, 0) < level_priority.get(current_log_level, 1):
            return
        
        # Filtra log sensibili
        msg = record.getMessage()
        if any(word in msg.lower() for word in ['token', 'password', 'key', 'secret']):
            msg = "[REDACTED]"
        
        # ✅ FIX: ESCAPE CORRETTO PER CSV
        msg = msg.replace('"', "'")
        msg = msg.replace(';', ',')
        msg = msg.replace('\n', ' ')
        msg = msg.replace('\r', ' ')
        msg = msg.replace('\t', ' ')
        
        if ',' in msg:
            msg = f'"{msg}"'
        
        # ✅ CHECK DUPLICATI: Non aggiungere se già presente (ultimi 10)
        log_signature = f"{record.created}_{record.funcName}_{record.lineno}"
        
        # Verifica ultimi 10 log per evitare duplicati immediati
        recent_logs = self.log_buffer[-10:] if len(self.log_buffer) >= 10 else self.log_buffer
        for existing_log in recent_logs:
            # Confronta timestamp + funzione + linea
            if log_signature in existing_log:
                return  # ← Skip, è duplicato
        
        # Formato CSV
        timestamp = datetime.fromtimestamp(record.created).isoformat()
        server_id = SERVER_ID
        level = record.levelname
        logger_name = record.name
        function = record.funcName
        line = record.lineno
        is_leader = "1" if ha_manager.is_leader else "0"
        
        log_entry = f'{timestamp},{server_id},{level},{logger_name},{function},{line},"{msg}",{is_leader}'
        
        self.log_buffer.append(log_entry)
        
        # Limita buffer
        if len(self.log_buffer) > self.max_buffer_size:
            remove_count = len(self.log_buffer) - (self.max_buffer_size // 2)
            self.log_buffer = self.log_buffer[remove_count:]
            
    def set_upload_interval(self, seconds: int):
        """Imposta intervallo upload (min 60s, max 3600s)"""
        if seconds < 60:
            raise ValueError("Intervallo minimo: 60 secondi")
        if seconds > 3600:
            raise ValueError("Intervallo massimo: 3600 secondi (1 ora)")
        
        # ✅ Salva in settings invece di variabile istanza
        from service_monitor_singleton import service_monitor
        service_monitor.update_settings({'gist_upload_interval': seconds})
        
        self.upload_interval = seconds
        state_exporter.set_export_interval(seconds)
        
        logger.info(f"⏱️ Intervallo upload Gist: {seconds}s ({seconds//60}m)")
    
    def set_retention_days(self, days: int):
        """Imposta retention files (min 1, max 90 giorni)"""
        if days < 1:
            raise ValueError("Retention minima: 1 giorno")
        if days > 90:
            raise ValueError("Retention massima: 90 giorni")
        
        # ✅ Salva in settings
        from service_monitor_singleton import service_monitor
        service_monitor.update_settings({'gist_retention_days': days})
        
        self.retention_days = days
        logger.info(f"🗑️ Retention log Gist: {days} giorni")

    def set_log_level(self, level: str):
        """Imposta log level per upload Gist"""
        valid_levels = ['DEBUG', 'INFO', 'WARNING', 'ERROR', 'CRITICAL']
        
        if level.upper() not in valid_levels:
            raise ValueError(f"Log level non valido. Usa: {', '.join(valid_levels)}")
        
        # ✅ Salva in settings
        from service_monitor_singleton import service_monitor
        service_monitor.update_settings({'gist_log_level': level.upper()})
        
        logger.info(f"📊 Log level Gist: {level.upper()}")

    async def start(self):
        """Avvia upload periodico"""
        if not GIST_ENABLED:
            logger.info("📤 Gist Logger disabilitato")
            return
        
        # ✅ PREVIENI AVVIO MULTIPLO
        if self.upload_task and not self.upload_task.done():
            logger.warning("⚠️ Gist Logger già in esecuzione")
            return
        
        self.running = True
        self.upload_task = asyncio.create_task(self._upload_loop())
        logger.info(f"📤 Gist Logger avviato (intervallo: {self.upload_interval}s, retention: {self.retention_days}d)")
    
    async def stop(self):
        """Ferma upload"""
        self.running = False
        
        if self.upload_task:
            self.upload_task.cancel()
            try:
                await self.upload_task
            except asyncio.CancelledError:
                pass
        
        # ✅ UPLOAD FINALE PRIMA DI USCIRE
        if self.log_buffer and GIST_ENABLED:
            try:
                # ✅ FIX: Controlla se siamo leader usando ha_manager, non self
                from main import ha_manager
                if ha_manager.is_leader:
                    await self._upload_to_gist()
            except Exception as e:
                logger.error(f"❌ Errore upload finale: {e}")
        
        logger.info("📤 Gist Logger fermato")

    async def _upload_loop(self):
        upload_count = 0
        
        while self.running:
            try:
                upload_count += 1
                
                # ✅ FIX: PRIMO UPLOAD IMMEDIATO, POI SLEEP
                if upload_count == 1:
                    logger.info(f"🚀 Primo ciclo upload, controllo immediato...")
                    # Non fare sleep prima del primo check
                else:
                    await asyncio.sleep(self.upload_interval)
                
                if not ha_manager.is_leader:
                    logger.debug("💤 Non sono leader, skip upload")
                    continue
                
                # ✅ UPLOAD LOG
                if self.log_buffer:
                    logger.info(f"📤 Inizio upload {len(self.log_buffer)} log...")
                    await self._upload_to_gist()
                else:
                    logger.info("📤 Buffer vuoto, nessun upload necessario")
                
                # ✅ UPLOAD RIAVVII
                if reboot_logger.reboot_buffer:
                    logger.info(f"🔄 Upload {len(reboot_logger.reboot_buffer)} riavvii...")
                    await reboot_logger.upload_to_gist()
                
                # ✅ UPLOAD STATO
                logger.info("📊 Upload stato monitoraggio...")
                await state_exporter.upload_to_gist()
                
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"❌ Errore Gist upload loop: {e}", exc_info=True)
                await asyncio.sleep(30)

    async def _upload_to_gist(self):
        """Upload con LOCK + RETRY su conflitti 409"""
        if not GIST_ENABLED:
            return
        
        lock_key = "gist_upload_lock"
        max_retries = 3
        
        # ✅ TENTATIVO ACQUISIZIONE LOCK
        if not storage.acquire_lock(lock_key, timeout=5):
            logger.debug("⏳ Altro server sta uploadando su Gist, skip")
            return
        
        try:
            if not ha_manager.is_leader:
                logger.debug("💤 Non sono più leader, skip upload Gist")
                return
            
            if not self.log_buffer:
                logger.debug("📤 Buffer vuoto, skip upload")
                return
            
            logger.info(f"📤 Inizio upload Gist: {len(self.log_buffer)} log")
            
            # ✅ RETRY LOOP per gestire 409
            for attempt in range(max_retries):
                try:
                    # STEP 1: Genera CSV dei NUOVI log
                    output = io.StringIO()
                    writer = csv.writer(output, quoting=csv.QUOTE_MINIMAL)
                    
                    for log_line in self.log_buffer:
                        parts = []
                        current_field = ""
                        in_quotes = False
                        
                        for char in log_line:
                            if char == '"' and not in_quotes:
                                in_quotes = True
                            elif char == '"' and in_quotes:
                                in_quotes = False
                            elif char == ',' and not in_quotes:
                                parts.append(current_field)
                                current_field = ""
                            else:
                                current_field += char
                        
                        if current_field:
                            parts.append(current_field)
                        
                        while len(parts) < 8:
                            parts.append("")
                        
                        if len(parts) >= 7:
                            parts[6] = parts[6].strip('"').strip()
                        
                        writer.writerow(parts[:8])
                    
                    new_logs_csv = output.getvalue()
                    output.close()
                    
                    # STEP 2: Ottieni file ESISTENTE (sempre fresh per retry)
                    today_filename = f"monitor_log_{datetime.now().strftime('%Y%m%d')}.csv"
                    existing_logs = await self._get_existing_logs()
                    existing_content = existing_logs.get(today_filename, "")
                    
                    # STEP 3: COMBINA vecchio + nuovo
                    if existing_content:
                        combined_content = existing_content.rstrip('\n') + '\n' + new_logs_csv
                        logger.debug(f"📝 Append a file esistente (attempt {attempt+1})")
                    else:
                        csv_header = "timestamp,server_id,level,logger,function,line,message,is_leader\n"
                        combined_content = csv_header + new_logs_csv
                        logger.debug(f"📝 Nuovo file con header (attempt {attempt+1})")
                    
                    # STEP 4: Prepara upload
                    files_to_upload = {
                        today_filename: {
                            "content": combined_content
                        }
                    }
                    
                    # STEP 5: Cleanup file vecchi (solo al primo tentativo)
                    if attempt == 0:
                        cutoff_date = datetime.now() - timedelta(days=self.retention_days)
                        
                        for filename in existing_logs.keys():
                            if not filename.startswith('monitor_log_'):
                                continue
                            
                            try:
                                date_str = filename.replace('monitor_log_', '').replace('.csv', '')
                                file_date = datetime.strptime(date_str, '%Y%m%d')
                                
                                if file_date < cutoff_date:
                                    files_to_upload[filename] = None
                                    logger.info(f"🗑️ Eliminazione log vecchio: {filename}")
                            except ValueError:
                                pass
                    
                    # STEP 6: Upload su Gist
                    url = f"https://api.github.com/gists/{GIST_ID}"
                    headers = {
                        "Authorization": f"token {GIST_TOKEN}",
                        "Accept": "application/vnd.github.v3+json"
                    }
                    
                    payload = {
                        "files": files_to_upload,
                        "description": f"Service Monitor Logs - {SERVER_ID}"
                    }
                    
                    ssl_context = ssl.create_default_context()
                    ssl_context.check_hostname = False
                    ssl_context.verify_mode = ssl.CERT_NONE
                    
                    connector = aiohttp.TCPConnector(ssl=ssl_context)
                    timeout = aiohttp.ClientTimeout(total=30)
                    
                    async with aiohttp.ClientSession(connector=connector, timeout=timeout) as session:
                        async with session.patch(url, headers=headers, json=payload, ssl=False) as resp:
                            if resp.status == 200:
                                total_lines = len(combined_content.split('\n'))
                                logger.info(f"✅ Log caricati: {len(self.log_buffer)} nuove righe (totale file: {total_lines} righe)")
                                self.log_buffer.clear()
                                self.last_upload = time.time()
                                return  # ✅ SUCCESSO - ESCI
                            
                            elif resp.status == 409:
                                # Conflitto - retry con backoff
                                if attempt < max_retries - 1:
                                    backoff = 2 ** attempt  # 1s, 2s, 4s
                                    logger.warning(f"⚠️ Conflitto Gist (409), retry {attempt+1}/{max_retries} tra {backoff}s...")
                                    await asyncio.sleep(backoff)
                                    continue  # ✅ RETRY
                                else:
                                    logger.error(f"❌ Upload Gist fallito dopo {max_retries} tentativi (409)")
                                    # ✅ NON svuotare buffer - riproveremo dopo
                                    return
                            
                            else:
                                error_text = await resp.text()
                                error_clean = error_text.replace('"', "'").replace(';', ',')[:200]
                                logger.error(f"❌ Upload Gist fallito (status {resp.status}): {error_clean}")
                                return
                
                except Exception as e:
                    logger.error(f"❌ Errore upload Gist (attempt {attempt+1}): {e}")
                    if attempt < max_retries - 1:
                        await asyncio.sleep(2 ** attempt)
                        continue
                    else:
                        raise
        
        except Exception as e:
            logger.error(f"❌ Errore critico upload Gist: {str(e)}", exc_info=True)
        
        finally:
            storage.release_lock(lock_key)

    async def _get_existing_logs(self) -> dict:
        """Ottieni file log esistenti su Gist"""
        try:
            url = f"https://api.github.com/gists/{GIST_ID}"
            headers = {
                "Authorization": f"token {GIST_TOKEN}",
                "Accept": "application/vnd.github.v3+json"
            }
            
            ssl_context = ssl.create_default_context()
            ssl_context.check_hostname = False
            ssl_context.verify_mode = ssl.CERT_NONE
            
            connector = aiohttp.TCPConnector(ssl=ssl_context)
            timeout = aiohttp.ClientTimeout(total=10)
            
            async with aiohttp.ClientSession(connector=connector, timeout=timeout) as session:
                async with session.get(url, headers=headers, ssl=False) as resp:
                    if resp.status != 200:
                        logger.warning(f"⚠️ Impossibile leggere Gist esistente: {resp.status}")
                        return {}
                    
                    gist_data = await resp.json()
                    files = gist_data.get('files', {})
                    
                    return {
                        filename: file_info.get('content', '')
                        for filename, file_info in files.items()
                        if filename.startswith('monitor_log_')
                    }
        
        except Exception as e:
            logger.error(f"❌ Errore lettura Gist esistente: {e}")
            return {}
    
    def get_gist_url(self) -> str:
        """Ottieni URL pubblico del Gist"""
        return f"https://gist.github.com/{GIST_ID}"
    
    def get_stats(self) -> dict:
        """Statistiche per admin"""
        return {
            'enabled': GIST_ENABLED,
            'buffer_size': len(self.log_buffer),
            'max_buffer': self.max_buffer_size,
            'last_upload': self.last_upload,
            'upload_interval': self._get_upload_interval(),  # ✅ Dinamico
            'retention_days': self._get_retention_days(),    # ✅ Dinamico
            'log_level': self._get_log_level(),              # ✅ Dinamico
            'url': self.get_gist_url()
        }

gist_logger = GistLogger()

# ===== HA MANAGER - SOLO LEADER FA POLLING ===== 
class HAManager:
    """HA Manager COMPLETO con tutti i componenti"""
    
    def __init__(self):
        self.state = "INIT"
        self.is_leader = False
        self.app = None
        self.app_lock = threading.Lock()
        self.running = False
        self.polling_active = False
        
        # Event loop principale
        self.main_loop = None
        self.main_loop_thread = None
        
        # Componenti
        self.monitoring_loop = None
        self.gist_logger_started = False
        
        # Controlli
        self.last_leadership_check = 0
        self.leadership_check_interval = 5.0
        self.consecutive_leader_checks = 0
        self.required_consecutive_checks = 2
        
        # Lock renewal
        self.last_lock_renewal = 0
        self.lock_renewal_interval = 10  # Rinnova ogni 10s invece di ogni 2s
        
        self._heartbeat_lock = threading.Lock()

        logger.info("✅ HAManager inizializzato")
    
    def set_application(self, app):
        """Imposta Application"""
        with self.app_lock:
            if self.app is not None:
                logger.warning("⚠️ Application già impostata")
                return
            self.app = app
            logger.info("✅ Application impostata")
    
    def start_as_standby(self):
        """Avvia in modalità standby"""
        if self.running:
            logger.warning("⚠️ Già in esecuzione")
            return
        
        self.state = "STANDBY"
        self.running = True
        
        # Bootstrap check
        logger.info("🔍 Bootstrap: verifico leadership...")
        if self._can_bootstrap_as_leader():
            logger.info("🚀 Nessun leader, divento LEADER")
            self._become_leader()
        else:
            logger.info("💤 Leader esistente, resto STANDBY")
        
        # Thread controllo principale
        self.control_thread = threading.Thread(
            target=self._control_loop,
            daemon=True,
            name="HAManager-Control"
        )
        self.control_thread.start()
        
        logger.info("💤 Avviato in modalità STANDBY")

    async def _control_loop(self):
        """Control loop OTTIMIZZATO"""
        health_counter = 0
        cleanup_counter = 0
        
        while self.running and self.state != "STOPPING":
            try:
                # Health check ogni minuto
                health_counter += 1
                if health_counter >= 60:
                    storage._check_network_health()
                    health_counter = 0
                
                # Aggiorna heartbeat sempre
                self._update_heartbeat()
                
                # Rinnova lock solo se leader E ogni 10 secondi
                if self.is_leader:
                    now = time.time()
                    if now - self.last_lock_renewal >= self.lock_renewal_interval:
                        if not self._renew_leadership():
                            logger.error("❌ Perso leadership!")
                            self._become_standby()
                        self.last_lock_renewal = now
                
                # Check leadership ogni 5 secondi
                now = time.time()
                if now - self.last_leadership_check >= self.leadership_check_interval:
                    self.last_leadership_check = now
                    
                    if not self.is_leader:  # Solo se NON sono leader
                        current_state = self._check_leadership_state()
                        
                        if current_state == "SHOULD_BE_LEADER":
                            self.consecutive_leader_checks += 1
                            
                            if self.consecutive_leader_checks >= self.required_consecutive_checks:
                                logger.info(f"👑 Posso diventare LEADER")
                                self._become_leader()
                        else:
                            self.consecutive_leader_checks = 0
                
                cleanup_counter += 1
                if cleanup_counter >= 300:  # 5 minuti
                    self._cleanup_orphaned_locks()
                    cleanup_counter = 0

                log_activity_counter += 1
                if log_activity_counter >= 300:  # 5 minuti (1s * 300)
                    logger.info(
                        f"📊 HA Status: leader={self.is_leader}, "
                        f"state={self.state}, "
                        f"polling={self.polling_active}, "
                        f"consecutive_checks={self.consecutive_leader_checks}"
                    )
                    log_activity_counter = 0

                time.sleep(1)
                
            except Exception as e:
                logger.error(f"❌ Errore control loop: {e}", exc_info=True)
                time.sleep(5)

    def _cleanup_orphaned_locks(self):
        """Pulisce lock di server morti"""
        import sqlite3
        
        try:
            conn = sqlite3.connect(str(storage.db_path), timeout=10.0)
            cursor = conn.cursor()
            
            # Trova tutti i lock
            cursor.execute("SELECT key, value FROM storage WHERE key LIKE 'lock_%'")
            locks = cursor.fetchall()
            
            for key, value in locks:
                try:
                    lock_data = pickle.loads(value)
                    lock_owner = lock_data.get('server_id', 'unknown')
                    lock_age = time.time() - lock_data.get('timestamp', 0)
                    
                    # ✅ Se lock > 5 minuti, verifica heartbeat
                    if lock_age > 300:
                        hb_key = f"heartbeat_{lock_owner}"
                        cursor.execute('SELECT value FROM storage WHERE key = ?', (hb_key,))
                        hb_row = cursor.fetchone()
                        
                        if hb_row:
                            hb_data = pickle.loads(hb_row[0])
                            hb_age = time.time() - hb_data.get('timestamp', 0)
                            
                            if hb_age > 300:  # Server morto da 5+ minuti
                                cursor.execute('DELETE FROM storage WHERE key = ?', (key,))
                                logger.warning(f"🧹 Rimosso lock orfano di {lock_owner} (age: {lock_age:.0f}s)")
                        else:
                            # Nessun heartbeat = server morto
                            cursor.execute('DELETE FROM storage WHERE key = ?', (key,))
                            logger.warning(f"🧹 Rimosso lock orfano di {lock_owner} (no heartbeat)")
                except:
                    pass
            
            conn.commit()
            conn.close()
            
        except Exception as e:
            logger.error(f"❌ Errore cleanup lock orfani: {e}")

    def _can_bootstrap_as_leader(self) -> bool:
        """Verifica se può diventare leader immediatamente (bootstrap)"""
        import sqlite3
        
        lock_key = f"lock_{LOCK_FILE}"
        
        try:
            conn = sqlite3.connect(str(storage.db_path), timeout=10.0, check_same_thread=False)
            cursor = conn.cursor()
            
            # Leggi lock
            cursor.execute('SELECT value FROM storage WHERE key = ?', (lock_key,))
            row = cursor.fetchone()
            
            if not row:
                # Nessun lock = posso diventare leader
                conn.close()
                logger.info("✅ Bootstrap: nessun lock esistente")
                return True
            
            try:
                lock_data = pickle.loads(row[0])
                lock_owner = lock_data.get('server_id', 'unknown')
                lock_age = time.time() - lock_data.get('timestamp', 0)
                
                # Lock troppo vecchio (> 60s) = posso forzare
                if lock_age > 60:
                    logger.warning(f"🚨 Bootstrap: lock di {lock_owner} VECCHIO ({lock_age:.0f}s), FORZO leadership")
                    
                    # Elimina lock vecchio
                    cursor.execute('DELETE FROM storage WHERE key = ?', (lock_key,))
                    conn.commit()
                    conn.close()
                    return True
                
                # Lock recente = c'è già un leader attivo
                logger.info(f"⏳ Bootstrap: leader attivo {lock_owner} (lock age: {lock_age:.0f}s)")
                conn.close()
                return False
                
            except Exception as e:
                logger.error(f"❌ Errore parsing lock bootstrap: {e}")
                # In caso di errore, forza comunque
                conn.close()
                return True
        
        except Exception as e:
            logger.error(f"❌ Errore bootstrap check: {e}")
            return True  # In caso di errore, prova comunque
            
    def stop(self):
        """Ferma HA manager"""
        logger.info("🛑 Arresto HA Manager...")
        
        self.state = "STOPPING"
        self.running = False
        
        if self.is_leader:
            self._become_standby()
        
        # Aspetta thread
        if hasattr(self, 'control_thread') and self.control_thread.is_alive():
            self.control_thread.join(timeout=5)
        
        if self.main_loop_thread and self.main_loop_thread.is_alive():
            if self.main_loop:
                self.main_loop.call_soon_threadsafe(self.main_loop.stop)
            self.main_loop_thread.join(timeout=10)
        
        logger.info("✅ HA Manager fermato")
    
    def _stop_polling_safe(self):
        """Stop polling (idempotente) - VERSIONE SEMPLIFICATA"""
        if not self.polling_active:
            logger.debug("💤 Polling già fermo")
            return
        
        logger.info("🛑 Fermo polling...")
        
        try:
            # ✅ FIX: NON creare nuovi event loop
            # Setta solo i flag, lascia che i loop si fermino da soli
            
            # 1. Stop monitoring loop
            if self.monitoring_loop:
                self.monitoring_loop.running = False
                logger.info("✅ Monitoring loop: stop richiesto")
            
            # 2. Stop updater
            if self.app and self.app.updater and self.app.updater.running:
                # ✅ NON creare async def qui dentro
                # Lascia che si fermi al prossimo check
                logger.info("✅ Updater: stop richiesto")
            
            self.polling_active = False
            logger.info("✅ Polling fermato (flag impostati)")
            
        except Exception as e:
            logger.error(f"❌ Errore stop polling: {e}", exc_info=True)
            
    async def _standby_control_loop(self):
        """Loop di controllo - CON FIX PRIMO AVVIO"""
        if sys.platform == "win32":
            asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
        
        health_counter = 0
        first_check = True  # ✅ Flag per primo check
        
        while self.running and self.state != "STOPPING":
            try:
                # Health check periodico
                health_counter += 1
                if health_counter >= 60:
                    storage._check_network_health()
                    health_counter = 0
                
                # Aggiorna heartbeat
                self._update_heartbeat()
                
                # ✅ RINNOVA LOCK SE GIÀ LEADER
                if self.is_leader:
                    if not self._renew_leadership():
                        logger.error("❌ IMPOSSIBILE RINNOVARE LOCK")
                
                # ✅ THROTTLE: Check leadership ogni 5s
                now = time.time()
                if now - self.last_leadership_check < self.leadership_check_interval:
                    time.sleep(1)
                    continue
                
                self.last_leadership_check = now
                
                # ✅ VERIFICA STATO
                current_state = self._check_leadership_state()
                
                if current_state == "SHOULD_BE_LEADER":
                    self.consecutive_leader_checks += 1
                    
                    # ✅ FIX: Al primo check, NON richiedere checks consecutivi
                    required_checks = 1 if first_check else self.required_consecutive_checks
                    
                    if self.consecutive_leader_checks >= required_checks:
                        if not self.is_leader:
                            logger.info(f"👑 Diventando LEADER (checks: {self.consecutive_leader_checks}/{required_checks})")
                            self._become_leader()
                            first_check = False  # ✅ Disabilita modalità "primo check"
                        else:
                            if not self.polling_active:
                                self._ensure_polling_active()
                
                elif current_state == "SHOULD_BE_STANDBY":
                    self.consecutive_leader_checks = 0
                    first_check = False
                    
                    if self.is_leader:
                        self._become_standby()
                
                else:  # "UNKNOWN"
                    self.consecutive_leader_checks = 0
                    logger.debug("⚪ Stato leadership sconosciuto")
                
                time.sleep(5)
                
            except Exception as e:
                logger.error(f"❌ Errore control loop: {e}", exc_info=True)
                self.consecutive_leader_checks = 0
                time.sleep(10)

    def _check_leadership_state(self) -> str:
        """Verifica stato leadership con TOLLERANZA AUMENTATA"""
        import sqlite3
        
        lock_key = f"lock_{LOCK_FILE}"
        
        try:
            conn = sqlite3.connect(str(storage.db_path), timeout=10.0, check_same_thread=False)
            cursor = conn.cursor()
            
            cursor.execute('SELECT value FROM storage WHERE key = ?', (lock_key,))
            row = cursor.fetchone()
            
            if not row:
                logger.info("🔓 Nessun lock trovato → Posso diventare LEADER")
                conn.close()
                return "SHOULD_BE_LEADER"
            
            try:
                lock_data = pickle.loads(row[0])
                lock_owner = lock_data.get('server_id', 'unknown')
                lock_timestamp = lock_data.get('timestamp', 0)
                lock_age = time.time() - lock_timestamp
                
                # ✅ FIX: TOLLERANZA 120s invece di 60s
                DEADLOCK_TIMEOUT = 120  # ← Era 60
                
                if lock_owner == SERVER_ID:
                    if lock_age < FAILOVER_TIMEOUT * 3:
                        logger.debug(f"✅ Lock è mio e valido ({lock_age:.1f}s)")
                        conn.close()
                        return "SHOULD_BE_LEADER"
                    else:
                        logger.error(f"🚨 Lock mio MOLTO vecchio ({lock_age:.1f}s)")
                        conn.close()
                        return "SHOULD_BE_LEADER"
                
                logger.info(f"👁️ Lock appartiene a {lock_owner} (age: {lock_age:.1f}s)")
                
                # ✅ DEADLOCK detection con tolleranza aumentata
                if lock_age > DEADLOCK_TIMEOUT:
                    logger.warning(f"🚨 DEADLOCK rilevato: lock vecchio {lock_age:.1f}s")
                    watchdog.report_error('database')
                    conn.close()
                    return "SHOULD_BE_LEADER"
                
                # ✅ Verifica heartbeat
                if lock_age >= FAILOVER_TIMEOUT:
                    logger.warning(f"⚠️ Lock scaduto ({lock_age:.1f}s), verifico heartbeat...")
                    
                    heartbeat_key = f"heartbeat_{lock_owner}"
                    cursor.execute('SELECT value FROM storage WHERE key = ?', (heartbeat_key,))
                    hb_row = cursor.fetchone()
                    
                    if hb_row:
                        try:
                            hb_data = pickle.loads(hb_row[0])
                            hb_age = time.time() - hb_data.get('timestamp', 0)
                            
                            # ✅ Tolleranza 90s invece di 60s
                            if hb_age < 90:
                                logger.info(f"✅ Leader {lock_owner} vivo (heartbeat {hb_age:.1f}s fa)")
                                conn.close()
                                return "SHOULD_BE_STANDBY"
                            else:
                                logger.warning(f"💀 Leader {lock_owner} morto (heartbeat {hb_age:.1f}s fa)")
                        except Exception as e:
                            logger.warning(f"⚠️ Heartbeat corrotto: {e}")
                    else:
                        logger.warning(f"⚠️ Nessun heartbeat per {lock_owner}")
                    
                    conn.close()
                    return "SHOULD_BE_LEADER"
                
                logger.debug(f"💤 Lock valido di {lock_owner}, rimango STANDBY")
                conn.close()
                return "SHOULD_BE_STANDBY"
                
            except Exception as e:
                logger.error(f"❌ Errore parsing lock: {e}", exc_info=True)
                conn.close()
                return "UNKNOWN"
        
        except Exception as e:
            logger.error(f"❌ Errore check leadership: {e}", exc_info=True)
            return "UNKNOWN"
            
    def _become_leader(self):
        """Diventa leader con VERIFICA ATOMICA"""
        logger.info(f"👑 {SERVER_ID} tenta acquisizione leadership...")
        
        # ✅ ACQUISIZIONE ATOMICA
        if not self._acquire_leadership():
            logger.error("❌ Impossibile acquisire lock (altro server più veloce)")
            return
        
        # ✅ VERIFICA DOPPIA che siamo effettivamente leader
        time.sleep(0.5)  # Piccola pausa per race condition
        lock_owner = storage.get_lock_owner(LOCK_FILE)
        
        if lock_owner != SERVER_ID:
            logger.error(f"❌ Race condition rilevata! Lock appartiene a {lock_owner}")
            self.is_leader = False
            return
        
        self.is_leader = True
        self.state = "LEADER"
        
        # Avvia polling
        if not self.polling_active:
            self._start_main_event_loop()
        
        logger.info(f"✅ {SERVER_ID} è ora LEADER")
    
    def _start_main_event_loop(self):
        """Avvia UN SOLO event loop principale"""
        if self.main_loop_thread and self.main_loop_thread.is_alive():
            logger.warning("⚠️ Event loop già attivo")
            return
        
        self.main_loop_thread = threading.Thread(
            target=self._run_main_loop,
            daemon=True,
            name="MainEventLoop"
        )
        self.main_loop_thread.start()
        
        # Aspetta che il loop sia pronto
        for _ in range(50):  # Max 5 secondi
            if self.main_loop and self.polling_active:
                break
            time.sleep(0.1)

    def _run_main_loop(self):
        """Esegue event loop principale - VERSIONE ROBUSTA"""
        try:
            # ✅ FIX: FORZA policy PRIMA di creare loop
            if sys.platform == "win32":
                asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
            
            # ✅ Chiudi loop esistente se c'è
            try:
                old_loop = asyncio.get_event_loop()
                if not old_loop.is_closed():
                    old_loop.close()
            except:
                pass
            
            # ✅ Crea NUOVO loop
            self.main_loop = asyncio.new_event_loop()
            asyncio.set_event_loop(self.main_loop)
            
            logger.info(f"🔄 Event loop principale creato: {id(self.main_loop)}")
            
            # ✅ Esegui startup
            self.main_loop.run_until_complete(self._async_startup())
            
            # ✅ Keep alive loop
            self.main_loop.run_until_complete(self._keep_alive())
            
        except Exception as e:
            logger.error(f"❌ Errore main loop: {e}", exc_info=True)
        finally:
            self.polling_active = False
            
            # ✅ Cleanup FORZATO
            try:
                if self.main_loop and not self.main_loop.is_closed():
                    # Cancella task pendenti
                    pending = asyncio.all_tasks(self.main_loop)
                    for task in pending:
                        task.cancel()
                    
                    # Aspetta cancellazione
                    try:
                        self.main_loop.run_until_complete(
                            asyncio.gather(*pending, return_exceptions=True)
                        )
                    except:
                        pass
                    
                    self.main_loop.close()
                    logger.info("✅ Event loop chiuso")
            except Exception as e:
                logger.error(f"❌ Errore cleanup loop: {e}")
            
            self.main_loop = None

    async def _keep_alive(self):
        """Keep alive loop con gestione cancellazione"""
        try:
            while self.running and self.is_leader:
                await asyncio.sleep(1)
                
                # Check se dobbiamo fermarci
                if not self.is_leader or not self.running:
                    break
        except asyncio.CancelledError:
            logger.info("📛 Keep alive cancellato")
        finally:
            # Cleanup sempre
            await self._async_cleanup()
            
    async def _async_cleanup(self):
        """Cleanup asincrono COMPLETO"""
        logger.info("🧹 Cleanup componenti...")
        
        try:
            # 1. Stop Gist Logger
            if self.gist_logger_started:
                await gist_logger.stop()
                self.gist_logger_started = False
                logger.info("✅ Gist Logger fermato")
            
            # 2. Stop MonitoringLoop
            if self.monitoring_loop:
                await self.monitoring_loop.stop()
                logger.info("✅ Monitoring fermato")
            
            # 3. Stop Telegram
            if self.app:
                if self.app.updater and self.app.updater.running:
                    await self.app.updater.stop()
                
                if self.app.running:
                    await self.app.stop()
                
                logger.info("✅ Telegram fermato")
                
        except Exception as e:
            logger.error(f"❌ Errore cleanup: {e}")
    
    async def _recover_pending_reboots(self):
        """Recupera riavvii pendenti dopo failover"""
        logger.info("🔄 Recupero riavvii pendenti...")
        
        try:
            all_reboots = pending_reboots.get_all()
            recovered = 0
            
            for reboot_id, info in all_reboots.items():
                # Verifica se è nostro
                if info.get('server_id') != SERVER_ID:
                    continue
                    
                service_id = info['service_id']
                service_name = info['service_name']
                owner_id = info['owner_id']
                
                # Notifica recupero
                try:
                    await self.app.bot.send_message(
                        chat_id=owner_id,
                        text=f"🔄 <b>RIAVVIO RECUPERATO</b>\n\n"
                             f"📛 Servizio: {service_name}\n"
                             f"⚠️ Recuperato dopo restart",
                        parse_mode='HTML'
                    )
                    recovered += 1
                except:
                    pass
                
                # Rimuovi dalla coda
                pending_reboots.remove(reboot_id)
            
            if recovered > 0:
                logger.info(f"✅ Recuperati {recovered} riavvii pendenti")
                
        except Exception as e:
            logger.error(f"❌ Errore recupero riavvii: {e}")

    async def _async_startup(self):
        """Startup asincrono COMPLETO"""
        try:
            if not self.app:
                logger.error("❌ App non disponibile")
                return
            
            # 1. Avvia MonitoringLoop (che include i check servizi/websites/API)
            self.monitoring_loop = MonitoringLoop(self.app)
            await self.monitoring_loop.start()
            logger.info("✅ Monitoring avviato (servizi, websites, REST API)")
            
            # 2. Avvia Gist Logger se abilitato
            if GIST_ENABLED and not self.gist_logger_started:
                await gist_logger.start()
                self.gist_logger_started = True
                logger.info(f"✅ Gist Logger avviato (intervallo: {gist_logger.upload_interval}s)")
            
            # 3. Recupera riavvii pendenti
            await self._recover_pending_reboots()
            
            # 4. Avvia polling Telegram
            if not self.app.running:
                await self.app.initialize()
                await self.app.start()
            
            await self.app.updater.start_polling(
                allowed_updates=Update.ALL_TYPES,
                drop_pending_updates=False
            )
            
            self.polling_active = True
            logger.info("✅ Polling Telegram avviato")
            
            # 5. Notifica admin
            try:
                await self._notify_leadership_acquired()
            except:
                pass  # Non critico
            
        except Exception as e:
            logger.error(f"❌ Errore async startup: {e}", exc_info=True)
            raise

    def _become_standby(self):
        """Diventa standby con shutdown pulito"""
        logger.info(f"💤 {SERVER_ID} diventa STANDBY...")
        
        # ✅ FIX: Segnala stop PRIMA di fermare il loop
        self.is_leader = False
        self.state = "STANDBY"
        
        # Ferma event loop principale se esiste
        if self.main_loop and not self.main_loop.is_closed():
            # Schedula stop sicuro
            self.main_loop.call_soon_threadsafe(self._schedule_stop)
            
            # Aspetta che si fermi
            timeout = time.time() + 5
            while self.main_loop and not self.main_loop.is_closed() and time.time() < timeout:
                time.sleep(0.1)
        
        # Rilascia lock
        self._release_leadership()
        
        self.polling_active = False
        
        logger.info(f"✅ {SERVER_ID} è ora STANDBY")

    def _schedule_stop(self):
        """Schedula stop sicuro del loop"""
        if self.main_loop and not self.main_loop.is_closed():
            # Cancella tutti i task pendenti
            for task in asyncio.all_tasks(self.main_loop):
                task.cancel()
            # Poi ferma il loop
            self.main_loop.stop()

    def _ensure_polling_active(self):
        """Assicura che il polling sia attivo - VERSIONE ROBUSTA"""
        if self.polling_active:
            logger.debug("✅ Polling già attivo")
            return
        
        # ✅ CHECK: App disponibile?
        if not self.app:
            logger.error("❌ Application non disponibile, impossibile avviare polling")
            return
        
        # ✅ COOLDOWN
        now = time.time()
        if now - self.last_polling_start_attempt < self.polling_start_cooldown:
            remaining = self.polling_start_cooldown - (now - self.last_polling_start_attempt)
            logger.warning(f"⏳ Polling start cooldown: {remaining:.0f}s")
            return
        
        self.last_polling_start_attempt = now
        
        logger.info("🚀 Avvio polling...")
        
        try:
            # ✅ FIX: Verifica che monitoring loop non sia già avviato
            if not self.monitoring_loop or not self.monitoring_loop.running:
                self.monitoring_loop = MonitoringLoop(self.app)
                
                # Avvia in thread separato
                def start_monitoring():
                    if sys.platform == "win32":
                        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
                    
                    loop = asyncio.new_event_loop()
                    asyncio.set_event_loop(loop)
                    
                    try:
                        loop.run_until_complete(self.monitoring_loop.start())
                    except Exception as e:
                        logger.error(f"❌ Errore start monitoring: {e}")
                    finally:
                        try:
                            loop.close()
                        except:
                            pass
                
                threading.Thread(target=start_monitoring, daemon=True, name="MonitoringLoop").start()
                logger.info("✅ Monitoring loop avviato")
            else:
                logger.info("✅ Monitoring loop già running")
            
            # ✅ FIX: Avvia updater SOLO se non è già running
            if self.app:
                async def start_updater():
                    try:
                        # ✅ Verifica stato prima di avviare
                        if not self.app.running:
                            logger.warning("⚠️ App non running, inizializzo prima...")
                            await self.app.initialize()
                            await self.app.start()
                        
                        if not self.app.updater.running:
                            await self.app.updater.start_polling(
                                allowed_updates=Update.ALL_TYPES,
                                drop_pending_updates=False
                            )
                            logger.info("✅ Telegram polling avviato")
                        else:
                            logger.info("✅ Telegram polling già attivo")
                            
                    except Exception as e:
                        logger.error(f"❌ Errore start updater: {e}")
                
                # Esegui in thread separato
                def run_updater():
                    if sys.platform == "win32":
                        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
                    
                    loop = asyncio.new_event_loop()
                    asyncio.set_event_loop(loop)
                    
                    try:
                        loop.run_until_complete(start_updater())
                    finally:
                        try:
                            loop.close()
                        except:
                            pass
                
                threading.Thread(target=run_updater, daemon=True, name="Updater").start()
            
            self.polling_active = True
            logger.info("✅ Polling avviato con successo")
            
        except Exception as e:
            logger.error(f"❌ Errore avvio polling: {e}", exc_info=True)
            self.polling_active = False

    def _acquire_leadership(self) -> bool:
        """Acquisisce lock di leadership con TIMESTAMP CORRETTO"""
        import sqlite3
        
        lock_key = f"lock_{LOCK_FILE}"
        
        try:
            # ✅ FIX: Usa timeout più generoso
            conn = sqlite3.connect(str(storage.db_path), timeout=15.0, check_same_thread=False)
            cursor = conn.cursor()
            
            # ✅ FIX: Timestamp in FLOAT per precisione
            now = time.time()
            
            lock_data = {
                'server_id': SERVER_ID,
                'timestamp': now,  # ✅ Usa now, non time.time() dentro
                'pid': os.getpid(),
                'acquired_at': datetime.now().isoformat()
            }
            
            serialized = pickle.dumps(lock_data)
            
            cursor.execute('''
                INSERT OR REPLACE INTO storage (key, value, updated_at)
                VALUES (?, ?, ?)
            ''', (lock_key, serialized, now))  # ✅ Usa now
            
            conn.commit()
            conn.close()
            
            logger.info(f"🔒 Lock acquisito da {SERVER_ID} (timestamp: {now})")
            return True
            
        except Exception as e:
            logger.error(f"❌ Errore acquisizione lock: {e}")
            return False
            
    def _try_acquire_leadership(self) -> bool:
        """Acquisizione leadership con COMPARE-AND-SWAP atomico"""
        import sqlite3
        
        lock_key = f"lock_{LOCK_FILE}"
        max_attempts = 3
        
        for attempt in range(max_attempts):
            try:
                conn = sqlite3.connect(str(storage.db_path), timeout=10.0, check_same_thread=False)
                cursor = conn.cursor()
                
                # ✅ FIX: BEGIN IMMEDIATE per lock esclusivo immediato
                cursor.execute('BEGIN IMMEDIATE')
                
                try:
                    # Leggi lock esistente
                    cursor.execute('SELECT value, updated_at FROM storage WHERE key = ?', (lock_key,))
                    row = cursor.fetchone()
                    
                    now = time.time()
                    can_acquire = False
                    
                    if not row:
                        # Nessun lock
                        can_acquire = True
                        logger.info("🔓 Nessun lock, posso acquisire")
                    else:
                        try:
                            lock_data = pickle.loads(row[0])
                            lock_owner = lock_data.get('server_id', 'unknown')
                            lock_age = now - lock_data.get('timestamp', 0)
                            
                            # Sono io il owner E lock recente
                            if lock_owner == SERVER_ID and lock_age < FAILOVER_TIMEOUT:
                                can_acquire = True
                                logger.debug(f"✅ Rinnovo mio lock (age: {lock_age:.1f}s)")
                            
                            # Lock scaduto (>60s) o deadlock (>120s)
                            elif lock_age > 120 or (lock_age > 60 and lock_owner != SERVER_ID):
                                # ✅ Verifica heartbeat prima di forzare
                                heartbeat_key = f"heartbeat_{lock_owner}"
                                cursor.execute('SELECT value FROM storage WHERE key = ?', (heartbeat_key,))
                                hb_row = cursor.fetchone()
                                
                                if hb_row:
                                    try:
                                        hb_data = pickle.loads(hb_row[0])
                                        hb_age = now - hb_data.get('timestamp', 0)
                                        
                                        if hb_age > 90:
                                            can_acquire = True
                                            logger.warning(f"🚨 Leader {lock_owner} morto (hb: {hb_age:.1f}s), forzo acquisizione")
                                        else:
                                            logger.info(f"⏳ Leader {lock_owner} vivo (hb: {hb_age:.1f}s), non forzo")
                                    except:
                                        can_acquire = True
                                        logger.warning(f"⚠️ Heartbeat corrotto per {lock_owner}, forzo acquisizione")
                                else:
                                    can_acquire = True
                                    logger.warning(f"⚠️ Nessun heartbeat per {lock_owner}, forzo acquisizione")
                            
                            else:
                                logger.debug(f"💤 Lock valido di {lock_owner} (age: {lock_age:.1f}s)")
                        
                        except Exception as e:
                            logger.warning(f"⚠️ Lock corrotto: {e}, forzo acquisizione")
                            can_acquire = True
                    
                    if can_acquire:
                        # ✅ Scrivi nuovo lock ATOMICAMENTE
                        lock_data = {
                            'server_id': SERVER_ID,
                            'timestamp': now,
                            'pid': os.getpid(),
                            'acquired_at': datetime.now().isoformat(),
                            'attempt': attempt
                        }
                        
                        serialized = pickle.dumps(lock_data)
                        
                        cursor.execute('''
                            INSERT OR REPLACE INTO storage (key, value, updated_at)
                            VALUES (?, ?, ?)
                        ''', (lock_key, serialized, now))
                        
                        conn.commit()
                        logger.info(f"🔒 Lock acquisito da {SERVER_ID} (attempt {attempt+1})")
                        return True
                    else:
                        conn.rollback()
                        return False
                
                except Exception as e:
                    conn.rollback()
                    raise
                
                finally:
                    conn.close()
            
            except sqlite3.OperationalError as e:
                if 'locked' in str(e).lower() and attempt < max_attempts - 1:
                    logger.debug(f"⏳ DB locked, retry {attempt+1}/{max_attempts}")
                    time.sleep(0.5)
                    continue
                else:
                    logger.error(f"❌ Errore acquisizione leadership: {e}")
                    return False
            
            except Exception as e:
                logger.error(f"❌ Errore acquisizione leadership: {e}")
                return False
        
        return False

    def _renew_leadership(self) -> bool:
        """Rinnova lock di leadership SENZA SPAM"""
        # Non loggare ogni rinnovo riuscito
        success = self._try_acquire_leadership()
        if not success:
            logger.error("❌ Impossibile rinnovare leadership")
        return success
    
    def _release_leadership(self):
        """Rilascia lock"""
        import sqlite3
        
        lock_key = f"lock_{LOCK_FILE}"
        
        try:
            conn = sqlite3.connect(str(storage.db_path), timeout=5.0)
            cursor = conn.cursor()
            cursor.execute('DELETE FROM storage WHERE key = ?', (lock_key,))
            conn.commit()
            conn.close()
            
            logger.info(f"🔓 Lock rilasciato da {SERVER_ID}")
            
        except Exception as e:
            logger.error(f"❌ Errore rilascio lock: {e}")
    
    def _update_heartbeat(self):
        """Aggiorna heartbeat con LOCK"""
        with self._heartbeat_lock:  # ✅ Thread-safe
            heartbeat_key = f"heartbeat_{SERVER_ID}"
            heartbeat_data = {
                'server_id': SERVER_ID,
                'timestamp': time.time(),
                'is_leader': self.is_leader,
                'pid': os.getpid(),
                'state': self.state,
                'polling_active': self.polling_active
            }
            
            # ✅ RETRY in caso di failure
            for attempt in range(3):
                if storage.save_pickle(heartbeat_key, heartbeat_data):
                    return
                time.sleep(0.1)
            
            logger.warning(f"⚠️ Heartbeat update fallito dopo 3 tentativi")
    
    def _start_polling_safe(self):
        """Wrapper sicuro per start_polling"""
        try:
            self._start_polling()
        except Exception as e:
            logger.error(f"❌ Errore start_polling_safe: {e}", exc_info=True)
    
    def _start_polling(self):
        """Avvia polling Telegram - CREA Application qui"""
        if self.polling_task:
            return
        
        logger.info("🚀 Avvio polling Telegram...")
        
        try:
            def run_polling_thread():
                """Thread function - CREA Application con event loop corretto"""
                # ✅ DEFINISCI QUI thread_start_time
                thread_start_time = time.time()
                max_thread_lifetime = 1800  # 30 minuti
                
                # ✅ FORZA WindowsSelectorEventLoopPolicy
                if sys.platform == "win32":
                    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
                
                # ✅ Crea NUOVO event loop
                loop = asyncio.new_event_loop()
                asyncio.set_event_loop(loop)
                
                logger.info(f"🔄 Event loop creato: {id(loop)}, closed={loop.is_closed()}")
                
                async def polling_lifecycle():
                    """Gestisce lifecycle"""
                    monitoring = None
                    
                    try:
                        # ✅ CREA APPLICATION QUI con event loop corretto
                        from telegram.request import HTTPXRequest
                        
                        request = HTTPXRequest(
                            connection_pool_size=8,
                            connect_timeout=10.0,
                            read_timeout=30.0,
                            write_timeout=30.0,
                            pool_timeout=10.0
                        )
                        
                        app = Application.builder()\
                            .token(TELEGRAM_BOT_TOKEN)\
                            .request(request)\
                            .build()
                        
                        # Salva in self per altri metodi
                        self.app = app
                        
                        logger.info("✅ Application creata")
                        
                        # Registra handlers
                        self._register_handlers()
                        
                        # 1. AVVIA MONITORING
                        monitoring = MonitoringLoop(app)
                        await monitoring.start()
                        app.bot_data['monitoring'] = monitoring
                        logger.info("✅ Monitoring avviato")
                        
                        # 2. INIZIALIZZA APPLICATION
                        await app.initialize()
                        logger.info("✅ Application inizializzata")
                        
                        # 3. AVVIA APPLICATION
                        await app.start()
                        logger.info("✅ Application avviata")
                        
                        # 4. AVVIA UPDATER
                        await app.updater.start_polling(
                            allowed_updates=Update.ALL_TYPES,
                            drop_pending_updates=False
                        )
                        logger.info("✅ Polling avviato")
                        
                        # 5. LOOP PRINCIPALE
                        loop_start = time.time()
                        
                        logger.info("🔄 Entrato nel loop principale polling")
                        
                        while not shutdown_handler.shutdown_requested and self.running:
                            await asyncio.sleep(1)
                            
                            # ✅ CHECK TIMEOUT (usa thread_start_time dalla closure)
                            if time.time() - thread_start_time > max_thread_lifetime:
                                logger.error("🚨 Thread polling TIMEOUT - esco dal loop")
                                break
                            
                            try:
                                watchdog.heartbeat()
                            except:
                                pass
                        
                        logger.info("🛑 Shutdown richiesto")
                        
                    except Exception as e:
                        logger.error(f"❌ Errore polling lifecycle: {e}", exc_info=True)
                    
                    finally:
                        logger.info("🧹 Cleanup polling...")
                        
                        # Stop monitoring
                        if monitoring:
                            try:
                                await monitoring.stop()
                                logger.info("✅ Monitoring fermato")
                            except Exception as e:
                                logger.error(f"❌ Errore stop monitoring: {e}")
                        
                        # Stop updater
                        if self.app:
                            try:
                                if self.app.updater and self.app.updater.running:
                                    await self.app.updater.stop()
                                    logger.info("✅ Updater fermato")
                            except Exception as e:
                                logger.error(f"❌ Errore stop updater: {e}")
                            
                            # Stop application
                            try:
                                if self.app.running:
                                    await self.app.stop()
                                    logger.info("✅ Application fermata")
                            except Exception as e:
                                logger.error(f"❌ Errore stop application: {e}")
                            
                            # Shutdown
                            try:
                                await self.app.shutdown()
                                logger.info("✅ Application shutdown")
                            except Exception as e:
                                logger.error(f"❌ Errore shutdown: {e}")
                            
                            # Reset
                            self.app = None
                
                # ESEGUI lifecycle
                try:
                    loop.run_until_complete(polling_lifecycle())
                except Exception as e:
                    logger.error(f"❌ Errore lifecycle: {e}", exc_info=True)
                finally:
                    # CLEANUP LOOP
                    try:
                        pending = asyncio.all_tasks(loop)
                        if pending:
                            for task in pending:
                                task.cancel()
                            try:
                                loop.run_until_complete(
                                    asyncio.gather(*pending, return_exceptions=True)
                                )
                            except:
                                pass
                        
                        if not loop.is_closed():
                            loop.close()
                            logger.info("✅ Event loop chiuso")
                    except Exception as e:
                        logger.error(f"❌ Errore cleanup: {e}")
            
            # Avvia thread
            self.polling_task = threading.Thread(target=run_polling_thread, daemon=True)
            self.polling_task.start()
            logger.info("✅ Polling thread avviato")
            
        except Exception as e:
            logger.error(f"❌ Errore start_polling: {e}", exc_info=True)

    def _stop_polling(self):
        """Ferma polling Telegram"""
        if not self.app:
            logger.debug("⚠️ App non disponibile per stop polling")
            return
        
        logger.info("🛑 Fermo polling Telegram...")
        
        try:
            # ✅ 1. SEGNALA STOP
            self.running = False
            shutdown_handler.shutdown_requested = True
            
            # ✅ 2. ASPETTA THREAD CON TIMEOUT GENEROSO
            if self.polling_task and self.polling_task.is_alive():
                logger.info("⏳ Aspetto thread polling...")
                self.polling_task.join(timeout=30)  # ← Aumentato da 20 a 30
                
                if self.polling_task.is_alive():
                    logger.warning("⚠️ Polling thread non terminato (timeout)")
                else:
                    logger.info("✅ Polling thread terminato")
            
            # ✅ 3. RIMUOVI HANDLERS
            try:
                self._unregister_handlers()
            except Exception as e:
                logger.error(f"❌ Errore unregister handlers: {e}")
            
            # ✅ 4. CLEANUP
            self.polling_task = None
            
            # ✅ 5. RESET FLAG
            shutdown_handler.shutdown_requested = False
            
            logger.info("✅ Polling fermato")
            
        except Exception as e:
            logger.error(f"❌ Errore stop polling: {e}", exc_info=True)
            
    def _register_handlers(self):
        """Registra handlers (chiamato UNA VOLTA all'avvio)"""
        if not self.app:
            logger.error("❌ Application non disponibile")
            return
        
        # Pulisci handlers esistenti
        self.app.handlers.clear()
        
        logger.info("📝 Registrazione handlers...")
        
        self.app.add_handler(CommandHandler("start", start_command))
        self.app.add_handler(CommandHandler("menu", menu_command))
        self.app.add_handler(CommandHandler("help", help_command))
        self.app.add_handler(CommandHandler("status", status_command))
        self.app.add_handler(CommandHandler("myid", myid_command))
        self.app.add_handler(CommandHandler("cancel", cancel_command))
        self.app.add_handler(CommandHandler("pending", pending_requests_command))
        self.app.add_handler(CommandHandler("metrics", metrics_command))
        self.app.add_handler(CommandHandler("healthcheck", healthcheck_command))
        self.app.add_handler(CommandHandler("sync", sync_command))
        self.app.add_handler(CommandHandler("export", export_data_command))
        self.app.add_handler(CommandHandler("logs", logs_command))
        self.app.add_handler(CommandHandler("config", config_command))
        self.app.add_handler(CommandHandler("encryption", encryption_command))
        self.app.add_handler(CommandHandler("switch_leader", switch_leader_command))
        self.app.add_handler(CommandHandler("watchdog", watchdog_command))
        self.app.add_handler(CommandHandler("gistdebug", gist_debug_command))
        
        self.app.add_handler(CallbackQueryHandler(button_callback))
        self.app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text_message))
        self.app.add_error_handler(error_handler)
        
        logger.info("✅ Handlers registrati")
    
    def _unregister_handlers(self):
        """Rimuovi handlers Telegram"""
        try:
            if self.app and hasattr(self.app, 'handlers'):  # ✅ CHECK
                self.app.handlers.clear()
                logger.debug("✅ Handlers rimossi")
            else:
                logger.debug("⚠️ App non disponibile per rimozione handlers")
        except Exception as e:
            logger.error(f"❌ Errore rimozione handlers: {e}")
    
    async def _notify_leadership_acquired(self):
        """Notifica admin"""
        if not self.app:
            return
        
        try:
            admin_id = ADMIN_USER_ID
            if not admin_id:
                return
            
            message = (
                f"👑 <b>LEADERSHIP ACQUIRED</b>\n\n"
                f"Server: <code>{SERVER_ID}</code>\n"
                f"PID: <code>{os.getpid()}</code>\n"
                f"Timestamp: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n\n"
                f"✅ Polling Telegram attivo"
            )
            
            await self.app.bot.send_message(
                chat_id=admin_id,
                text=message,
                parse_mode='HTML'
            )
            
        except Exception as e:
            logger.error(f"❌ Errore notifica: {e}")
    
    def force_leadership_change(self, target_server_id: str = None) -> dict:
        """Forza cambio leadership (admin only) CON CLEANUP"""
        import sqlite3
        
        lock_key = f"lock_{LOCK_FILE}"
        
        try:
            conn = sqlite3.connect(str(storage.db_path), timeout=10.0)
            cursor = conn.cursor()
            
            if target_server_id is None:
                # Release leadership (diventa standby)
                if not self.is_leader:
                    conn.close()
                    return {'success': False, 'error': 'Non sono leader'}
                
                logger.info("🔓 Rilascio leadership, fermo polling...")
                self._stop_polling()
                
                # Elimina lock
                cursor.execute('DELETE FROM storage WHERE key = ?', (lock_key,))
                conn.commit()
                conn.close()
                
                self.is_leader = False
                
                return {
                    'success': True,
                    'action': 'released',
                    'message': f"{SERVER_ID} ha rilasciato la leadership"
                }
            
            else:
                # Force leadership su target_server
                if target_server_id == SERVER_ID:
                    conn.close()
                    return {'success': False, 'error': 'Già questo server'}
                
                # Se ero leader, ferma polling PRIMA
                if self.is_leader:
                    logger.info("🔓 Forzo switch, fermo polling...")
                    self._stop_polling()
                
                # Rimuovi lock attuale
                cursor.execute('DELETE FROM storage WHERE key = ?', (lock_key,))
                
                # Crea lock scaduto per target
                lock_data = {
                    'server_id': target_server_id,
                    'timestamp': time.time() - FAILOVER_TIMEOUT - 5,
                    'pid': 0,
                    'forced': True
                }
                
                serialized = pickle.dumps(lock_data)
                cursor.execute('''
                    INSERT INTO storage (key, value, updated_at)
                    VALUES (?, ?, ?)
                ''', (lock_key, serialized, time.time()))
                
                conn.commit()
                conn.close()
                
                self.is_leader = False
                
                return {
                    'success': True,
                    'action': 'forced',
                    'message': f"Leadership forzata su {target_server_id}",
                    'note': 'Il target acquisirà leadership entro 10 secondi'
                }
        
        except Exception as e:
            logger.error(f"❌ Errore force leadership: {e}")
            return {'success': False, 'error': str(e)}
    
    def get_cluster_status(self) -> dict:
        """Ottieni stato cluster"""
        try:
            heartbeats = {}
            alive_count = 0
            
            import sqlite3
            conn = sqlite3.connect(str(storage.db_path), timeout=5.0)
            cursor = conn.cursor()
            cursor.execute("SELECT key FROM storage WHERE key LIKE 'heartbeat_%'")
            rows = cursor.fetchall()
            conn.close()
            
            for row in rows:
                key = row[0]
                server_id = key.replace('heartbeat_', '')
                try:
                    hb_data = storage.load_pickle(key, {})
                    
                    if hb_data:
                        age = time.time() - hb_data.get('timestamp', 0)
                        is_alive = age < 60
                        
                        heartbeats[server_id] = {
                            'server_id': server_id,
                            'alive': is_alive,
                            'online': is_alive,
                            'age': age,
                            'is_leader': hb_data.get('is_leader', False),
                            'pid': hb_data.get('pid', 0),
                            'state': hb_data.get('state', 'UNKNOWN'),
                            'polling_active': hb_data.get('polling_active', False)
                        }
                        
                        if is_alive:
                            alive_count += 1
                except Exception as e:
                    logger.debug(f"⚠️ Errore lettura heartbeat {server_id}: {e}")
            
            # Aggiungi questo server se non presente
            if SERVER_ID not in heartbeats:
                heartbeats[SERVER_ID] = {
                    'server_id': SERVER_ID,
                    'alive': True,
                    'online': True,
                    'age': 0,
                    'is_leader': self.is_leader,
                    'pid': os.getpid(),
                    'state': self.state,
                    'polling_active': self.polling_active
                }
                alive_count += 1
            
            total_count = len(heartbeats)
            
            # Lista active_servers
            active_servers_list = []
            for server_id, info in heartbeats.items():
                active_servers_list.append({
                    'server_id': server_id,
                    'online': info.get('alive', False),
                    'is_leader': info.get('is_leader', False),
                    'age': info.get('age', 0),
                    'pid': info.get('pid', 0),
                    'state': info.get('state', 'UNKNOWN'),
                    'polling_active': info.get('polling_active', False),
                    'handlers_active': info.get('is_leader', False) and self.app is not None
                })
            
            # Lock owner
            try:
                lock_owner = storage.get_lock_owner(LOCK_FILE) or 'unknown'
            except:
                lock_owner = 'unknown'
            
            return {
                'current_server': SERVER_ID,
                'is_leader': self.is_leader,
                'state': self.state,
                'lock_owner': lock_owner,
                'servers': heartbeats,
                'active_servers': active_servers_list,
                'total_servers': total_count,
                'alive_servers': alive_count,
                'dead_servers': total_count - alive_count,
                'failover_timeout': FAILOVER_TIMEOUT,
                'handlers_registered': self.app is not None,
                'polling_active': self.polling_active,
            }
            
        except Exception as e:
            logger.error(f"❌ Errore get_cluster_status: {e}", exc_info=True)
            
            fallback_server = {
                'server_id': SERVER_ID,
                'alive': True,
                'online': True,
                'age': 0,
                'is_leader': self.is_leader,
                'pid': os.getpid(),
                'state': self.state,
                'polling_active': self.polling_active,
                'handlers_active': self.is_leader and self.app is not None
            }
            
            return {
                'current_server': SERVER_ID,
                'is_leader': self.is_leader,
                'state': self.state,
                'lock_owner': 'unknown',
                'servers': {SERVER_ID: fallback_server},
                'active_servers': [fallback_server],
                'total_servers': 1,
                'alive_servers': 1,
                'dead_servers': 0,
                'failover_timeout': FAILOVER_TIMEOUT,
                'handlers_registered': False,
                'polling_active': self.polling_active,
            }

# ✅ Istanza globale
ha_manager = HAManager()

# ===== GESTIONE UTENTI =====
class UserManager:
    @staticmethod
    def init_admin():
        users = storage.load_pickle(USERS_FILE, {})
        admin_id = int(CHAT_ID)
        
        if admin_id not in users:
            users[admin_id] = {
                'user_id': admin_id,
                'username': 'Admin',
                'status': 'approved',
                'is_admin': True,
                'can_control_switch': True,
                'approved_at': datetime.now().isoformat(),
                'approved_by': 'system'
            }
            storage.save_pickle_atomic(USERS_FILE, users)
            logger.info(f"✅ Admin principale configurato: {admin_id}")
    
    @staticmethod
    def get_user(user_id: int) -> Optional[Dict]:
        users = storage.load_pickle(USERS_FILE, {})
        return users.get(user_id)
    
    @staticmethod
    def is_authorized(user_id: int) -> bool:
        user = UserManager.get_user(user_id)
        return user and user.get('status') == 'approved'
    
    @staticmethod
    def is_admin(user_id: int) -> bool:
        user = UserManager.get_user(user_id)
        return user and user.get('is_admin', False)
    
    @staticmethod
    def can_control_switch(user_id: int) -> bool:
        return UserManager.is_admin(user_id)
    
    @staticmethod
    def add_pending_user(user_id: int, username: str):
        users = storage.load_pickle(USERS_FILE, {})
        
        if user_id not in users:
            users[user_id] = {
                'user_id': user_id,
                'username': sanitize_string(username),
                'status': 'pending',
                'requested_at': datetime.now().isoformat(),
                'is_admin': False,
                'can_control_switch': False
            }
            storage.save_pickle_atomic(USERS_FILE, users)
            logger.info(f"📝 Richiesta accesso: {username} ({user_id})")
    
    @staticmethod
    def approve_user(user_id: int, approved_by: int, is_admin: bool = False) -> bool:
        if not storage.acquire_lock("users.lock", timeout=10):
            return False
        
        try:
            users = storage.load_pickle(USERS_FILE, {})
            
            if user_id in users:
                users[user_id]['status'] = 'approved'
                users[user_id]['is_admin'] = is_admin
                users[user_id]['can_control_switch'] = is_admin
                users[user_id]['approved_at'] = datetime.now().isoformat()
                users[user_id]['approved_by'] = approved_by
                
                storage.save_pickle(USERS_FILE, users)
                logger.info(f"✅ Utente approvato: {user_id} (admin={is_admin})")
                return True
        finally:
            storage.release_lock("users.lock")
        
        return False
    
    @staticmethod
    def reject_user(user_id: int) -> bool:
        if not storage.acquire_lock("users.lock", timeout=10):
            return False
        
        try:
            users = storage.load_pickle(USERS_FILE, {})
            
            if user_id in users:
                del users[user_id]
                storage.save_pickle(USERS_FILE, users)
                
                from service_monitor_singleton import service_monitor
                service_monitor.delete_user_data(user_id)
                
                logger.info(f"❌ Utente rifiutato: {user_id}")
                return True
        finally:
            storage.release_lock("users.lock")
        
        return False
    
    @staticmethod
    def get_pending_users() -> List[Dict]:
        users = storage.load_pickle(USERS_FILE, {})
        pending = []
        
        for user_id, user_data in users.items():
            if user_data.get('status') == 'pending':
                pending.append(user_data)
        
        return pending

# ===== GESTIONE SERVIZI =====
class ServiceMonitor:
    def __init__(self):
        self._cache = None
        self._cache_time = 0
        self._cache_ttl = 30  # ← 30 secondi (era 5) per responsiveness
        self._cache_lock = threading.Lock()
    
    def _get_config(self, force_reload: bool = False) -> Dict:
        """Carica config con cache aggressiva e timeout"""
        now = time.time()
        
        with self._cache_lock:
            # Cache HIT
            if not force_reload and self._cache and (now - self._cache_time) < self._cache_ttl:
                logger.debug(f"📂 Config da cache (age: {now - self._cache_time:.1f}s)")
                return self._cache
            
            # Cache MISS
            logger.debug(f"📂 Config da database...")
            start = time.time()
            
            # ✅ TIMEOUT per evitare hang
            max_wait = 10.0  # 10 secondi max
            config = None
            
            try:
                # Prova caricamento con timeout
                config = storage.load_pickle(CONFIG_FILE, timeout=max_wait)
                
                if not config:
                    # Fallback a default
                    config = {
                        'services': {},
                        'websites': {},
                        'rest_apis': {},
                        'settings': DEFAULT_SETTINGS.copy(),
                        'version': 1
                    }
            except Exception as e:
                logger.error(f"❌ Errore caricamento config: {e}")
                # Usa cache vecchia se disponibile
                if self._cache:
                    logger.warning("⚠️ Uso cache vecchia per errore caricamento")
                    return self._cache
                
                # Altrimenti default
                config = {
                    'services': {},
                    'websites': {},
                    'rest_apis': {},
                    'settings': DEFAULT_SETTINGS.copy(),
                    'version': 1
                }
            
            elapsed = time.time() - start
            logger.debug(f"📂 Config caricata in {elapsed*1000:.0f}ms")
            
            self._cache = config
            self._cache_time = now
        
        return self._cache

    def invalidate_cache(self):
        """Invalida cache dopo modifiche"""
        with self._cache_lock:
            self._cache = None
            self._cache_time = 0
    
    def _save_config(self, config: Dict) -> bool:
        config['last_update'] = time.time()
        config['updated_by'] = SERVER_ID
        config['version'] = 1
        
        if storage.save_pickle_atomic(CONFIG_FILE, config):
            self.invalidate_cache()  # ← Invalida cache
            return True
        
        self._cache = None
        self._cache_time = 0
        return False

    async def check_website(self, website_id: str) -> Optional[str]:
        """Controlla sito web e ritorna hash del contenuto"""
        website = self.get_website(website_id)
        if not website or not website.get('enabled'):
            return None
        
        url = website['url']
        selector = website.get('selector')
        
        try:
            timeout = aiohttp.ClientTimeout(total=30, connect=10)
            
            ssl_context = ssl.create_default_context()
            ssl_context.check_hostname = False
            ssl_context.verify_mode = ssl.CERT_NONE
            
            connector = aiohttp.TCPConnector(ssl=ssl_context, force_close=True)
            
            async with aiohttp.ClientSession(connector=connector, timeout=timeout) as session:
                async with session.get(url, allow_redirects=True, ssl=False) as resp:
                    if resp.status >= 400:
                        logger.warning(f"⚠️ Website {url} status {resp.status}")
                        return None
                    
                    html = await resp.text()
                    
                    # Parsing con BeautifulSoup
                    soup = BeautifulSoup(html, 'html.parser')
                    
                    # Filtra contenuto
                    if selector:
                        try:
                            elements = soup.select(selector)
                            if not elements:
                                logger.warning(f"⚠️ Selettore '{selector}' non trovato in {url}")
                                content = html  # Fallback a tutto
                            else:
                                content = ' '.join([el.get_text() for el in elements])
                        except Exception as e:
                            logger.error(f"❌ Errore parsing selettore '{selector}': {e}")
                            content = html
                    else:
                        content = soup.get_text()
                    
                    # Normalizza (rimuovi spazi multipli, newline)
                    content = ' '.join(content.split())
                    
                    # Hash
                    import hashlib
                    content_hash = hashlib.sha256(content.encode()).hexdigest()
                    
                    return content_hash
        
        except asyncio.TimeoutError:
            logger.warning(f"⏱️ Timeout check website: {url}")
            return None
        except Exception as e:
            logger.error(f"❌ Errore check website {url}: {e}")
            return None

    def get_services(self) -> Dict:
        return self._get_config().get('services', {})
    
    def get_websites(self) -> Dict:
        return self._get_config().get('websites', {})

    def get_rest_apis(self) -> Dict:
        """Ottieni tutti i REST API"""
        return self._get_config().get('rest_apis', {})
    
    def add_rest_api(self, url: str, name: str, owner_id: int, 
                    method: str = 'GET', headers: dict = None, 
                    body: dict = None, expected_status_codes: list = None,
                    monitor_changes: bool = True, 
                    monitor_key: str = None) -> str:  # ✅ NUOVO PARAMETRO
        """Aggiungi nuovo endpoint REST da monitorare"""
        api_id = f"{owner_id}_{int(time.time())}_{name.replace(' ', '_')}"
        
        config = self._get_config(force_reload=True)
        
        if 'rest_apis' not in config:
            config['rest_apis'] = {}
        
        config['rest_apis'][api_id] = {
            'id': api_id,
            'url': url,
            'name': sanitize_string(name),
            'owner_id': owner_id,
            'method': method.upper(),
            'headers': headers or {},
            'body': body,
            'expected_status_codes': expected_status_codes or [200],
            'monitor_changes': monitor_changes,
            'monitor_key': monitor_key,  # ✅ NUOVO CAMPO
            'enabled': True,
            'timeout': 30,
            'created_at': datetime.now().isoformat(),
            'last_check': None,
            'last_status': None,
            'last_notification': 0,
            'check_count': 0
        }
        
        self._save_config(config)
        self.invalidate_cache()
        logger.info(f"➕ REST API aggiunta: {name}")
        return api_id
    
    def get_user_rest_apis(self, user_id: int, include_disabled: bool = False) -> List[Dict]:
        """Ottieni REST API di un utente"""
        apis = self.get_rest_apis()
        user_apis = []
        
        for api_id, api in apis.items():
            if api.get('owner_id') == user_id:
                if include_disabled or api.get('enabled', True):
                    user_apis.append(api)
        
        return user_apis
    
    def get_rest_api(self, api_id: str) -> Optional[Dict]:
        """Ottieni singola REST API"""
        return self.get_rest_apis().get(api_id)
    
    def update_rest_api(self, api_id: str, updates: Dict) -> bool:
        """Aggiorna REST API"""
        config = self._get_config(force_reload=True)
        
        if 'rest_apis' not in config:
            return False
        
        if api_id in config['rest_apis']:
            config['rest_apis'][api_id].update(updates)
            self.invalidate_cache()
            return self._save_config(config)
        
        return False
    
    def delete_rest_api(self, api_id: str) -> bool:
        """Elimina REST API"""
        config = self._get_config(force_reload=True)
        
        if 'rest_apis' not in config:
            return False
        
        if api_id in config['rest_apis']:
            del config['rest_apis'][api_id]
            self._save_config(config)
            self.invalidate_cache()
            logger.info(f"🗑️ REST API eliminata: {api_id}")
            return True
        
        return False
    
    def can_add_rest_api(self, user_id: int) -> bool:
        """Verifica se utente può aggiungere REST API"""
        if UserManager.is_admin(user_id):
            return True
        
        settings = self.get_settings()
        max_apis = settings.get('max_rest_apis_user', 5)
        user_apis = self.get_user_rest_apis(user_id)
        return len(user_apis) < max_apis
    
    def get_settings(self) -> Dict:
        return self._get_config().get('settings', DEFAULT_SETTINGS.copy())
    
    def add_service(self, name: str, host: str, service_type: str, port: int,
                   owner_id: int, notify_only: bool = True, auto_restart: bool = False) -> str:
        service_id = f"{owner_id}_{int(time.time())}_{name.replace(' ', '_')}"
        
        config = self._get_config(force_reload=True)
        
        config['services'][service_id] = {
            'id': service_id,
            'name': sanitize_string(name),
            'host': host,
            'type': service_type,
            'port': port,
            'owner_id': owner_id,
            'enabled': True,
            'notify_only': notify_only,
            'auto_restart': auto_restart,
            'reboot_condition_type': 'single',
            'reboot_depends_on': [],
            'created_at': datetime.now().isoformat(),
            'status': 'unknown',
            'last_check': None,
            'last_notification': 0,
            'consecutive_failures': 0,
            'consecutive_successes': 0,
            'total_downtime': 0,
            'down_since': None
        }
        
        self._save_config(config)
        self.invalidate_cache()
        logger.info(f"➕ Servizio aggiunto: {name}")
        return service_id
    
    def add_website(self, url: str, name: str, owner_id: int, selector: str = None) -> str:
        website_id = f"{owner_id}_{int(time.time())}_{name.replace(' ', '_')}"
        
        config = self._get_config(force_reload=True)
        
        config['websites'][website_id] = {
            'id': website_id,
            'url': url,
            'name': sanitize_string(name),
            'owner_id': owner_id,
            'selector': sanitize_string(selector) if selector else None,
            'enabled': True,
            'created_at': datetime.now().isoformat(),
            'last_check': None,
            'last_hash': None,
            'last_notification': 0,
            'check_count': 0
        }
        
        self._save_config(config)
        self.invalidate_cache()
        logger.info(f"➕ Sito web aggiunto: {name}")
        return website_id
    
    def get_user_services(self, user_id: int, include_disabled: bool = False) -> List[Dict]:
        services = self.get_services()
        user_services = []
        
        for service_id, service in services.items():
            if service.get('owner_id') == user_id:
                if include_disabled or service.get('enabled', True):
                    user_services.append(service)
        
        return user_services
    
    def get_user_websites(self, user_id: int, include_disabled: bool = False) -> List[Dict]:
        websites = self.get_websites()
        user_websites = []
        
        for website_id, website in websites.items():
            if website.get('owner_id') == user_id:
                if include_disabled or website.get('enabled', True):
                    user_websites.append(website)
        
        return user_websites
    
    def get_service(self, service_id: str) -> Optional[Dict]:
        return self.get_services().get(service_id)
    
    def get_website(self, website_id: str) -> Optional[Dict]:
        return self.get_websites().get(website_id)
    
    def update_service(self, service_id: str, updates: Dict) -> bool:
        config = self._get_config(force_reload=True)
        
        if service_id in config['services']:
            config['services'][service_id].update(updates)
            self.invalidate_cache()
            return self._save_config(config)
        
        return False
    
    def update_website(self, website_id: str, updates: Dict) -> bool:
        config = self._get_config(force_reload=True)
        
        if website_id in config['websites']:
            config['websites'][website_id].update(updates)
            self.invalidate_cache()
            return self._save_config(config)
        
        return False
    
    def delete_service(self, service_id: str) -> bool:
        config = self._get_config(force_reload=True)
        
        if service_id in config['services']:
            del config['services'][service_id]
            self._save_config(config)
            self.invalidate_cache()
            logger.info(f"🗑️ Servizio eliminato: {service_id}")
            return True
        
        return False
    
    def delete_website(self, website_id: str) -> bool:
        config = self._get_config(force_reload=True)
        
        if website_id in config['websites']:
            del config['websites'][website_id]
            self._save_config(config)
            self.invalidate_cache()
            logger.info(f"🗑️ Sito web eliminato: {website_id}")
            return True
        
        return False
    
    def delete_user_data(self, user_id: int) -> int:
        """Elimina tutti i dati utente (thread-safe)"""
        if not storage.acquire_lock("config.lock", timeout=10):
            logger.error(f"❌ Impossibile acquisire lock per delete_user_data: {user_id}")
            return 0
        
        try:
            config = self._get_config(force_reload=True)
            deleted_count = 0
            
            # Servizi
            for service_id in list(config['services'].keys()):
                if config['services'][service_id].get('owner_id') == user_id:
                    del config['services'][service_id]
                    deleted_count += 1
            
            # Siti web
            for website_id in list(config['websites'].keys()):
                if config['websites'][website_id].get('owner_id') == user_id:
                    del config['websites'][website_id]
                    deleted_count += 1
            
            # REST API
            if 'rest_apis' in config:
                for api_id in list(config['rest_apis'].keys()):
                    if config['rest_apis'][api_id].get('owner_id') == user_id:
                        del config['rest_apis'][api_id]
                        deleted_count += 1
            
            if deleted_count > 0:
                self._save_config(config)
                self.invalidate_cache()
            
            return deleted_count
        
        finally:
            storage.release_lock("config.lock")

    def can_add_service(self, user_id: int) -> bool:
        if UserManager.is_admin(user_id):
            return True
        
        settings = self.get_settings()
        max_services = settings.get('max_services_user', 10)
        user_services = self.get_user_services(user_id)
        return len(user_services) < max_services
    
    def can_add_website(self, user_id: int) -> bool:
        if UserManager.is_admin(user_id):
            return True
        
        settings = self.get_settings()
        max_websites = settings.get('max_websites_user', 5)
        user_websites = self.get_user_websites(user_id)
        return len(user_websites) < max_websites
    
    def update_settings(self, new_settings: Dict) -> bool:
        config = self._get_config(force_reload=True)
        config['settings'].update(new_settings)
        self.invalidate_cache()
        return self._save_config(config)
    
    async def check_service(self, service_id: str) -> bool:
        service = self.get_service(service_id)
        if not service or not service.get('enabled'):
            return True
        
        settings = self.get_settings()
        timeout = settings['service_timeout']
        
        try:
            result = await asyncio.wait_for(
                self._do_check_service(service, settings),
                timeout=timeout * 3  # ← Timeout totale molto generoso
            )
            metrics.record_check(result)
            return result
        except asyncio.TimeoutError:
            logger.debug(f"⏱️ Timeout totale check {service_id}")
            metrics.record_check(False)
            return False
        except Exception as e:
            logger.error(f"❌ Errore check {service_id}: {e}")
            metrics.record_check(False)
            return False
    
    async def _do_check_service(self, service: Dict, settings: Dict) -> bool:
        """
        ✅ Controlla servizio con AUTO-DETECTION TLS
        """
        host = service['host']
        port = service['port']
        service_type = service['type'].lower()
        base_timeout = settings['service_timeout']
        
        max_retries = 2
        retry_delay = 2
        
        for attempt in range(max_retries):
            try:
                # ==================== HTTP ====================
                if service_type == 'http':
                    timeout = aiohttp.ClientTimeout(
                        total=base_timeout * 1.5,
                        connect=base_timeout,
                        sock_read=base_timeout
                    )
                    
                    async with aiohttp.ClientSession(timeout=timeout) as session:
                        async with session.get(f"http://{host}:{port}", allow_redirects=True) as resp:
                            is_up = resp.status < 500
                            
                            if is_up or attempt == max_retries - 1:
                                if is_up:
                                    logger.debug(f"✅ HTTP {host}:{port} UP (status: {resp.status})")
                                else:
                                    logger.debug(f"❌ HTTP {host}:{port} DOWN (status: {resp.status})")
                                return is_up
                            
                            logger.debug(f"⚠️ HTTP {host}:{port} status {resp.status}, retry {attempt+1}/{max_retries}")
                            await asyncio.sleep(retry_delay)
                            continue
                
                # ==================== HTTPS ====================
                elif service_type == 'https':
                    # ✅ USA SSL CONTEXT AUTO-RILEVATO
                    ssl_context = tls_detector.get_ssl_context()
                    
                    timeout = aiohttp.ClientTimeout(
                        total=base_timeout * 4,
                        connect=base_timeout * 3,
                        sock_read=base_timeout * 2
                    )
                    
                    connector = aiohttp.TCPConnector(
                        ssl=ssl_context,
                        force_close=True,
                        limit=10,
                        ttl_dns_cache=300,
                        limit_per_host=5
                    )
                    
                    try:
                        async with aiohttp.ClientSession(connector=connector, timeout=timeout) as session:
                            url = f"https://{host}:{port}"
                            
                            try:
                                async with session.get(url, allow_redirects=True) as resp:
                                    is_up = resp.status < 500
                                    
                                    if is_up or attempt == max_retries - 1:
                                        if is_up:
                                            logger.debug(f"✅ HTTPS {host}:{port} UP (status: {resp.status})")
                                        else:
                                            logger.debug(f"❌ HTTPS {host}:{port} DOWN (status: {resp.status})")
                                        return is_up
                                    
                                    logger.debug(f"⚠️ HTTPS {host}:{port} status {resp.status}, retry {attempt+1}/{max_retries}")
                                    await asyncio.sleep(retry_delay)
                                    continue
                                    
                            except (aiohttp.ClientConnectorError, aiohttp.ClientSSLError) as e:
                                # ✅ FALLBACK 1: Prova senza porta se 443
                                if port == 443 and attempt == 0:
                                    logger.debug(f"⚠️ HTTPS {host}:{port} error, provo senza porta...")
                                    try:
                                        url_alt = f"https://{host}"
                                        async with session.get(url_alt, allow_redirects=True) as resp:
                                            is_up = resp.status < 500
                                            if is_up:
                                                logger.debug(f"✅ HTTPS {host} UP (senza porta)")
                                            return is_up
                                    except:
                                        pass
                                
                                raise
                            
                    except (aiohttp.ClientConnectorSSLError, aiohttp.ServerTimeoutError, 
                            aiohttp.ClientConnectorError) as e:
                        
                        # ✅ FALLBACK 2: Su sistemi legacy, prova HTTP
                        if tls_detector.should_use_legacy_fallback():
                            logger.warning(f"⚠️ HTTPS fallito su sistema legacy, provo HTTP per {host}:{port}")
                            try:
                                timeout_http = aiohttp.ClientTimeout(total=base_timeout * 2)
                                async with aiohttp.ClientSession(timeout=timeout_http) as http_session:
                                    url_http = f"http://{host}:{port}"
                                    async with http_session.get(url_http, allow_redirects=True) as resp:
                                        is_up = resp.status < 500
                                        if is_up:
                                            logger.info(f"✅ {host}:{port} UP via HTTP (HTTPS non supportato)")
                                        return is_up
                            except:
                                pass
                        
                        if attempt < max_retries - 1:
                            logger.debug(f"⚠️ HTTPS {host}:{port} {type(e).__name__}, retry {attempt+1}/{max_retries}")
                            await asyncio.sleep(retry_delay)
                            continue
                        
                        logger.debug(f"❌ HTTPS {host}:{port} DOWN dopo {max_retries} tentativi")
                        return False
                
                # ==================== TCP ====================
                elif service_type == 'tcp':
                    try:
                        reader, writer = await asyncio.wait_for(
                            asyncio.open_connection(host, port),
                            timeout=base_timeout
                        )
                        writer.close()
                        await writer.wait_closed()
                        
                        logger.debug(f"✅ TCP {host}:{port} UP")
                        return True
                        
                    except (asyncio.TimeoutError, ConnectionRefusedError, OSError) as e:
                        if attempt < max_retries - 1:
                            logger.debug(f"⚠️ TCP {host}:{port} error: {e}, retry {attempt+1}/{max_retries}")
                            await asyncio.sleep(retry_delay)
                            continue
                        logger.debug(f"❌ TCP {host}:{port} DOWN dopo {max_retries} tentativi")
                        return False
                
                # ==================== PING ====================
                elif service_type == 'ping':
                    try:
                        ping_timeout = max(base_timeout * 3, 30)
                        
                        if sys.platform == "win32":
                            cmd = ["ping", "-n", "2", "-w", str(int(ping_timeout*1000)), host]
                        else:
                            cmd = ["ping", "-c", "2", "-W", str(int(ping_timeout)), host]
                        
                        logger.debug(f"🔍 PING command: {' '.join(cmd)}")
                        
                        loop = asyncio.get_event_loop()
                        
                        def sync_ping():
                            import subprocess
                            try:
                                result = subprocess.run(
                                    cmd,
                                    capture_output=True,
                                    timeout=ping_timeout + 5,
                                    text=False
                                )
                                return result
                            except subprocess.TimeoutExpired:
                                return None
                            except Exception as e:
                                logger.error(f"Sync ping error: {e}")
                                return None
                        
                        result = await loop.run_in_executor(None, sync_ping)
                        
                        if result is None:
                            if attempt < max_retries - 1:
                                logger.warning(f"⏱️ PING {host} TIMEOUT, retry {attempt+1}/{max_retries}")
                                await asyncio.sleep(retry_delay)
                                continue
                            logger.error(f"❌ PING {host} TIMEOUT dopo {max_retries} tentativi")
                            return False
                        
                        # Decodifica output
                        try:
                            stdout_str = result.stdout.decode('cp850', errors='ignore')
                        except:
                            stdout_str = result.stdout.decode('utf-8', errors='ignore')
                        
                        # Logica: Almeno 1 risposta su 2 = UP
                        is_up = (result.returncode == 0)
                        
                        if not is_up and "TTL=" in stdout_str:
                            is_up = True
                            logger.debug(f"✅ PING {host} UP (almeno 1 risposta ricevuta)")
                        
                        if is_up:
                            logger.info(f"✅ PING {host} UP (returncode: {result.returncode})")
                            for line in stdout_str.split('\n'):
                                if 'TTL=' in line or 'tempo=' in line or 'time=' in line:
                                    logger.debug(f"   {line.strip()}")
                        else:
                            logger.warning(f"❌ PING {host} DOWN (returncode: {result.returncode})")
                            if stdout_str:
                                logger.debug(f"   Output: {stdout_str[:300]}")
                        
                        if is_up or attempt == max_retries - 1:
                            return is_up
                        
                        logger.debug(f"⚠️ PING {host} retry {attempt+1}/{max_retries}")
                        await asyncio.sleep(retry_delay)
                        continue
                    
                    except Exception as e:
                        if attempt < max_retries - 1:
                            logger.warning(f"⚠️ PING {host} exception: {type(e).__name__}: {e}, retry {attempt+1}/{max_retries}")
                            await asyncio.sleep(retry_delay)
                            continue
                        logger.error(f"❌ PING {host} FAILED: {type(e).__name__}: {e}", exc_info=True)
                        return False
                
                else:
                    logger.error(f"❌ Tipo servizio non supportato: {service_type}")
                    return False
                    
            except asyncio.TimeoutError:
                if attempt < max_retries - 1:
                    logger.debug(f"⚠️ {service_type.upper()} {host}:{port} timeout, retry {attempt+1}/{max_retries}")
                    await asyncio.sleep(retry_delay)
                    continue
                logger.debug(f"❌ {service_type.upper()} {host}:{port} timeout dopo {max_retries} tentativi")
                return False
            
            except aiohttp.ClientError as e:
                if attempt < max_retries - 1:
                    logger.debug(f"⚠️ {service_type.upper()} {host}:{port} client error, retry {attempt+1}/{max_retries}")
                    await asyncio.sleep(retry_delay)
                    continue
                logger.debug(f"❌ {service_type.upper()} {host}:{port} client error: {e}")
                return False
            
            except Exception as e:
                if attempt < max_retries - 1:
                    logger.debug(f"⚠️ {service_type.upper()} {host}:{port} error, retry {attempt+1}/{max_retries}")
                    await asyncio.sleep(retry_delay)
                    continue
                logger.error(f"❌ Check failed for {service['id']}: {e}", exc_info=True)
                return False
        
        return False

# ===== TLS CAPABILITY DETECTOR =====
class TLSCapabilityDetector:
    """Rileva automaticamente le capacità TLS del sistema"""
    
    def __init__(self):
        self.has_modern_tls = None
        self.ssl_version = None
        self.supported_protocols = []
        self._detect()
    
    def _detect(self):
        """Rileva capacità TLS"""
        import ssl
        
        try:
            # Versione OpenSSL
            self.ssl_version = ssl.OPENSSL_VERSION
            logger.info(f"🔐 OpenSSL version: {self.ssl_version}")
            
            # Test TLS 1.2+
            try:
                ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
                ctx.minimum_version = ssl.TLSVersion.TLSv1_2
                self.has_modern_tls = True
                self.supported_protocols.append('TLSv1.2')
                logger.info("✅ TLS 1.2+ supportato")
            except:
                self.has_modern_tls = False
                logger.warning("⚠️ TLS 1.2+ NON supportato")
            
            # Test TLS 1.3
            try:
                ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
                ctx.minimum_version = ssl.TLSVersion.TLSv1_3
                self.supported_protocols.append('TLSv1.3')
                logger.info("✅ TLS 1.3 supportato")
            except:
                logger.debug("⚠️ TLS 1.3 non supportato")
            
            # Test cipher moderni
            try:
                ctx = ssl.create_default_context()
                ciphers = ctx.get_ciphers()
                logger.debug(f"🔐 Cipher disponibili: {len(ciphers)}")
            except:
                pass
            
        except Exception as e:
            logger.error(f"❌ Errore detection TLS: {e}")
            self.has_modern_tls = False
    
    def get_ssl_context(self, purpose='client'):
        """
        Ottieni SSL context ottimale per questo sistema
        
        Returns:
            ssl.SSLContext configurato per massima compatibilità
        """
        import ssl
        
        try:
            if self.has_modern_tls:
                # Sistema moderno - usa defaults sicuri
                ctx = ssl.create_default_context()
                ctx.check_hostname = False
                ctx.verify_mode = ssl.CERT_NONE
                
                # Supporta da TLS 1.0 a 1.3 per massima compatibilità
                try:
                    ctx.minimum_version = ssl.TLSVersion.TLSv1
                except:
                    pass
                
                try:
                    ctx.maximum_version = ssl.TLSVersion.TLSv1_3
                except:
                    pass
                
                logger.debug("🔐 SSL Context: Moderno")
                
            else:
                # Sistema legacy - massima permissività
                ctx = ssl.SSLContext(ssl.PROTOCOL_TLS)
                ctx.check_hostname = False
                ctx.verify_mode = ssl.CERT_NONE
                
                # Cipher ultra-permissivi
                try:
                    ctx.set_ciphers('ALL:@SECLEVEL=0')
                except:
                    try:
                        ctx.set_ciphers('ALL')
                    except:
                        pass
                
                # Opzioni permissive
                ctx.options |= ssl.OP_NO_SSLv2
                ctx.options |= ssl.OP_NO_SSLv3
                # NON disabilitare TLS 1.0/1.1
                
                logger.debug("🔐 SSL Context: Legacy")
            
            return ctx
            
        except Exception as e:
            logger.error(f"❌ Errore creazione SSL context: {e}")
            # Fallback assoluto
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS)
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
            return ctx
    
    def should_use_legacy_fallback(self) -> bool:
        """Determina se usare fallback HTTP per HTTPS"""
        return not self.has_modern_tls

# ✅ Inizializza detector globale
tls_detector = TLSCapabilityDetector()

# ===== MONITORING REST API =====
class RestApiMonitor:
    """Monitora endpoint REST e rileva cambiamenti nelle response"""
    
    def __init__(self):
        self.state_file = "rest_api_state.pkl"
    
    async def check_rest_api(self, api_id: str) -> dict:
        """Controlla endpoint REST e confronta response"""
        from service_monitor_singleton import service_monitor
        
        api = service_monitor.get_rest_api(api_id)
        if not api or not api.get('enabled'):
            return {'success': False, 'error': 'API non trovata o disabilitata'}
        
        url = api['url']
        method = api.get('method', 'GET').upper()
        headers = api.get('headers', {})
        body = api.get('body')
        timeout_val = api.get('timeout', 30)
        
        try:
            timeout = aiohttp.ClientTimeout(total=timeout_val, connect=timeout_val//2)
            
            ssl_context = ssl.create_default_context()
            ssl_context.check_hostname = False
            ssl_context.verify_mode = ssl.CERT_NONE
            
            connector = aiohttp.TCPConnector(ssl=ssl_context, force_close=True)
            
            # ✅ MISURA TEMPO
            start_time = time.time()
            
            async with aiohttp.ClientSession(connector=connector, timeout=timeout) as session:
                kwargs = {'headers': headers}
                
                if method in ['POST', 'PUT', 'PATCH']:
                    if isinstance(body, dict):
                        kwargs['json'] = body
                    elif body:
                        kwargs['data'] = body
                
                async with session.request(method, url, **kwargs) as resp:
                    # ✅ CALCOLA RESPONSE TIME
                    response_time_ms = int((time.time() - start_time) * 1000)
                    
                    status_code = resp.status
                    response_text = await resp.text()
                    
                    # Calcola hash della response
                    import hashlib
                    response_hash = hashlib.sha256(response_text.encode()).hexdigest()
                    
                    # Parsing JSON se possibile
                    try:
                        response_json = await resp.json()
                        # ✅ FORMATTA JSON IN MODO LEGGIBILE
                        import json
                        response_formatted = json.dumps(response_json, indent=2, ensure_ascii=False)
                    except:
                        response_formatted = response_text[:1000]  # ✅ Primi 1000 caratteri
                    
                    result = {
                        'success': True,
                        'status_code': status_code,
                        'response_hash': response_hash,
                        'response_preview': response_formatted,
                        'response_time': f"{response_time_ms}ms",  # ✅ AGGIUNGI
                        'timestamp': datetime.now().isoformat()
                    }
                    
                    # Verifica status code aspettato
                    expected_status = api.get('expected_status_codes', [200])
                    if status_code not in expected_status:
                        result['warning'] = f"Status code {status_code} non atteso"
                    
                    return result
        
        except asyncio.TimeoutError:
            return {'success': False, 'error': 'Timeout'}
        except Exception as e:
            return {'success': False, 'error': str(e)}

    def compare_responses(self, api_id: str, new_result: dict) -> dict:
        """Confronta response con quella precedente - CON SUPPORTO CHIAVI ANNIDATE"""
        if not new_result.get('success'):
            return {'changed': False, 'error': new_result.get('error')}
        
        # ✅ OTTIENI API CONFIG
        from service_monitor_singleton import service_monitor
        api = service_monitor.get_rest_api(api_id)
        
        if not api:
            return {'changed': False, 'error': 'API not found'}
        
        # Carica stato precedente
        states = storage.load_pickle(self.state_file, {})
        last_state = states.get(api_id)
        
        if not last_state:
            # Prima esecuzione
            states[api_id] = new_result
            storage.save_pickle(self.state_file, states)
            return {'changed': False, 'first_run': True}
        
        changes = {}
        
        # ✅ SE monitor_key SPECIFICATO, confronta SOLO quella chiave
        monitor_key = api.get('monitor_key')
        
        if monitor_key:
            # ✅ MODALITÀ: Monitora solo chiave specifica (CON SUPPORTO ANNIDATO)
            try:
                import json
                
                # Parse JSON responses
                try:
                    new_json = json.loads(new_result.get('response_preview', '{}'))
                except:
                    new_json = {}
                
                try:
                    old_json = json.loads(last_state.get('response_preview', '{}'))
                except:
                    old_json = {}
                
                # ✅ FIX: Naviga percorsi annidati tipo "data.temperature"
                def get_nested_value(obj, key_path):
                    """Ottieni valore da percorso annidato (es: 'data.temperature')"""
                    keys = key_path.split('.')
                    value = obj
                    for k in keys:
                        if isinstance(value, dict):
                            value = value.get(k)
                        else:
                            return None
                    return value
                
                # Confronta solo la chiave specificata
                new_value = get_nested_value(new_json, monitor_key)
                old_value = get_nested_value(old_json, monitor_key)
                
                if new_value != old_value:
                    changes['monitored_key'] = {
                        'key': monitor_key,
                        'old': old_value,
                        'new': new_value
                    }
                    logger.info(f"🔔 REST API {api['name']}: chiave '{monitor_key}' cambiata: {old_value} → {new_value}")
            
            except Exception as e:
                logger.error(f"❌ Errore confronto chiave {monitor_key}: {e}", exc_info=True)
        
        else:
            # ✅ MODALITÀ NORMALE: Confronta hash intero
            if last_state.get('response_hash') != new_result.get('response_hash'):
                changes['response_content'] = {
                    'old_hash': last_state.get('response_hash'),
                    'new_hash': new_result.get('response_hash')
                }
        
        # Confronta status code
        if last_state.get('status_code') != new_result.get('status_code'):
            changes['status_code'] = {
                'old': last_state.get('status_code'),
                'new': new_result.get('status_code')
            }
        
        # Salva nuovo stato
        states[api_id] = new_result
        storage.save_pickle(self.state_file, states)
        
        return {
            'changed': len(changes) > 0,
            'changes': changes,
            'new_result': new_result
        }

rest_api_monitor = RestApiMonitor()

def check_reboot_conditions(service_id: str) -> bool:
    """
    Verifica se le condizioni per il riavvio sono soddisfatte.
    Se il servizio ha dipendenze, TUTTI i servizi devono essere DOWN.
    """
    from service_monitor_singleton import service_monitor
    
    service = service_monitor.get_service(service_id)
    if not service:
        return False
    
    # Se non ha auto-restart, non riavviare
    if not service.get('auto_restart'):
        return False
    
    condition_type = service.get('reboot_condition_type', 'single')
    
    # Modalità singola: riavvia solo se questo servizio è down
    if condition_type == 'single':
        return True
    
    # Modalità multipla AND: verifica che TUTTI i servizi nella lista siano DOWN
    depends_on = service.get('reboot_depends_on', [])
    
    if not depends_on:
        return True  # Nessuna dipendenza = riavvia
    
    settings = service_monitor.get_settings()
    failures_threshold = settings['failures_before_reboot']
    
    for dep_service_id in depends_on:
        dep_service = service_monitor.get_service(dep_service_id)
        
        if not dep_service:
            continue
        
        # Il servizio dipendente deve essere DOWN con abbastanza failures
        if dep_service.get('status') != 'down':
            return False
        
        if dep_service.get('consecutive_failures', 0) < failures_threshold:
            return False
    
    # Tutti i servizi sono DOWN con abbastanza failures
    logger.info(f"✅ Condizioni riavvio soddisfatte per {service['name']}: tutti i servizi dipendenti sono DOWN")
    return True

# ===== DICHIARAZIONE FORWARD DELLE FUNZIONI =====
# (Queste saranno definite dopo, ma servono per l'export)
start_command = None
menu_command = None
myid_command = None
status_command = None
pending_command = None
help_command = None
metrics_command = None
healthcheck_command = None
force_sync_command = None
export_data_command = None
handle_text_message = None
button_callback = None
unknown_command = None
error_handler = None

# ===== CONTROLLO PRESA TUYA =====
class TuyaSwitchController:
    def __init__(self):
        self.device = None
        self.state_file = "tuya_state.pkl"
        self.min_reboot_interval = 120
        self._init_device()
    
    def _init_device(self):
        try:
            self.device = tinytuya.OutletDevice(
                dev_id=TUYA_DEVICE_ID,
                address=TUYA_ADDRESS,
                local_key=TUYA_LOCAL_KEY,
                version=TUYA_VERSION
            )
            self.device.set_socketPersistent(True)
            logger.info("✅ Presa Tuya inizializzata")
        except Exception as e:
            logger.error(f"❌ Errore inizializzazione Tuya: {e}")
            metrics.record_error(f"Tuya init: {e}")
    
    def can_reboot(self) -> bool:
        try:
            state = storage.load_pickle(self.state_file, {})
            last_reboot = state.get('last_reboot', 0)
            elapsed = time.time() - last_reboot
            return elapsed >= self.min_reboot_interval
        except:
            return True
    
    async def reboot(self, delay: int = 30) -> bool:
        if not self.can_reboot():
            state = storage.load_pickle(self.state_file, {})
            remaining = self.min_reboot_interval - (time.time() - state.get('last_reboot', 0))
            logger.warning(f"⚠️ Cooldown riavvio: {remaining:.0f}s rimanenti")
            return False
        
        if not self.device:
            self._init_device()
        
        try:
            logger.info(f"🔌 Riavvio presa in {delay}s...")
            await asyncio.sleep(delay)
            
            self.device.turn_off(switch=TUYA_SWITCH_NUMBER)
            logger.info("🔴 Presa spenta")
            
            await asyncio.sleep(5)
            
            self.device.turn_on(switch=TUYA_SWITCH_NUMBER)
            logger.info("🟢 Presa accesa")
            
            state = {'last_reboot': time.time(), 'server_id': SERVER_ID}
            storage.save_pickle(self.state_file, state)
            
            metrics.record_reboot()
            return True
            
        except Exception as e:
            logger.error(f"❌ Errore riavvio presa: {e}")
            metrics.record_error(f"Tuya reboot: {e}")
            return False
    
    def get_status(self) -> Dict:
        if not self.device:
            return {'connected': False}
        
        try:
            status = self.device.status()
            return {
                'connected': True,
                'online': status.get('dps', {}).get(str(TUYA_SWITCH_NUMBER), False),
                'can_reboot': self.can_reboot()
            }
        except Exception as e:
            return {'connected': False}

tuya_controller = TuyaSwitchController()

# ===== REBOOT LOGGER (LOG RIAVVII TUYA) =====
class RebootLogger:
    """Log riavvii automatici Tuya su Gist - file unico sempre crescente"""
    
    def __init__(self):
        self.reboot_buffer = []
        self.max_buffer_size = 1000
        self.last_upload = 0
        self.filename = "reboot_history.csv"  # ✅ File unico, non per giorno
    
    def log_reboot(self, service_id: str, service_name: str, reason: str, 
                   failures_count: int, status: str, additional_info: dict = None):
        """
        Logga un riavvio Tuya
        
        Args:
            service_id: ID del servizio
            service_name: Nome del servizio che ha causato riavvio
            reason: Motivo ("auto_restart_failures", "manual_reboot", "recovered_after_failover")
            failures_count: Numero di failures consecutivi
            status: Status ("scheduled", "executing", "completed", "failed", "cancelled")
            additional_info: Info aggiuntive opzionali
        """
        if not GIST_ENABLED:
            return
        
        timestamp = datetime.now().isoformat()
        server_id = SERVER_ID
        is_leader = "1" if ha_manager.is_leader else "0"
        
        # Escape CSV
        service_name_safe = service_name.replace(',', ';').replace('\n', ' ')
        reason_safe = reason.replace(',', ';').replace('\n', ' ')
        
        # Info aggiuntive
        extra = ""
        if additional_info:
            extra_str = str(additional_info).replace(',', ';').replace('\n', ' ')
            extra = extra_str[:100]
        
        # Formato CSV: timestamp,server_id,service_name,service_id,reason,failures_count,status,is_leader,extra_info
        log_entry = f"{timestamp},{server_id},{service_name_safe},{service_id},{reason_safe},{failures_count},{status},{is_leader},{extra}"
        
        self.reboot_buffer.append(log_entry)
        
        logger.info(f"📝 Reboot logged: {service_name} - {reason} - {status}")
        
        # Limita buffer
        if len(self.reboot_buffer) > self.max_buffer_size:
            self.reboot_buffer.pop(0)

    async def upload_to_gist(self):
        """Upload stato su Gist con RETRY"""
        if not GIST_ENABLED:
            return
        
        max_retries = 3
        
        try:
            csv_content = self.generate_state_csv()
            
            if not csv_content or csv_content.count('\n') < 2:
                logger.debug("📊 Nessun dato da esportare")
                return
            
            filename = "monitor_state.csv"
            
            for attempt in range(max_retries):
                try:
                    url = f"https://api.github.com/gists/{GIST_ID}"
                    headers = {
                        "Authorization": f"token {GIST_TOKEN}",
                        "Accept": "application/vnd.github.v3+json"
                    }
                    
                    payload = {
                        "files": {
                            filename: {
                                "content": csv_content
                            }
                        },
                        "description": f"Service Monitor State - Updated: {datetime.now().isoformat()}"
                    }
                    
                    ssl_context = ssl.create_default_context()
                    ssl_context.check_hostname = False
                    ssl_context.verify_mode = ssl.CERT_NONE
                    
                    connector = aiohttp.TCPConnector(ssl=ssl_context)
                    timeout = aiohttp.ClientTimeout(total=30)
                    
                    async with aiohttp.ClientSession(connector=connector, timeout=timeout) as session:
                        async with session.patch(url, headers=headers, json=payload, ssl=False) as resp:
                            if resp.status == 200:
                                lines_count = csv_content.count('\n')
                                logger.info(f"✅ State uploaded: {lines_count} righe → {filename}")
                                self.last_export = time.time()
                                return  # ✅ SUCCESSO
                            
                            elif resp.status == 409:
                                if attempt < max_retries - 1:
                                    backoff = 2 ** attempt
                                    logger.warning(f"⚠️ Conflitto State (409), retry {attempt+1}/{max_retries} tra {backoff}s...")
                                    await asyncio.sleep(backoff)
                                    continue
                                else:
                                    logger.error(f"❌ State upload fallito dopo {max_retries} tentativi (409)")
                                    return
                            
                            else:
                                error_text = await resp.text()
                                logger.error(f"❌ Errore upload state (status {resp.status}): {error_text[:200]}")
                                return
                
                except Exception as e:
                    if attempt < max_retries - 1:
                        logger.warning(f"⚠️ Errore State upload (attempt {attempt+1}), retry...")
                        await asyncio.sleep(2 ** attempt)
                        continue
                    else:
                        raise
            
        except Exception as e:
            logger.error(f"❌ Errore upload state: {e}", exc_info=True)

    async def _get_existing_log(self) -> str:
        """Ottieni contenuto file log esistente"""
        try:
            url = f"https://api.github.com/gists/{GIST_ID}"
            headers = {
                "Authorization": f"token {GIST_TOKEN}",
                "Accept": "application/vnd.github.v3+json"
            }
            
            ssl_context = ssl.create_default_context()
            ssl_context.check_hostname = False
            ssl_context.verify_mode = ssl.CERT_NONE
            
            connector = aiohttp.TCPConnector(ssl=ssl_context)
            timeout = aiohttp.ClientTimeout(total=10)
            
            async with aiohttp.ClientSession(connector=connector, timeout=timeout) as session:
                async with session.get(url, headers=headers, ssl=False) as resp:
                    if resp.status != 200:
                        logger.warning(f"⚠️ Impossibile leggere Gist esistente: {resp.status}")
                        return ""
                    
                    gist_data = await resp.json()
                    files = gist_data.get('files', {})
                    
                    if self.filename in files:
                        return files[self.filename].get('content', '')
                    
                    return ""
        
        except Exception as e:
            logger.error(f"❌ Errore lettura log esistente: {e}")
            return ""
    
    def get_stats(self) -> dict:
        """Statistiche reboot logger"""
        return {
            'buffer_size': len(self.reboot_buffer),
            'max_buffer': self.max_buffer_size,
            'last_upload': self.last_upload
        }

reboot_logger = RebootLogger()

# ===== MONITORING LOOP =====
class MonitoringLoop:
    def __init__(self, app: Application):
        self.app = app
        self.running = False
        self.service_task = None
        self.website_task = None
        self.rest_api_task = None  # ✅ Inizializza
        self.cleanup_task = None
        self.heartbeat_task = None
        self.cache_cleanup_task = None  # ✅ Inizializza
        self.db_cleanup_task = None  # ✅ Inizializza
        self.conv_cleanup_task = None  # ✅ Inizializza
        self.memory_monitor_task = None

        # Import service_monitor dal singleton
        from service_monitor_singleton import service_monitor
        self.service_monitor = service_monitor
    
    async def start(self):
        self.running = True
        
        # ✅ AVVIA GIST LOGGER SOLO SE LEADER E NON GIÀ AVVIATO
        if ha_manager.is_leader:
            await self._recover_pending_reboots()
            
            # ✅ CHECK: Gist logger già running?
            if not gist_logger.upload_task or gist_logger.upload_task.done():
                await gist_logger.start()
            else:
                logger.debug("⚠️ Gist logger già in esecuzione, skip start")
        
        self.service_task = asyncio.create_task(self._service_check_loop())
        self.website_task = asyncio.create_task(self._website_check_loop())
        self.rest_api_task = asyncio.create_task(self._rest_api_check_loop())
        self.cleanup_task = asyncio.create_task(self._cleanup_expired_reboots())
        self.db_cleanup_task = asyncio.create_task(self._cleanup_database())
        self.heartbeat_task = asyncio.create_task(self._heartbeat_update_loop())
        self.cache_cleanup_task = asyncio.create_task(self._cleanup_callback_cache())
        self.conv_cleanup_task = asyncio.create_task(self._cleanup_conversations())
        self.memory_monitor_task = asyncio.create_task(self._memory_monitor_loop())
        self.wal_cleanup_task = asyncio.create_task(self._cleanup_wal_files())
        self.keepalive_task = asyncio.create_task(self._keepalive_log_loop())
        
        logger.info("🔄 Monitoring loop avviato")

    async def _keepalive_log_loop(self):
        """Log keep-alive ogni 5 minuti per verificare attività"""
        while self.running:
            try:
                await asyncio.sleep(300)  # 5 minuti
                
                if not ha_manager.is_leader:
                    logger.info(f"💤 [{SERVER_ID}] Keep-alive: STANDBY mode")
                    continue
                
                # Conta risorse monitorate
                services = self.service_monitor.get_services()
                websites = self.service_monitor.get_websites()
                apis = self.service_monitor.get_rest_apis()
                
                logger.info(
                    f"💓 [{SERVER_ID}] Keep-alive: "
                    f"{len(services)} servizi, "
                    f"{len(websites)} siti, "
                    f"{len(apis)} API monitorati - "
                    f"Polling={'✅' if ha_manager.polling_active else '❌'}"
                )
                
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"❌ Errore keepalive log: {e}")

    async def _cleanup_wal_files(self):
        """Pulisce file WAL periodicamente"""
        while self.running:
            try:
                await asyncio.sleep(3600)  # Ogni ora
                
                if not ha_manager.is_leader:
                    continue
                
                import sqlite3
                
                logger.info("🧹 Cleanup file WAL...")
                
                # Checkpoint e vacuum
                conn = sqlite3.connect(str(storage.db_path), timeout=30.0)
                cursor = conn.cursor()
                
                # ✅ Forza checkpoint WAL
                cursor.execute('PRAGMA wal_checkpoint(TRUNCATE)')
                
                # ✅ Vacuum (compatta DB)
                cursor.execute('VACUUM')
                
                conn.close()
                
                logger.info("✅ WAL cleanup completato")
                
            except Exception as e:
                logger.error(f"❌ Errore WAL cleanup: {e}")

    async def _memory_monitor_loop(self):
        """Monitora memoria e fa cleanup se necessario"""
        while self.running:
            try:
                await asyncio.sleep(300)  # Ogni 5 minuti
                
                # Check memoria processo
                import psutil
                process = psutil.Process(os.getpid())
                memory_mb = process.memory_info().rss / 1024 / 1024
                
                logger.debug(f"📊 Memoria: {memory_mb:.0f}MB")
                
                # ✅ CLEANUP SE MEMORIA ALTA
                if memory_mb > 800:  # >800MB
                    logger.warning(f"⚠️ Memoria alta ({memory_mb:.0f}MB), cleanup...")
                    
                    # Limita cache
                    storage._cache.clear()
                    gist_logger.log_buffer = gist_logger.log_buffer[-500:]  # Tieni solo ultimi 500
                    reboot_logger.log_buffer = reboot_logger.log_buffer[-200:]
                    
                    # Forza garbage collection
                    import gc
                    gc.collect()
                    
                    memory_after = process.memory_info().rss / 1024 / 1024
                    logger.info(f"✅ Cleanup: {memory_mb:.0f}MB → {memory_after:.0f}MB")
                
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"❌ Errore memory monitor: {e}")
                await asyncio.sleep(60)

    async def _cleanup_conversations(self):
        """Pulisce conversazioni scadute periodicamente"""
        while self.running:
            try:
                await asyncio.sleep(3600)  # Ogni ora
                
                if not ha_manager.is_leader:
                    continue
                
                persistent_conv.cleanup_expired_states(max_age=600)  # 10 minuti
                
            except Exception as e:
                logger.error(f"❌ Errore cleanup conversazioni: {e}")


    async def stop(self):
        logger.info("🛑 Arresto monitoring loop...")
        self.running = False
        
        # ✅ STOP GIST LOGGER
        try:
            await gist_logger.stop()
        except Exception as e:
            logger.error(f"❌ Errore stop gist_logger: {e}")
        
        # ✅ LISTA TASK
        tasks = [
            self.service_task,
            self.website_task,
            self.rest_api_task,
            self.cleanup_task,
            self.db_cleanup_task,
            self.heartbeat_task,
            self.cache_cleanup_task,
            self.conv_cleanup_task,
            self.memory_monitor_task
        ]
        
        # ✅ FILTRA SOLO TASK VALIDI
        valid_tasks = [t for t in tasks if t is not None and not t.done()]
        
        # ✅ CANCELLA TUTTI I TASK
        for task in valid_tasks:
            task.cancel()
        
        # ✅ ASPETTA CANCELLAZIONE CON TIMEOUT AUMENTATO
        if valid_tasks:
            try:
                await asyncio.wait_for(
                    asyncio.gather(*valid_tasks, return_exceptions=True),
                    timeout=20.0  # ← Aumentato da 15 a 20
                )
                logger.info("✅ Tutti i task fermati")
            except asyncio.TimeoutError:
                logger.warning("⏱️ Timeout stop tasks")
            except Exception as e:
                logger.error(f"❌ Errore stop tasks: {e}")
        
        # ✅ PAUSA FINALE
        await asyncio.sleep(1)
        
        logger.info("✅ Monitoring loop fermato")
        
    async def _heartbeat_update_loop(self):
        while self.running:
            try:
                ha_manager._update_heartbeat()
                await asyncio.sleep(HEARTBEAT_INTERVAL)
            except Exception as e:
                logger.error(f"❌ Errore heartbeat update: {e}")
                await asyncio.sleep(5)
    
    async def _cleanup_callback_cache(self):
        """Pulisce cache callback ogni 2 minuti invece di 5"""
        while self.running:
            try:
                await asyncio.sleep(120)  # ✅ Era 300, ora 120
                
                if not ha_manager.is_leader:
                    continue
                
                callback_cache.cleanup()
                
                # ✅ Log se troppo grande
                cache_size = len(storage.load_pickle(callback_cache.state_file, {}))
                if cache_size > 100:
                    logger.warning(f"⚠️ Callback cache grande: {cache_size} items")
                
            except Exception as e:
                logger.error(f"❌ Errore cleanup cache: {e}")

    async def _cleanup_database(self):
        """Pulisce vecchi dati dal database"""
        while self.running:
            try:
                await asyncio.sleep(3600)  # Ogni ora
                
                if not ha_manager.is_leader:
                    continue
                
                import sqlite3
                
                # Elimina lock vecchi
                cutoff = time.time() - 3600  # Più vecchi di 1 ora
                
                conn = sqlite3.connect(str(storage.db_path), timeout=10.0)
                cursor = conn.cursor()
                
                cursor.execute('''
                    DELETE FROM storage 
                    WHERE key LIKE 'lock_%' 
                    AND updated_at < ?
                ''', (cutoff,))
                
                deleted = cursor.rowcount
                
                conn.commit()
                conn.close()
                
                if deleted > 0:
                    logger.info(f"🧹 Puliti {deleted} lock vecchi dal database")
                
            except Exception as e:
                logger.error(f"❌ Errore cleanup database: {e}")

    async def _recover_pending_reboots(self):
        """Recupera riavvii pendenti dopo failover"""
        logger.info("🔄 Recupero riavvii pendenti...")
        
        try:
            all_reboots = pending_reboots.get_all()
            recovered = 0
            
            for reboot_id, info in all_reboots.items():
                # Verifica se è nostro
                if info.get('server_id') != SERVER_ID:
                    continue
                    
                service_id = info['service_id']
                service_name = info['service_name']
                owner_id = info['owner_id']
                
                # Notifica recupero
                try:
                    await self.app.bot.send_message(
                        chat_id=owner_id,
                        text=f"🔄 <b>RIAVVIO RECUPERATO</b>\n\n"
                             f"📛 Servizio: {service_name}\n"
                             f"⚠️ Recuperato dopo restart",
                        parse_mode='HTML'
                    )
                    recovered += 1
                except:
                    pass
                
                # Rimuovi dalla coda
                pending_reboots.remove(reboot_id)
            
            if recovered > 0:
                logger.info(f"✅ Recuperati {recovered} riavvii pendenti")
                
        except Exception as e:
            logger.error(f"❌ Errore recupero riavvii: {e}")

    async def _service_check_loop(self):
        check_count = 0
        while self.running:
            try:
                if not ha_manager.is_leader:
                    await asyncio.sleep(5)
                    continue
                
                services = self.service_monitor.get_services()
                
                check_count += 1
                if check_count % 10 == 0:
                    logger.info(f"🔍 Check servizi #{check_count}: {len(services)} servizi monitorati")

                for service_id, service in services.items():
                    if not service.get('enabled'):
                        continue
                    
                    is_up = False  # Default a False
                    try:
                        is_up = await self.service_monitor.check_service(service_id)
                    except Exception as e:
                        logger.error(f"❌ Errore check servizio {service_id}: {e}")
                        is_up = False  # Considera fallito se c'è errore
                    
                    try:
                        await self._handle_service_result(service_id, is_up)
                    except Exception as e:
                        logger.error(f"❌ Errore handle result {service_id}: {e}")
                        watchdog.report_error('event_loop')
                
                settings = self.service_monitor.get_settings()
                await asyncio.sleep(settings['check_interval'])
                
            except Exception as e:
                logger.error(f"❌ Errore service check loop: {e}")
                await asyncio.sleep(10)
    
    async def _handle_service_result(self, service_id: str, is_up: bool):
        service = self.service_monitor.get_service(service_id)
        if not service:
            return
        
        current_status = service.get('status', 'unknown')
        settings = self.service_monitor.get_settings()
        stability_checks = settings.get('status_stability_checks', 2)
        
        updates = {'last_check': datetime.now().isoformat()}
        
        if is_up:
            updates['consecutive_successes'] = service.get('consecutive_successes', 0) + 1
            updates['consecutive_failures'] = 0
            
            if current_status == 'down':
                if updates['consecutive_successes'] >= stability_checks:
                    down_since = service.get('down_since')
                    if down_since:
                        try:
                            # ✅ PARSING ROBUSTO
                            if isinstance(down_since, str):
                                down_datetime = datetime.fromisoformat(down_since)
                            else:
                                down_datetime = datetime.fromtimestamp(down_since)
                            
                            downtime = (datetime.now() - down_datetime).total_seconds()
                            updates['total_downtime'] = service.get('total_downtime', 0) + downtime
                        except Exception as e:
                            logger.error(f"❌ Errore calcolo downtime: {e}")
                    
                    updates['status'] = 'up'
                    updates['consecutive_successes'] = 0
                    updates['down_since'] = None  # ✅ RESET
                    
                    self.service_monitor.update_service(service_id, updates)
                    await self._notify_service_recovery(service_id)
                    
                    logger.info(f"✅ Servizio {service['name']} RECOVERED dopo {stability_checks} check UP")
                else:
                    self.service_monitor.update_service(service_id, updates)
                    logger.debug(f"⏳ Servizio {service['name']} recovering... {updates['consecutive_successes']}/{stability_checks}")
            else:
                updates['status'] = 'up'
                updates['consecutive_successes'] = 0
                self.service_monitor.update_service(service_id, updates)
        
        else:
            updates['consecutive_failures'] = service.get('consecutive_failures', 0) + 1
            updates['consecutive_successes'] = 0
            
            if current_status == 'up' or current_status == 'unknown':
                if updates['consecutive_failures'] >= stability_checks:
                    updates['status'] = 'down'
                    updates['down_since'] = datetime.now().isoformat()  # ✅ SALVA ISO STRING
                    
                    self.service_monitor.update_service(service_id, updates)
                    await self._notify_service_down(service_id)
                    
                    logger.info(f"🔴 Servizio {service['name']} DOWN dopo {stability_checks} check FAIL")
                else:
                    self.service_monitor.update_service(service_id, updates)
                    logger.debug(f"⏳ Servizio {service['name']} degrading... {updates['consecutive_failures']}/{stability_checks}")
            else:
                self.service_monitor.update_service(service_id, updates)
                
                service = self.service_monitor.get_service(service_id)
                
                if (service.get('auto_restart') and 
                    settings['auto_reboot_enabled'] and
                    service['consecutive_failures'] >= settings['failures_before_reboot']):
                    
                    if check_reboot_conditions(service_id):
                        last_notif = service.get('last_notification', 0)
                        if time.time() - last_notif > settings['notification_cooldown']:
                            await self._trigger_auto_reboot(service_id)
                                                    
    async def _notify_service_down(self, service_id: str):
        service = self.service_monitor.get_service(service_id)
        if not service:
            return
        
        owner_id = service.get('owner_id')
        if not owner_id:
            return
        
        # ✅ CHECK 1: Cooldown base
        last_notif = service.get('last_notification', 0)
        settings = self.service_monitor.get_settings()
        cooldown = settings['notification_cooldown']
        
        if time.time() - last_notif < cooldown:
            logger.debug(f"⏳ Cooldown attivo per {service['name']}")
            return
        
        # ✅ CHECK 2: Rate limit per servizio (max N notifiche/ora)
        max_per_hour = settings.get('max_notifications_per_service_hour', 12)
        notification_history = service.get('notification_history', [])
        
        # Pulisci history vecchia (oltre 1 ora)
        now = time.time()
        notification_history = [ts for ts in notification_history if now - ts < 3600]
        
        if len(notification_history) >= max_per_hour:
            logger.warning(f"⚠️ Rate limit notifiche raggiunto per {service['name']}")
            return
        
        # ✅ CHECK 3: Rate limiter globale utente
        if not rate_limiter.can_send(owner_id):
            logger.debug(f"⏳ Rate limit globale per user {owner_id}")
            return
        
        # Invia notifica
        message = (
            f"🔴 <b>SERVIZIO DOWN</b>\n\n"
            f"📛 Nome: {service['name']}\n"
            f"🌐 Host: {service['host']}:{service['port']}\n"
            f"🔧 Tipo: {service['type'].upper()}\n"
            f"⏰ Rilevato: {datetime.now().strftime('%H:%M:%S')}\n"
            f"❌ Failures: {service.get('consecutive_failures', 0)}"
        )
        
        success = await safe_send_message(
            self.app.bot,
            owner_id,
            message,
            parse_mode='HTML'
        )
        
        if success:
            # Aggiorna history
            notification_history.append(now)
            
            self.service_monitor.update_service(service_id, {
                'last_notification': now,
                'notification_history': notification_history
            })
            
            metrics.record_notification()

    async def _notify_service_recovery(self, service_id: str):
        """Notifica recupero servizio"""
        service = self.service_monitor.get_service(service_id)
        if not service:
            return
        
        owner_id = service.get('owner_id')
        if not owner_id:
            return
        
        if not rate_limiter.can_send(owner_id):
            return
        
        # ✅ FIX: CALCOLO DOWNTIME CORRETTO
        down_since = service.get('down_since')
        downtime_str = "N/A"
        
        if down_since:
            try:
                # ✅ PARSING datetime da ISO string O timestamp
                if isinstance(down_since, str):
                    down_datetime = datetime.fromisoformat(down_since)
                else:
                    # Se è un timestamp numerico
                    down_datetime = datetime.fromtimestamp(down_since)
                
                now_datetime = datetime.now()
                
                # Calcola differenza
                downtime_seconds = (now_datetime - down_datetime).total_seconds()
                
                # Formatta in modo leggibile
                if downtime_seconds < 60:
                    downtime_str = f"{int(downtime_seconds)}s"
                elif downtime_seconds < 3600:
                    minutes = int(downtime_seconds / 60)
                    seconds = int(downtime_seconds % 60)
                    downtime_str = f"{minutes}m {seconds}s"
                else:
                    hours = int(downtime_seconds / 3600)
                    minutes = int((downtime_seconds % 3600) / 60)
                    downtime_str = f"{hours}h {minutes}m"
                
                logger.debug(f"✅ Downtime calcolato: {downtime_str} per {service['name']}")
                
            except (ValueError, TypeError, AttributeError) as e:
                logger.warning(f"⚠️ Errore calcolo downtime per {service['name']}: {e}, down_since={down_since}")
                downtime_str = "Sconosciuto"
        else:
            # ✅ Se non c'è down_since, prova con total_downtime
            total_downtime = service.get('total_downtime', 0)
            if total_downtime > 0:
                if total_downtime < 60:
                    downtime_str = f"{int(total_downtime)}s"
                elif total_downtime < 3600:
                    minutes = int(total_downtime / 60)
                    seconds = int(total_downtime % 60)
                    downtime_str = f"{minutes}m {seconds}s"
                else:
                    hours = int(total_downtime / 3600)
                    minutes = int((total_downtime % 3600) / 60)
                    downtime_str = f"{hours}h {minutes}m"
        
        # Messaggio notifica
        message = (
            f"🟢 <b>SERVIZIO RECOVERED</b>\n\n"
            f"📛 Nome: {service['name']}\n"
            f"🌐 Host: {service['host']}:{service['port']}\n"
            f"⏱️ Downtime: {downtime_str}\n"
            f"⏰ {datetime.now().strftime('%H:%M:%S')}"
        )
        
        success = await safe_send_message(
            self.app.bot,
            owner_id,
            message,
            parse_mode='HTML'
        )
        
        if success:
            metrics.record_notification()
            
    async def _trigger_auto_reboot(self, service_id: str):
        service = self.service_monitor.get_service(service_id)
        if not service:
            return
        
        owner_id = service.get('owner_id')
        settings = self.service_monitor.get_settings()
        delay = settings['reboot_delay']
        
        reboot_id = f"{service_id}_{int(time.time())}"
        
        keyboard = [[InlineKeyboardButton("🚫 Annulla", callback_data=f"cancel_reboot:{reboot_id}")]]
        
        message = (
            f"🔄 <b>RIAVVIO AUTOMATICO</b>\n\n"
            f"📛 Servizio: {service['name']}\n"
            f"❌ Failures: {service['consecutive_failures']}\n"
            f"⏰ Riavvio tra: <b>{delay} secondi</b>\n\n"
            f"Premi per annullare:"
        )
        
        sent_message = await self.app.bot.send_message(
            chat_id=owner_id,
            text=message,
            parse_mode='HTML',
            reply_markup=InlineKeyboardMarkup(keyboard)
        )
        
        reboot_info = {
            'service_id': service_id,
            'service_name': service['name'],
            'owner_id': owner_id,
            'message_id': sent_message.message_id,
            'start_time': time.time(),
            'delay': delay,
            'server_id': SERVER_ID
        }
        
        if not pending_reboots.add(reboot_id, reboot_info):
            await self.app.bot.edit_message_text(
                chat_id=owner_id,
                message_id=sent_message.message_id,
                text=f"❌ Errore schedulazione riavvio",
                parse_mode='HTML'
            )
            return
        
        asyncio.create_task(
            self._execute_delayed_reboot(service_id, delay, reboot_id, owner_id, sent_message.message_id)
        )
        
        self.service_monitor.update_service(service_id, {'last_notification': time.time()})
        metrics.record_notification()

    async def _execute_delayed_reboot(self, service_id: str, delay: int, reboot_id: str, owner_id: int, message_id: int):
        if sys.platform == "win32":
            try:
                loop = asyncio.get_event_loop()
                if not isinstance(loop, asyncio.SelectorEventLoop):
                    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
            except:
                pass
        try:
            remaining = delay
            service = self.service_monitor.get_service(service_id)
            
            while remaining > 0:
                if not pending_reboots.get(reboot_id):
                    return
                
                if remaining % 5 == 0 or remaining <= 10:
                    keyboard = [[InlineKeyboardButton("🚫 Annulla", callback_data=f"cancel_reboot:{reboot_id}")]]
                    
                    try:
                        await self.app.bot.edit_message_text(
                            chat_id=owner_id,
                            message_id=message_id,
                            text=(
                                f"🔄 <b>RIAVVIO AUTOMATICO</b>\n\n"
                                f"📛 Servizio: {service['name']}\n"
                                f"❌ Failures: {service.get('consecutive_failures', 0)}\n"
                                f"⏰ Riavvio tra: <b>{remaining}s</b> ⏳\n\n"
                                f"Premi per annullare:"
                            ),
                            parse_mode='HTML',
                            reply_markup=InlineKeyboardMarkup(keyboard)
                        )
                    except:
                        pass
                
                await asyncio.sleep(1)
                remaining -= 1
            
            if not pending_reboots.get(reboot_id):
                return
            
            success = await tuya_controller.reboot(delay=0)
            
            pending_reboots.remove(reboot_id)
            
            result_msg = (
                f"{'✅' if success else '❌'} <b>Riavvio {'completato' if success else 'fallito'}</b>\n\n"
                f"📛 Servizio: {service['name']}\n"
                f"⏰ {datetime.now().strftime('%H:%M:%S')}"
            )
            
            try:
                await self.app.bot.edit_message_text(
                    chat_id=owner_id,
                    message_id=message_id,
                    text=result_msg,
                    parse_mode='HTML'
                )
            except:
                await safe_send_message(self.app.bot, owner_id, result_msg, parse_mode='HTML')
            
        except asyncio.CancelledError:
            pending_reboots.remove(reboot_id)
        except Exception as e:
            logger.error(f"❌ Errore esecuzione riavvio: {e}")
            pending_reboots.remove(reboot_id)

    async def _website_check_loop(self):
        while self.running:
            try:
                if not ha_manager.is_leader:
                    await asyncio.sleep(5)
                    continue
                
                websites = self.service_monitor.get_websites()
                
                for website_id, website in websites.items():
                    if not website.get('enabled'):
                        continue
                    
                    try:
                        current_hash = await self.service_monitor.check_website(website_id)
                        
                        if current_hash:
                            last_hash = website.get('last_hash')
                            
                            updates = {
                                'last_check': datetime.now().isoformat(),
                                'check_count': website.get('check_count', 0) + 1
                            }
                            
                            if last_hash and current_hash != last_hash:
                                updates['last_hash'] = current_hash
                                self.service_monitor.update_website(website_id, updates)
                                await self._notify_website_change(website_id)
                            else:
                                updates['last_hash'] = current_hash
                                self.service_monitor.update_website(website_id, updates)
                            
                    except Exception as e:
                        logger.error(f"❌ Errore check website {website_id}: {e}")
                
                settings = self.service_monitor.get_settings()
                await asyncio.sleep(settings['website_check_interval'])
                
            except Exception as e:
                logger.error(f"❌ Errore website check loop: {e}")
                await asyncio.sleep(10)
    
    async def _notify_website_change(self, website_id: str):
        website = self.service_monitor.get_website(website_id)
        if not website:
            return
        
        owner_id = website.get('owner_id')
        if not owner_id:
            return
        
        if not rate_limiter.can_send(owner_id):
            return
        
        message = (
            f"🔔 <b>SITO WEB MODIFICATO</b>\n\n"
            f"📛 Nome: {website['name']}\n"
            f"🌐 URL: {website['url']}\n"
            f"⏰ {datetime.now().strftime('%H:%M:%S')}"
        )
        
        success = await safe_send_message(
            self.app.bot,
            owner_id,
            message,
            parse_mode='HTML'
        )
        
        if success:
            metrics.record_notification()

    async def _cleanup_expired_reboots(self):
        while self.running:
            try:
                await asyncio.sleep(60)
                
                if not ha_manager.is_leader:
                    continue
                
                pending_reboots.cleanup_expired(max_age=300)
                
            except Exception as e:
                logger.error(f"❌ Errore cleanup: {e}")

    async def _rest_api_check_loop(self):
        """Loop monitoring REST API"""
        while self.running:
            try:
                if not ha_manager.is_leader:
                    await asyncio.sleep(5)
                    continue
                
                apis = self.service_monitor.get_rest_apis()
                
                for api_id, api in apis.items():
                    if not api.get('enabled'):
                        continue
                    
                    try:
                        # Esegui check
                        result = await rest_api_monitor.check_rest_api(api_id)
                        
                        # Confronta con precedente
                        comparison = rest_api_monitor.compare_responses(api_id, result)
                        
                        # Aggiorna database
                        updates = {
                            'last_check': datetime.now().isoformat(),
                            'check_count': api.get('check_count', 0) + 1,
                            'last_status': result.get('status_code')
                        }
                        
                        self.service_monitor.update_rest_api(api_id, updates)
                        
                        # Notifica se cambiamenti o errori
                        if not result.get('success'):
                            await self._notify_rest_api_error(api_id, result)
                        elif comparison.get('changed') and api.get('monitor_changes'):
                            await self._notify_rest_api_change(api_id, comparison)
                        
                    except Exception as e:
                        logger.error(f"❌ Errore check REST API {api_id}: {e}")
                
                settings = self.service_monitor.get_settings()
                await asyncio.sleep(settings.get('rest_api_check_interval', 300))
                
            except Exception as e:
                logger.error(f"❌ Errore rest api check loop: {e}")
                await asyncio.sleep(10)

    async def _notify_rest_api_error(self, api_id: str, result: dict):
        """Notifica errore REST API"""
        api = self.service_monitor.get_rest_api(api_id)
        if not api:
            return
        
        owner_id = api.get('owner_id')
        if not owner_id:
            return
        
        last_notif = api.get('last_notification', 0)
        settings = self.service_monitor.get_settings()
        cooldown = settings['notification_cooldown']
        
        if time.time() - last_notif < cooldown:
            return
        
        if not rate_limiter.can_send(owner_id):
            return
        
        message = (
            f"🔴 <b>REST API ERROR</b>\n\n"
            f"📛 Nome: {api['name']}\n"
            f"🔗 URL: {api['url']}\n"
            f"🔧 Method: {api['method']}\n"
            f"❌ Errore: {result.get('error', 'Unknown')}\n"
            f"⏰ {datetime.now().strftime('%H:%M:%S')}"
        )
        
        success = await safe_send_message(
            self.app.bot,
            owner_id,
            message,
            parse_mode='HTML'
        )
        
        if success:
            self.service_monitor.update_rest_api(api_id, {'last_notification': time.time()})
            metrics.record_notification()

    async def _notify_rest_api_change(self, api_id: str, comparison: dict):
        """Notifica cambiamento REST API - CON DIFF"""
        api = self.service_monitor.get_rest_api(api_id)
        if not api:
            return
        
        owner_id = api.get('owner_id')
        if not owner_id:
            return
        
        if not rate_limiter.can_send(owner_id):
            return
        
        changes = comparison.get('changes', {})
        new_result = comparison.get('new_result', {})
        
        # ✅ ESTRAI RESPONSE PREVIEW
        response_preview = new_result.get('response_preview', 'N/A')
        if len(response_preview) > 300:
            response_preview = response_preview[:300] + "..."
        
        change_text = []
        if 'response_content' in changes:
            old_hash = changes['response_content']['old_hash'][:16]
            new_hash = changes['response_content']['new_hash'][:16]
            change_text.append(f"📝 Contenuto modificato")
            change_text.append(f"   Old: {old_hash}...")
            change_text.append(f"   New: {new_hash}...")
        if 'status_code' in changes:
            old_status = changes['status_code']['old']
            new_status = changes['status_code']['new']
            change_text.append(f"📊 Status: {old_status} → {new_status}")
        
        message = (
            f"🔔 <b>REST API MODIFICATA</b>\n\n"
            f"📛 Nome: {api['name']}\n"
            f"🔗 URL: {api['url']}\n\n"
            f"<b>Cambiamenti:</b>\n" + "\n".join(change_text) + "\n\n"
            f"📄 <b>Nuova Response:</b>\n"
            f"<code>{response_preview}</code>\n\n"
            f"⏰ {datetime.now().strftime('%H:%M:%S')}"
        )
        
        success = await safe_send_message(
            self.app.bot,
            owner_id,
            message,
            parse_mode='HTML'
        )
        
        if success:
            metrics.record_notification()

# ===== DECORATORI =====
def with_timeout(timeout: int = COMMAND_TIMEOUT):
    def decorator(func):
        @wraps(func)
        async def wrapper(update: Update, context: ContextTypes.DEFAULT_TYPE, *args, **kwargs):
            try:
                return await asyncio.wait_for(
                    func(update, context, *args, **kwargs),
                    timeout=timeout
                )
            except asyncio.TimeoutError:
                logger.error(f"⏱️ Timeout comando: {func.__name__}")
                try:
                    await update.effective_message.reply_text(
                        "⏱️ Operazione timeout. Riprova."
                    )
                except:
                    pass
        return wrapper
    return decorator

def require_auth(func):
    @wraps(func)
    async def wrapper(update: Update, context: ContextTypes.DEFAULT_TYPE, *args, **kwargs):
        user_id = update.effective_user.id
        if not UserManager.is_authorized(user_id):
            await update.effective_message.reply_text(
                "❌ Non autorizzato. Usa /start per richiedere accesso."
            )
            return
        return await func(update, context, *args, **kwargs)
    return wrapper


def require_admin(func):
    @wraps(func)
    async def wrapper(update: Update, context: ContextTypes.DEFAULT_TYPE, *args, **kwargs):
        user_id = update.effective_user.id
        if not UserManager.is_admin(user_id):
            await update.effective_message.reply_text("❌ Comando riservato agli admin.")
            return
        return await func(update, context, *args, **kwargs)
    return wrapper

# ===== COMANDI BASE =====

@with_timeout(30)
async def start_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    user_id = user.id
    
    if UserManager.is_authorized(user_id):
        await update.message.reply_text(
            f"👋 Bentornato {user.first_name}!\n\n"
            "Usa /menu per accedere alle funzioni."
        )
        return
    
    existing_user = UserManager.get_user(user_id)
    if existing_user and existing_user.get('status') == 'pending':
        await update.message.reply_text(
            "⏳ Richiesta in attesa di approvazione."
        )
        return
    
    username = user.username or user.first_name or f"User_{user_id}"
    UserManager.add_pending_user(user_id, username)
    
    await update.message.reply_text(
        "📝 Richiesta di accesso inviata!\n\n"
        "Un amministratore la esaminerà presto."
    )
    
    admin_id = int(CHAT_ID)
    keyboard = [
        [
            InlineKeyboardButton("✅ Approva Utente", callback_data=f"approve_user:{user_id}:user"),
            InlineKeyboardButton("👑 Approva Admin", callback_data=f"approve_user:{user_id}:admin")
        ],
        [
            InlineKeyboardButton("❌ Rifiuta", callback_data=f"reject_user:{user_id}")
        ]
    ]
    
    await safe_send_message(
        context.bot,
        admin_id,
        (
            f"🔔 <b>NUOVA RICHIESTA ACCESSO</b>\n\n"
            f"👤 Nome: {username}\n"
            f"🆔 ID: <code>{user_id}</code>\n"
            f"⏰ {datetime.now().strftime('%d/%m/%Y %H:%M')}"
        ),
        parse_mode='HTML',
        reply_markup=InlineKeyboardMarkup(keyboard)
    )

@with_timeout(30)
@require_auth
async def menu_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    is_admin = UserManager.is_admin(user_id)
    
    keyboard = [
        [InlineKeyboardButton("📊 I Miei Servizi", callback_data="my_services")],
        [InlineKeyboardButton("🌐 I Miei Siti Web", callback_data="my_websites")],
        [InlineKeyboardButton("🔌 Le Mie REST API", callback_data="my_rest_apis")],
        [InlineKeyboardButton("📈 Le Mie Statistiche", callback_data="my_stats")]
    ]
    
    if is_admin:
        keyboard.extend([
            [InlineKeyboardButton("👥 Gestione Utenti", callback_data="admin_users")],
            [InlineKeyboardButton("🔧 Tutti i Servizi", callback_data="admin_all_services")],
            [InlineKeyboardButton("⚙️ Impostazioni Sistema", callback_data="admin_settings")],
            [InlineKeyboardButton("🖥️ Server Cluster", callback_data="admin_cluster")]
        ])
    
    keyboard.append([InlineKeyboardButton("❓ Guida Completa", callback_data="help:main")])
    
    await update.message.reply_text(
        "🎛️ <b>MENU PRINCIPALE</b>\n\n"
        "Seleziona un'opzione:",
        parse_mode='HTML',
        reply_markup=InlineKeyboardMarkup(keyboard)
    )

@with_timeout(30)
@require_auth
async def myid_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    user = UserManager.get_user(user_id)
    
    settings = service_monitor.get_settings()
    max_services = settings.get('max_services_user', 10)
    max_websites = settings.get('max_websites_user', 5)
    
    role = "👑 Admin" if user.get('is_admin') else "👤 Utente Base"
    
    limits = ""
    if not user.get('is_admin'):
        limits = f"\n\n📊 <b>Limiti:</b>\n• Servizi: {max_services}\n• Siti web: {max_websites}"
    
    await update.message.reply_text(
        f"🆔 <b>IL TUO ID</b>\n\n"
        f"ID: <code>{user_id}</code>\n"
        f"Username: {user.get('username', 'N/A')}\n"
        f"Ruolo: {role}{limits}",
        parse_mode='HTML'
    )

@with_timeout(30)
@require_admin
async def pending_requests_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Visualizza richieste accesso pendenti (Admin)"""
    try:
        pending = UserManager.get_pending_users()
        
        if not pending:
            await update.message.reply_text("✅ Nessuna richiesta pendente")
            return
        
        text = f"📝 <b>RICHIESTE ACCESSO PENDENTI</b>\n\n"
        
        # ✅ FIX: pending è una LISTA, non dict
        for user_data in pending:
            user_id = user_data.get('user_id')
            username = user_data.get('username', 'unknown')
            requested_at = user_data.get('requested_at', 'N/A')
            
            text += f"👤 {username}\n"
            text += f"   ID: <code>{user_id}</code>\n"
            
            # ✅ Formatta data se possibile
            try:
                if requested_at != 'N/A':
                    dt = datetime.fromisoformat(requested_at)
                    text += f"   Data: {dt.strftime('%Y-%m-%d %H:%M')}\n\n"
                else:
                    text += f"   Data: N/A\n\n"
            except:
                text += f"   Data: {requested_at}\n\n"
        
        # Bottoni per approvare/rifiutare
        keyboard = []
        for user_data in pending[:5]:  # ✅ Max 5 per messaggio
            user_id = user_data.get('user_id')
            username = user_data.get('username', 'unknown')
            
            keyboard.append([
                InlineKeyboardButton(f"✅ {username}", callback_data=f"approve_user:{user_id}:user"),
                InlineKeyboardButton(f"❌ Rifiuta", callback_data=f"reject_user:{user_id}")
            ])
        
        keyboard.append([InlineKeyboardButton("🔄 Aggiorna", callback_data="refresh_pending")])
        
        await update.message.reply_text(
            text,
            parse_mode='HTML',
            reply_markup=InlineKeyboardMarkup(keyboard)
        )
        
    except Exception as e:
        logger.error(f"❌ Errore pending_requests: {e}", exc_info=True)
        await update.message.reply_text(f"❌ Errore: {e}")

@with_timeout(30)
@require_auth
async def status_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    # Esegui operazioni I/O in thread separato
    loop = asyncio.get_event_loop()
    cluster = await loop.run_in_executor(None, ha_manager.get_cluster_status)
    
    status_lines = [
        "🖥️ <b>STATO SERVER E CLUSTER</b>\n",
        f"📍 Server Corrente: <code>{cluster.get('current_server', 'unknown')}</code>",
        f"👑 Ruolo: {'LEADER ✅' if cluster['is_leader'] else 'STANDBY 😴'}",
        f"🎛️ Handlers: {'✅ Attivi' if cluster.get('handlers_registered', False) else '💤 Disattivati'}",
        f"🌐 Server Online: {cluster.get('alive_servers', 0)}/{cluster.get('total_servers', 1)}\n"
    ]
    
    # ✅ USA active_servers LISTA
    active_servers = cluster.get('active_servers', [])
    if active_servers:
        status_lines.append("<b>Server nel Cluster:</b>")
        for srv in active_servers:
            role = "👑 LEADER" if srv['is_leader'] else "😴 Standby"
            age = int(srv.get('age', 0))
            online_status = "🟢" if srv['online'] else "🔴"
            handlers = "🎛️" if srv.get('handlers_active', False) else "💤"
            
            status_lines.append(
                f"  {online_status} {srv['server_id']}: {role} {handlers} ({age}s fa)"
            )
    
    switch_status = tuya_controller.get_status()
    status_lines.append(f"\n🔌 <b>Presa Tuya:</b> {'✅ Connessa' if switch_status['connected'] else '❌ Disconnessa'}")
    if switch_status['connected']:
        can_reboot_status = '✅ Pronto' if switch_status['can_reboot'] else '⏳ Cooldown'
        status_lines.append(f"   Stato riavvio: {can_reboot_status}")
    
    share_ok = storage.use_network
    status_lines.append(f"\n📂 <b>Network Share:</b> {'✅ Connessa' if share_ok else '⚠️ Backup Locale'}")
    
    await update.message.reply_text(
        '\n'.join(status_lines),
        parse_mode='HTML'
    )

@with_timeout(30)
@require_admin
async def pending_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    pending_users = UserManager.get_pending_users()
    
    if not pending_users:
        await update.message.reply_text("✅ Nessuna richiesta pendente.")
        return
    
    message_lines = ["📝 <b>RICHIESTE PENDENTI</b>\n"]
    
    for user_data in pending_users:
        user_id = user_data['user_id']
        username = user_data.get('username', 'N/A')
        requested = user_data.get('requested_at', 'N/A')
        
        message_lines.append(
            f"👤 {username}\n"
            f"   ID: <code>{user_id}</code>\n"
            f"   Data: {requested[:16]}\n"
        )
    
    await update.message.reply_text(
        '\n'.join(message_lines),
        parse_mode='HTML'
    )

@with_timeout(30)
@require_auth
async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Mostra menu guida completa"""
    keyboard = [
        [InlineKeyboardButton("📖 Guida Generale", callback_data="help:general")],
        [InlineKeyboardButton("🔧 Gestione Servizi", callback_data="help:services")],
        [InlineKeyboardButton("🌐 Gestione Siti Web", callback_data="help:websites")],
        [InlineKeyboardButton("⚙️ Impostazioni", callback_data="help:settings")],
        [InlineKeyboardButton("👥 Multi-Utente", callback_data="help:users")],
        [InlineKeyboardButton("🖥️ High Availability", callback_data="help:ha")],
        [InlineKeyboardButton("❓ FAQ", callback_data="help:faq")],
        [InlineKeyboardButton("🔙 Menu", callback_data="open_menu")]
    ]
    
    await update.message.reply_text(
        "📚 <b>GUIDA COMPLETA BOT</b>\n\n"
        "Seleziona una sezione per saperne di più:",
        parse_mode='HTML',
        reply_markup=InlineKeyboardMarkup(keyboard)
    )

@with_timeout(30)
@require_admin
async def metrics_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Comando /metrics"""
    stats = metrics.get_stats()
    
    text = (
        f"📊 <b>METRICHE SISTEMA</b>\n\n"
        f"{stats}"
    )
    
    await update.message.reply_text(text, parse_mode='HTML')

@with_timeout(30)
@require_admin
async def logs_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Ottieni link ai log su Gist"""
    # ✅ IMPORT CORRETTI
    from main import (
        GIST_ENABLED, 
        gist_logger, 
        reboot_logger, 
        state_exporter
    )
    
    if not GIST_ENABLED:
        await update.message.reply_text("❌ Upload log su Gist disabilitato")
        return
    
    gist_url = gist_logger.get_gist_url()
    gist_stats = gist_logger.get_stats()
    reboot_stats = reboot_logger.get_stats()
    state_stats = state_exporter.get_stats()
    
    stats = (
        f"📋 <b>LOG SU GITHUB GIST</b>\n\n"
        f"🔗 <a href='{gist_url}'>Apri Gist</a>\n\n"
        
        f"📊 <b>Log Sistema:</b>\n"
        f"   File: <code>monitor_log_YYYYMMDD.csv</code>\n"
        f"   Buffer: {gist_stats['buffer_size']}/{gist_stats['max_buffer']}\n"
        f"   Ultimo upload: {datetime.fromtimestamp(gist_stats['last_upload']).strftime('%H:%M:%S') if gist_stats['last_upload'] else 'Mai'}\n"
        f"   ⏱️ Intervallo: {gist_stats['upload_interval']}s ({gist_stats['upload_interval']//60}m)\n"
        f"   🗑️ Retention: {gist_stats['retention_days']} giorni\n\n"
        
        f"🔄 <b>Log Riavvii Tuya:</b>\n"
        f"   File: <code>reboot_history.csv</code>\n"
        f"   Buffer: {reboot_stats['buffer_size']}/{reboot_stats['max_buffer']}\n"
        f"   Ultimo upload: {datetime.fromtimestamp(reboot_stats['last_upload']).strftime('%H:%M:%S') if reboot_stats['last_upload'] else 'Mai'}\n\n"
        
        f"📈 <b>Stato Monitoraggio:</b>\n"
        f"   File: <code>monitor_state.csv</code>\n"
        f"   Ultimo export: {datetime.fromtimestamp(state_stats['last_export']).strftime('%H:%M:%S') if state_stats['last_export'] else 'Mai'}\n"
        f"   Contiene: Tutti i servizi/siti/API monitorati\n\n"
        
        f"📈 Livello log: {gist_logger._get_log_level()}\n\n" 
        f"<i>💡 I log sistema vengono organizzati per giorno.\n"
        f"I file più vecchi di {gist_stats['retention_days']} giorni vengono eliminati automaticamente.\n"
        f"Lo stato di monitoraggio viene aggiornato ogni {gist_stats['upload_interval']}s.</i>"
    )
    
    keyboard = [
        [
            InlineKeyboardButton("⏱️ Intervallo", callback_data="change_gist_interval"),
            InlineKeyboardButton("🗑️ Retention", callback_data="change_gist_retention")
        ],
        [InlineKeyboardButton("🔄 Upload Ora", callback_data="gist_upload_now")],
        [InlineKeyboardButton("⚙️ Altre Opzioni", callback_data="gist_settings")]
    ]
    
    await update.message.reply_text(
        stats,
        parse_mode='HTML',
        reply_markup=InlineKeyboardMarkup(keyboard),
        disable_web_page_preview=True
    )

@with_timeout(30)
@require_admin
async def config_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Menu configurazione completo"""
    from service_monitor_singleton import service_monitor
    
    settings = service_monitor.get_settings()
    gist_stats = gist_logger.get_stats()
    
    config_text = (
        "⚙️ <b>CONFIGURAZIONE SISTEMA</b>\n\n"
        
        "🔄 <b>Auto-Reboot</b>\n"
        f"   Stato: {'✅ Abilitato' if settings['auto_reboot_enabled'] else '❌ Disabilitato'}\n"
        f"   Failures prima riavvio: {settings['failures_before_reboot']}\n"
        f"   Check stabilità: {settings['status_stability_checks']}\n"
        f"   Delay riavvio: {settings['reboot_delay']}s\n\n"
        
        "⏱️ <b>Intervalli Check</b>\n"
        f"   Servizi: {settings['check_interval']}s\n"
        f"   Siti web: {settings['website_check_interval']}s\n"
        f"   REST API: {settings['rest_api_check_interval']}s\n"
        f"   Timeout servizi: {settings['service_timeout']}s\n\n"
        
        "🔔 <b>Notifiche</b>\n"
        f"   Cooldown: {settings['notification_cooldown']}s\n"
        f"   Max notifiche/ora per servizio: {settings['max_notifications_per_service_hour']}\n"
        f"   Rate limit msg/min: {settings['rate_limit_per_minute']}\n\n"
        
        "👥 <b>Limiti Utenti</b>\n"
        f"   Max servizi: {settings['max_services_user']}\n"
        f"   Max siti web: {settings['max_websites_user']}\n"
        f"   Max REST API: {settings['max_rest_apis_user']}\n\n"
        
        "📋 <b>Log Gist</b>\n"
        f"   Upload: {'✅' if gist_stats['enabled'] else '❌'}\n"
        f"   Intervallo: {gist_stats['upload_interval']}s ({gist_stats['upload_interval']//60}m)\n"
        f"   Retention: {gist_stats['retention_days']} giorni\n"
        f"   Log Level: {gist_logger._get_log_level()}"  # ✅ CORRETTO
    )
    
    keyboard = [
        [InlineKeyboardButton("🔄 Auto-Reboot", callback_data="config_autoreboot")],
        [InlineKeyboardButton("⏱️ Intervalli", callback_data="config_intervals")],
        [InlineKeyboardButton("🔔 Notifiche", callback_data="config_notifications")],
        [InlineKeyboardButton("👥 Limiti Utenti", callback_data="config_limits")],
        [InlineKeyboardButton("📋 Log Gist", callback_data="config_gist")],
        [InlineKeyboardButton("🎛️ Menu", callback_data="open_menu")]
    ]
    
    await update.message.reply_text(
        config_text,
        parse_mode='HTML',
        reply_markup=InlineKeyboardMarkup(keyboard)
    )

@with_timeout(30)
@require_admin
async def encryption_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Gestione encryption database"""
    # ✅ IMPORT
    from main import encryption_manager, ENCRYPTION_ENABLED
    
    key_info = encryption_manager.get_key_info()
    
    stats = (
        f"🔐 <b>ENCRYPTION DATABASE</b>\n\n"
        f"🔒 Stato: {'✅ Abilitata' if ENCRYPTION_ENABLED else '❌ Disabilitata'}\n"
        f"🔑 Chiave: <code>{key_info['key_preview']}</code>\n"
        f"📁 File: <code>{key_info['key_file']}</code>\n\n"
        f"<i>La chiave è salvata localmente su ogni server.</i>"
    )
    
    keyboard = [
        [InlineKeyboardButton("📤 Esporta Chiave", callback_data="export_encryption_key")],
        [InlineKeyboardButton("📥 Importa Chiave", callback_data="import_encryption_key")],
        [InlineKeyboardButton(
            "🔒 Disabilita" if ENCRYPTION_ENABLED else "🔓 Abilita",
            callback_data="toggle_encryption"
        )],
        [InlineKeyboardButton("🎛️ Menu", callback_data="open_menu")]
    ]
    
    await update.message.reply_text(
        stats,
        parse_mode='HTML',
        reply_markup=InlineKeyboardMarkup(keyboard)
    )

@with_timeout(30)
@require_admin
async def switch_leader_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Switch manuale del leader"""
    cluster = ha_manager.get_cluster_status()
    
    # ✅ USA active_servers LISTA
    active_servers = cluster.get('active_servers', [])
    
    if not active_servers:
        await update.message.reply_text("❌ Nessun server disponibile nel cluster")
        return
    
    text = (
        f"👑 <b>SWITCH LEADER</b>\n\n"
        f"📍 Leader Corrente: <code>{cluster.get('current_server', 'unknown')}</code>\n"
        f"🌐 Server Disponibili: {cluster.get('total_servers', 1)}\n\n"
        f"Seleziona il nuovo leader:"
    )
    
    keyboard = []
    
    # ✅ ITERA SULLA LISTA
    for srv in active_servers:
        if srv['online']:
            is_current = srv['server_id'] == SERVER_ID
            icon = "👑" if srv['is_leader'] else "😴"
            
            keyboard.append([InlineKeyboardButton(
                f"{icon} {srv['server_id']}{' (corrente)' if is_current else ''}",
                callback_data=f"force_leader:{srv['server_id']}"
            )])
    
    # Opzione per rilasciare leadership
    if ha_manager.is_leader:
        keyboard.append([InlineKeyboardButton(
            "🔓 Rilascia Leadership",
            callback_data="release_leadership"
        )])
    
    keyboard.append([InlineKeyboardButton("❌ Annulla", callback_data="admin_cluster")])
    
    await update.message.reply_text(
        text,
        parse_mode='HTML',
        reply_markup=InlineKeyboardMarkup(keyboard)
    )

@with_timeout(30)
@require_admin
async def sync_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Comando /sync - forza sincronizzazione"""
    await update.message.reply_text("🔄 Sincronizzazione forzata...")
    
    try:
        # Invalida cache
        storage._cache.clear()
        
        # ✅ IMPORT CORRETTO
        from service_monitor_singleton import service_monitor
        service_monitor.invalidate_cache()
        
        # Ricarica config
        config = service_monitor._get_config(force_reload=True)
        
        await update.message.reply_text(
            f"✅ <b>SYNC COMPLETATO</b>\n\n"
            f"Configurazione ricaricata:\n"
            f"• Servizi: {len(config.get('services', {}))}\n"
            f"• Siti web: {len(config.get('websites', {}))}\n"
            f"• REST API: {len(config.get('rest_apis', {}))}\n"
            f"• Server: {config.get('updated_by', 'N/A')}\n"
            f"• Timestamp: {datetime.fromtimestamp(config.get('last_update', 0)).strftime('%H:%M:%S')}",
            parse_mode='HTML'
        )
        
    except Exception as e:
        logger.error(f"❌ Errore sync: {e}")
        await update.message.reply_text(f"❌ Errore: {e}")

@with_timeout(30)
@require_admin
async def healthcheck_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Health check completo CON METRICHE"""
    import psutil
    
    checks = []
    all_ok = True
    
    try:
        # 1. TLS
        tls_status = "✅" if tls_detector.has_modern_tls else "⚠️"
        checks.append(f"{tls_status} TLS: {tls_detector.ssl_version}")
        
        # 2. Memoria
        process = psutil.Process(os.getpid())
        memory_mb = process.memory_info().rss / 1024 / 1024
        mem_status = "✅" if memory_mb < 800 else "⚠️"
        checks.append(f"{mem_status} Memoria: {memory_mb:.0f}MB")
        
        # 3. Thread count
        thread_count = threading.active_count()
        thread_status = "✅" if thread_count < 30 else "⚠️"
        checks.append(f"{thread_status} Threads: {thread_count}")
        
        # 4. Uptime
        uptime_hours = (time.time() - watchdog.start_time) / 3600
        uptime_status = "✅" if uptime_hours < 168 else "⚠️"  # 7 giorni
        checks.append(f"{uptime_status} Uptime: {uptime_hours:.1f}h")
        
        # 5. Database
        db_status = "✅" if not storage.circuit_open else "⚠️"
        db_location = "Network" if storage.use_network else "Local"
        checks.append(f"{db_status} Database: {db_location}")
        if storage.circuit_open:
            checks.append(f"   ⚠️ Circuit breaker APERTO")
        
        # 6. Network share
        network_status = "✅" if storage.use_network else "❌"
        checks.append(f"{network_status} Network share: {NETWORK_SHARE_PATH}")
        
        # 7. Leadership
        leader_status = "👑" if ha_manager.is_leader else "💤"
        checks.append(f"{leader_status} Leadership: {SERVER_ID}")
        
        # 8. Watchdog
        heartbeat_age = time.time() - watchdog.last_heartbeat
        watchdog_status = "✅" if heartbeat_age < 120 else "⚠️"
        checks.append(f"{watchdog_status} Watchdog: {heartbeat_age:.0f}s ago")
        checks.append(f"   Failures: {watchdog.checks_failed}/{watchdog.max_failures}")
        
        # 9. Cache
        cache_size = len(storage._cache)
        cache_status = "✅" if cache_size < 500 else "⚠️"
        checks.append(f"{cache_status} Cache: {cache_size} items")
        
        # 10. Gist logger
        gist_buffer = len(gist_logger.log_buffer)
        gist_status = "✅" if gist_buffer < 1500 else "⚠️"
        checks.append(f"{gist_status} Gist buffer: {gist_buffer}/{gist_logger.max_buffer_size}")
        
        all_ok = "⚠️" not in "\n".join(checks) and "❌" not in "\n".join(checks)
        
        status_icon = "✅" if all_ok else "⚠️"
        
        health_report = (
            f"{status_icon} <b>HEALTH CHECK</b>\n\n"
            + "\n".join(checks)
            + f"\n\n<i>Server: {SERVER_ID}\n"
            f"PID: {os.getpid()}\n"
            f"Restart count: {watchdog.restart_count}</i>"
        )
        
        await update.message.reply_text(health_report, parse_mode='HTML')
        
    except Exception as e:
        logger.error(f"❌ Errore healthcheck: {e}")
        await update.message.reply_text(f"❌ Errore healthcheck: {e}")

@with_timeout(30)
@require_admin
async def force_sync_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    # ✅ IMPORT CORRETTO
    from service_monitor_singleton import service_monitor
    
    service_monitor._cache = None
    service_monitor._cache_time = 0
    
    config = service_monitor._get_config(force_reload=True)
    
    services_count = len(config.get('services', {}))
    websites_count = len(config.get('websites', {}))
    
    await update.message.reply_text(
        f"✅ <b>SYNC FORZATO</b>\n\n"
        f"Configurazione ricaricata:\n"
        f"• Servizi: {services_count}\n"
        f"• Siti web: {websites_count}\n"
        f"• Server: {config.get('updated_by', 'N/A')}\n"
        f"• Timestamp: {datetime.fromtimestamp(config.get('last_update', 0)).strftime('%H:%M:%S')}",
        parse_mode='HTML'
    )

@with_timeout(30)
@require_auth
async def export_data_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Comando /export - esporta dati utente (GDPR)"""
    user_id = update.effective_user.id
    
    await update.message.reply_text("📦 Preparazione export...")
    
    try:
        # ✅ IMPORT CORRETTO
        from service_monitor_singleton import service_monitor
        
        # Ottieni dict dei servizi/websites/api
        all_services = service_monitor.get_services()
        all_websites = service_monitor.get_websites()
        all_rest_apis = service_monitor.get_rest_apis()
        
        # Filtra solo quelli dell'utente
        user_services = [s for s in all_services.values() if s.get('owner_id') == user_id]
        user_websites = [w for w in all_websites.values() if w.get('owner_id') == user_id]
        user_rest_apis = [a for a in all_rest_apis.values() if a.get('owner_id') == user_id]
        
        # Raccogli dati utente
        user_data = {
            'user_info': UserManager.get_user(user_id),
            'services': user_services,
            'websites': user_websites,
            'rest_apis': user_rest_apis,
            'export_date': datetime.now().isoformat()
        }
        
        # Crea JSON
        import json
        json_data = json.dumps(user_data, indent=2, default=str)
        
        # Invia come file
        from io import BytesIO
        file = BytesIO(json_data.encode('utf-8'))
        file.name = f"export_{user_id}_{int(time.time())}.json"
        
        await update.message.reply_document(
            document=file,
            filename=file.name,
            caption="📦 Export dati GDPR"
        )
        
    except Exception as e:
        logger.error(f"❌ Errore export: {e}", exc_info=True)
        await update.message.reply_text(f"❌ Errore: {e}")

@with_timeout(30)
@require_auth
async def cancel_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Annulla qualsiasi operazione in corso"""
    user_id = update.effective_user.id
    
    # Pulisci stato conversazione
    persistent_conv.clear_state(user_id)
    
    keyboard = [[InlineKeyboardButton("🎛️ Menu Principale", callback_data="open_menu")]]
    
    await update.message.reply_text(
        "🚫 <b>OPERAZIONE ANNULLATA</b>\n\n"
        "Tutte le operazioni in corso sono state cancellate.",
        parse_mode='HTML',
        reply_markup=InlineKeyboardMarkup(keyboard)
    )

async def unknown_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = update.message.text
    
    if text.startswith('/'):
        await update.message.reply_text(
            f"❓ Comando non riconosciuto: <code>{text}</code>\n\n"
            "Usa /menu per vedere i comandi disponibili.",
            parse_mode='HTML'
        )
    else:
        await update.message.reply_text(
            "🤔 Non ho capito. Usa /menu!",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("🎛️ Apri Menu", callback_data="open_menu")]
            ])
        )

@with_timeout(30)
@require_admin
async def gist_debug_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Debug configurazione Gist"""
    
    stats = gist_logger.get_stats()
    reboot_stats = reboot_logger.get_stats()
    
    # Check handler
    has_gist_handler = False
    for handler in logger.handlers:
        if isinstance(handler, logging.Handler) and handler.__class__.__name__ == 'GistHandler':
            has_gist_handler = True
            break
    
    text = (
        f"🔍 <b>GIST DEBUG</b>\n\n"
        
        f"<b>Configurazione:</b>\n"
        f"📤 Enabled: {GIST_ENABLED}\n"
        f"📈 Log Level: {gist_logger._get_log_level()}\n"  # ✅ CORRETTO
        f"⏱️ Intervallo: {stats['upload_interval']}s\n"
        f"🗑️ Retention: {stats['retention_days']}d\n\n"
        
        f"<b>Buffer Status:</b>\n"
        f"📋 Log buffer: {stats['buffer_size']}/{stats['max_buffer']}\n"
        f"🔄 Reboot buffer: {reboot_stats['buffer_size']}/{reboot_stats['max_buffer']}\n\n"
        
        f"<b>Upload Status:</b>\n"
        f"📤 Last upload: {datetime.fromtimestamp(stats['last_upload']).strftime('%H:%M:%S') if stats['last_upload'] else 'Mai'}\n"
        f"⏰ Next upload: ~{stats['upload_interval'] - (time.time() - stats['last_upload']):.0f}s\n\n"
        
        f"<b>Logging:</b>\n"
        f"🎛️ Handler registrato: {'✅' if has_gist_handler else '❌'}\n"
        f"📊 Log in memoria: {len([h for h in logger.handlers])}\n\n"
        
        f"<b>Leadership:</b>\n"
        f"👑 Is leader: {ha_manager.is_leader}\n"
        f"🎛️ Polling active: {ha_manager.polling_active}\n"
    )
    
    keyboard = [
        [InlineKeyboardButton("🔄 Force Upload", callback_data="gist_upload_now")],
        [InlineKeyboardButton("📋 View Logs", url=gist_logger.get_gist_url())],
        [InlineKeyboardButton("🎛️ Menu", callback_data="open_menu")]
    ]
    
    await update.message.reply_text(
        text,
        parse_mode='HTML',
        reply_markup=InlineKeyboardMarkup(keyboard)
    )


@with_timeout(30)
@require_admin
async def watchdog_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Statistiche watchdog (Admin)"""
    stats = watchdog.get_stats()
    
    uptime_hours = stats['uptime_hours']
    uptime_days = int(uptime_hours / 24)
    uptime_hours_remain = uptime_hours % 24
    
    text = (
        f"🐕 <b>WATCHDOG STATUS</b>\n\n"
        f"⏱️ Uptime: {uptime_days}d {uptime_hours_remain:.1f}h\n"
        f"💓 Heartbeat: {stats['last_heartbeat_age']:.0f}s fa\n"
        f"❌ Check falliti: {stats['checks_failed']}/{watchdog.max_failures}\n"
        f"🔄 Restart totali: {stats['restart_count']}\n"
        f"📊 Restart recenti: {stats['recent_restarts']}/5 (ultima ora)\n\n"
        
        f"<b>Errori per Tipo:</b>\n"
    )
    
    for error_type, count in stats['error_types'].items():
        icon = "❌" if count > 0 else "✅"
        text += f"   {icon} {error_type}: {count}\n"
    
    if stats['graceful_restart_pending']:
        text += f"\n⚠️ <b>Graceful restart in attesa</b>"
    
    keyboard = [
        [InlineKeyboardButton("🔄 Request Restart", callback_data="watchdog_restart")],
        [InlineKeyboardButton("📊 Dettagli Sistema", callback_data="system_details")],
        [InlineKeyboardButton("🎛️ Menu", callback_data="open_menu")]
    ]
    
    await update.message.reply_text(
        text,
        parse_mode='HTML',
        reply_markup=InlineKeyboardMarkup(keyboard)
    )



# ===== HANDLER MESSAGGI TESTUALI =====
# SOSTITUISCI handle_text_message() con questa versione completa:

async def handle_text_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handler per messaggi di testo - gestisce conversazioni persistenti"""
    user_id = update.effective_user.id
    
    # ✅ GESTIONE UPLOAD FILE (prima di tutto)
    if update.message.document:
        state_data = persistent_conv.load_state(user_id)
        
        if state_data and state_data['type'] == 'import_encryption_key':
            file = await update.message.document.get_file()
            file_bytes = await file.download_as_bytearray()
            
            try:
                backup_json = file_bytes.decode('utf-8')
                
                if encryption_manager.import_key_backup(backup_json):
                    await update.message.reply_text(
                        "✅ <b>CHIAVE IMPORTATA</b>\n\n"
                        "Riavvia il bot per applicare la nuova chiave.",
                        parse_mode='HTML'
                    )
                else:
                    await update.message.reply_text("❌ Errore import chiave. Verifica il file.")
            except Exception as e:
                await update.message.reply_text(f"❌ Errore: {e}")
            
            persistent_conv.clear_state(user_id)
            return
        else:
            # File non gestito
            await update.message.reply_text(
                "❓ File ricevuto ma nessuna operazione in corso.\n"
                "Usa /menu per iniziare."
            )
            return
    
    # Stato conversazione
    state_data = persistent_conv.load_state(user_id)
    
    if not state_data:
        keyboard = [[InlineKeyboardButton("🎛️ Apri Menu", callback_data="open_menu")]]
        
        await update.message.reply_text(
            "👋 Ciao! Usa il pulsante qui sotto per aprire il menu:",
            reply_markup=InlineKeyboardMarkup(keyboard)
        )
        return
    
    conv_type = state_data['type']
    
    if conv_type == 'add_service':
        await handle_service_data(update, context, state_data)
    elif conv_type == 'add_website':
        await handle_website_data(update, context, state_data)
    elif conv_type == 'add_rest_api':
        await handle_rest_api_data(update, context, state_data)
    elif conv_type == 'edit_setting':
        await handle_setting_edit(update, context, state_data)
    elif conv_type == 'change_gist_retention':
        await handle_gist_retention_change(update, context, state_data)
    elif conv_type == 'gist_interval_custom':
        await handle_gist_interval_custom(update, context, state_data)
    elif conv_type == 'gist_retention_custom':
        await handle_gist_retention_custom(update, context, state_data)

    elif conv_type == 'import_encryption_key':
        # Già gestito sopra se è un file
        await update.message.reply_text(
            "📥 Per favore invia il file JSON della chiave.\n"
            "Oppure /cancel per annullare."
        )

async def handle_service_data(update: Update, context: ContextTypes.DEFAULT_TYPE, state_data: Dict):
    """Gestisce dati servizio"""
    user_id = update.effective_user.id
    service_type = state_data['data']['service_type']
    text = update.message.text.strip()
    
    parts = [p.strip() for p in text.split('|')]
    
    if service_type == 'ping':
        if len(parts) != 2:
            await update.message.reply_text(
                "❌ Formato errato per PING\n\n"
                "Usa: <code>nome|host</code>",
                parse_mode='HTML'
            )
            return
        name, host = parts
        port = 0
    else:
        if len(parts) != 3:
            await update.message.reply_text(
                "❌ Formato errato\n\n"
                "Usa: <code>nome|host|porta</code>",
                parse_mode='HTML'
            )
            return
        name, host, port_str = parts
        try:
            port = int(port_str)
            if not (1 <= port <= 65535):
                raise ValueError
        except:
            await update.message.reply_text(
                "❌ Porta non valida (1-65535)"
            )
            return
    
    if len(name) < 2:
        await update.message.reply_text("❌ Nome troppo corto (min 2 caratteri)")
        return
    
    if not validate_host(host):
        await update.message.reply_text("❌ Host non valido")
        return
    
    can_control = UserManager.can_control_switch(user_id)
    
    # Salva dati in cache per evitare limite 64 char Telegram
    notify_data = {
        'action': 'finalize_service',
        'option': 'notify',
        'name': name,
        'host': host,
        'port': port,
        'service_type': service_type
    }
    notify_id = callback_cache.store(notify_data)

    keyboard = [
        [InlineKeyboardButton("🔔 Solo Notifiche", callback_data=f"cached:{notify_id}")]
    ]

    if can_control:
        restart_data = notify_data.copy()
        restart_data['option'] = 'restart'
        restart_id = callback_cache.store(restart_data)
        
        keyboard.append([
            InlineKeyboardButton("🔄 Auto-Restart", callback_data=f"cached:{restart_id}")
        ])
    
    keyboard.append([InlineKeyboardButton("❌ Annulla", callback_data="my_services")])
    
    await update.message.reply_text(
        f"✅ <b>Dati ricevuti</b>\n\n"
        f"📛 Nome: {name}\n"
        f"🌐 Host: {host}\n"
        f"🔌 Porta: {port}\n"
        f"🔧 Tipo: {service_type.upper()}\n\n"
        f"Seleziona le opzioni:",
        parse_mode='HTML',
        reply_markup=InlineKeyboardMarkup(keyboard)
    )
    
    persistent_conv.clear_state(user_id)

async def handle_website_data(update: Update, context: ContextTypes.DEFAULT_TYPE, state_data: Dict):
    """Gestisce dati website"""
    user_id = update.effective_user.id
    data = state_data['data']
    text = update.message.text.strip()
    
    if 'url' not in data:
        if not validate_url(text):
            await update.message.reply_text(
                "❌ URL non valido. Deve iniziare con http:// o https://\n\n"
                "Riprova:"
            )
            return
        
        data['url'] = text
        persistent_conv.save_state(user_id, 'add_website', data)
        
        await update.message.reply_text(
            "📛 Inserisci un nome descrittivo per questo sito:"
        )
    
    elif 'name' not in data:
        if len(text) < 2:
            await update.message.reply_text(
                "❌ Nome troppo corto. Inserisci almeno 2 caratteri:"
            )
            return
        
        data['name'] = sanitize_string(text, 50)
        persistent_conv.save_state(user_id, 'add_website', data)
        
        keyboard = [
            [InlineKeyboardButton("📄 Tutto il sito", callback_data="selector_none")],
            [InlineKeyboardButton("🎯 Selettore CSS specifico", callback_data="selector_custom")]
        ]
        
        await update.message.reply_text(
            "🎯 Vuoi monitorare tutto il sito o solo una parte?",
            reply_markup=InlineKeyboardMarkup(keyboard)
        )
    
    elif 'selector_choice' in data and data['selector_choice'] == 'custom':
        data['selector'] = sanitize_string(text, 100)
        
        website_id = service_monitor.add_website(
            url=data['url'],
            name=data['name'],
            owner_id=user_id,
            selector=data.get('selector')
        )
        
        selector_text = data.get('selector', 'Tutto il sito')
        
        keyboard = [
            [InlineKeyboardButton("🌐 I Miei Siti Web", callback_data="my_websites")],
            [InlineKeyboardButton("🎛️ Menu Principale", callback_data="open_menu")]
        ]

        await update.message.reply_text(
            f"✅ <b>SITO WEB AGGIUNTO</b>\n\n"
            f"📛 Nome: {data['name']}\n"
            f"🔗 URL: {data['url']}\n"
            f"🎯 Monitoraggio: {selector_text}",
            parse_mode='HTML',
            reply_markup=InlineKeyboardMarkup(keyboard)
        )

        persistent_conv.clear_state(user_id)

async def handle_rest_api_data(update: Update, context: ContextTypes.DEFAULT_TYPE, state_data: Dict):
    """Gestisce dati REST API"""
    user_id = update.effective_user.id
    data = state_data['data']
    text = update.message.text.strip()
    step = data.get('step')
    
    if step == 'url':
        is_valid, error_msg = validate_rest_api_url(text)
        if not is_valid:
            await update.message.reply_text(
                f"❌ {error_msg}\n\nRiprova:"
            )
            return
        
        data['url'] = text
        data['step'] = 'name'
        persistent_conv.save_state(user_id, 'add_rest_api', data)
        
        await update.message.reply_text("📛 Inserisci un nome descrittivo:")
    
    elif step == 'name':
        if len(text) < 2:
            await update.message.reply_text("❌ Nome troppo corto. Inserisci almeno 2 caratteri:")
            return
        
        data['name'] = sanitize_string(text, 50)
        data['step'] = 'method'
        persistent_conv.save_state(user_id, 'add_rest_api', data)
        
        keyboard = [
            [InlineKeyboardButton("GET", callback_data="rest_method:GET")],
            [InlineKeyboardButton("POST", callback_data="rest_method:POST")],
            [InlineKeyboardButton("PUT", callback_data="rest_method:PUT")],
            [InlineKeyboardButton("DELETE", callback_data="rest_method:DELETE")],
            [InlineKeyboardButton("PATCH", callback_data="rest_method:PATCH")]
        ]
        
        await update.message.reply_text(
            "🔧 Seleziona il metodo HTTP:",
            reply_markup=InlineKeyboardMarkup(keyboard)
        )
    
    elif step == 'headers':
        # Headers opzionali in formato: "Key: Value\nKey2: Value2"
        if text.lower() == 'skip':
            data['headers'] = {}
        else:
            headers = {}
            for line in text.split('\n'):
                if ':' in line:
                    key, value = line.split(':', 1)
                    headers[key.strip()] = value.strip()
            data['headers'] = headers
        
        # ✅ Per GET/DELETE, salta body
        if data['method'] in ['GET', 'DELETE']:
            data['body'] = None
            data['step'] = 'monitor_key'
            persistent_conv.save_state(user_id, 'add_rest_api', data)
            
            # ✅ VAI DIRETTO A MONITOR KEY
            await update.message.reply_text(
                "🔑 <b>MONITORAGGIO CHIAVE SPECIFICA</b>\n\n"
                "Vuoi monitorare solo una chiave specifica della response JSON?\n\n"
                "Questo è utile per ignorare campi come 'timestamp' che cambiano sempre.\n\n"
                "<b>Per il tuo endpoint:</b>\n"
                f"<code>{data['url']}</code>\n\n"
                "<b>Esempi validi:</b>\n"
                "• <code>status</code> - chiave radice ✅\n"
                "• <code>message</code> - chiave radice ✅\n"
                "• <code>data.temperature</code> - chiave annidata ✅\n"
                "• <code>user.profile.name</code> - multi-livello ✅\n\n"
                "Oppure scrivi <code>skip</code> per monitorare l'intera response (include timestamp).",
                parse_mode='HTML'
            )
        else:
            # POST/PUT/PATCH - chiedi body
            data['step'] = 'body'
            persistent_conv.save_state(user_id, 'add_rest_api', data)
            
            await update.message.reply_text(
                "📝 Inserisci il body JSON (o scrivi 'skip'):\n"
                "Esempio:\n"
                "<code>{\"key\": \"value\"}</code>",
                parse_mode='HTML'
            )
    
    elif step == 'body':
        if text.lower() == 'skip':
            data['body'] = None
        else:
            try:
                import json
                data['body'] = json.loads(text)
            except:
                await update.message.reply_text(
                    "❌ JSON non valido. Riprova o scrivi 'skip':"
                )
                return
        
        # ✅ CHIEDI MONITOR KEY
        data['step'] = 'monitor_key'
        persistent_conv.save_state(user_id, 'add_rest_api', data)
        
        await update.message.reply_text(
            "🔑 <b>MONITORAGGIO CHIAVE SPECIFICA</b>\n\n"
            "Vuoi monitorare solo una chiave specifica della response JSON?\n\n"
            "Questo è utile per ignorare campi come 'timestamp' che cambiano sempre.\n\n"
            "<b>Esempi:</b>\n"
            "• <code>status</code> - chiave radice\n"
            "• <code>message</code> - chiave radice\n"
            "• <code>data.temperature</code> - chiave annidata\n\n"
            "Oppure scrivi <code>skip</code> per monitorare l'intera response.",
            parse_mode='HTML'
        )
    
    elif step == 'monitor_key':
        # ✅ SALVA MONITOR KEY
        if text.lower() == 'skip':
            data['monitor_key'] = None
        else:
            data['monitor_key'] = text
        
        # ✅ FINALIZZA
        await finalize_rest_api(update, user_id, data)


async def handle_gist_retention_change(update: Update, context: ContextTypes.DEFAULT_TYPE, state_data: Dict):
    """Gestisce cambio retention Gist"""
    user_id = update.effective_user.id
    text = update.message.text.strip()
    
    try:
        days = int(text)
        
        if days < 1 or days > 90:
            await update.message.reply_text("❌ Valore non valido. Deve essere tra 1 e 90 giorni.")
            return
        
        gist_logger.set_retention_days(days)
        
        keyboard = [
            [InlineKeyboardButton("🔙 Impostazioni Gist", callback_data="gist_settings")],
            [InlineKeyboardButton("🎛️ Menu", callback_data="open_menu")]
        ]
        
        await update.message.reply_text(
            f"✅ <b>RETENTION AGGIORNATA</b>\n\n"
            f"Nuova retention: {days} giorni\n\n"
            f"<i>I file più vecchi di {days} giorni saranno eliminati al prossimo upload.</i>",
            parse_mode='HTML',
            reply_markup=InlineKeyboardMarkup(keyboard)
        )
        
        persistent_conv.clear_state(user_id)
        
    except ValueError:
        await update.message.reply_text("❌ Valore non valido. Inserisci un numero intero.")

async def handle_gist_interval_custom(update: Update, context: ContextTypes.DEFAULT_TYPE, state_data: Dict):
    """Gestisce intervallo custom"""
    user_id = update.effective_user.id
    text = update.message.text.strip()
    
    try:
        seconds = int(text)
        
        gist_logger.set_upload_interval(seconds)
        
        keyboard = [
            [InlineKeyboardButton("🔙 Impostazioni Gist", callback_data="gist_settings")],
            [InlineKeyboardButton("🎛️ Menu", callback_data="open_menu")]
        ]
        
        await update.message.reply_text(
            f"✅ <b>INTERVALLO AGGIORNATO</b>\n\n"
            f"Nuovo intervallo: {seconds}s ({seconds//60}m)\n\n"
            f"<i>Le modifiche sono attive immediatamente.</i>",
            parse_mode='HTML',
            reply_markup=InlineKeyboardMarkup(keyboard)
        )
        
        persistent_conv.clear_state(user_id)
        
    except ValueError as e:
        await update.message.reply_text(f"❌ {e}")
    except:
        await update.message.reply_text("❌ Valore non valido. Inserisci un numero tra 60 e 3600.")

async def handle_gist_retention_custom(update: Update, context: ContextTypes.DEFAULT_TYPE, state_data: Dict):
    """Gestisce retention custom"""
    user_id = update.effective_user.id
    text = update.message.text.strip()
    
    try:
        days = int(text)
        
        gist_logger.set_retention_days(days)
        
        keyboard = [
            [InlineKeyboardButton("🔙 Impostazioni Gist", callback_data="gist_settings")],
            [InlineKeyboardButton("🎛️ Menu", callback_data="open_menu")]
        ]
        
        await update.message.reply_text(
            f"✅ <b>RETENTION AGGIORNATA</b>\n\n"
            f"Nuova retention: {days} giorni\n\n"
            f"<i>I file più vecchi di {days} giorni saranno eliminati al prossimo upload.</i>",
            parse_mode='HTML',
            reply_markup=InlineKeyboardMarkup(keyboard)
        )
        
        persistent_conv.clear_state(user_id)
        
    except ValueError as e:
        await update.message.reply_text(f"❌ {e}")
    except:
        await update.message.reply_text("❌ Valore non valido. Inserisci un numero tra 1 e 90.")

async def finalize_rest_api(update: Update, user_id: int, data: Dict):
    """Finalizza creazione REST API"""
    from service_monitor_singleton import service_monitor
    
    try:
        api_id = service_monitor.add_rest_api(
            url=data['url'],
            name=data['name'],
            owner_id=user_id,
            method=data.get('method', 'GET'),
            headers=data.get('headers', {}),
            body=data.get('body'),
            expected_status_codes=[200, 201, 204],
            monitor_changes=True,
            monitor_key=data.get('monitor_key')
        )
        
        # ✅ MOSTRA CHIAVE MONITORATA
        monitor_info = ""
        if data.get('monitor_key'):
            monitor_info = f"\n🔑 Monitora chiave: <code>{data['monitor_key']}</code>\n💡 Ignorerà cambiamenti in altri campi"
        else:
            monitor_info = "\n📄 Monitora: Intera response (include timestamp)"
        
        keyboard = [
            [InlineKeyboardButton("🌐 Le Mie API", callback_data="my_rest_apis")],
            [InlineKeyboardButton("🎛️ Menu Principale", callback_data="open_menu")]
        ]
        
        await update.message.reply_text(
            f"✅ <b>REST API AGGIUNTA</b>\n\n"
            f"📛 Nome: {data['name']}\n"
            f"🔗 URL: {data['url']}\n"
            f"🔧 Method: {data.get('method', 'GET')}"
            f"{monitor_info}",
            parse_mode='HTML',
            reply_markup=InlineKeyboardMarkup(keyboard)
        )
        
        persistent_conv.clear_state(user_id)
        
    except Exception as e:
        logger.error(f"Errore creazione REST API: {e}", exc_info=True)
        await update.message.reply_text(f"❌ Errore: {e}")
        
async def handle_setting_edit(update: Update, context: ContextTypes.DEFAULT_TYPE, state_data: Dict):
    """Gestisce modifica impostazione"""
    user_id = update.effective_user.id
    
    if not UserManager.is_admin(user_id):
        await update.message.reply_text("❌ Non autorizzato")
        persistent_conv.clear_state(user_id)
        return
    
    setting_key = state_data['data']['setting_key']
    setting_name = state_data['data']['setting_name']
    setting_type = state_data['data']['setting_type']
    text = update.message.text.strip()
    
    try:
        if setting_type == 'int':
            new_value = int(text)
            if new_value < 1:
                raise ValueError("Valore deve essere positivo")
        elif setting_type == 'bool':
            if text.lower() in ['true', 'si', 'sì', 'yes', '1', 'on']:
                new_value = True
            elif text.lower() in ['false', 'no', '0', 'off']:
                new_value = False
            else:
                raise ValueError("Valore booleano non valido")
        else:
            new_value = text
        
        service_monitor.update_settings({setting_key: new_value})
        
        keyboard = [
            [InlineKeyboardButton("🔙 Impostazioni", callback_data="admin_settings")],
            [InlineKeyboardButton("🎛️ Menu Principale", callback_data="open_menu")]
        ]

        await update.message.reply_text(
            f"✅ <b>IMPOSTAZIONE AGGIORNATA</b>\n\n"
            f"Parametro: {setting_name}\n"
            f"Nuovo valore: <code>{new_value}</code>",
            parse_mode='HTML',
            reply_markup=InlineKeyboardMarkup(keyboard)
        )
        
        persistent_conv.clear_state(user_id)
        
    except ValueError as e:
        await update.message.reply_text(
            f"❌ Valore non valido: {e}\n\n"
            "Riprova:"
        )

# ===== CALLBACK HANDLER PRINCIPALE =====
@require_auth
async def button_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await safe_answer_callback(query)
    
    data = query.data
    user_id = update.effective_user.id
    
    # ✅ IMPORT CORRETTI - service_monitor dal singleton
    from main import (
        gist_logger, 
        reboot_logger, 
        state_exporter,
        GIST_ENABLED, 
        # GIST_LOG_LEVEL,
        UserManager,
        persistent_conv,
        callback_cache,
        storage,
        tuya_controller,
        ha_manager,
        SERVER_ID,
        rate_limiter,
        pending_reboots,
        rest_api_monitor
    )
    
    # ✅ service_monitor dal singleton
    from service_monitor_singleton import service_monitor
    
    # Importa handler specifici
    from callback_handlers import (
        handle_cancel_reboot,
        handle_quickadd_service,
        handle_finalize_service,
        handle_selector,
        handle_menu_navigation,
        handle_service_management,
        handle_website_management,
        handle_rest_api_management,
        handle_user_management,
        handle_admin_functions,
        handle_help_system,
        handle_settings_edit,
        handle_reboot_conditions,
        handle_set_condition,
        handle_select_services,
        handle_toggle_dependency
    )
    
    
    # Routing callback
    if data.startswith("cancel_reboot:"):
        await handle_cancel_reboot(query, data, user_id, context)
    
    elif data.startswith("quickadd:"):
        await handle_quickadd_service(query, data, user_id)
    
    elif data.startswith("finalize_service:"):
        await handle_finalize_service(query, data, user_id)

    elif data.startswith("cached:"):
        # Recupera dati dalla cache
        cache_id = data.split(":", 1)[1]
        cached_data = callback_cache.retrieve(cache_id)
        
        if not cached_data:
            await safe_answer_callback(query, "⚠️ Dati scaduti, riprova", show_alert=True)
            return
        
        action = cached_data.get('action')
        
        if action == 'finalize_service':
            # Ricostruisci callback_data originale
            reconstructed = f"finalize_service:{cached_data['option']}:{cached_data['name']}:{cached_data['host']}:{cached_data['port']}:{cached_data['service_type']}"
            await handle_finalize_service(query, reconstructed, user_id)

    elif data.startswith("rest_method:"):
        method = data.split(":", 1)[1]
        
        state_data = persistent_conv.load_state(user_id)
        if state_data and state_data['type'] == 'add_rest_api':
            rest_data = state_data['data']
            rest_data['method'] = method
            rest_data['step'] = 'headers'
            persistent_conv.save_state(user_id, 'add_rest_api', rest_data)
            
            await query.message.reply_text(
                f"✅ Method: {method}\n\n"
                "📋 Inserisci headers (opzionale):\n"
                "Formato:\n<code>Key: Value\nKey2: Value2</code>\n"
                "Oppure scrivi 'skip'",
                parse_mode='HTML'
            )

    elif data.startswith("selector_"):
        await handle_selector(query, data, user_id)
    
    elif data in ["open_menu", "my_services", "my_websites", "my_stats", "add_service", "add_website"]:
        await handle_menu_navigation(query, data, user_id)
    
    elif data == "my_rest_apis":
        await handle_menu_navigation(query, data, user_id)
    
    elif data == "add_rest_api":
        await handle_menu_navigation(query, data, user_id)

    elif data.startswith("service_detail:") or data.startswith("toggle_service:") or data.startswith("toggle_restart:") or data.startswith("manual_reboot:") or data.startswith("delete_service:") or data.startswith("confirm_delete_service:") or data.startswith("check_now:"):
        await handle_service_management(query, data, user_id, context)

    elif data.startswith("reboot_conditions:"):
        from callback_handlers import handle_reboot_conditions
        await handle_reboot_conditions(query, data, user_id)

    elif data.startswith("set_condition:"):
        from callback_handlers import handle_set_condition
        await handle_set_condition(query, data, user_id)

    elif data.startswith("select_services:"):
        from callback_handlers import handle_select_services
        await handle_select_services(query, data, user_id)

    elif data.startswith("toggle_dep:"):
        from callback_handlers import handle_toggle_dependency
        await handle_toggle_dependency(query, data, user_id)
    
    elif data.startswith("website_detail:") or data.startswith("toggle_website:") or data.startswith("delete_website:") or data.startswith("confirm_delete_website:"):
        await handle_website_management(query, data, user_id)
    
    elif data.startswith("rest_api_detail:") or data.startswith("toggle_rest_api:") or data.startswith("toggle_rest_monitor:") or data.startswith("delete_rest_api:") or data.startswith("confirm_delete_rest_api:") or data.startswith("check_rest_now:"):
        await handle_rest_api_management(query, data, user_id, context)

    elif data.startswith("approve_user:") or data.startswith("reject_user:"):
        await handle_user_management(query, data, user_id, context)

    elif data.startswith("force_leader:"):
        if not UserManager.is_admin(user_id):
            await safe_answer_callback(query, "❌ Solo admin", show_alert=True)
            return
        
        target_server = data.split(":", 1)[1]
        
        from main import ha_manager
        
        result = ha_manager.force_leadership_change(target_server)
        
        if result['success']:
            await safe_answer_callback(query, f"✅ {result['message']}", show_alert=True)
            
            # Notifica cambio
            await query.message.reply_text(
                f"👑 <b>LEADERSHIP CAMBIATA</b>\n\n"
                f"{result['message']}\n\n"
                f"<i>{result.get('note', '')}</i>",
                parse_mode='HTML'
            )
        else:
            await safe_answer_callback(query, f"❌ {result['error']}", show_alert=True)

    elif data == "show_switch_leader":
        if not UserManager.is_admin(user_id):
            await safe_answer_callback(query, "❌ Solo admin", show_alert=True)
            return
        
        from main import ha_manager
        cluster = ha_manager.get_cluster_status()
        
        text = (
            f"👑 <b>SWITCH LEADER</b>\n\n"
            f"📍 Leader Corrente: <code>{cluster.get('current_server', 'unknown')}</code>\n"
            f"🌐 Server Disponibili: {cluster.get('total_servers', 1)}\n\n"
            f"Seleziona il nuovo leader:"
        )
        
        keyboard = []
        
        # ✅ USA active_servers LISTA
        active_servers = cluster.get('active_servers', [])
        
        for srv in active_servers:
            if srv['online']:
                from main import SERVER_ID
                is_current = srv['server_id'] == SERVER_ID
                icon = "👑" if srv['is_leader'] else "😴"
                
                keyboard.append([InlineKeyboardButton(
                    f"{icon} {srv['server_id']}{' (corrente)' if is_current else ''}",
                    callback_data=f"force_leader:{srv['server_id']}"
                )])
        
        if ha_manager.is_leader:
            keyboard.append([InlineKeyboardButton(
                "🔓 Rilascia Leadership",
                callback_data="release_leadership"
            )])
        
        keyboard.append([InlineKeyboardButton("❌ Annulla", callback_data="admin_cluster")])
        
        await safe_edit_message(query, text, parse_mode='HTML', reply_markup=InlineKeyboardMarkup(keyboard))

    elif data == "release_leadership":
        if not UserManager.is_admin(user_id):
            await safe_answer_callback(query, "❌ Solo admin", show_alert=True)
            return
        
        from main import ha_manager
        
        if not ha_manager.is_leader:
            await safe_answer_callback(query, "❌ Non sono leader", show_alert=True)
            return
        
        result = ha_manager.force_leadership_change(target_server_id=None)
        
        if result['success']:
            await safe_answer_callback(query, f"✅ {result['message']}", show_alert=True)
            
            await query.message.reply_text(
                f"🔓 <b>LEADERSHIP RILASCIATA</b>\n\n"
                f"{result['message']}\n\n"
                f"<i>Un altro server acquisirà la leadership automaticamente.</i>",
                parse_mode='HTML'
            )
        else:
            await safe_answer_callback(query, f"❌ {result['error']}", show_alert=True)

    elif data == "gist_upload_now":
        if not UserManager.is_admin(user_id):
            await safe_answer_callback(query, "❌ Solo admin", show_alert=True)
            return
        
        if not GIST_ENABLED:
            await safe_answer_callback(query, "❌ Gist disabilitato", show_alert=True)
            return
        
        await safe_answer_callback(query, "⏳ Upload in corso...")
        
        try:
            # ✅ UPLOAD LOG
            if gist_logger.log_buffer:
                await gist_logger._upload_to_gist()
                log_uploaded = True
            else:
                log_uploaded = False
            
            # ✅ UPLOAD RIAVVII
            if reboot_logger.reboot_buffer:
                await reboot_logger.upload_to_gist()
                reboot_uploaded = True
            else:
                reboot_uploaded = False
            
            # ✅ UPLOAD STATO (SEMPRE, anche se vuoto crea header)
            await state_exporter.upload_to_gist()
            state_uploaded = True
            
            # Messaggio risultato
            results = []
            if log_uploaded:
                results.append("✅ Log sistema")
            if reboot_uploaded:
                results.append("✅ Log riavvii")
            if state_uploaded:
                results.append("✅ Stato monitoraggio")
            
            if not results:
                results.append("⚠️ Nessun dato da uploadare")
            
            keyboard = [[InlineKeyboardButton("🔙 Log", callback_data="back_to_logs")]]
            
            await query.message.reply_text(
                f"📤 <b>UPLOAD COMPLETATO</b>\n\n" + "\n".join(results),
                parse_mode='HTML',
                reply_markup=InlineKeyboardMarkup(keyboard)
            )
            
        except Exception as e:
            logger.error(f"❌ Errore upload manuale: {e}")
            await query.message.reply_text(f"❌ Errore: {e}")
            
    elif data == "back_to_logs":
        if not UserManager.is_admin(user_id):
            await safe_answer_callback(query, "❌ Solo admin", show_alert=True)
            return
        
        # ✅ Variabili già importate
        if not GIST_ENABLED:
            await query.message.reply_text("❌ Upload log su Gist disabilitato")
            return
        
        gist_url = gist_logger.get_gist_url()
        gist_stats = gist_logger.get_stats()
        reboot_stats = reboot_logger.get_stats()
        state_stats = state_exporter.get_stats()
        
        stats = (
            f"📋 <b>LOG SU GITHUB GIST</b>\n\n"
            f"🔗 <a href='{gist_url}'>Apri Gist</a>\n\n"
            
            f"📊 <b>Log Sistema:</b>\n"
            f"   File: <code>monitor_log_YYYYMMDD.csv</code>\n"
            f"   Buffer: {gist_stats['buffer_size']}/{gist_stats['max_buffer']}\n"
            f"   Ultimo upload: {datetime.fromtimestamp(gist_stats['last_upload']).strftime('%H:%M:%S') if gist_stats['last_upload'] else 'Mai'}\n"
            f"   ⏱️ Intervallo: {gist_stats['upload_interval']}s ({gist_stats['upload_interval']//60}m)\n"
            f"   🗑️ Retention: {gist_stats['retention_days']} giorni\n\n"
            
            f"🔄 <b>Log Riavvii Tuya:</b>\n"
            f"   File: <code>reboot_history.csv</code>\n"
            f"   Buffer: {reboot_stats['buffer_size']}/{reboot_stats['max_buffer']}\n"
            f"   Ultimo upload: {datetime.fromtimestamp(reboot_stats['last_upload']).strftime('%H:%M:%S') if reboot_stats['last_upload'] else 'Mai'}\n\n"
            
            f"📈 <b>Stato Monitoraggio:</b>\n"
            f"   File: <code>monitor_state.csv</code>\n"
            f"   Ultimo export: {datetime.fromtimestamp(state_stats['last_export']).strftime('%H:%M:%S') if state_stats['last_export'] else 'Mai'}\n"
            f"   Contiene: Tutti i servizi/siti/API monitorati\n\n"
            
            f"📈 Livello log: {gist_logger._get_log_level()}\n\n"  # ✅ CORRETTO
            f"<i>💡 I log sistema vengono organizzati per giorno.\n"
            f"I file più vecchi di {gist_stats['retention_days']} giorni vengono eliminati automaticamente.\n"
            f"Lo stato di monitoraggio viene aggiornato ogni {gist_stats['upload_interval']}s.</i>"
        )
        
        keyboard = [
            [
                InlineKeyboardButton("⏱️ Intervallo", callback_data="change_gist_interval"),
                InlineKeyboardButton("🗑️ Retention", callback_data="change_gist_retention")
            ],
            [InlineKeyboardButton("🔄 Upload Ora", callback_data="gist_upload_now")],
            [InlineKeyboardButton("⚙️ Altre Opzioni", callback_data="gist_settings")]
        ]
        
        await safe_edit_message(
            query,
            stats,
            parse_mode='HTML',
            reply_markup=InlineKeyboardMarkup(keyboard),
            disable_web_page_preview=True
        )

    elif data == "gist_settings":
        if not UserManager.is_admin(user_id):
            await safe_answer_callback(query, "❌ Solo admin", show_alert=True)
            return
        
        from service_monitor_singleton import service_monitor
        settings = service_monitor.get_settings()
        
        gist_stats = gist_logger.get_stats()
        reboot_stats = reboot_logger.get_stats()
        
        text = (
            f"⚙️ <b>IMPOSTAZIONI GIST</b>\n\n"
            f"📤 Upload: {'✅ Abilitato' if gist_stats['enabled'] else '❌ Disabilitato'}\n"
            f"⏱️ Intervallo: {gist_stats['upload_interval']}s ({gist_stats['upload_interval']//60}m)\n"
            f"🗑️ Retention: {gist_stats['retention_days']} giorni\n"
            f"📊 Log Level: {gist_stats['log_level']}\n\n"
            
            f"<b>Buffer Status:</b>\n"
            f"📋 Log buffer: {gist_stats['buffer_size']}/{gist_stats['max_buffer']}\n"
            f"🔄 Reboot buffer: {reboot_stats['buffer_size']}/{reboot_stats['max_buffer']}\n\n"
            
            f"<b>Upload Info:</b>\n"
            f"📤 Ultimo upload: {datetime.fromtimestamp(gist_stats['last_upload']).strftime('%H:%M:%S') if gist_stats['last_upload'] else 'Mai'}\n"
            f"⏰ Prossimo upload: ~{gist_stats['upload_interval'] - int(time.time() - gist_stats['last_upload'])}s"
        )
        
        keyboard = [
            [InlineKeyboardButton(
                "📤 Disabilita" if gist_stats['enabled'] else "📤 Abilita",
                callback_data="toggle_gist"
            )],
            [InlineKeyboardButton("⏱️ Intervallo Upload", callback_data="change_gist_interval")],
            [InlineKeyboardButton("🗑️ Retention Files", callback_data="change_gist_retention")],
            [InlineKeyboardButton("📊 Log Level", callback_data="change_gist_loglevel")],  # ✅ NUOVO
            [InlineKeyboardButton("🔄 Upload Ora", callback_data="gist_upload_now")],
            [InlineKeyboardButton("🔙 Configurazione", callback_data="back_to_config")]
        ]
        
        await safe_edit_message(query, text, parse_mode='HTML', reply_markup=InlineKeyboardMarkup(keyboard))

    elif data == "change_gist_loglevel":
        if not UserManager.is_admin(user_id):
            await safe_answer_callback(query, "❌ Solo admin", show_alert=True)
            return
        
        from service_monitor_singleton import service_monitor
        settings = service_monitor.get_settings()
        current_level = settings.get('gist_log_level', 'INFO')
        
        levels = [
            ('DEBUG', '🔍 DEBUG - Tutti i log (molto verboso)'),
            ('INFO', '📋 INFO - Log informativi e superiori'),
            ('WARNING', '⚠️ WARNING - Solo avvisi e errori'),
            ('ERROR', '❌ ERROR - Solo errori'),
            ('CRITICAL', '🚨 CRITICAL - Solo errori critici')
        ]
        
        keyboard = []
        for level, description in levels:
            icon = "✅" if level == current_level else "⚪"
            keyboard.append([InlineKeyboardButton(
                f"{icon} {description}",
                callback_data=f"set_gist_loglevel:{level}"
            )])
        
        keyboard.append([InlineKeyboardButton("🔙 Impostazioni Gist", callback_data="gist_settings")])
        
        await safe_edit_message(
            query,
            f"📊 <b>LOG LEVEL GIST</b>\n\n"
            f"Attuale: <b>{current_level}</b>\n\n"
            f"Seleziona il livello minimo di log da caricare su Gist:\n\n"
            f"<i>💡 DEBUG cattura tutto ma crea molti log.\n"
            f"INFO è un buon compromesso.</i>",
            parse_mode='HTML',
            reply_markup=InlineKeyboardMarkup(keyboard)
        )

    elif data.startswith("set_gist_loglevel:"):
        if not UserManager.is_admin(user_id):
            await safe_answer_callback(query, "❌ Solo admin", show_alert=True)
            return
        
        level = data.split(":", 1)[1]
        
        try:
            gist_logger.set_log_level(level)
            await safe_answer_callback(query, f"✅ Log level: {level}")
            
            # Torna al menu settings
            # Simula click su gist_settings per refresh
            query.data = "gist_settings"
            await button_callback(update, context)
            
        except Exception as e:
            await safe_answer_callback(query, f"❌ {e}", show_alert=True)

    elif data == "config_autoreboot":
        if not UserManager.is_admin(user_id):
            await safe_answer_callback(query, "❌ Solo admin", show_alert=True)
            return
        
        from service_monitor_singleton import service_monitor
        settings = service_monitor.get_settings()
        
        text = (
            "🔄 <b>AUTO-REBOOT</b>\n\n"
            f"Stato: {'✅ Abilitato' if settings['auto_reboot_enabled'] else '❌ Disabilitato'}\n"
            f"Failures prima riavvio: {settings['failures_before_reboot']}\n"
            f"Check stabilità stato: {settings['status_stability_checks']}\n"
            f"Delay riavvio: {settings['reboot_delay']}s\n\n"
            "<i>Seleziona cosa modificare:</i>"
        )
        
        keyboard = [
            [InlineKeyboardButton(
                f"{'❌ Disabilita' if settings['auto_reboot_enabled'] else '✅ Abilita'} Auto-Reboot",
                callback_data="toggle_autoreboot"
            )],
            [InlineKeyboardButton(
                f"❌ Failures: {settings['failures_before_reboot']}",
                callback_data="edit_setting:failures_before_reboot"
            )],
            [InlineKeyboardButton(
                f"🔍 Check stabilità: {settings['status_stability_checks']}",
                callback_data="edit_setting:status_stability_checks"
            )],
            [InlineKeyboardButton(
                f"⏱️ Delay: {settings['reboot_delay']}s",
                callback_data="edit_setting:reboot_delay"
            )],
            [InlineKeyboardButton("🔙 Configurazione", callback_data="back_to_config")]
        ]
        
        await safe_edit_message(query, text, parse_mode='HTML', reply_markup=InlineKeyboardMarkup(keyboard))

    elif data == "config_intervals":
        if not UserManager.is_admin(user_id):
            await safe_answer_callback(query, "❌ Solo admin", show_alert=True)
            return
        
        from service_monitor_singleton import service_monitor
        settings = service_monitor.get_settings()
        
        text = (
            "⏱️ <b>INTERVALLI CHECK</b>\n\n"
            f"Check servizi: {settings['check_interval']}s\n"
            f"Check siti web: {settings['website_check_interval']}s\n"
            f"Check REST API: {settings['rest_api_check_interval']}s\n"
            f"Timeout servizi: {settings['service_timeout']}s\n\n"
            "<i>Seleziona cosa modificare:</i>"
        )
        
        keyboard = [
            [InlineKeyboardButton(
                f"🔍 Check servizi: {settings['check_interval']}s",
                callback_data="edit_setting:check_interval"
            )],
            [InlineKeyboardButton(
                f"🌐 Check siti: {settings['website_check_interval']}s",
                callback_data="edit_setting:website_check_interval"
            )],
            [InlineKeyboardButton(
                f"🔌 Check REST API: {settings['rest_api_check_interval']}s",
                callback_data="edit_setting:rest_api_check_interval"
            )],
            [InlineKeyboardButton(
                f"⏰ Timeout: {settings['service_timeout']}s",
                callback_data="edit_setting:service_timeout"
            )],
            [InlineKeyboardButton("🔙 Configurazione", callback_data="back_to_config")]
        ]
        
        await safe_edit_message(query, text, parse_mode='HTML', reply_markup=InlineKeyboardMarkup(keyboard))

    elif data == "config_notifications":
        if not UserManager.is_admin(user_id):
            await safe_answer_callback(query, "❌ Solo admin", show_alert=True)
            return
        
        from service_monitor_singleton import service_monitor
        settings = service_monitor.get_settings()
        
        text = (
            "🔔 <b>NOTIFICHE</b>\n\n"
            f"Cooldown: {settings['notification_cooldown']}s ({settings['notification_cooldown']//60}m)\n"
            f"Max notifiche/ora per servizio: {settings['max_notifications_per_service_hour']}\n"
            f"Rate limit messaggi/minuto: {settings['rate_limit_per_minute']}\n\n"
            "<i>Seleziona cosa modificare:</i>"
        )
        
        keyboard = [
            [InlineKeyboardButton(
                f"⏱️ Cooldown: {settings['notification_cooldown']}s",
                callback_data="edit_setting:notification_cooldown"
            )],
            [InlineKeyboardButton(
                f"📊 Max notif/ora: {settings['max_notifications_per_service_hour']}",
                callback_data="edit_setting:max_notifications_per_service_hour"
            )],
            [InlineKeyboardButton(
                f"🚦 Rate limit: {settings['rate_limit_per_minute']}/min",
                callback_data="edit_setting:rate_limit_per_minute"
            )],
            [InlineKeyboardButton("🔙 Configurazione", callback_data="back_to_config")]
        ]
        
        await safe_edit_message(query, text, parse_mode='HTML', reply_markup=InlineKeyboardMarkup(keyboard))

    elif data == "config_limits":
        if not UserManager.is_admin(user_id):
            await safe_answer_callback(query, "❌ Solo admin", show_alert=True)
            return
        
        from service_monitor_singleton import service_monitor
        settings = service_monitor.get_settings()
        
        text = (
            "👥 <b>LIMITI UTENTI BASE</b>\n\n"
            f"Max servizi per utente: {settings['max_services_user']}\n"
            f"Max siti web per utente: {settings['max_websites_user']}\n"
            f"Max REST API per utente: {settings['max_rest_apis_user']}\n\n"
            "<i>Gli admin non hanno limiti.</i>\n\n"
            "Seleziona cosa modificare:"
        )
        
        keyboard = [
            [InlineKeyboardButton(
                f"📊 Max servizi: {settings['max_services_user']}",
                callback_data="edit_setting:max_services_user"
            )],
            [InlineKeyboardButton(
                f"🌐 Max siti: {settings['max_websites_user']}",
                callback_data="edit_setting:max_websites_user"
            )],
            [InlineKeyboardButton(
                f"🔌 Max API: {settings['max_rest_apis_user']}",
                callback_data="edit_setting:max_rest_apis_user"
            )],
            [InlineKeyboardButton("🔙 Configurazione", callback_data="back_to_config")]
        ]
        
        await safe_edit_message(query, text, parse_mode='HTML', reply_markup=InlineKeyboardMarkup(keyboard))

    elif data == "config_gist":
        if not UserManager.is_admin(user_id):
            await safe_answer_callback(query, "❌ Solo admin", show_alert=True)
            return
        
        # ✅ Variabili già importate
        stats = gist_logger.get_stats()
        
        text = (
            "📋 <b>LOG GIST</b>\n\n"
            f"Upload: {'✅ Abilitato' if stats['enabled'] else '❌ Disabilitato'}\n"
            f"Intervallo upload: {stats['upload_interval']}s ({stats['upload_interval']//60}m)\n"
            f"Retention files: {stats['retention_days']} giorni\n"
            f"Livello log: {gist_logger._get_log_level()}\n"  # ✅ CORRETTO
            f"Buffer: {stats['buffer_size']}/{stats['max_buffer']}\n\n"
            "<i>Seleziona cosa modificare:</i>"
        )
        
        keyboard = [
            [InlineKeyboardButton(
                f"{'❌ Disabilita' if stats['enabled'] else '✅ Abilita'}",
                callback_data="toggle_gist"
            )],
            [InlineKeyboardButton(
                f"⏱️ Intervallo: {stats['upload_interval']}s",
                callback_data="change_gist_interval"
            )],
            [InlineKeyboardButton(
                f"🗑️ Retention: {stats['retention_days']}d",
                callback_data="change_gist_retention"
            )],
            [InlineKeyboardButton("🔄 Upload Ora", callback_data="gist_upload_now")],
            [InlineKeyboardButton("🔙 Configurazione", callback_data="back_to_config")]
        ]
        
        await safe_edit_message(query, text, parse_mode='HTML', reply_markup=InlineKeyboardMarkup(keyboard))

    elif data == "back_to_config":
        # ✅ Variabili già importate
        settings = service_monitor.get_settings()
        gist_stats = gist_logger.get_stats()
        
        config_text = (
            "⚙️ <b>CONFIGURAZIONE SISTEMA</b>\n\n"
            
            "🔄 <b>Auto-Reboot</b>\n"
            f"   Stato: {'✅ Abilitato' if settings['auto_reboot_enabled'] else '❌ Disabilitato'}\n"
            f"   Failures prima riavvio: {settings['failures_before_reboot']}\n"
            f"   Check stabilità: {settings['status_stability_checks']}\n"
            f"   Delay riavvio: {settings['reboot_delay']}s\n\n"
            
            "⏱️ <b>Intervalli Check</b>\n"
            f"   Servizi: {settings['check_interval']}s\n"
            f"   Siti web: {settings['website_check_interval']}s\n"
            f"   REST API: {settings['rest_api_check_interval']}s\n"
            f"   Timeout servizi: {settings['service_timeout']}s\n\n"
            
            "🔔 <b>Notifiche</b>\n"
            f"   Cooldown: {settings['notification_cooldown']}s\n"
            f"   Max notifiche/ora per servizio: {settings['max_notifications_per_service_hour']}\n"
            f"   Rate limit msg/min: {settings['rate_limit_per_minute']}\n\n"
            
            "👥 <b>Limiti Utenti</b>\n"
            f"   Max servizi: {settings['max_services_user']}\n"
            f"   Max siti web: {settings['max_websites_user']}\n"
            f"   Max REST API: {settings['max_rest_apis_user']}\n\n"
            
            "📋 <b>Log Gist</b>\n"
            f"   Upload: {'✅' if gist_stats['enabled'] else '❌'}\n"
            f"   Intervallo: {gist_stats['upload_interval']}s ({gist_stats['upload_interval']//60}m)\n"
            f"   Retention: {gist_stats['retention_days']} giorni\n"
            f"   Livello: {gist_logger._get_log_level()}"  # ✅ CORRETTO
        )
        
        keyboard = [
            [InlineKeyboardButton("🔄 Auto-Reboot", callback_data="config_autoreboot")],
            [InlineKeyboardButton("⏱️ Intervalli", callback_data="config_intervals")],
            [InlineKeyboardButton("🔔 Notifiche", callback_data="config_notifications")],
            [InlineKeyboardButton("👥 Limiti Utenti", callback_data="config_limits")],
            [InlineKeyboardButton("📋 Log Gist", callback_data="config_gist")],
            [InlineKeyboardButton("🎛️ Menu", callback_data="open_menu")]
        ]
        
        await safe_edit_message(query, config_text, parse_mode='HTML', reply_markup=InlineKeyboardMarkup(keyboard))

    elif data == "change_gist_retention":
        if not UserManager.is_admin(user_id):
            await safe_answer_callback(query, "❌ Solo admin", show_alert=True)
            return
        
        from main import gist_logger
        
        current = gist_logger.retention_days
        
        presets = [
            ("1 giorno", 1),
            ("3 giorni", 3),
            ("7 giorni", 7),
            ("15 giorni", 15),
            ("30 giorni", 30),
            ("60 giorni", 60),
            ("90 giorni", 90)
        ]
        
        keyboard = []
        for label, days in presets:
            icon = "✅" if days == current else "⚪"
            keyboard.append([InlineKeyboardButton(
                f"{icon} {label}",
                callback_data=f"set_gist_retention:{days}"
            )])
        
        keyboard.append([InlineKeyboardButton("✏️ Personalizzato", callback_data="gist_retention_custom")])
        keyboard.append([InlineKeyboardButton("🔙 Indietro", callback_data="gist_settings")])
        
        await safe_edit_message(
            query,
            f"🗑️ <b>RETENTION FILES LOG</b>\n\n"
            f"Attuale: {current} giorni\n\n"
            f"I file più vecchi di N giorni verranno eliminati.\n"
            f"Seleziona retention:",
            parse_mode='HTML',
            reply_markup=InlineKeyboardMarkup(keyboard)
        )

    elif data.startswith("set_gist_retention:"):
        if not UserManager.is_admin(user_id):
            await safe_answer_callback(query, "❌ Solo admin", show_alert=True)
            return
        
        from main import gist_logger
        
        days = int(data.split(":", 1)[1])
        
        try:
            gist_logger.set_retention_days(days)
            await safe_answer_callback(query, f"✅ Retention: {days} giorni")
            
            keyboard = [[InlineKeyboardButton("🔙 Impostazioni Gist", callback_data="gist_settings")]]
            await query.message.reply_text(
                f"✅ <b>RETENTION AGGIORNATA</b>\n\n"
                f"Nuova retention: {days} giorni\n\n"
                f"<i>I file più vecchi di {days} giorni saranno eliminati al prossimo upload.</i>",
                parse_mode='HTML',
                reply_markup=InlineKeyboardMarkup(keyboard)
            )
        except Exception as e:
            await safe_answer_callback(query, f"❌ {e}", show_alert=True)

    elif data == "gist_retention_custom":
        if not UserManager.is_admin(user_id):
            await safe_answer_callback(query, "❌ Solo admin", show_alert=True)
            return
        
        from main import persistent_conv
        persistent_conv.save_state(user_id, 'gist_retention_custom', {})
        
        await query.message.reply_text(
            "🗑️ <b>RETENTION PERSONALIZZATA</b>\n\n"
            "Inserisci numero di giorni (1-90):\n\n"
            "Esempi:\n"
            "• <code>14</code> = 14 giorni\n"
            "• <code>45</code> = 45 giorni",
            parse_mode='HTML'
        )

    elif data == "change_gist_interval":
        if not UserManager.is_admin(user_id):
            await safe_answer_callback(query, "❌ Solo admin", show_alert=True)
            return
        
        from main import gist_logger
        
        current = gist_logger.upload_interval
        
        presets = [
            ("1 minuto", 60),
            ("2 minuti", 120),
            ("3 minuti", 180),
            ("5 minuti", 300),
            ("10 minuti", 600),
            ("15 minuti", 900),
            ("30 minuti", 1800),
            ("1 ora", 3600)
        ]
        
        keyboard = []
        for label, seconds in presets:
            icon = "✅" if seconds == current else "⚪"
            keyboard.append([InlineKeyboardButton(
                f"{icon} {label}",
                callback_data=f"set_gist_interval:{seconds}"
            )])
        
        keyboard.append([InlineKeyboardButton("✏️ Personalizzato", callback_data="gist_interval_custom")])
        keyboard.append([InlineKeyboardButton("🔙 Indietro", callback_data="gist_settings")])
        
        await safe_edit_message(
            query,
            f"⏱️ <b>INTERVALLO UPLOAD GIST</b>\n\n"
            f"Attuale: {current}s ({current//60}m)\n\n"
            f"Seleziona nuovo intervallo:",
            parse_mode='HTML',
            reply_markup=InlineKeyboardMarkup(keyboard)
        )

    elif data.startswith("set_gist_interval:"):
        if not UserManager.is_admin(user_id):
            await safe_answer_callback(query, "❌ Solo admin", show_alert=True)
            return
        
        from main import gist_logger
        
        seconds = int(data.split(":", 1)[1])
        
        try:
            gist_logger.set_upload_interval(seconds)
            await safe_answer_callback(query, f"✅ Intervallo: {seconds}s ({seconds//60}m)")
            
            # Torna al menu settings
            from main import button_callback
            await button_callback(update, context)  # ← Refresh menu
            
            # Oppure mostra conferma
            keyboard = [[InlineKeyboardButton("🔙 Impostazioni Gist", callback_data="gist_settings")]]
            await query.message.reply_text(
                f"✅ <b>INTERVALLO AGGIORNATO</b>\n\n"
                f"Nuovo intervallo: {seconds}s ({seconds//60}m)\n\n"
                f"<i>Le modifiche sono attive immediatamente.\n"
                f"Il prossimo upload avverrà tra {seconds}s.</i>",
                parse_mode='HTML',
                reply_markup=InlineKeyboardMarkup(keyboard)
            )
        except Exception as e:
            await safe_answer_callback(query, f"❌ {e}", show_alert=True)

    elif data == "gist_interval_custom":
        if not UserManager.is_admin(user_id):
            await safe_answer_callback(query, "❌ Solo admin", show_alert=True)
            return
        
        from main import persistent_conv
        persistent_conv.save_state(user_id, 'gist_interval_custom', {})
        
        await query.message.reply_text(
            "⏱️ <b>INTERVALLO PERSONALIZZATO</b>\n\n"
            "Inserisci intervallo in secondi (60-3600):\n\n"
            "Esempi:\n"
            "• <code>180</code> = 3 minuti\n"
            "• <code>420</code> = 7 minuti\n"
            "• <code>900</code> = 15 minuti",
            parse_mode='HTML'
        )

    elif data == "export_encryption_key":
        if not UserManager.is_admin(user_id):
            await safe_answer_callback(query, "❌ Solo admin", show_alert=True)
            return
        
        from main import encryption_manager
        
        backup = encryption_manager.export_key_backup()
        
        # Salva in file temporaneo
        temp_file = Path("encryption_backup.json")
        with open(temp_file, 'w') as f:
            f.write(backup)
        
        try:
            with open(temp_file, 'rb') as f:
                await query.message.reply_document(
                    document=f,
                    filename=f"encryption_key_backup_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json",
                    caption="🔐 <b>BACKUP CHIAVE ENCRYPTION</b>\n\n⚠️ MANTIENI QUESTO FILE SICURO!",
                    parse_mode='HTML'
                )
        finally:
            try:
                temp_file.unlink()
            except:
                pass
        
        await safe_answer_callback(query, "✅ Chiave esportata")

    elif data == "import_encryption_key":
        if not UserManager.is_admin(user_id):
            await safe_answer_callback(query, "❌ Solo admin", show_alert=True)
            return
        
        from main import persistent_conv
        persistent_conv.save_state(user_id, 'import_encryption_key', {})
        
        await query.message.reply_text(
            "📥 <b>IMPORTA CHIAVE ENCRYPTION</b>\n\n"
            "Invia il file JSON di backup della chiave.\n\n"
            "⚠️ <b>ATTENZIONE:</b> Questa operazione sovrascriverà la chiave attuale!",
            parse_mode='HTML'
        )

    elif data == "toggle_encryption":
        if not UserManager.is_admin(user_id):
            await safe_answer_callback(query, "❌ Solo admin", show_alert=True)
            return
        
        import main
        main.ENCRYPTION_ENABLED = not main.ENCRYPTION_ENABLED
        
        await safe_answer_callback(query, 
            f"✅ Encryption {'abilitata' if main.ENCRYPTION_ENABLED else 'disabilitata'}\n\n"
            f"⚠️ Riavvia bot per applicare",
            show_alert=True
        )

    elif data.startswith("show_full_response:"):
        api_id = data.split(":", 1)[1]
        
        from service_monitor_singleton import service_monitor
        api = service_monitor.get_rest_api(api_id)
        
        if not api:
            await safe_answer_callback(query, "❌ API non trovata", show_alert=True)
            return
        
        # ✅ RECUPERA ULTIMA RESPONSE
        last_response = api.get('last_response', 'N/A')
        
        # ✅ INVIA COME FILE SE TROPPO LUNGA
        if len(last_response) > 4000:
            from io import BytesIO
            
            file = BytesIO(last_response.encode('utf-8'))
            file.name = f"response_{api['name']}_{int(time.time())}.json"
            
            await query.message.reply_document(
                document=file,
                filename=file.name,
                caption=f"📄 <b>Response Completa</b>\n\n"
                        f"API: {api['name']}\n"
                        f"Dimensione: {len(last_response)} bytes",
                parse_mode='HTML'
            )
        else:
            # ✅ INVIA COME MESSAGGIO
            await query.message.reply_text(
                f"📄 <b>RESPONSE COMPLETA</b>\n\n"
                f"API: {api['name']}\n"
                f"URL: {api['url']}\n\n"
                f"<code>{last_response}</code>",
                parse_mode='HTML'
            )

    elif data == "toggle_gist":
        if not UserManager.is_admin(user_id):
            await safe_answer_callback(query, "❌ Solo admin", show_alert=True)
            return
        
        # ✅ Import main module per modificare variabile globale
        import main
        main.GIST_ENABLED = not main.GIST_ENABLED
        
        if main.GIST_ENABLED:
            await gist_logger.start()
        else:
            await gist_logger.stop()
        
        await safe_answer_callback(query, f"✅ Upload {'abilitato' if main.GIST_ENABLED else 'disabilitato'}")
        
        # Refresh menu
        await handle_admin_functions(query, "gist_settings", user_id)

    elif data in ["admin_users", "admin_all_services", "admin_settings", "admin_cluster", "toggle_autoreboot"]:
        await handle_admin_functions(query, data, user_id)
    
    elif data.startswith("help:"):
        await handle_help_system(query, data, user_id)
    
    elif data.startswith("edit_setting:"):
        await handle_settings_edit(query, data, user_id)
    elif data == "admin_cluster_info":
        await handle_admin_functions(query, data, user_id)

# ===== ERROR HANDLER =====
async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Gestisce errori globali dell'applicazione"""
    logger.error(f"❌ Errore globale: {context.error}", exc_info=context.error)
    
    # Informa l'utente se possibile
    if update and hasattr(update, 'effective_user') and update.effective_user:
        try:
            await context.bot.send_message(
                chat_id=update.effective_user.id,
                text="⚠️ Si è verificato un errore. Riprova tra poco."
            )
        except Exception as e:
            logger.error(f"Impossibile inviare messaggio errore: {e}")
    
    # Notifica admin per errori critici
    critical_errors = [
        'NetworkError',
        'TimedOut', 
        'RetryAfter',
        'Conflict'
    ]
    
    error_name = type(context.error).__name__
    if error_name in critical_errors:
        try:
            await context.bot.send_message(
                chat_id=CHAT_ID,
                text=f"🚨 <b>ERRORE CRITICO BOT</b>\n\n"
                     f"Tipo: {error_name}\n"
                     f"Dettagli: {str(context.error)[:200]}",
                parse_mode='HTML'
            )
        except:
            pass

# ===== POST INIT E SHUTDOWN =====
async def post_init(app: Application):
    """Hook post inizializzazione"""
    logger.info("🚀 Bot inizializzato")
    UserManager.init_admin()

async def post_shutdown(app: Application):
    """Hook post shutdown"""
    logger.info("🛑 Shutdown...")
    try:
        monitoring = app.bot_data.get('monitoring')
        if monitoring:
            await monitoring.stop()
    except Exception as e:
        logger.error(f"❌ Errore shutdown: {e}")


# ===== EXPORT HANDLERS (DEVE ESSERE DOPO LE DEFINIZIONI) =====
sys.modules['telegram_handlers'] = type(sys)('telegram_handlers')
sys.modules['telegram_handlers'].start_command = start_command
sys.modules['telegram_handlers'].menu_command = menu_command
sys.modules['telegram_handlers'].myid_command = myid_command
sys.modules['telegram_handlers'].status_command = status_command
sys.modules['telegram_handlers'].pending_command = pending_command
sys.modules['telegram_handlers'].help_command = help_command
sys.modules['telegram_handlers'].metrics_command = metrics_command
sys.modules['telegram_handlers'].healthcheck_command = healthcheck_command
sys.modules['telegram_handlers'].force_sync_command = force_sync_command
sys.modules['telegram_handlers'].export_data_command = export_data_command
sys.modules['telegram_handlers'].cancel_command = cancel_command
sys.modules['telegram_handlers'].handle_text_message = handle_text_message
sys.modules['telegram_handlers'].button_callback = button_callback
sys.modules['telegram_handlers'].unknown_command = unknown_command
sys.modules['telegram_handlers'].error_handler = error_handler

def cleanup_logging():
    """Chiude handlers logging prima dello shutdown"""
    try:
        log = logging.getLogger('MonitorBot')
        handlers = log.handlers[:]
        for handler in handlers:
            try:
                handler.flush()
                handler.close()
                log.removeHandler(handler)
            except:
                pass
    except:
        pass

# ===== MAIN =====
def main():
    """Entry point - VERSIONE CORRETTA"""
    shutdown_handler.initialize()
    watchdog.start()
    
    logger.info("=" * 70)
    logger.info("🤖 SERVICE MONITOR BOT v2.1 - FIXED")
    logger.info(f"📍 Server ID: {SERVER_ID}")
    logger.info("=" * 70)
    
    # Inizializza
    UserManager.init_admin()
    
    from service_monitor_singleton import initialize_service_monitor
    initialize_service_monitor(ServiceMonitor())
    
    # Variabile debug_counter DEFINITA!
    debug_counter = 0
    
    try:
        # Crea Application UNA VOLTA con UN event loop temporaneo
        from telegram.request import HTTPXRequest
        
        request = HTTPXRequest(
            connection_pool_size=8,
            connect_timeout=10.0,
            read_timeout=30.0,
            write_timeout=30.0,
            pool_timeout=10.0
        )
        
        # Crea app con builder
        app = Application.builder()\
            .token(TELEGRAM_BOT_TOKEN)\
            .request(request)\
            .build()
        
        logger.info("✅ Application creata")
        
        # Imposta in HA manager
        ha_manager.set_application(app)
        
        
        # Registra handlers
        ha_manager._register_handlers()
        
        # Avvia HA manager
        ha_manager.start_as_standby()
        
        logger.info("⏳ Bot avviato, controllo leadership...")
        
        # Loop principale SEMPLICE
        while not shutdown_handler.shutdown_requested:
            try:
                time.sleep(0.5)  # ✅ Ridotto a 0.5s per risposta più rapida
                
                # Heartbeat watchdog
                if time.time() % 5 < 0.5:  # Ogni 5 secondi
                    watchdog.heartbeat()
                
                # Debug periodico
                debug_counter += 1
                if debug_counter >= 60:  # Ogni 30 secondi (0.5s * 60)
                    logger.debug(f"📊 Status: leader={ha_manager.is_leader}")
                    debug_counter = 0
                
            except KeyboardInterrupt:
                logger.info("\n🛑 CTRL+C rilevato, shutdown graceful...")
                shutdown_handler.shutdown_requested = True
                break
    
    except Exception as e:
        logger.error(f"❌ Errore fatale: {e}", exc_info=True)
    
    finally:
        logger.info("🧹 Cleanup finale...")
        
        # ✅ Stop ordinato
        try:
            ha_manager.stop()
        except Exception as e:
            logger.error(f"⚠️ Errore stop HA: {e}")
        
        try:
            watchdog.stop()
        except Exception as e:
            logger.error(f"⚠️ Errore stop watchdog: {e}")
        
        time.sleep(1)  # Pausa per cleanup
        
        cleanup_logging()
        
        logger.info("👋 Bot terminato correttamente")


if __name__ == "__main__":
    main()