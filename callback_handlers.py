"""
Handler per callback Telegram
Separato per migliore organizzazione
"""

from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import ContextTypes
import time
from datetime import datetime

# Import solo da utils
from utils import safe_answer_callback, safe_edit_message, safe_send_message

def get_server_id():
    """Lazy import SERVER_ID"""
    from main import SERVER_ID
    return SERVER_ID

def get_user_manager():
    """Lazy import UserManager"""
    from main import UserManager
    return UserManager

# Alias
UserManager = type('obj', (object,), {
    'is_admin': lambda uid: get_user_manager().is_admin(uid),
    'is_authorized': lambda uid: get_user_manager().is_authorized(uid),
    'can_control_switch': lambda uid: get_user_manager().can_control_switch(uid),
    'get_user': lambda uid: get_user_manager().get_user(uid),
})()

def get_persistent_conv():
    """Lazy import per evitare circular dependency"""
    from main import persistent_conv
    return persistent_conv

# Alias per comodità
persistent_conv = type('obj', (object,), {
    'save_state': lambda *args: get_persistent_conv().save_state(*args),
    'load_state': lambda *args: get_persistent_conv().load_state(*args),
    'clear_state': lambda *args: get_persistent_conv().clear_state(*args)
})()

def get_service_monitor():
    """Lazy import service_monitor - ✅ DAL SINGLETON"""
    from service_monitor_singleton import service_monitor
    return service_monitor

# Alias
service_monitor = type('obj', (object,), {
    'get_user_rest_apis': lambda *args, **kwargs: get_service_monitor().get_user_rest_apis(*args, **kwargs),
    'get_rest_api': lambda *args: get_service_monitor().get_rest_api(*args),
    'can_add_rest_api': lambda *args: get_service_monitor().can_add_rest_api(*args),
    'update_rest_api': lambda *args: get_service_monitor().update_rest_api(*args),
    'delete_rest_api': lambda *args: get_service_monitor().delete_rest_api(*args),
    'get_settings': lambda *args: get_service_monitor().get_settings(*args),
    'get_user_services': lambda *args, **kwargs: get_service_monitor().get_user_services(*args, **kwargs),
    'get_service': lambda *args: get_service_monitor().get_service(*args),
    'get_user_websites': lambda *args, **kwargs: get_service_monitor().get_user_websites(*args, **kwargs),
    'get_website': lambda *args: get_service_monitor().get_website(*args),
    'update_service': lambda *args: get_service_monitor().update_service(*args),
    'delete_service': lambda *args: get_service_monitor().delete_service(*args),
    'update_website': lambda *args: get_service_monitor().update_website(*args),
    'delete_website': lambda *args: get_service_monitor().delete_website(*args),
    'can_add_service': lambda *args: get_service_monitor().can_add_service(*args),
    'can_add_website': lambda *args: get_service_monitor().can_add_website(*args),
    'add_service': lambda *args, **kwargs: get_service_monitor().add_service(*args, **kwargs),
    'add_website': lambda *args, **kwargs: get_service_monitor().add_website(*args, **kwargs),
    'check_service': lambda *args: get_service_monitor().check_service(*args),
    'get_services': lambda *args: get_service_monitor().get_services(*args),
})()

async def handle_cancel_reboot(query, data: str, user_id: int, context: ContextTypes.DEFAULT_TYPE):
    """Gestisce annullamento riavvio"""
    from main import pending_reboots, UserManager, logger
    
    reboot_id = data.split(":", 1)[1]
    reboot_info = pending_reboots.get(reboot_id)
    
    if not reboot_info:
        await safe_answer_callback(query, "⚠️ Riavvio già eseguito o annullato", show_alert=True)
        return
    
    if reboot_info['owner_id'] != user_id and not UserManager.is_admin(user_id):
        await safe_answer_callback(query, "❌ Non autorizzato", show_alert=True)
        return
    
    service_name = reboot_info['service_name']
    elapsed = int(time.time() - reboot_info['start_time'])
    
    if pending_reboots.remove(reboot_id):
        await safe_answer_callback(query, "✅ Riavvio annullato")
        
        await safe_edit_message(
            query,
            f"🚫 <b>RIAVVIO ANNULLATO</b>\n\n"
            f"📛 Servizio: {service_name}\n"
            f"👤 Annullato da: {query.from_user.first_name}\n"
            f"⏰ Dopo {elapsed} secondi",
            parse_mode='HTML'
        )
        
        logger.info(f"🚫 Riavvio annullato da user {user_id}")
    else:
        await safe_answer_callback(query, "❌ Errore annullamento", show_alert=True)

async def handle_quickadd_service(query, data: str, user_id: int):
    """Gestisce selezione tipo servizio"""
    from main import persistent_conv
    
    service_type = data.split(":")[1]
    persistent_conv.save_state(user_id, 'add_service', {'service_type': service_type})
    
    port_hint = "" if service_type == "ping" else "|porta"
    
    await safe_edit_message(
        query,
        f"🔧 <b>Tipo: {service_type.upper()}</b>\n\n"
        f"Invia ora i dati nel formato:\n"
        f"<code>nome|host{port_hint}</code>\n\n"
        f"<b>Esempio:</b>\n"
        f"<code>Mio Servizio|example.com{port_hint if port_hint else ''}</code>\n\n"
        f"⏱️ Hai 5 minuti.",
        parse_mode='HTML'
    )


async def handle_finalize_service(query, data: str, user_id: int):
    """Finalizza creazione servizio"""
    from main import UserManager, sanitize_string, logger
    from service_monitor_singleton import service_monitor
    
    parts = data.split(":")
    
    if len(parts) < 6:
        await query.message.reply_text("❌ Errore formato dati")
        return
    
    _, option, name, host, port_str, service_type = parts[0], parts[1], parts[2], parts[3], parts[4], parts[5]
    
    port = int(port_str)
    notify_only = (option == "notify")
    auto_restart = (option == "restart")
    
    if auto_restart and not UserManager.can_control_switch(user_id):
        await query.message.reply_text("❌ Non hai permessi per auto-restart")
        return
    
    try:
        service_id = service_monitor.add_service(
            name=sanitize_string(name, 50),
            host=host,
            service_type=service_type,
            port=port,
            owner_id=user_id,
            notify_only=notify_only,
            auto_restart=auto_restart
        )
        
        keyboard = [
            [InlineKeyboardButton("📊 I Miei Servizi", callback_data="my_services")],
            [InlineKeyboardButton("🎛️ Menu Principale", callback_data="open_menu")]
        ]
        
        await safe_edit_message(
            query,
            f"✅ <b>SERVIZIO CREATO</b>\n\n"
            f"📛 {name}\n"
            f"🌐 {host}:{port}\n"
            f"🔧 {service_type.upper()}\n"
            f"🔔 Notifiche: ✅\n"
            f"🔄 Auto-restart: {'✅' if auto_restart else '❌'}",
            parse_mode='HTML',
            reply_markup=InlineKeyboardMarkup(keyboard)
        )
        
    except Exception as e:
        logger.error(f"Errore creazione servizio: {e}")
        await query.message.reply_text(f"❌ Errore: {e}")


async def handle_selector(query, data: str, user_id: int):
    """Gestisce selezione selettore CSS website"""
    from main import persistent_conv
    from service_monitor_singleton import service_monitor
    
    if data == "selector_none":
        state_data = persistent_conv.load_state(user_id)
        if state_data and state_data['type'] == 'add_website':
            website_data = state_data['data']
            
            service_monitor.add_website(
                url=website_data['url'],
                name=website_data['name'],
                owner_id=user_id,
                selector=None
            )
            
            await safe_edit_message(
                query,
                f"✅ <b>SITO WEB AGGIUNTO</b>\n\n"
                f"📛 Nome: {website_data['name']}\n"
                f"🔗 URL: {website_data['url']}\n"
                f"🎯 Monitoraggio: Tutto il sito",
                parse_mode='HTML'
            )
            
            persistent_conv.clear_state(user_id)
    
    elif data == "selector_custom":
        state_data = persistent_conv.load_state(user_id)
        if state_data and state_data['type'] == 'add_website':
            website_data = state_data['data']
            website_data['selector_choice'] = 'custom'
            persistent_conv.save_state(user_id, 'add_website', website_data)
            
            await query.message.reply_text(
                "🎯 Inserisci il selettore CSS (es: #content, .article):"
            )


