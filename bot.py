import asyncio
import logging
import os
from typing import Any
from urllib.parse import urlparse

import httpx


BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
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
    f"{APP_URL.rstrip('/')}/assets/cryptosniffer-icon.png",
).strip()

if not BOT_TOKEN:
    raise RuntimeError("Falta la variable TELEGRAM_BOT_TOKEN.")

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
    "Bienvenido a CryptoSniffer.\n"
    "Abre la Mini App o elige una opción:"
)
HOW_IT_WORKS_TEXT = (
    "Abre la Mini App, selecciona y configura una red disponible y pulsa "
    "“Sniff” para iniciar. La demo gratis permite usar BTC; los planes "
    "habilitan más redes."
)
PLANS_TEXT = (
    "Para ver las opciones de plan, abre la Mini App y toca una red bloqueada."
)

MENU_KEYBOARD: dict[str, Any] = {
    "inline_keyboard": [
        [{"text": "🚀 Abrir Mini App", "web_app": {"url": APP_URL}}],
        [{"text": "📢 Canal oficial", "url": CHANNEL_URL}],
        [
            {"text": "ℹ️ Cómo funciona", "callback_data": "how_it_works"},
            {"text": "💎 Ver planes", "callback_data": "plans"},
        ],
        [{"text": "🆓 Prueba gratis (BTC)", "web_app": {"url": APP_URL}}],
        [{"text": "📲 Soporte", "url": SUPPORT_URL}],
    ]
}

OPEN_APP_MENU_BUTTON: dict[str, Any] = {
    "type": "web_app",
    "text": "Open App",
    "web_app": {"url": APP_URL},
}


class TelegramAPIError(RuntimeError):
    pass


def is_start_command(text: str) -> bool:
    parts = text.strip().split(maxsplit=1)
    return bool(parts) and parts[0].split("@", 1)[0].lower() == "/start"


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

    await telegram_call(
        client,
        "sendPhoto",
        {
            "chat_id": chat_id,
            "photo": WELCOME_IMAGE_URL,
            "caption": START_CAPTION,
            "reply_markup": MENU_KEYBOARD,
        },
    )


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

    if data == "how_it_works":
        text = HOW_IT_WORKS_TEXT
    elif data == "plans":
        text = PLANS_TEXT
    else:
        return

    await telegram_call(
        client,
        "sendMessage",
        {
            "chat_id": chat_id,
            "text": text,
            "reply_markup": {
                "inline_keyboard": [
                    [{"text": "🚀 Abrir Mini App", "web_app": {"url": APP_URL}}]
                ]
            },
        },
    )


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
                    if isinstance(update_id, int):
                        offset = update_id + 1
                    try:
                        await process_update(client, update)
                    except (httpx.HTTPError, TelegramAPIError):
                        logger.exception(
                            "No se pudo procesar la actualización update_id=%s.",
                            update_id,
                        )
            except (httpx.HTTPError, TelegramAPIError):
                logger.exception("Error consultando Telegram; se reintentará.")
                await asyncio.sleep(POLL_RETRY_SECONDS)


if __name__ == "__main__":
    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        logger.info("Bot detenido.")
