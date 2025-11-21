"""
Singleton per ServiceMonitor per evitare circular imports
"""

_service_monitor = None

def initialize_service_monitor(instance):
    """Inizializza il singleton"""
    global _service_monitor
    _service_monitor = instance

def get_service_monitor():
    """Ottieni l'istanza singleton"""
    if _service_monitor is None:
        raise RuntimeError("ServiceMonitor non inizializzato")
    return _service_monitor

# Esponi come attributo del modulo per import facile
class ServiceMonitorProxy:
    """Proxy per accedere al singleton"""
    def __getattr__(self, name):
        return getattr(get_service_monitor(), name)

service_monitor = ServiceMonitorProxy()