async def handle_menu_navigation(query, data: str, user_id: int):
    """Gestisce navigazione menu - FUNZIONE COMPLETA"""
    from main import UserManager
    from service_monitor_singleton import service_monitor
    
    if data == "open_menu":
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
                [InlineKeyboardButton("⚙️ Impostazioni", callback_data="admin_settings")],
                [InlineKeyboardButton("🖥️ Server Cluster", callback_data="admin_cluster")]
            ])
        
        keyboard.append([InlineKeyboardButton("❓ Guida", callback_data="help:main")])
        
        await safe_edit_message(query,
            "🎛️ <b>MENU PRINCIPALE</b>\n\nSeleziona:",
            parse_mode='HTML',
            reply_markup=InlineKeyboardMarkup(keyboard)
        )
    
    elif data == "my_services":
        services = service_monitor.get_user_services(user_id, include_disabled=True)
        
        if not services:
            keyboard = [
                [InlineKeyboardButton("➕ Aggiungi Servizio", callback_data="add_service")],
                [InlineKeyboardButton("🔙 Menu", callback_data="open_menu")]
            ]
            await safe_edit_message(query,
                "📊 <b>I TUOI SERVIZI</b>\n\nNon hai servizi configurati.",
                parse_mode='HTML',
                reply_markup=InlineKeyboardMarkup(keyboard)
            )
            return
        
        settings = service_monitor.get_settings()
        max_services = settings.get('max_services_user', 10)
        
        keyboard = []
        for svc in services:
            status_icon = "🟢" if svc.get('status') == 'up' else "🔴" if svc.get('status') == 'down' else "⚪"
            enabled_icon = "" if svc.get('enabled') else "💤 "
            keyboard.append([
                InlineKeyboardButton(
                    f"{status_icon} {enabled_icon}{svc['name']}",
                    callback_data=f"service_detail:{svc['id']}"
                )
            ])
        
        keyboard.append([InlineKeyboardButton("➕ Aggiungi", callback_data="add_service")])
        keyboard.append([InlineKeyboardButton("🔙 Menu", callback_data="open_menu")])
        
        limit_text = f"/{max_services}" if not UserManager.is_admin(user_id) else "/∞"
        
        await safe_edit_message(query,
            f"📊 <b>I TUOI SERVIZI</b> ({len(services)}{limit_text})\n\nClicca per dettagli:",
            parse_mode='HTML',
            reply_markup=InlineKeyboardMarkup(keyboard)
        )
    
    elif data == "my_websites":
        websites = service_monitor.get_user_websites(user_id)
        
        if not websites:
            keyboard = [
                [InlineKeyboardButton("➕ Aggiungi Sito Web", callback_data="add_website")],
                [InlineKeyboardButton("🔙 Menu", callback_data="open_menu")]
            ]
            await safe_edit_message(query,
                "🌐 <b>I TUOI SITI WEB</b>\n\nNon hai siti web configurati.",
                parse_mode='HTML',
                reply_markup=InlineKeyboardMarkup(keyboard)
            )
            return
        
        settings = service_monitor.get_settings()
        max_websites = settings.get('max_websites_user', 5)
        
        keyboard = []
        for web in websites:
            enabled_icon = "" if web.get('enabled') else "💤 "
            keyboard.append([
                InlineKeyboardButton(
                    f"{enabled_icon}{web['name']}",
                    callback_data=f"website_detail:{web['id']}"
                )
            ])
        
        keyboard.append([InlineKeyboardButton("➕ Aggiungi", callback_data="add_website")])
        keyboard.append([InlineKeyboardButton("🔙 Menu", callback_data="open_menu")])
        
        limit_text = f"/{max_websites}" if not UserManager.is_admin(user_id) else "/∞"
        
        await safe_edit_message(query,
            f"🌐 <b>I TUOI SITI WEB</b> ({len(websites)}{limit_text})\n\nClicca per dettagli:",
            parse_mode='HTML',
            reply_markup=InlineKeyboardMarkup(keyboard)
        )
    
    elif data == "my_rest_apis":
        apis = service_monitor.get_user_rest_apis(user_id, include_disabled=True)
        
        if not apis:
            keyboard = [
                [InlineKeyboardButton("➕ Aggiungi REST API", callback_data="add_rest_api")],
                [InlineKeyboardButton("🔙 Menu", callback_data="open_menu")]
            ]
            await safe_edit_message(query,
                "🌐 <b>LE TUE REST API</b>\n\nNon hai REST API configurate.",
                parse_mode='HTML',
                reply_markup=InlineKeyboardMarkup(keyboard)
            )
            return
        
        settings = service_monitor.get_settings()
        max_apis = settings.get('max_rest_apis_user', 5)
        
        keyboard = []
        for api in apis:
            status_icon = "🟢" if api.get('last_status') in api.get('expected_status_codes', [200]) else "🔴" if api.get('last_status') else "⚪"
            enabled_icon = "" if api.get('enabled') else "💤 "
            keyboard.append([
                InlineKeyboardButton(
                    f"{status_icon} {enabled_icon}{api['name']}",
                    callback_data=f"rest_api_detail:{api['id']}"
                )
            ])
        
        keyboard.append([InlineKeyboardButton("➕ Aggiungi", callback_data="add_rest_api")])
        keyboard.append([InlineKeyboardButton("🔙 Menu", callback_data="open_menu")])
        
        limit_text = f"/{max_apis}" if not UserManager.is_admin(user_id) else "/∞"
        
        await safe_edit_message(query,
            f"🌐 <b>LE TUE REST API</b> ({len(apis)}{limit_text})\n\nClicca per dettagli:",
            parse_mode='HTML',
            reply_markup=InlineKeyboardMarkup(keyboard)
        )

    elif data == "add_rest_api":
        if not service_monitor.can_add_rest_api(user_id):
            settings = service_monitor.get_settings()
            max_apis = settings.get('max_rest_apis_user', 5)
            await safe_answer_callback(query, f"❌ Limite raggiunto ({max_apis} API)", show_alert=True)
            return
        
        from main import persistent_conv
        persistent_conv.save_state(user_id, 'add_rest_api', {'step': 'url'})
        
        await query.message.reply_text(
            "➕ <b>AGGIUNGI REST API</b>\n\n"
            "Inserisci l'URL completo dell'endpoint:\n"
            "Esempio: <code>https://api.example.com/v1/status</code>",
            parse_mode='HTML'
        )
    
    elif data == "my_stats":
        services = service_monitor.get_user_services(user_id, include_disabled=True)
        websites = service_monitor.get_user_websites(user_id, include_disabled=True)
        rest_apis = service_monitor.get_user_rest_apis(user_id, include_disabled=True)  # ← AGGIUNGI
        
        total_services = len(services)
        active_services = len([s for s in services if s.get('enabled')])
        up_services = len([s for s in services if s.get('status') == 'up'])
        down_services = len([s for s in services if s.get('status') == 'down'])
        
        total_downtime = sum([s.get('total_downtime', 0) for s in services])
        if total_downtime < 60:
            downtime_str = f"{int(total_downtime)}s"
        elif total_downtime < 3600:
            downtime_str = f"{int(total_downtime/60)}m"
        else:
            downtime_str = f"{int(total_downtime/3600)}h {int((total_downtime%3600)/60)}m"
        
        # ✅ Stats REST API
        total_apis = len(rest_apis)
        active_apis = len([a for a in rest_apis if a.get('enabled')])
        ok_apis = len([a for a in rest_apis if a.get('last_status') in a.get('expected_status_codes', [200])])
        
        stats_text = (
            "📈 <b>LE TUE STATISTICHE</b>\n\n"
            f"📊 <b>Servizi:</b> {total_services}\n"
            f"   • Attivi: {active_services}\n"
            f"   • Online: 🟢 {up_services}\n"
            f"   • Offline: 🔴 {down_services}\n\n"
            f"🌐 <b>Siti Web:</b> {len(websites)}\n\n"
            f"🔌 <b>REST API:</b> {total_apis}\n"  # ← AGGIUNGI
            f"   • Attive: {active_apis}\n"  # ← AGGIUNGI
            f"   • OK: 🟢 {ok_apis}\n\n"  # ← AGGIUNGI
            f"⏱️ <b>Downtime Totale:</b> {downtime_str}"
        )
        
        keyboard = [[InlineKeyboardButton("🔙 Menu", callback_data="open_menu")]]
        
        await safe_edit_message(query, stats_text, parse_mode='HTML', reply_markup=InlineKeyboardMarkup(keyboard))

    elif data == "add_service":
        if not service_monitor.can_add_service(user_id):
            settings = service_monitor.get_settings()
            max_services = settings.get('max_services_user', 10)
            await safe_answer_callback(query, f"❌ Limite raggiunto ({max_services} servizi)", show_alert=True)
            return
        
        keyboard = [
            [InlineKeyboardButton("HTTP", callback_data="quickadd:http")],
            [InlineKeyboardButton("HTTPS", callback_data="quickadd:https")],
            [InlineKeyboardButton("TCP", callback_data="quickadd:tcp")],
            [InlineKeyboardButton("PING", callback_data="quickadd:ping")],
            [InlineKeyboardButton("🔙 Annulla", callback_data="my_services")]
        ]
        
        await safe_edit_message(
            query,
            "➕ <b>AGGIUNGI SERVIZIO</b>\n\n"
            "Seleziona il tipo:\n\n"
            "Dopo la selezione, invia:\n"
            "<code>nome|host|porta</code>\n\n"
            "<b>Esempi:</b>\n"
            "• <code>Sito Web|example.com|80</code>\n"
            "• <code>Database|192.168.1.10|3306</code>\n"
            "• <code>Router|10.0.0.1</code> (PING)",
            parse_mode='HTML',
            reply_markup=InlineKeyboardMarkup(keyboard)
        )
    
    elif data == "add_website":
        if not service_monitor.can_add_website(user_id):
            settings = service_monitor.get_settings()
            max_websites = settings.get('max_websites_user', 5)
            await safe_answer_callback(query, f"❌ Limite raggiunto ({max_websites} siti)", show_alert=True)
            return
        
        from main import persistent_conv
        persistent_conv.save_state(user_id, 'add_website', {})
        
        await query.message.reply_text(
            "➕ <b>AGGIUNGI SITO WEB</b>\n\n"
            "Inserisci l'URL completo:",
            parse_mode='HTML'
        )

