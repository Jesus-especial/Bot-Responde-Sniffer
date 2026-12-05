import asyncio
import logging
import os
from typing import Any
from urllib.parse import urlparse

import httpx


BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
AFFILIATES_SETTING = os.getenv("AFFILIATES_ENABLED", "false").strip().lower()
if AFFILIATES_SETTING not in ("true", "false"):
    raise RuntimeError("AFFILIATES_ENABLED debe ser true o false.")
AFFILIATES_ENABLED = AFFILIATES_SETTING == "true"
SUPABASE_URL = os.getenv("SUPABASE_URL", "").strip().rstrip("/")
SUPABASE_API_KEY = (
    os.getenv("SUPABASE_SECRET_KEY", "").strip()
    or os.getenv("SUPABASE_SERVICE_ROLE_KEY", "").strip()
)
APP_URL = os.getenv(
    "APP_URL",
    "https://bot-sniffer.inverfast-ec.workers.dev/",
).strip()
CHANNEL_URL = os.getenv(
    "CHANNEL_URL",
    "https://t.me/+zagMuLJk_DszMDkx",
).strip()
SUPPORT_URL = os.getenv("SUPPORT_URL", "https://t.me/realnexo").strip()
WELCOME_IMAGE_URL = os.getenv(
    "WELCOME_IMAGE_URL",
    "https://i.ibb.co/20GQ66YZ/5eca159a-d9b6-4427-acf8-74a298e74ac1.png",
).strip()

if not BOT_TOKEN:
    raise RuntimeError("Falta la variable TELEGRAM_BOT_TOKEN.")
if AFFILIATES_ENABLED and (not SUPABASE_URL or not SUPABASE_API_KEY):
    raise RuntimeError("Afiliados requiere SUPABASE_URL y una clave privada de Supabase.")
if AFFILIATES_ENABLED:
    parsed_supabase_url = urlparse(SUPABASE_URL)
    if parsed_supabase_url.scheme != "https" or not parsed_supabase_url.netloc:
        raise RuntimeError("SUPABASE_URL debe ser una URL HTTPS válida.")

for setting_name, setting_value in (
    ("APP_URL", APP_URL),
    ("CHANNEL_URL", CHANNEL_URL),
    ("SUPPORT_URL", SUPPORT_URL),
    ("WELCOME_IMAGE_URL", WELCOME_IMAGE_URL),
):
    parsed_url = urlparse(setting_value)
    if parsed_url.scheme != "https" or not parsed_url.netloc:
        raise RuntimeError(f"{setting_name} debe ser una URL HTTPS válida.")

