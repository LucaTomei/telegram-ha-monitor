"""
Watchdog per monitorare salute del bot e fare auto-recovery
VERSIONE MULTI-SERVER SAFE
"""
import time
import threading
import psutil
import os
import sys
import logging
from datetime import datetime
from pathlib import Path
import pickle

logger = logging.getLogger('Watchdog')

class BotWatchdog:
    """Watchdog che monitora il bot e fa restart se necessario"""
    
    def __init__(self):
        self.running = False
        self.thread = None
        self.last_heartbeat = time.time()
        self.checks_failed = 0
        self.max_failures = 5  # Restart dopo 5 check falliti consecutivi
        self.check_interval = 60  # Check ogni 60s
        
        self.memory_limit_mb = 1000  # Restart se supera 1GB
        self.max_uptime_hours = 168  # Restart preventivo dopo 7 giorni
        
        self.start_time = time.time()
        self.restart_count = 0
        self.max_restarts = 10  # Max 10 restart, poi exit definitivo
        
        # ✅ FIX 1: STATO PERSISTENTE su disco (sopravvive ai restart)
        self.state_file = Path("watchdog_state.pkl")
        self._load_state()
        
        # ✅ FIX 2: Lock per thread-safety
        self._lock = threading.Lock()
        
        # ✅ FIX 3: Tracking errori specifici
        self.error_types = {
            'heartbeat': 0,
            'memory': 0,
            'uptime': 0,
            'threads': 0,
            'event_loop': 0,
            'database': 0
        }
        
        # ✅ FIX 4: Restart window (non contare restart vecchi)
        self.restart_window = 3600  # 1 ora
        self.restart_times = []
        
        # ✅ FIX 5: Graceful restart flag
        self.graceful_restart_requested = False
    
    def _load_state(self):
        """Carica stato da file (persiste tra restart)"""
        try:
            if self.state_file.exists():
                with open(self.state_file, 'rb') as f:
                    state = pickle.load(f)
                
                # Carica restart count e times
                self.restart_count = state.get('restart_count', 0)
                self.restart_times = state.get('restart_times', [])
                
                # ✅ Filtra restart vecchi (oltre 1 ora)
                now = time.time()
                self.restart_times = [t for t in self.restart_times if now - t < self.restart_window]
                
                logger.info(f"📂 Watchdog state caricato: {self.restart_count} restart totali, {len(self.restart_times)} recenti")
        except Exception as e:
            logger.warning(f"⚠️ Impossibile caricare watchdog state: {e}")
            self.restart_count = 0
            self.restart_times = []
    
    def _save_state(self):
        """Salva stato su file"""
        try:
            state = {
                'restart_count': self.restart_count,
                'restart_times': self.restart_times,
                'last_save': time.time()
            }
            with open(self.state_file, 'wb') as f:
                pickle.dump(state, f)
        except Exception as e:
            logger.error(f"❌ Errore salvataggio watchdog state: {e}")
    
    def heartbeat(self):
        """Aggiorna heartbeat (chiamato dal bot periodicamente) - THREAD SAFE"""
        with self._lock:
            self.last_heartbeat = time.time()
            self.checks_failed = 0  # Reset counter
            
            # ✅ Reset error types
            for key in self.error_types:
                self.error_types[key] = 0
    
    def report_error(self, error_type: str):
        """Segnala errore specifico al watchdog"""
        with self._lock:
            if error_type in self.error_types:
                self.error_types[error_type] += 1
                logger.warning(f"⚠️ Watchdog error: {error_type} (count: {self.error_types[error_type]})")
    
    def request_graceful_restart(self, reason: str = "Manual request"):
        """Richiede restart graceful"""
        logger.warning(f"🔄 Graceful restart richiesto: {reason}")
        self.graceful_restart_requested = True
    
    def start(self):
        """Avvia watchdog"""
        if self.running:
            return
        
        self.running = True
        self.thread = threading.Thread(target=self._monitor_loop, daemon=True, name="Watchdog")
        self.thread.start()
        logger.info("🐕 Watchdog avviato")
    
    def stop(self):
        """Ferma watchdog"""
        self.running = False
        if self.thread:
            self.thread.join(timeout=5)
        
        # ✅ Salva stato prima di uscire
        self._save_state()
        logger.info("🐕 Watchdog fermato")
    
    def _monitor_loop(self):
        """Loop di monitoraggio"""
        while self.running:
            try:
                time.sleep(self.check_interval)
                
                # ✅ FIX 6: Check graceful restart request
                if self.graceful_restart_requested:
                    logger.info("🔄 Eseguo graceful restart...")
                    self._perform_restart(graceful=True)
                    return
                
                # Check 1: Heartbeat
                heartbeat_age = time.time() - self.last_heartbeat
                if heartbeat_age > 300:  # 5 minuti senza heartbeat
                    self.checks_failed += 1
                    self.error_types['heartbeat'] += 1
                    logger.error(f"❌ Heartbeat MORTO: {heartbeat_age:.0f}s (failures: {self.checks_failed}/{self.max_failures})")
                else:
                    logger.debug(f"✅ Heartbeat OK ({heartbeat_age:.0f}s)")
                
                # Check 2: Memoria
                try:
                    process = psutil.Process(os.getpid())
                    memory_mb = process.memory_info().rss / 1024 / 1024
                    
                    if memory_mb > self.memory_limit_mb:
                        logger.error(f"❌ MEMORIA ALTA: {memory_mb:.0f}MB > {self.memory_limit_mb}MB")
                        self.checks_failed += 1
                        self.error_types['memory'] += 1
                    else:
                        logger.debug(f"✅ Memoria OK: {memory_mb:.0f}MB")
                except Exception as e:
                    logger.error(f"❌ Errore check memoria: {e}")
                
                # Check 3: Uptime (solo warning, non critico)
                uptime_hours = (time.time() - self.start_time) / 3600
                if uptime_hours > self.max_uptime_hours:
                    logger.warning(f"⏱️ UPTIME ALTO: {uptime_hours:.1f}h > {self.max_uptime_hours}h (consider restart)")
                    # ✅ NON incrementare checks_failed, è solo informativo
                
                # Check 4: Thread count
                thread_count = threading.active_count()
                if thread_count > 50:  # Troppi thread = leak
                    logger.error(f"❌ THREAD LEAK: {thread_count} threads attivi")
                    self.checks_failed += 1
                    self.error_types['threads'] += 1
                else:
                    logger.debug(f"✅ Threads OK: {thread_count}")
                
                # ✅ FIX 7: Check 5 - Event loop (se disponibile)
                try:
                    from main import ha_manager
                    
                    if ha_manager.is_leader:
                        # Verifica che il loop sia responsive
                        if ha_manager.main_loop and not ha_manager.main_loop.is_closed():
                            # Loop esiste ma verifica età heartbeat
                            if heartbeat_age > 180:  # 3 minuti
                                logger.error(f"❌ EVENT LOOP probabilmente bloccato (heartbeat age: {heartbeat_age:.0f}s)")
                                self.checks_failed += 1
                                self.error_types['event_loop'] += 1
                except Exception as e:
                    logger.debug(f"⚠️ Skip event loop check: {e}")
                
                # ✅ Check 6: Database health
                try:
                    from main import storage
                    
                    if storage.circuit_open:
                        logger.error(f"❌ DATABASE CIRCUIT OPEN (failures: {storage.circuit_failures})")
                        self.checks_failed += 1
                        self.error_types['database'] += 1
                except Exception as e:
                    logger.debug(f"⚠️ Skip database check: {e}")
                
                # DECISIONE: Restart?
                if self.checks_failed >= self.max_failures:
                    logger.critical(
                        f"🚨 WATCHDOG: {self.checks_failed} check falliti consecutivi\n"
                        f"   Errori: {self.error_types}\n"
                        f"   RESTART necessario"
                    )
                    self._perform_restart(graceful=False)
                elif self.checks_failed > 0:
                    logger.warning(f"⚠️ Watchdog: {self.checks_failed}/{self.max_failures} failures")
                
            except Exception as e:
                logger.error(f"❌ Errore watchdog loop: {e}", exc_info=True)
    
    def _perform_restart(self, graceful: bool = False):
        """Esegue restart del processo"""
        now = time.time()
        self.restart_count += 1
        self.restart_times.append(now)
        
        # ✅ Filtra restart vecchi
        self.restart_times = [t for t in self.restart_times if now - t < self.restart_window]
        
        # ✅ Check rate limit restart
        if len(self.restart_times) > 5:
            logger.critical(
                f"🚨 TROPPI RESTART RECENTI ({len(self.restart_times)} in ultima ora)\n"
                f"   Restart totali: {self.restart_count}\n"
                f"   EXIT DEFINITIVO per evitare loop infinito"
            )
            self._save_state()
            os._exit(1)
        
        if self.restart_count > self.max_restarts:
            logger.critical(f"🚨 TROPPI RESTART TOTALI ({self.restart_count}), EXIT DEFINITIVO")
            self._save_state()
            os._exit(1)
        
        # ✅ Salva stato PRIMA del restart
        self._save_state()
        
        restart_type = "GRACEFUL" if graceful else "FORCED"
        logger.warning(
            f"🔄 {restart_type} RESTART #{self.restart_count}\n"
            f"   Recent restarts: {len(self.restart_times)}\n"
            f"   Uptime: {(time.time() - self.start_time) / 3600:.1f}h\n"
            f"   Errors: {self.error_types}"
        )
        
        try:
            # ✅ Graceful cleanup se richiesto
            if graceful:
                try:
                    from main import ha_manager, gist_logger
                    
                    logger.info("🧹 Graceful cleanup...")
                    
                    # Stop componenti
                    ha_manager.stop()
                    
                    # Upload finale log
                    import asyncio
                    if gist_logger.log_buffer:
                        loop = asyncio.new_event_loop()
                        asyncio.set_event_loop(loop)
                        loop.run_until_complete(gist_logger._upload_to_gist())
                        loop.close()
                    
                    time.sleep(2)  # Pausa per cleanup
                except Exception as e:
                    logger.error(f"❌ Errore graceful cleanup: {e}")
            
            # ✅ Riavvia il processo corrente
            python = sys.executable
            logger.info(f"🚀 Eseguo: {python} {' '.join(sys.argv)}")
            os.execl(python, python, *sys.argv)
            
        except Exception as e:
            logger.error(f"❌ Restart fallito: {e}", exc_info=True)
            os._exit(1)
    
    def get_stats(self) -> dict:
        """Ottieni statistiche watchdog"""
        uptime = time.time() - self.start_time
        
        return {
            'uptime_seconds': uptime,
            'uptime_hours': uptime / 3600,
            'last_heartbeat_age': time.time() - self.last_heartbeat,
            'checks_failed': self.checks_failed,
            'restart_count': self.restart_count,
            'recent_restarts': len(self.restart_times),
            'error_types': self.error_types.copy(),
            'graceful_restart_pending': self.graceful_restart_requested
        }

# ✅ Istanza globale
watchdog = BotWatchdog()