async def handle_service_management(query, data: str, user_id: int, context: ContextTypes.DEFAULT_TYPE):
    """Gestisce operazioni sui servizi - CON FIX PING"""
    from main import UserManager, logger, tuya_controller
    from service_monitor_singleton import service_monitor
    
    if data.startswith("service_detail:"):
        service_id = data.split(":", 1)[1]
        service = service_monitor.get_service(service_id)
        
        if not service:
            await safe_answer_callback(query, "❌ Servizio non trovato", show_alert=True)
            return
        
        if service.get('owner_id') != user_id and not UserManager.is_admin(user_id):
            await safe_answer_callback(query, "❌ Non autorizzato", show_alert=True)
            return
        
        status_icon = "🟢" if service.get('status') == 'up' else "🔴" if service.get('status') == 'down' else "⚪"
        last_check = service.get('last_check', 'Mai')
        if last_check != 'Mai':
            try:
                last_check = datetime.fromisoformat(last_check).strftime('%d/%m %H:%M:%S')
            except:
                pass
        
        downtime = service.get('total_downtime', 0)
        if downtime < 60:
            downtime_str = f"{int(downtime)}s"
        elif downtime < 3600:
            downtime_str = f"{int(downtime/60)}m"
        else:
            downtime_str = f"{int(downtime/3600)}h {int((downtime%3600)/60)}m"
        
        # ✅ FIX PING: mostra porta solo se non è PING
        port_display = f":{service['port']}" if service['type'].lower() != 'ping' else ""
        
        detail_text = (
            f"{status_icon} <b>{service['name']}</b>\n\n"
            f"🌐 Host: {service['host']}{port_display}\n"
            f"🔧 Tipo: {service['type'].upper()}\n"
            f"📊 Stato: {service.get('status', 'unknown').upper()}\n"
            f"⏰ Ultimo Check: {last_check}\n"
            f"❌ Failures: {service.get('consecutive_failures', 0)}\n"
            f"⏱️ Downtime: {downtime_str}\n\n"
            f"🔔 Notifiche: ✅\n"
        )
        
        if UserManager.can_control_switch(user_id):
            detail_text += f"🔄 Auto-restart: {'✅' if service.get('auto_restart') else '❌'}\n"
            
            condition_type = service.get('reboot_condition_type', 'single')
            if condition_type == 'multiple_and':
                depends_on = service.get('reboot_depends_on', [])
                if depends_on:
                    detail_text += f"🔗 Riavvia se DOWN: {len(depends_on)} servizi\n"
        
        detail_text += f"💡 Abilitato: {'✅' if service.get('enabled') else '❌'}"
        
        keyboard = [
            [InlineKeyboardButton(
                "💡 Disabilita" if service.get('enabled') else "💡 Abilita",
                callback_data=f"toggle_service:{service_id}"
            )],
            [InlineKeyboardButton("🔍 Check Ora", callback_data=f"check_now:{service_id}")]
        ]
        
        if UserManager.can_control_switch(user_id):
            keyboard.append([InlineKeyboardButton(
                "🔄 Disattiva Auto-Restart" if service.get('auto_restart') else "🔄 Attiva Auto-Restart",
                callback_data=f"toggle_restart:{service_id}"
            )])
            
            if service.get('auto_restart'):
                keyboard.append([InlineKeyboardButton(
                    "🔗 Condizioni Riavvio", 
                    callback_data=f"reboot_conditions:{service_id}"
                )])
            
            keyboard.append([InlineKeyboardButton("🔌 Riavvia Ora", callback_data=f"manual_reboot:{service_id}")])
        
        keyboard.append([InlineKeyboardButton("🗑️ Elimina", callback_data=f"delete_service:{service_id}")])
        keyboard.append([InlineKeyboardButton("🔙 I Miei Servizi", callback_data="my_services")])
        
        await safe_edit_message(query, detail_text, parse_mode='HTML', reply_markup=InlineKeyboardMarkup(keyboard))
    
    elif data.startswith("toggle_service:"):
        service_id = data.split(":", 1)[1]
        service = service_monitor.get_service(service_id)
        
        if not service or (service.get('owner_id') != user_id and not UserManager.is_admin(user_id)):
            await safe_answer_callback(query, "❌ Non autorizzato", show_alert=True)
            return
        
        new_state = not service.get('enabled', True)
        service_monitor.update_service(service_id, {'enabled': new_state})
        
        await safe_answer_callback(query, f"✅ Servizio {'abilitato' if new_state else 'disabilitato'}")
        await handle_service_management(query, f"service_detail:{service_id}", user_id, context)
    
    elif data.startswith("toggle_restart:"):
        service_id = data.split(":", 1)[1]
        service = service_monitor.get_service(service_id)
        
        if not service or (service.get('owner_id') != user_id and not UserManager.is_admin(user_id)):
            await safe_answer_callback(query, "❌ Non autorizzato", show_alert=True)
            return
        
        if not UserManager.can_control_switch(user_id):
            await safe_answer_callback(query, "❌ Richiede permessi admin", show_alert=True)
            return
        
        new_state = not service.get('auto_restart', False)
        service_monitor.update_service(service_id, {'auto_restart': new_state})
        
        await safe_answer_callback(query, f"✅ Auto-restart {'attivato' if new_state else 'disattivato'}")
        await handle_service_management(query, f"service_detail:{service_id}", user_id, context)
    
    elif data.startswith("check_now:"):
        service_id = data.split(":", 1)[1]
        service = service_monitor.get_service(service_id)
        
        if not service or (service.get('owner_id') != user_id and not UserManager.is_admin(user_id)):
            await safe_answer_callback(query, "❌ Non autorizzato", show_alert=True)
            return
        
        await safe_answer_callback(query, "🔍 Controllo in corso...")
        
        import asyncio
        asyncio.create_task(_do_manual_check(context, user_id, service_id, query))
    
    elif data.startswith("manual_reboot:"):
        if not UserManager.can_control_switch(user_id):
            await safe_answer_callback(query, "❌ Non hai permessi", show_alert=True)
            return
        
        service_id = data.split(":", 1)[1]
        service = service_monitor.get_service(service_id)
        
        if not service:
            await safe_answer_callback(query, "❌ Servizio non trovato", show_alert=True)
            return
        
        if not tuya_controller.can_reboot():
            await safe_answer_callback(query, "⏳ Presa in cooldown", show_alert=True)
            return
        
        await safe_answer_callback(query, "🔄 Riavvio in corso...")
        
        import asyncio
        asyncio.create_task(_do_manual_reboot(context, user_id, service['name']))
    
    elif data.startswith("delete_service:"):
        service_id = data.split(":", 1)[1]
        service = service_monitor.get_service(service_id)
        
        if not service or (service.get('owner_id') != user_id and not UserManager.is_admin(user_id)):
            await safe_answer_callback(query, "❌ Non autorizzato", show_alert=True)
            return
        
        keyboard = [
            [
                InlineKeyboardButton("✅ Conferma", callback_data=f"confirm_delete_service:{service_id}"),
                InlineKeyboardButton("❌ Annulla", callback_data=f"service_detail:{service_id}")
            ]
        ]
        
        await safe_edit_message(query,
            f"⚠️ <b>CONFERMA ELIMINAZIONE</b>\n\n"
            f"Eliminare il servizio:\n<b>{service['name']}</b> ?",
            parse_mode='HTML',
            reply_markup=InlineKeyboardMarkup(keyboard)
        )
    
    elif data.startswith("confirm_delete_service:"):
        service_id = data.split(":", 1)[1]
        service = service_monitor.get_service(service_id)
        
        if not service or (service.get('owner_id') != user_id and not UserManager.is_admin(user_id)):
            await safe_answer_callback(query, "❌ Non autorizzato", show_alert=True)
            return
        
        service_monitor.delete_service(service_id)
        await safe_answer_callback(query, "✅ Servizio eliminato")
        await handle_menu_navigation(query, "my_services", user_id)

async def _do_manual_reboot(context: ContextTypes.DEFAULT_TYPE, user_id: int, service_name: str):
    """Esegue riavvio manuale"""
    from main import tuya_controller
    
    try:
        await safe_send_message(
            context.bot,
            user_id,
            f"🔄 Riavvio manuale: {service_name}\n\nIn corso..."
        )
        
        success = await tuya_controller.reboot(delay=5)
        
        result_msg = (
            f"{'✅' if success else '❌'} Riavvio {'completato' if success else 'fallito'}\n\n"
            f"Servizio: {service_name}"
        )
        
        keyboard = [[InlineKeyboardButton("🎛️ Menu Principale", callback_data="open_menu")]]
        
        await context.bot.send_message(
            chat_id=user_id,
            text=result_msg,
            reply_markup=InlineKeyboardMarkup(keyboard)
        )
    except Exception as e:
        from main import logger
        logger.error(f"❌ Errore riavvio manuale: {e}")

async def _do_manual_check(context: ContextTypes.DEFAULT_TYPE, user_id: int, service_id: str, query):
    """Esegue check manuale del servizio - CON FIX PING"""
    from main import logger
    from service_monitor_singleton import service_monitor
    
    try:
        service = service_monitor.get_service(service_id)
        if not service:
            return
        
        is_up = await service_monitor.check_service(service_id)
        
        status_icon = "🟢" if is_up else "🔴"
        status_text = "ONLINE ✅" if is_up else "OFFLINE ❌"
        
        # ✅ FIX PING: mostra porta solo se non è PING
        port_display = f":{service['port']}" if service['type'].lower() != 'ping' else ""
        
        result_msg = (
            f"{status_icon} <b>CHECK MANUALE</b>\n\n"
            f"📛 Servizio: {service['name']}\n"
            f"🌐 Host: {service['host']}{port_display}\n"
            f"📊 Stato: {status_text}\n"
            f"⏰ {datetime.now().strftime('%H:%M:%S')}"
        )
        
        service_monitor.update_service(service_id, {
            'last_check': datetime.now().isoformat(),
            'status': 'up' if is_up else 'down'
        })
        
        keyboard = [
            [InlineKeyboardButton("🔙 Dettagli Servizio", callback_data=f"service_detail:{service_id}")],
            [InlineKeyboardButton("🎛️ Menu Principale", callback_data="open_menu")]
        ]
        
        await context.bot.send_message(
            chat_id=user_id,
            text=result_msg,
            parse_mode='HTML',
            reply_markup=InlineKeyboardMarkup(keyboard)
        )
        
        try:
            await query.delete_message()
        except:
            pass
        
    except Exception as e:
        logger.error(f"❌ Errore check manuale: {e}")
        await safe_send_message(
            context.bot, 
            user_id, 
            f"❌ Errore durante il check: {e}"
        )

async def handle_reboot_conditions(query, data: str, user_id: int):
    """Gestisce configurazione condizioni riavvio"""
    from main import UserManager
    from service_monitor_singleton import service_monitor
    
    if not UserManager.can_control_switch(user_id):
        await safe_answer_callback(query, "❌ Non autorizzato", show_alert=True)
        return
    
    service_id = data.split(":", 1)[1]
    service = service_monitor.get_service(service_id)
    
    if not service:
        await safe_answer_callback(query, "❌ Servizio non trovato", show_alert=True)
        return
    
    # Ottieni tutti i servizi dell'utente (escluso questo)
    all_services = service_monitor.get_user_services(user_id)
    other_services = [s for s in all_services if s['id'] != service_id]
    
    if not other_services:
        await safe_answer_callback(query, "⚠️ Nessun altro servizio disponibile", show_alert=True)
        return
    
    condition_type = service.get('reboot_condition_type', 'single')
    depends_on = service.get('reboot_depends_on', [])
    
    text = (
        f"🔗 <b>CONDIZIONI RIAVVIO</b>\n\n"
        f"📛 Servizio: {service['name']}\n\n"
        f"<b>Modalità Corrente:</b>\n"
    )
    
    if condition_type == 'single':
        text += "• Riavvia quando SOLO questo servizio va DOWN"
    else:
        text += f"• Riavvia quando {len(depends_on) + 1} servizi sono DOWN simultaneamente"
    
    text += "\n\n<b>Seleziona modalità:</b>"
    
    keyboard = [
        [InlineKeyboardButton(
            f"{'✅' if condition_type == 'single' else '⚪'} Solo Questo Servizio",
            callback_data=f"set_condition:single:{service_id}"
        )],
        [InlineKeyboardButton(
            f"{'✅' if condition_type == 'multiple_and' else '⚪'} Multipli (AND)",
            callback_data=f"set_condition:multiple:{service_id}"
        )]
    ]
    
    if condition_type == 'multiple_and':
        keyboard.append([InlineKeyboardButton(
            "⚙️ Seleziona Servizi",
            callback_data=f"select_services:{service_id}"
        )])
    
    keyboard.append([InlineKeyboardButton("🔙 Indietro", callback_data=f"service_detail:{service_id}")])
    
    await safe_edit_message(query, text, parse_mode='HTML', reply_markup=InlineKeyboardMarkup(keyboard))