logging.basicConfig(
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger("cryptosniffer-start-menu-bot")

TELEGRAM_API_URL = f"https://api.telegram.org/bot{BOT_TOKEN}"
POLL_SECONDS = 25
POLL_RETRY_SECONDS = 3

START_CAPTION = (
    "Bienvenido a Crypto Sniffer.\n\n"
    "Toque el botón de abajo para iniciar la Mini App, o explore el menú para obtener más información."
)
HOW_IT_WORKS_TEXT = (
    "Abre la Mini App, selecciona y configura una red disponible y pulsa "
    "“Sniff” para iniciar. La demo gratis permite usar BTC; los planes "
    "habilitan más redes."
)
FREE_TRIAL_TEXT = "ESCRIBE AQUÍ EL TEXTO DE PRUEBA GRATIS"
MENU_KEYBOARD: dict[str, Any] = {
    "inline_keyboard": [
        [{"text": "🚀 Abrir Mini App", "web_app": {"url": APP_URL}}],
        [
            {"text": "📢 Canal oficial", "url": CHANNEL_URL},
            {"text": "📲 Soporte", "url": SUPPORT_URL},
        ],
        [
            {"text": "ℹ️ Cómo funciona", "callback_data": "how_it_works"},
            {"text": "🆓 Prueba gratis", "callback_data": "free_trial"},
        ],
    ]
}
DETAIL_KEYBOARD: dict[str, Any] = {
    "inline_keyboard": [
        [{"text": "🚀 Abrir Mini App", "web_app": {"url": APP_URL}}],
        [{"text": "⬅️ Atrás", "callback_data": "back_to_menu"}],
    ]
}

OPEN_APP_MENU_BUTTON: dict[str, Any] = {
    "type": "web_app",
    "text": "Open App",
    "web_app": {"url": APP_URL},
}

MENU_MESSAGE_IDS: dict[int, set[int]] = {}


class TelegramAPIError(RuntimeError):
    pass


class AffiliateAPIError(RuntimeError):
    pass


def is_start_command(text: str) -> bool:
    parts = text.strip().split(maxsplit=1)
    return bool(parts) and parts[0].split("@", 1)[0].lower() == "/start"


async def record_affiliate_start(
    client: httpx.AsyncClient, update_id: int, client_id: int, text: str
) -> None:
    parts = text.strip().split(maxsplit=1)
    headers = {"apikey": SUPABASE_API_KEY, "Content-Type": "application/json"}
    if not SUPABASE_API_KEY.startswith("sb_secret_"):
        headers["Authorization"] = f"Bearer {SUPABASE_API_KEY}"
    response = await client.post(
        f"{SUPABASE_URL}/rest/v1/rpc/record_affiliate_start",
        headers=headers,
        json={
            "p_update_id": update_id,
            "p_client_id": client_id,
            "p_code": parts[1] if len(parts) == 2 else None,
        },
    )
    if not response.is_success:
        raise AffiliateAPIError(f"No se pudo registrar /start en Supabase (HTTP {response.status_code}).")
    try:
        result = response.json()
    except ValueError as error:
        raise AffiliateAPIError("Supabase devolvió una respuesta de /start inválida.") from error
    if not isinstance(result, dict) or not result.get("event_id"):
        raise AffiliateAPIError("Supabase no confirmó el registro de /start.")


async def telegram_call(
    client: httpx.AsyncClient,
    method: str,
    payload: dict[str, Any],
) -> Any:
    response = await client.post(f"{TELEGRAM_API_URL}/{method}", json=payload)
    try:
        body = response.json()
    except ValueError as error:
        raise TelegramAPIError(
            f"Telegram devolvió una respuesta inválida ({response.status_code})."
        ) from error

    if not response.is_success or not body.get("ok"):
        description = body.get("description", f"HTTP {response.status_code}")
        raise TelegramAPIError(f"Telegram {method}: {description}")
    return body.get("result")


async def send_start_menu(
    client: httpx.AsyncClient,
    chat_id: int,
) -> None:
    await clear_menu_messages(client, chat_id)

    try:
        await telegram_call(
            client,
            "setChatMenuButton",
            {
                "chat_id": chat_id,
                "menu_button": OPEN_APP_MENU_BUTTON,
            },
        )
    except TelegramAPIError:
        logger.exception("No se pudo configurar el botón Open App para chat_id=%s.", chat_id)

    result = await telegram_call(
        client,
        "sendPhoto",
        {
            "chat_id": chat_id,
            "photo": WELCOME_IMAGE_URL,
            "caption": START_CAPTION,
            "reply_markup": MENU_KEYBOARD,
        },
    )
    track_menu_message(chat_id, result)


async def clear_menu_messages(
    client: httpx.AsyncClient,
    chat_id: int,
    additional_message_id: int | None = None,
) -> None:
    message_ids = MENU_MESSAGE_IDS.pop(chat_id, set())
    if additional_message_id is not None:
        message_ids.add(additional_message_id)

    remaining_message_ids: set[int] = set()
    for message_id in message_ids:
        try:
            await telegram_call(
                client,
                "deleteMessage",
                {
                    "chat_id": chat_id,
                    "message_id": message_id,
                },
            )
        except (httpx.HTTPError, TelegramAPIError):
            logger.exception(
                "No se pudo borrar un mensaje anterior del menú para chat_id=%s.",
                chat_id,
            )
            remaining_message_ids.add(message_id)
    if remaining_message_ids:
        MENU_MESSAGE_IDS[chat_id] = remaining_message_ids


def track_menu_message(chat_id: int, result: Any) -> int:
    message_id = result.get("message_id") if isinstance(result, dict) else None
    if not isinstance(message_id, int):
        raise TelegramAPIError("Telegram no devolvió el message_id del menú.")
    MENU_MESSAGE_IDS.setdefault(chat_id, set()).add(message_id)
    return message_id


async def send_callback_response(
    client: httpx.AsyncClient,
    callback_query: dict[str, Any],
) -> None:
    callback_id = callback_query.get("id")
    data = callback_query.get("data")
    message = callback_query.get("message")
    if (
        not isinstance(callback_id, str)
        or not isinstance(data, str)
        or not isinstance(message, dict)
    ):
        return

    chat = message.get("chat")
    chat_id = chat.get("id") if isinstance(chat, dict) else None
    if not isinstance(chat_id, int) or chat.get("type") != "private":
        return

    await telegram_call(
        client,
        "answerCallbackQuery",
        {"callback_query_id": callback_id},
    )

    message_id = message.get("message_id")
    if not isinstance(message_id, int):
        return

    if data == "back_to_menu":
        await clear_menu_messages(client, chat_id, message_id)
        await send_start_menu(client, chat_id)
        return

    if data == "how_it_works":
        text = HOW_IT_WORKS_TEXT
    elif data == "free_trial":
        text = FREE_TRIAL_TEXT
    else:
        return

    await clear_menu_messages(client, chat_id, message_id)

    result = await telegram_call(
        client,
        "sendMessage",
        {
            "chat_id": chat_id,
            "text": text,
            "reply_markup": DETAIL_KEYBOARD,
        },
    )
    track_menu_message(chat_id, result)


async def process_update(
    client: httpx.AsyncClient,
    update: dict[str, Any],
) -> None:
    message = update.get("message")
    if isinstance(message, dict):
        chat = message.get("chat")
        text = message.get("text")
        chat_id = chat.get("id") if isinstance(chat, dict) else None
        chat_type = chat.get("type") if isinstance(chat, dict) else None
        if (
            isinstance(chat_id, int)
            and chat_type == "private"
            and isinstance(text, str)
            and is_start_command(text)
        ):
            if AFFILIATES_ENABLED:
                sender = message.get("from")
                sender_id = sender.get("id") if isinstance(sender, dict) else None
                update_id = update.get("update_id")
                if not isinstance(update_id, int) or sender_id != chat_id or chat_id <= 0:
                    raise AffiliateAPIError("No se pudo verificar el remitente o la actualización de /start.")
                await record_affiliate_start(client, update_id, chat_id, text)
            await send_start_menu(client, chat_id)
        return

    callback_query = update.get("callback_query")
    if isinstance(callback_query, dict):
        await send_callback_response(client, callback_query)


async def run() -> None:
    timeout = httpx.Timeout(35.0, connect=10.0)
    async with httpx.AsyncClient(timeout=timeout) as client:
        webhook = await telegram_call(client, "getWebhookInfo", {})
        if webhook and webhook.get("url"):
            raise RuntimeError(
                "Este bot tiene un webhook activo. Confirma su servicio actual "
                "antes de cambiarlo a polling en Railway."
            )

        offset: int | None = None
        logger.info("Worker listo; esperando /start y botones del menú.")

        while True:
            payload: dict[str, Any] = {
                "timeout": POLL_SECONDS,
                "allowed_updates": ["message", "callback_query"],
            }
            if offset is not None:
                payload["offset"] = offset

            try:
                updates = await telegram_call(client, "getUpdates", payload)
                for update in updates or []:
                    update_id = update.get("update_id")
                    if not AFFILIATES_ENABLED and isinstance(update_id, int):
                        offset = update_id + 1
                    try:
                        await process_update(client, update)
                    except (httpx.HTTPError, TelegramAPIError, AffiliateAPIError):
                        logger.exception(
                            "No se pudo procesar la actualización update_id=%s.",
                            update_id,
                        )
                        if AFFILIATES_ENABLED:
                            await asyncio.sleep(POLL_RETRY_SECONDS)
                            break
                    if AFFILIATES_ENABLED and isinstance(update_id, int):
                        offset = update_id + 1
            except (httpx.HTTPError, TelegramAPIError):
                logger.exception("Error consultando Telegram; se reintentará.")
                await asyncio.sleep(POLL_RETRY_SECONDS)


if __name__ == "__main__":
    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        logger.info("Bot detenido.")
