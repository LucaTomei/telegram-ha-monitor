"""
Utility Functions - NO Circular Imports
"""

import asyncio
import logging
from telegram import error as telegram_error

logger = logging.getLogger('MonitorBot')


async def safe_send_message(bot, chat_id: int, text: str, **kwargs) -> bool:
    """Invia messaggio con gestione errori avanzata"""
    max_retries = 3
    
    for attempt in range(max_retries):
        try:
            # ✅ CHECK: Event loop disponibile?
            try:
                loop = asyncio.get_event_loop()
                if loop.is_closed():
                    logger.warning("⚠️ Event loop closed, skip send")
                    return False
            except RuntimeError:
                logger.warning("⚠️ No event loop, skip send")
                return False
            
            await bot.send_message(chat_id=chat_id, text=text, **kwargs)
            return True
            
        except telegram_error.RetryAfter as e:
            if attempt < max_retries - 1:
                await asyncio.sleep(e.retry_after)
                continue
            return False
            
        except telegram_error.NetworkError as e:
            if "Event loop is closed" in str(e) or "closed" in str(e).lower():
                logger.warning("⚠️ Event loop closed in error, skip send")
                return False
            
            if attempt < max_retries - 1:
                await asyncio.sleep(2)
                continue
            return False
            
        except Exception as e:
            logger.error(f"❌ Errore send_message: {e}")
            return False
    
    return False

async def safe_edit_message(query, text: str, **kwargs) -> bool:
    """Modifica messaggio con gestione errori avanzata"""
    try:
        # ✅ CHECK: Event loop disponibile?
        try:
            loop = asyncio.get_event_loop()
            if loop.is_closed():
                logger.warning("⚠️ Event loop closed, skip edit")
                return False
        except RuntimeError:
            logger.warning("⚠️ No event loop, skip edit")
            return False
        
        await query.edit_message_text(text=text, **kwargs)
        return True
        
    except telegram_error.BadRequest as e:
        if "message is not modified" in str(e).lower():
            return True
        logger.debug(f"⚠️ BadRequest edit: {e}")
        return False
        
    except telegram_error.NetworkError as e:
        if "Event loop is closed" in str(e) or "closed" in str(e).lower():
            logger.warning("⚠️ Event loop closed in error, skip edit")
            return False
        
        logger.debug(f"⚠️ NetworkError edit: {e}")
        return False
        
    except Exception as e:
        logger.error(f"❌ Errore edit_message: {e}")
        return False

async def safe_answer_callback(query, text: str = None, show_alert: bool = False) -> bool:
    """Answer callback query con gestione errori avanzata"""
    try:
        # ✅ CHECK: Event loop disponibile?
        try:
            loop = asyncio.get_event_loop()
            if loop.is_closed():
                logger.warning("⚠️ Event loop closed, skip answer")
                return False
        except RuntimeError:
            logger.warning("⚠️ No event loop, skip answer")
            return False
        
        await query.answer(text=text, show_alert=show_alert)
        return True
        
    except telegram_error.NetworkError as e:
        if "Event loop is closed" in str(e) or "closed" in str(e).lower():
            logger.warning("⚠️ Event loop closed in error, skip answer")
            return False
        
        logger.debug(f"⚠️ NetworkError answer: {e}")
        return False
        
    except Exception as e:
        logger.debug(f"⚠️ Errore answer_callback: {e}")
        return False
    """Answer callback query con gestione errori"""
    try:
        await query.answer(text=text, show_alert=show_alert)
        return True
        
    except telegram_error.NetworkError as e:
        # ✅ CHECK EVENT LOOP
        if "Event loop is closed" in str(e):
            logger.warning("⚠️ Event loop closed, skip answer")
            return False
        
        logger.debug(f"⚠️ NetworkError answer: {e}")
        return False
        
    except Exception as e:
        logger.debug(f"⚠️ Errore answer_callback: {e}")
        return False
    for attempt in range(max_retries):
        try:
            await bot.send_message(chat_id=chat_id, text=text, **kwargs)
            return True
        except telegram_error.TimedOut:
            if attempt < max_retries - 1:
                await asyncio.sleep(2 ** attempt)
                continue
            logger.warning(f"⏱️ Timeout invio a {chat_id} dopo {max_retries} tentativi")
            return False
        except telegram_error.Forbidden:
            logger.warning(f"⚠️ User {chat_id} ha bloccato il bot")
            return False
        except telegram_error.ChatNotFound:
            logger.warning(f"⚠️ Chat {chat_id} non trovata")
            return False
        except telegram_error.BadRequest as e:
            logger.error(f"❌ BadRequest invio a {chat_id}: {e}")
            return False
        except Exception as e:
            if attempt < max_retries - 1:
                await asyncio.sleep(1)
                continue
            logger.error(f"❌ Errore invio a {chat_id}: {e}")
            return False
    
    return False