async def handle_set_condition(query, data: str, user_id: int):
    """Imposta tipo condizione riavvio"""
    from service_monitor_singleton import service_monitor
    
    parts = data.split(":")
    condition_type = parts[1]  # 'single' o 'multiple'
    service_id = parts[2]
    
    service = service_monitor.get_service(service_id)
    if not service:
        return
    
    updates = {
        'reboot_condition_type': 'single' if condition_type == 'single' else 'multiple_and'
    }
    
    if condition_type == 'single':
        updates['reboot_depends_on'] = []
    
    service_monitor.update_service(service_id, updates)
    
    await safe_answer_callback(query, "✅ Modalità aggiornata")
    await handle_reboot_conditions(query, f"reboot_conditions:{service_id}", user_id)

async def handle_select_services(query, data: str, user_id: int):
    """Mostra lista servizi da selezionare per AND"""
    from service_monitor_singleton import service_monitor
    
    service_id = data.split(":", 1)[1]
    service = service_monitor.get_service(service_id)
    
    if not service:
        return
    
    all_services = service_monitor.get_user_services(user_id)
    other_services = [s for s in all_services if s['id'] != service_id]
    
    depends_on = service.get('reboot_depends_on', [])
    
    text = (
        f"🔗 <b>SELEZIONA SERVIZI</b>\n\n"
        f"📛 Servizio: {service['name']}\n\n"
        f"Seleziona i servizi che devono essere DOWN contemporaneamente "
        f"per attivare il riavvio:\n\n"
        f"<i>Attualmente selezionati: {len(depends_on)}</i>"
    )
    
    keyboard = []
    for svc in other_services:
        is_selected = svc['id'] in depends_on
        icon = "✅" if is_selected else "⚪"
        
        keyboard.append([InlineKeyboardButton(
            f"{icon} {svc['name']}",
            callback_data=f"toggle_dep:{service_id}:{svc['id']}"
        )])
    
    keyboard.append([InlineKeyboardButton("🔙 Indietro", callback_data=f"reboot_conditions:{service_id}")])
    
    await safe_edit_message(query, text, parse_mode='HTML', reply_markup=InlineKeyboardMarkup(keyboard))

async def handle_toggle_dependency(query, data: str, user_id: int):
    """Toggle dipendenza servizio"""
    from service_monitor_singleton import service_monitor
    
    parts = data.split(":")
    service_id = parts[1]
    dep_service_id = parts[2]
    
    service = service_monitor.get_service(service_id)
    if not service:
        return
    
    depends_on = service.get('reboot_depends_on', [])
    
    if dep_service_id in depends_on:
        depends_on.remove(dep_service_id)
        await safe_answer_callback(query, "❌ Rimosso")
    else:
        depends_on.append(dep_service_id)
        await safe_answer_callback(query, "✅ Aggiunto")
    
    service_monitor.update_service(service_id, {'reboot_depends_on': depends_on})
    
    # Ricarica lista
    await handle_select_services(query, f"select_services:{service_id}", user_id)

async def handle_website_management(query, data: str, user_id: int):
    """Gestisce operazioni sui siti web"""
    from main import UserManager
    from service_monitor_singleton import service_monitor
    
    if data.startswith("website_detail:"):
        website_id = data.split(":", 1)[1]
        website = service_monitor.get_website(website_id)
        
        if not website:
            await safe_answer_callback(query, "❌ Sito non trovato", show_alert=True)
            return
        
        if website.get('owner_id') != user_id and not UserManager.is_admin(user_id):
            await safe_answer_callback(query, "❌ Non autorizzato", show_alert=True)
            return
        
        last_check = website.get('last_check', 'Mai')
        if last_check != 'Mai':
            try:
                last_check = datetime.fromisoformat(last_check).strftime('%d/%m %H:%M:%S')
            except:
                pass
        
        detail_text = (
            f"🌐 <b>{website['name']}</b>\n\n"
            f"🔗 URL: {website['url']}\n"
            f"🎯 Selettore: {website.get('selector', 'Tutto il sito')}\n"
            f"⏰ Ultimo Check: {last_check}\n"
            f"🔍 Check Totali: {website.get('check_count', 0)}\n"
            f"💡 Abilitato: {'✅' if website.get('enabled') else '❌'}"
        )
        
        keyboard = [
            [InlineKeyboardButton(
                "💡 Disabilita" if website.get('enabled') else "💡 Abilita",
                callback_data=f"toggle_website:{website_id}"
            )],
            [InlineKeyboardButton("🗑️ Elimina", callback_data=f"delete_website:{website_id}")],
            [InlineKeyboardButton("🔙 I Miei Siti", callback_data="my_websites")]
        ]
        
        await safe_edit_message(query, detail_text, parse_mode='HTML', reply_markup=InlineKeyboardMarkup(keyboard))
    
    elif data.startswith("toggle_website:"):
        website_id = data.split(":", 1)[1]
        website = service_monitor.get_website(website_id)
        
        if not website or (website.get('owner_id') != user_id and not UserManager.is_admin(user_id)):
            await safe_answer_callback(query, "❌ Non autorizzato", show_alert=True)
            return
        
        new_state = not website.get('enabled', True)
        service_monitor.update_website(website_id, {'enabled': new_state})
        
        await safe_answer_callback(query, f"✅ Sito {'abilitato' if new_state else 'disabilitato'}")
        
        await handle_website_management(query, f"website_detail:{website_id}", user_id)
    
    elif data.startswith("delete_website:"):
        website_id = data.split(":", 1)[1]
        website = service_monitor.get_website(website_id)
        
        if not website or (website.get('owner_id') != user_id and not UserManager.is_admin(user_id)):
            await safe_answer_callback(query, "❌ Non autorizzato", show_alert=True)
            return
        
        keyboard = [
            [
                InlineKeyboardButton("✅ Conferma", callback_data=f"confirm_delete_website:{website_id}"),
                InlineKeyboardButton("❌ Annulla", callback_data=f"website_detail:{website_id}")
            ]
        ]
        
        await safe_edit_message(query,
            f"⚠️ <b>CONFERMA ELIMINAZIONE</b>\n\n"
            f"Eliminare il sito:\n<b>{website['name']}</b> ?",
            parse_mode='HTML',
            reply_markup=InlineKeyboardMarkup(keyboard)
        )
    
    elif data.startswith("confirm_delete_website:"):
        website_id = data.split(":", 1)[1]
        website = service_monitor.get_website(website_id)
        
        if not website or (website.get('owner_id') != user_id and not UserManager.is_admin(user_id)):
            await safe_answer_callback(query, "❌ Non autorizzato", show_alert=True)
            return
        
        service_monitor.delete_website(website_id)
        await safe_answer_callback(query, "✅ Sito eliminato")
        
        await handle_menu_navigation(query, "my_websites", user_id)

async def handle_rest_api_management(query, data: str, user_id: int, context: ContextTypes.DEFAULT_TYPE):
    """Gestisce operazioni REST API"""
    from main import UserManager, logger
    from service_monitor_singleton import service_monitor
    
    if data.startswith("rest_api_detail:"):
        api_id = data.split(":", 1)[1]
        api = service_monitor.get_rest_api(api_id)
        
        if not api:
            await safe_answer_callback(query, "❌ API non trovata", show_alert=True)
            return
        
        if api.get('owner_id') != user_id and not UserManager.is_admin(user_id):
            await safe_answer_callback(query, "❌ Non autorizzato", show_alert=True)
            return
        
        last_check = api.get('last_check', 'Mai')
        if last_check != 'Mai':
            try:
                last_check = datetime.fromisoformat(last_check).strftime('%d/%m %H:%M:%S')
            except:
                pass
        
        headers_str = "\n".join([f"   • {k}: {v}" for k, v in api.get('headers', {}).items()])
        headers_display = f"\n📋 Headers:\n{headers_str}" if headers_str else ""
        
        detail_text = (
            f"🌐 <b>{api['name']}</b>\n\n"
            f"🔗 URL: {api['url']}\n"
            f"🔧 Method: {api['method']}\n"
            f"📊 Status Atteso: {', '.join(map(str, api.get('expected_status_codes', [200])))}\n"
            f"📊 Ultimo Status: {api.get('last_status', 'N/A')}\n"
            f"⏰ Ultimo Check: {last_check}\n"
            f"🔍 Check Totali: {api.get('check_count', 0)}\n"
            f"🔔 Monitor Cambiamenti: {'✅' if api.get('monitor_changes') else '❌'}\n"
            f"💡 Abilitato: {'✅' if api.get('enabled') else '❌'}"
            f"{headers_display}"
        )
        
        keyboard = [
            [InlineKeyboardButton(
                "💡 Disabilita" if api.get('enabled') else "💡 Abilita",
                callback_data=f"toggle_rest_api:{api_id}"
            )],
            [InlineKeyboardButton(
                "🔔 Disattiva Monitor" if api.get('monitor_changes') else "🔔 Attiva Monitor",
                callback_data=f"toggle_rest_monitor:{api_id}"
            )],
            [InlineKeyboardButton("🔍 Check Ora", callback_data=f"check_rest_now:{api_id}")],
            [InlineKeyboardButton("🗑️ Elimina", callback_data=f"delete_rest_api:{api_id}")],
            [InlineKeyboardButton("🔙 Le Mie API", callback_data="my_rest_apis")]
        ]
        
        await safe_edit_message(query, detail_text, parse_mode='HTML', reply_markup=InlineKeyboardMarkup(keyboard))
    
    elif data.startswith("toggle_rest_api:"):
        api_id = data.split(":", 1)[1]
        api = service_monitor.get_rest_api(api_id)
        
        if not api or (api.get('owner_id') != user_id and not UserManager.is_admin(user_id)):
            await safe_answer_callback(query, "❌ Non autorizzato", show_alert=True)
            return
        
        new_state = not api.get('enabled', True)
        service_monitor.update_rest_api(api_id, {'enabled': new_state})
        
        await safe_answer_callback(query, f"✅ API {'abilitata' if new_state else 'disabilitata'}")
        await handle_rest_api_management(query, f"rest_api_detail:{api_id}", user_id, context)
    
    elif data.startswith("toggle_rest_monitor:"):
        api_id = data.split(":", 1)[1]
        api = service_monitor.get_rest_api(api_id)
        
        if not api or (api.get('owner_id') != user_id and not UserManager.is_admin(user_id)):
            await safe_answer_callback(query, "❌ Non autorizzato", show_alert=True)
            return
        
        new_state = not api.get('monitor_changes', True)
        service_monitor.update_rest_api(api_id, {'monitor_changes': new_state})
        
        await safe_answer_callback(query, f"✅ Monitor {'attivato' if new_state else 'disattivato'}")
        await handle_rest_api_management(query, f"rest_api_detail:{api_id}", user_id, context)
    
    elif data.startswith("check_rest_now:"):
        api_id = data.split(":", 1)[1]
        api = service_monitor.get_rest_api(api_id)
        
        if not api or (api.get('owner_id') != user_id and not UserManager.is_admin(user_id)):
            await safe_answer_callback(query, "❌ Non autorizzato", show_alert=True)
            return
        
        await safe_answer_callback(query, "🔍 Check in corso...")
        
        import asyncio
        asyncio.create_task(_do_rest_api_check(context, user_id, api_id, query))
    
    elif data.startswith("delete_rest_api:"):
        api_id = data.split(":", 1)[1]
        api = service_monitor.get_rest_api(api_id)
        
        if not api or (api.get('owner_id') != user_id and not UserManager.is_admin(user_id)):
            await safe_answer_callback(query, "❌ Non autorizzato", show_alert=True)
            return
        
        keyboard = [
            [
                InlineKeyboardButton("✅ Conferma", callback_data=f"confirm_delete_rest_api:{api_id}"),
                InlineKeyboardButton("❌ Annulla", callback_data=f"rest_api_detail:{api_id}")
            ]
        ]
        
        await safe_edit_message(query,
            f"⚠️ <b>CONFERMA ELIMINAZIONE</b>\n\n"
            f"Eliminare la REST API:\n<b>{api['name']}</b> ?",
            parse_mode='HTML',
            reply_markup=InlineKeyboardMarkup(keyboard)
        )
    
    elif data.startswith("confirm_delete_rest_api:"):
        api_id = data.split(":", 1)[1]
        api = service_monitor.get_rest_api(api_id)
        
        if not api or (api.get('owner_id') != user_id and not UserManager.is_admin(user_id)):
            await safe_answer_callback(query, "❌ Non autorizzato", show_alert=True)
            return
        
        service_monitor.delete_rest_api(api_id)
        await safe_answer_callback(query, "✅ API eliminata")
        await handle_menu_navigation(query, "my_rest_apis", user_id)

async def _do_rest_api_check(context: ContextTypes.DEFAULT_TYPE, user_id: int, api_id: str, query):
    """Esegue check manuale REST API"""
    from main import logger, rest_api_monitor
    from service_monitor_singleton import service_monitor
    
    try:
        api = service_monitor.get_rest_api(api_id)
        if not api:
            return
        
        result = await rest_api_monitor.check_rest_api(api_id)
        comparison = rest_api_monitor.compare_responses(api_id, result)
        
        if result.get('success'):
            status_icon = "🟢" if result['status_code'] in api.get('expected_status_codes', [200]) else "🟡"
            
            # Response preview
            response_full = result.get('response_preview', 'N/A')
            response_preview = response_full[:500] if len(response_full) > 500 else response_full
            show_full_button = len(response_full) > 500
            
            changes_text = ""
            if comparison.get('changed'):
                changes = comparison.get('changes', {})
                if 'response_content' in changes:
                    changes_text += "\n🔄 Contenuto modificato"
                    old_hash = changes['response_content']['old_hash'][:16]
                    new_hash = changes['response_content']['new_hash'][:16]
                    changes_text += f"\n   Old: {old_hash}..."
                    changes_text += f"\n   New: {new_hash}..."
                if 'status_code' in changes:
                    changes_text += f"\n📊 Status: {changes['status_code']['old']} → {changes['status_code']['new']}"
            
            result_msg = (
                f"{status_icon} <b>CHECK REST API</b>\n\n"
                f"📛 Nome: {api['name']}\n"
                f"🔗 URL: {api['url']}\n"
                f"🔧 Method: {api['method']}\n"
                f"📊 Status: {result['status_code']}\n"
                f"⏱️ Response Time: {result.get('response_time', 'N/A')}\n"
                f"🔍 Hash: {result['response_hash'][:16]}...\n"
                f"{changes_text}\n\n"
                f"📄 <b>Response Preview:</b>\n"
                f"<code>{response_preview}</code>"
            )
            
            if show_full_button:
                result_msg += "\n\n<i>Usa il bottone sotto per vedere la response completa</i>"
        else:
            result_msg = (
                f"🔴 <b>CHECK REST API FALLITO</b>\n\n"
                f"📛 Nome: {api['name']}\n"
                f"🔗 URL: {api['url']}\n"
                f"❌ Errore: {result.get('error')}\n"
                f"⏰ {datetime.now().strftime('%H:%M:%S')}"
            )
            show_full_button = False
        
        service_monitor.update_rest_api(api_id, {
            'last_check': datetime.now().isoformat(),
            'last_status': result.get('status_code'),
            'last_response': response_full if result.get('success') else None  # ✅ SALVA RESPONSE
        })
        
        keyboard = [
            [InlineKeyboardButton("🔙 Dettagli API", callback_data=f"rest_api_detail:{api_id}")]
        ]
        
        # ✅ BOTTONE RESPONSE COMPLETA
        if show_full_button:
            keyboard.insert(0, [InlineKeyboardButton("📄 Response Completa", callback_data=f"show_full_response:{api_id}")])
        
        keyboard.append([InlineKeyboardButton("🎛️ Menu", callback_data="open_menu")])
        
        await context.bot.send_message(
            chat_id=user_id,
            text=result_msg,
            parse_mode='HTML',
            reply_markup=InlineKeyboardMarkup(keyboard)
        )
        
        try:
            await query.delete_message()
        except:
            pass
        
    except Exception as e:
        logger.error(f"❌ Errore check REST API manuale: {e}")
        await safe_send_message(
            context.bot, 
            user_id, 
            f"❌ Errore durante il check: {e}"
        )
            
async def handle_user_management(query, data: str, user_id: int, context: ContextTypes.DEFAULT_TYPE):
    """Gestisce approvazione/rifiuto utenti"""
    from main import UserManager
    
    if not UserManager.is_admin(user_id):
        await safe_answer_callback(query, "❌ Solo admin", show_alert=True)
        return
    
    parts = data.split(":")
    target_user_id = int(parts[1])
    
    if data.startswith("reject_user:"):
        UserManager.reject_user(target_user_id)
        await safe_answer_callback(query, "❌ Utente rifiutato")
        await safe_edit_message(query,
            f"{query.message.text}\n\n❌ <b>RIFIUTATO</b> da {query.from_user.first_name}",
            parse_mode='HTML'
        )
        
        await safe_send_message(
            context.bot,
            target_user_id,
            "❌ La tua richiesta è stata rifiutata."
        )
    
    else:  # approve_user
        user_type = parts[2] if len(parts) > 2 else "user"
        is_admin_user = (user_type == "admin")
        
        UserManager.approve_user(target_user_id, user_id, is_admin_user)
        
        role_text = "👑 Admin" if is_admin_user else "👤 Utente Base"
        
        await safe_answer_callback(query, f"✅ Approvato: {role_text}")
        await safe_edit_message(query,
            f"{query.message.text}\n\n✅ <b>APPROVATO</b> da {query.from_user.first_name}\nRuolo: {role_text}",
            parse_mode='HTML'
        )
        
        await safe_send_message(
            context.bot,
            target_user_id,
            f"✅ Richiesta approvata!\n\nRuolo: {role_text}\n\nUsa /menu per iniziare."
        )

async def handle_admin_functions(query, data: str, user_id: int):
    """Gestisce funzioni admin"""
    from main import UserManager, ha_manager, storage
    from service_monitor_singleton import service_monitor
    
    if not UserManager.is_admin(user_id):
        await safe_answer_callback(query, "❌ Solo admin", show_alert=True)
        return
    
    if data == "admin_users":
        from main import UserManager
        
        all_users = UserManager.get_all_users()
        pending = UserManager.get_pending_users()
        
        text = (
            f"👥 <b>GESTIONE UTENTI</b>\n\n"
            f"Utenti Approvati: {len(all_users)}\n"
            f"Richieste Pendenti: {len(pending)}\n\n"
        )
        
        # Lista utenti approvati
        if all_users:
            text += "<b>Utenti Approvati:</b>\n"
            for user_id, user_data in list(all_users.items())[:10]:
                username = user_data.get('username', 'unknown')
                is_admin = user_data.get('is_admin', False)
                role = "👑 Admin" if is_admin else "👤 Utente"
                text += f"{role} @{username} (<code>{user_id}</code>)\n"
            
            if len(all_users) > 10:
                text += f"\n<i>... e altri {len(all_users) - 10} utenti</i>\n"
        
        # Richieste pendenti
        if pending:
            text += f"\n<b>⏳ Richieste Pendenti:</b>\n"
            for user_id, user_data in list(pending.items())[:5]:
                username = user_data.get('username', 'unknown')
                text += f"@{username} (<code>{user_id}</code>)\n"
        
        keyboard = [
            [InlineKeyboardButton("📝 Vedi Pendenti", callback_data="view_pending_users")],
            [InlineKeyboardButton("🔙 Menu Admin", callback_data="admin_menu")]
        ]
        
        await safe_edit_message(query, text, parse_mode='HTML', reply_markup=InlineKeyboardMarkup(keyboard))
    
    elif data == "admin_cluster_info":
        # ✅ OTTIENI CLUSTER STATUS CON WRAPPER SICURO
        raw_cluster = ha_manager.get_cluster_status()
        
        # ✅ GARANTISCI TUTTI I CAMPI POSSIBILI
        cluster = {
            'current_server': raw_cluster.get('current_server', 'unknown'),
            'is_leader': raw_cluster.get('is_leader', False),
            'lock_owner': raw_cluster.get('lock_owner', 'unknown'),
            'servers': raw_cluster.get('servers', {}),
            'total_servers': raw_cluster.get('total_servers', 1),
            'alive_servers': raw_cluster.get('alive_servers', 0),
            'failover_timeout': raw_cluster.get('failover_timeout', 30),
            'handlers_registered': raw_cluster.get('handlers_registered', False),
            'polling_active': raw_cluster.get('polling_active', False),
        }
        
        text = (
            f"🌐 <b>CLUSTER INFO</b>\n\n"
            f"Server Attuale: <code>{cluster['current_server']}</code>\n"
            f"Stato: {'👑 LEADER' if cluster['is_leader'] else '💤 STANDBY'}\n"
            f"Lock Owner: <code>{cluster['lock_owner']}</code>\n\n"
            
            f"📊 <b>Statistiche:</b>\n"
            f"🎛️ Handlers: {'✅ Attivi' if cluster['handlers_registered'] else '💤 Disattivati'}\n"
            f"📡 Polling: {'✅ Attivo' if cluster['polling_active'] else '💤 Inattivo'}\n"
            f"🌐 Server Online: {cluster['alive_servers']}/{cluster['total_servers']}\n"
            f"⏱️ Failover Timeout: {cluster['failover_timeout']}s\n\n"
            
            f"<b>Server nel Cluster:</b>\n"
        )
        
        # ✅ Lista server da DICT
        for server_id, info in cluster['servers'].items():
            status = "🟢" if info.get('alive', False) else "🔴"
            leader = "👑" if info.get('is_leader', False) else ""
            age = info.get('age', 0)
            pid = info.get('pid', 0)
            
            text += f"{status} {leader} <code>{server_id}</code>\n"
            text += f"   Heartbeat: {age:.0f}s fa (PID: {pid})\n"
        
        keyboard = [
            [InlineKeyboardButton("🔄 Aggiorna", callback_data="admin_cluster_info")],
            [InlineKeyboardButton("🔙 Menu Admin", callback_data="admin_menu")]
        ]
        
        await safe_edit_message(query, text, parse_mode='HTML', reply_markup=InlineKeyboardMarkup(keyboard))

    elif data == "force_become_leader":
        if not UserManager.is_admin(user_id):
            await safe_answer_callback(query, "❌ Solo admin", show_alert=True)
            return
        
        from main import ha_manager, storage, LOCK_FILE, SERVER_ID, logger
        import sqlite3
        import pickle
        
        # ✅ ELIMINA LOCK ESISTENTE E HEARTBEAT VECCHI
        try:
            conn = sqlite3.connect(str(storage.db_path), timeout=10.0)
            cursor = conn.cursor()
            
            # 1. Elimina lock
            lock_key = f"lock_{LOCK_FILE}"
            cursor.execute('DELETE FROM storage WHERE key = ?', (lock_key,))
            logger.info("🔓 Lock eliminato")
            
            # 2. Elimina heartbeat vecchi (oltre 2 minuti)
            cursor.execute('SELECT key, value FROM storage WHERE key LIKE "heartbeat_%"')
            rows = cursor.fetchall()
            
            now = time.time()
            for key, value in rows:
                try:
                    hb_data = pickle.loads(value)
                    age = now - hb_data.get('timestamp', 0)
                    if age > 120:  # Più vecchi di 2 minuti
                        cursor.execute('DELETE FROM storage WHERE key = ?', (key,))
                        server_id = key.replace('heartbeat_', '')
                        logger.info(f"🗑️ Heartbeat vecchio eliminato: {server_id} ({age:.0f}s)")
                except:
                    pass
            
            conn.commit()
            conn.close()
            
            # 3. Forza questo server a diventare leader
            ha_manager.is_leader = False  # Reset stato
            
            await safe_answer_callback(query, "✅ Lock eliminato, acquisizione in corso...")
            
            await query.message.reply_text(
                "🔓 <b>LOCK ELIMINATO</b>\n\n"
                f"Server: <code>{SERVER_ID}</code>\n"
                "Heartbeat vecchi puliti.\n\n"
                "⏳ Entro 3 secondi questo server diventerà LEADER.\n\n"
                "<i>Usa 'Aggiorna' per verificare.</i>",
                parse_mode='HTML'
            )
            
            logger.info(f"🚨 FORZA LEADERSHIP eseguito da user {user_id}")
            
        except Exception as e:
            logger.error(f"❌ Errore forza leadership: {e}", exc_info=True)
            await query.message.reply_text(f"❌ Errore: {e}")

    elif data == "admin_menu":
        text = (
            f"⚙️ <b>MENU AMMINISTRAZIONE</b>\n\n"
            f"Seleziona un'opzione:"
        )
        
        keyboard = [
            [InlineKeyboardButton("🌐 Cluster Info", callback_data="admin_cluster_info")],
            [InlineKeyboardButton("👥 Gestione Utenti", callback_data="admin_users")],
            [InlineKeyboardButton("📊 Metriche Sistema", callback_data="admin_metrics")],
            [InlineKeyboardButton("🔄 Forza Sync", callback_data="admin_force_sync")],
            [InlineKeyboardButton("📋 Log Gist", callback_data="admin_logs")],
            [InlineKeyboardButton("🔐 Encryption", callback_data="admin_encryption")],
            [InlineKeyboardButton("🔙 Menu Principale", callback_data="open_menu")]
        ]
        
        await safe_edit_message(query, text, parse_mode='HTML', reply_markup=InlineKeyboardMarkup(keyboard))

    elif data == "admin_logs":
        from main import gist_logger, GIST_ENABLED
        
        if not GIST_ENABLED:
            await safe_answer_callback(query, "❌ Gist disabilitato", show_alert=True)
            return
        
        gist_stats = gist_logger.get_stats()
        gist_url = gist_logger.get_gist_url()
        
        text = (
            f"📋 <b>LOG GIST</b>\n\n"
            f"🔗 <a href='{gist_url}'>Apri Gist</a>\n\n"
            f"Buffer: {gist_stats['buffer_size']}/{gist_stats['max_buffer']}\n"
            f"Ultimo upload: {gist_stats['last_upload']}\n"
            f"Intervallo: {gist_stats['upload_interval']}s\n"
            f"Retention: {gist_stats['retention_days']} giorni"
        )
        
        keyboard = [
            [InlineKeyboardButton("📤 Upload Ora", callback_data="gist_upload_now")],
            [InlineKeyboardButton("⚙️ Configura", callback_data="gist_settings")],
            [InlineKeyboardButton("🔙 Menu Admin", callback_data="admin_menu")]
        ]
        
        await safe_edit_message(query, text, parse_mode='HTML', reply_markup=InlineKeyboardMarkup(keyboard), disable_web_page_preview=True)

    elif data == "admin_encryption":
        from main import encryption_manager, ENCRYPTION_ENABLED
        
        info = encryption_manager.get_key_info()
        
        text = (
            f"🔐 <b>ENCRYPTION</b>\n\n"
            f"Stato: {'✅ Abilitata' if ENCRYPTION_ENABLED else '❌ Disabilitata'}\n"
            f"Inizializzata: {'✅' if info.get('initialized', False) else '❌'}\n"
            f"Key preview: <code>{info.get('key_preview', 'N/A')}</code>"
        )
        
        keyboard = [
            [InlineKeyboardButton("📤 Esporta Chiave", callback_data="export_encryption_key")],
            [InlineKeyboardButton("📥 Importa Chiave", callback_data="import_encryption_key")],
            [InlineKeyboardButton("🔙 Menu Admin", callback_data="admin_menu")]
        ]
        
        await safe_edit_message(query, text, parse_mode='HTML', reply_markup=InlineKeyboardMarkup(keyboard))

    elif data == "admin_metrics":
        from main import metrics
        
        stats = metrics.get_stats()
        
        text = (
            f"📊 <b>METRICHE SISTEMA</b>\n\n"
            f"{stats}"
        )
        
        keyboard = [
            [InlineKeyboardButton("🔄 Aggiorna", callback_data="admin_metrics")],
            [InlineKeyboardButton("🔙 Menu Admin", callback_data="admin_menu")]
        ]
        
        await safe_edit_message(query, text, parse_mode='HTML', reply_markup=InlineKeyboardMarkup(keyboard))

    elif data == "admin_force_sync":
        await safe_answer_callback(query, "🔄 Sincronizzazione in corso...")
        
        try:
            from main import storage
            storage._cache.clear()
            
            from service_monitor_singleton import service_monitor
            service_monitor._load_config()
            
            await query.message.reply_text("✅ Sincronizzazione completata")
        except Exception as e:
            await query.message.reply_text(f"❌ Errore: {e}")
    
    elif data == "admin_all_services":
        all_services = list(service_monitor.get_services().values())
        
        if not all_services:
            keyboard = [[InlineKeyboardButton("🔙 Menu", callback_data="open_menu")]]
            await safe_edit_message(query,
                "📊 <b>TUTTI I SERVIZI</b>\n\nNessun servizio configurato.",
                parse_mode='HTML',
                reply_markup=InlineKeyboardMarkup(keyboard)
            )
            return
        
        by_user = {}
        for svc in all_services:
            owner = svc.get('owner_id', 'unknown')
            if owner not in by_user:
                by_user[owner] = []
            by_user[owner].append(svc)
        
        message_lines = ["📊 <b>TUTTI I SERVIZI</b>\n"]
        
        for owner_id, services in by_user.items():
            user = UserManager.get_user(owner_id)
            username = user.get('username', f'User {owner_id}') if user else f'User {owner_id}'
            
            message_lines.append(f"\n👤 <b>{username}</b> ({len(services)} servizi):")
            
            for svc in services[:5]:
                status_icon = "🟢" if svc.get('status') == 'up' else "🔴" if svc.get('status') == 'down' else "⚪"
                message_lines.append(f"  {status_icon} {svc['name']}")
            
            if len(services) > 5:
                message_lines.append(f"  ... e altri {len(services)-5}")
        
        keyboard = [[InlineKeyboardButton("🔙 Menu", callback_data="open_menu")]]
        
        await safe_edit_message(query, '\n'.join(message_lines), parse_mode='HTML', reply_markup=InlineKeyboardMarkup(keyboard))
    
    elif data == "admin_settings":
        settings = service_monitor.get_settings()
        
        settings_text = (
            "⚙️ <b>IMPOSTAZIONI SISTEMA</b>\n\n"
            f"🔄 Auto-reboot: {'✅ ON' if settings['auto_reboot_enabled'] else '❌ OFF'}\n"
            f"❌ Failures prima riavvio: {settings['failures_before_reboot']}\n"
            f"🔍 Check stabilità stato: {settings.get('status_stability_checks', 2)}\n"
            f"⏱️ Delay riavvio: {settings['reboot_delay']}s\n"
            f"🔍 Intervallo check: {settings['check_interval']}s\n"
            f"⏰ Timeout servizi: {settings['service_timeout']}s\n"
            f"🔔 Cooldown notifiche: {settings['notification_cooldown']}s\n"
            f"🌐 Check siti web: {settings['website_check_interval']}s\n"
            f"📊 Max servizi utente: {settings.get('max_services_user', 10)}\n"
            f"🌐 Max siti utente: {settings.get('max_websites_user', 5)}\n"
            f"📨 Rate limit msg/min: {settings.get('rate_limit_per_minute', 20)}\n\n"
            f"<i>Clicca su un parametro per modificarlo:</i>"
        )
        
        keyboard = [
            [InlineKeyboardButton("🔄 Toggle Auto-reboot", callback_data="toggle_autoreboot")],
            [InlineKeyboardButton("✏️ Failures prima riavvio", callback_data="edit_setting:failures_before_reboot")],
            [InlineKeyboardButton("✏️ Check stabilità stato", callback_data="edit_setting:status_stability_checks")],
            [InlineKeyboardButton("✏️ Delay riavvio (s)", callback_data="edit_setting:reboot_delay")],
            [InlineKeyboardButton("✏️ Intervallo check (s)", callback_data="edit_setting:check_interval")],
            [InlineKeyboardButton("✏️ Timeout servizi (s)", callback_data="edit_setting:service_timeout")],
            [InlineKeyboardButton("✏️ Cooldown notifiche (s)", callback_data="edit_setting:notification_cooldown")],
            [InlineKeyboardButton("✏️ Check siti web (s)", callback_data="edit_setting:website_check_interval")],
            [InlineKeyboardButton("✏️ Max servizi utente", callback_data="edit_setting:max_services_user")],
            [InlineKeyboardButton("✏️ Max siti utente", callback_data="edit_setting:max_websites_user")],
            [InlineKeyboardButton("✏️ Rate limit msg/min", callback_data="edit_setting:rate_limit_per_minute")],
            [InlineKeyboardButton("🔙 Menu", callback_data="open_menu")]
        ]
        
        await safe_edit_message(query, settings_text, parse_mode='HTML', reply_markup=InlineKeyboardMarkup(keyboard))
    
    elif data == "toggle_autoreboot":
        settings = service_monitor.get_settings()
        new_state = not settings['auto_reboot_enabled']
        service_monitor.update_settings({'auto_reboot_enabled': new_state})
        
        await safe_answer_callback(query, f"✅ Auto-reboot {'attivato' if new_state else 'disattivato'}")
        
        await handle_admin_functions(query, "admin_settings", user_id)
    
    elif data == "admin_cluster":
        cluster = ha_manager.get_cluster_status()
        
        cluster_lines = [
            "🖥️ <b>SERVER CLUSTER</b>\n",
            f"📍 Server Corrente: <code>{cluster.get('current_server', 'unknown')}</code>",
            f"👑 Ruolo: {'LEADER ✅' if cluster.get('is_leader', False) else 'STANDBY 😴'}",
            f"🎛️ Handlers: {'✅ Attivi' if cluster.get('handlers_registered', False) else '💤 Disattivati'}",
            f"📡 Polling: {'✅ Attivo' if cluster.get('polling_active', False) else '💤 Inattivo'}",
            f"🌐 Server Online: {cluster.get('alive_servers', 0)}/{cluster.get('total_servers', 1)}",
            f"⏱️ Failover: {cluster.get('failover_timeout', 30)}s\n"
        ]
        
        # ✅ USA servers DICT (non active_servers)
        servers_dict = cluster.get('servers', {})
        
        if servers_dict:
            cluster_lines.append("<b>Server nel Cluster:</b>")
            
            for server_id, srv_info in servers_dict.items():
                # Status icon
                is_alive = srv_info.get('alive', False)
                online_status = "🟢" if is_alive else "🔴"
                
                # Role
                is_leader = srv_info.get('is_leader', False)
                role = "👑 LEADER" if is_leader else "😴 Standby"
                
                # Heartbeat age
                age = int(srv_info.get('age', 0))
                
                # PID
                pid = srv_info.get('pid', 0)
                
                # Handlers (solo per leader)
                handlers_icon = "🎛️" if (is_leader and cluster.get('handlers_registered', False)) else ""
                
                # Line 1: Server info
                cluster_lines.append(f"  {online_status} <code>{server_id}</code> {role} {handlers_icon}")
                
                # Line 2: Details
                cluster_lines.append(f"     Heartbeat: {age}s fa | PID: {pid}")
        else:
            cluster_lines.append("<i>Nessun server rilevato</i>")
        
        keyboard = [
            [InlineKeyboardButton("🔄 Aggiorna", callback_data="admin_cluster")],
            [InlineKeyboardButton("👑 Switch Leader", callback_data="show_switch_leader")],
            [InlineKeyboardButton("🚨 Forza Leadership", callback_data="force_become_leader")], 
            [InlineKeyboardButton("🔙 Menu", callback_data="open_menu")]
        ]
        
        await safe_edit_message(
            query, 
            '\n'.join(cluster_lines), 
            parse_mode='HTML', 
            reply_markup=InlineKeyboardMarkup(keyboard)
        )

    elif data == "gist_settings":
        if not UserManager.is_admin(user_id):
            await safe_answer_callback(query, "❌ Solo admin", show_alert=True)
            return
        
        from main import gist_logger, reboot_logger
        
        gist_stats = gist_logger.get_stats()
        reboot_stats = reboot_logger.get_stats()
        
        text = (
            f"⚙️ <b>IMPOSTAZIONI GIST</b>\n\n"
            f"📤 Upload: {'✅ Abilitato' if gist_stats['enabled'] else '❌ Disabilitato'}\n"
            f"⏱️ Intervallo: {gist_stats['upload_interval']}s\n"
            f"📈 Livello: {gist_stats['log_level']}\n\n"
            f"📊 <b>Log Sistema:</b>\n"
            f"   Buffer: {gist_stats['buffer_size']}/{gist_stats['max_buffer']}\n"
            f"   File: Giornalieri\n\n"
            f"🔄 <b>Log Riavvii:</b>\n"
            f"   Buffer: {reboot_stats['buffer_size']}/{reboot_stats['max_buffer']}\n"
            f"   File: Unico sempre crescente\n\n"
            f"<i>I file vecchi devono essere eliminati manualmente dal Gist.</i>"
        )
        
        keyboard = [
            [InlineKeyboardButton(
                "📤 Disabilita" if gist_stats['enabled'] else "📤 Abilita",
                callback_data="toggle_gist"
            )],
            [InlineKeyboardButton("🔙 Indietro", callback_data="admin_settings")]
        ]
        
        await safe_edit_message(query, text, parse_mode='HTML', reply_markup=InlineKeyboardMarkup(keyboard))

    elif data == "show_switch_leader":
        if not UserManager.is_admin(user_id):
            await safe_answer_callback(query, "❌ Solo admin", show_alert=True)
            return
        
        from main import ha_manager
        cluster = ha_manager.get_cluster_status()
        
        # ✅ OTTIENI SERVER_ID
        SERVER_ID = get_server_id()
        
        text = (
            f"👑 <b>SWITCH LEADER</b>\n\n"
            f"📍 Leader Corrente: <code>{cluster.get('current_server', 'unknown')}</code>\n"
            f"🌐 Server Disponibili: {cluster.get('total_servers', 1)}\n\n"
            f"Seleziona il nuovo leader:"
        )
        
        keyboard = []
        
        for srv in cluster['active_servers']:
            if srv['online']:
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

async def handle_settings_edit(query, data: str, user_id: int):
    """Avvia modifica impostazione"""
    from main import UserManager, persistent_conv
    
    if not UserManager.is_admin(user_id):
        await safe_answer_callback(query, "❌ Solo admin", show_alert=True)
        return
    
    setting_key = data.split(":", 1)[1]
    
    settings_info = {
        'failures_before_reboot': ('Failures prima riavvio', 'int'),
        'status_stability_checks': ('Check stabilità stato', 'int'),
        'reboot_delay': ('Delay riavvio (secondi)', 'int'),
        'check_interval': ('Intervallo check (secondi)', 'int'),
        'service_timeout': ('Timeout servizi (secondi)', 'int'),
        'notification_cooldown': ('Cooldown notifiche (secondi)', 'int'),
        'website_check_interval': ('Check siti web (secondi)', 'int'),
        'max_services_user': ('Max servizi per utente', 'int'),
        'max_websites_user': ('Max siti per utente', 'int'),
        'rate_limit_per_minute': ('Rate limit msg/minuto', 'int')
    }
    
    if setting_key not in settings_info:
        await safe_answer_callback(query, "❌ Impostazione non valida", show_alert=True)
        return
    
    setting_name, setting_type = settings_info[setting_key]
    
    persistent_conv.save_state(user_id, 'edit_setting', {
        'setting_key': setting_key,
        'setting_name': setting_name,
        'setting_type': setting_type
    })
    
    await query.message.reply_text(
        f"✏️ <b>MODIFICA IMPOSTAZIONE</b>\n\n"
        f"Parametro: {setting_name}\n"
        f"Tipo: {setting_type}\n\n"
        f"Inserisci il nuovo valore:",
        parse_mode='HTML'
    )

async def handle_help_system(query, data: str, user_id: int):
    """Sistema guida completo integrato"""
    from main import UserManager
    
    help_section = data.split(":", 1)[1]
    
    if help_section == "main":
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
        
        await safe_edit_message(query,
            "📚 <b>GUIDA COMPLETA BOT</b>\n\n"
            "Seleziona una sezione:",
            parse_mode='HTML',
            reply_markup=InlineKeyboardMarkup(keyboard)
        )
    
    elif help_section == "general":
        text = (
            "📖 <b>GUIDA GENERALE</b>\n\n"
            "<b>Cos'è questo bot?</b>\n"
            "Bot di monitoraggio servizi e siti web con:\n"
            "• Controllo automatico servizi HTTP/HTTPS/TCP/PING\n"
            "• Rilevamento modifiche siti web\n"
            "• Notifiche real-time\n"
            "• Riavvio automatico tramite presa Tuya\n"
            "• Alta affidabilità multi-server\n\n"
            "<b>Comandi Principali:</b>\n"
            "/menu - Menu principale\n"
            "/status - Stato sistema\n"
            "/myid - Il tuo ID e permessi\n"
            "/help - Questa guida\n"
            "/export - Esporta i tuoi dati (GDPR)\n\n"
            "<b>Come Iniziare:</b>\n"
            "1. Usa /menu per aprire il menu\n"
            "2. Vai in 'I Miei Servizi' o 'I Miei Siti Web'\n"
            "3. Clicca 'Aggiungi' e segui le istruzioni\n"
            "4. Il bot inizierà subito a monitorare!"
        )
        
        keyboard = [
            [InlineKeyboardButton("🔧 Gestione Servizi", callback_data="help:services")],
            [InlineKeyboardButton("🔙 Guida", callback_data="help:main")]
        ]
        
        await safe_edit_message(query, text, parse_mode='HTML', reply_markup=InlineKeyboardMarkup(keyboard))
    
    elif help_section == "services":
        text = (
            "🔧 <b>GESTIONE SERVIZI</b>\n\n"
            "<b>Tipi di Servizi Supportati:</b>\n"
            "• <b>HTTP</b> - Siti web non sicuri (porta 80)\n"
            "• <b>HTTPS</b> - Siti web sicuri (porta 443)\n"
            "• <b>TCP</b> - Servizi generici TCP\n"
            "• <b>PING</b> - Test di raggiungibilità\n\n"
            "<b>Come Aggiungere un Servizio:</b>\n"
            "1. Menu → 'I Miei Servizi' → 'Aggiungi'\n"
            "2. Seleziona il tipo (HTTP/HTTPS/TCP/PING)\n"
            "3. Invia: <code>nome|host|porta</code>\n"
            "   Esempio: <code>Sito Web|example.com|80</code>\n"
            "4. Scegli opzioni:\n"
            "   • Solo Notifiche: ricevi alert quando va down\n"
            "   • Auto-Restart: riavvia automaticamente (solo admin)\n\n"
            "<b>Gestione Servizio:</b>\n"
            "• Clicca sul servizio per vedere dettagli\n"
            "• Abilita/Disabilita monitoraggio\n"
            "• Attiva/Disattiva auto-restart\n"
            "• Riavvia manualmente la presa\n"
            "• Elimina servizio\n\n"
            "<b>Notifiche:</b>\n"
            "Riceverai notifiche quando:\n"
            "• Servizio va DOWN\n"
            "• Servizio torna UP (recovered)\n"
            "• Riavvio automatico schedulato\n"
            "• Riavvio completato"
        )
        
        keyboard = [
            [InlineKeyboardButton("🌐 Siti Web", callback_data="help:websites")],
            [InlineKeyboardButton("🔙 Guida", callback_data="help:main")]
        ]
        
        await safe_edit_message(query, text, parse_mode='HTML', reply_markup=InlineKeyboardMarkup(keyboard))
    
    elif help_section == "websites":
        text = (
            "🌐 <b>GESTIONE SITI WEB</b>\n\n"
            "<b>Monitoraggio Modifiche:</b>\n"
            "Il bot può rilevare quando un sito web cambia contenuto.\n\n"
            "<b>Come Aggiungere un Sito:</b>\n"
            "1. Menu → 'I Miei Siti Web' → 'Aggiungi'\n"
            "2. Inserisci URL completo (es: https://example.com)\n"
            "3. Inserisci nome descrittivo\n"
            "4. Scegli cosa monitorare:\n"
            "   • <b>Tutto il sito</b>: monitora l'intera pagina\n"
            "   • <b>Selettore CSS</b>: solo una parte specifica\n\n"
            "<b>Selettori CSS (Esempi):</b>\n"
            "• <code>#content</code> - elemento con ID 'content'\n"
            "• <code>.article</code> - elementi con classe 'article'\n"
            "• <code>div.news</code> - div con classe 'news'\n"
            "• <code>h1, h2</code> - tutti h1 e h2\n\n"
            "<b>Quando Ricevi Notifiche:</b>\n"
            "Il bot invia una notifica ogni volta che rileva una modifica "
            "nel contenuto monitorato.\n\n"
            "<b>Frequenza Check:</b>\n"
            "I siti web vengono controllati ogni 5 minuti (configurabile)."
        )
        
        keyboard = [
            [InlineKeyboardButton("⚙️ Impostazioni", callback_data="help:settings")],
            [InlineKeyboardButton("🔙 Guida", callback_data="help:main")]
        ]
        
        await safe_edit_message(query, text, parse_mode='HTML', reply_markup=InlineKeyboardMarkup(keyboard))
    
    elif help_section == "settings":
        text = (
            "⚙️ <b>IMPOSTAZIONI</b>\n\n"
            "<b>Parametri Configurabili (Solo Admin):</b>\n\n"
            "<b>Auto-Reboot:</b>\n"
            "• Abilita/disabilita riavvii automatici\n\n"
            "<b>Failures prima riavvio:</b>\n"
            "• Numero di check falliti prima di riavviare\n"
            "• Default: 3\n\n"
            "<b>Delay riavvio:</b>\n"
            "• Secondi di attesa prima del riavvio\n"
            "• Default: 30s\n\n"
            "<b>Intervallo check:</b>\n"
            "• Frequenza controllo servizi\n"
            "• Default: 30s\n\n"
            "<b>Timeout servizi:</b>\n"
            "• Tempo max attesa risposta\n"
            "• Default: 5s\n\n"
            "<b>Cooldown notifiche:</b>\n"
            "• Tempo minimo tra notifiche stesso servizio\n"
            "• Default: 300s (5 minuti)\n\n"
            "<b>Check siti web:</b>\n"
            "• Frequenza controllo siti\n"
            "• Default: 300s (5 minuti)\n\n"
            "<b>Rate limit:</b>\n"
            "• Messaggi max al minuto per utente\n"
            "• Default: 20/min\n\n"
            "<b>Limiti utenti:</b>\n"
            "• Max servizi per utente base\n"
            "• Max siti web per utente base"
        )
        
        keyboard = [
            [InlineKeyboardButton("👥 Multi-Utente", callback_data="help:users")],
            [InlineKeyboardButton("🔙 Guida", callback_data="help:main")]
        ]
        
        await safe_edit_message(query, text, parse_mode='HTML', reply_markup=InlineKeyboardMarkup(keyboard))
    
    elif help_section == "users":
        text = (
            "👥 <b>SISTEMA MULTI-UTENTE</b>\n\n"
            "<b>Ruoli Utente:</b>\n\n"
            "<b>👤 Utente Base:</b>\n"
            "• Può aggiungere servizi e siti web\n"
            "• Riceve notifiche sui propri elementi\n"
            "• Solo notifiche (no riavvio automatico)\n"
            "• Limiti: 10 servizi, 5 siti web\n\n"
            "<b>👑 Admin:</b>\n"
            "• Tutti i permessi utente base\n"
            "• Può riavviare la presa Tuya\n"
            "• Attiva auto-restart sui servizi\n"
            "• Gestisce richieste accesso\n"
            "• Modifica impostazioni sistema\n"
            "• Vede tutti i servizi\n"
            "• Nessun limite\n\n"
            "<b>Richiedere Accesso:</b>\n"
            "1. Invia /start al bot\n"
            "2. Attendi approvazione admin\n"
            "3. Riceverai notifica quando approvato\n\n"
            "<b>Privacy e GDPR:</b>\n"
            "• Ogni utente vede solo i propri dati\n"
            "• Admin vede tutti i servizi ma non i dati personali\n"
            "• Usa /export per scaricare i tuoi dati\n"
            "• Se rifiutato, tutti i tuoi dati vengono eliminati"
        )
        
        keyboard = [
            [InlineKeyboardButton("🖥️ High Availability", callback_data="help:ha")],
            [InlineKeyboardButton("🔙 Guida", callback_data="help:main")]
        ]
        
        await safe_edit_message(query, text, parse_mode='HTML', reply_markup=InlineKeyboardMarkup(keyboard))
    
    elif help_section == "ha":
        text = (
            "🖥️ <b>HIGH AVAILABILITY</b>\n\n"
            "<b>Cos'è l'HA?</b>\n"
            "Il bot può girare su più server contemporaneamente per garantire "
            "massima affidabilità. Se un server si spegne, un altro prende il controllo "
            "automaticamente.\n\n"
            "<b>Come Funziona:</b>\n"
            "• Solo 1 server è LEADER (attivo)\n"
            "• Gli altri sono STANDBY (in attesa)\n"
            "• Se il leader si spegne, uno standby diventa leader\n"
            "• Transizione: < 15 secondi\n"
            "• Zero perdita di dati\n"
            "• Riavvii pendenti vengono recuperati\n\n"
            "<b>Stato Server:</b>\n"
            "Usa /status per vedere:\n"
            "• Server corrente\n"
            "• Ruolo (Leader/Standby)\n"
            "• Server nel cluster\n"
            "• Ultima comunicazione\n\n"
            "<b>Failover Automatico:</b>\n"
            "Quando il leader si spegne:\n"
            "1. Standby rileva assenza (12s)\n"
            "2. Acquisisce leadership\n"
            "3. Attiva handlers Telegram\n"
            "4. Recupera riavvii pendenti\n"
            "5. Invia notifica admin\n\n"
            "<b>Zero Conflitti Telegram:</b>\n"
            "• Solo il leader fa polling\n"
            "• Standby NON fanno polling\n"
            "• Nessun errore 'altra istanza attiva'\n"
            "• Transizione trasparente"
        )
        
        keyboard = [
            [InlineKeyboardButton("❓ FAQ", callback_data="help:faq")],
            [InlineKeyboardButton("🔙 Guida", callback_data="help:main")]
        ]
        
        await safe_edit_message(query, text, parse_mode='HTML', reply_markup=InlineKeyboardMarkup(keyboard))

    elif help_section == "faq":
        text = (
            "❓ <b>DOMANDE FREQUENTI</b>\n\n"
            "<b>Q: Il bot non risponde ai comandi</b>\n"
            "A: Controlla con /status se il server corrente è LEADER. "
            "Solo il leader risponde.\n\n"
            "<b>Q: Ricevo troppe notifiche</b>\n"
            "A: Admin può aumentare il 'cooldown notifiche' nelle impostazioni.\n\n"
            "<b>Q: Come funziona il riavvio automatico?</b>\n"
            "A: Il bot spegne e riaccende la presa Tuya Smart dopo N failures consecutivi.\n\n"
            "<b>Q: Posso monitorare servizi esterni?</b>\n"
            "A: Sì, qualsiasi servizio raggiungibile via HTTP/HTTPS/TCP/PING.\n\n"
            "<b>Q: I miei dati sono al sicuro?</b>\n"
            "A: Sì. Ogni utente vede solo i propri servizi. Usa /export per GDPR.\n\n"
            "<b>Q: Quanti server posso usare?</b>\n"
            "A: Illimitati. Più server = più affidabilità.\n\n"
            "<b>Q: Cosa succede se tutti i server si spengono?</b>\n"
            "A: I dati sono salvati su network share. Al riavvio tutto riprende.\n\n"
            "<b>Q: Posso usare il bot senza presa Tuya?</b>\n"
            "A: Sì, disabilita auto-restart e usa solo notifiche.\n\n"
            "<b>Q: Come modifico le impostazioni?</b>\n"
            "A: Solo admin: Menu → Impostazioni → clicca sul parametro.\n\n"
            "<b>Serve Aiuto?</b>\n"
            "Contatta gli admin del bot."
        )
        
        keyboard = [[InlineKeyboardButton("🔙 Guida", callback_data="help:main")]]
        
        await safe_edit_message(query, text, parse_mode='HTML', reply_markup=InlineKeyboardMarkup(keyboard))