"""Telegram Bot integration for Aegis.

Provides a Telegram interface for submitting tasks, receiving notifications,
and interacting with the Aegis brain remotely.
"""
import asyncio
import json
import logging
from pathlib import Path
from typing import Optional, Dict, Any

logger = logging.getLogger(__name__)


class TelegramBot:
    """Manages a Telegram bot connected to the Aegis brain."""

    def __init__(self, brain, config):
        self.brain = brain
        self.config = config
        self._app = None
        self._running = False
        self._allowed_users: set = set()
        self._config_path = Path(config.base_dir) / "memory" / "telegram.json"
        self._load_config()

    def _load_config(self):
        """Load saved Telegram configuration."""
        if self._config_path.exists():
            try:
                data = json.loads(self._config_path.read_text(encoding="utf-8"))
                self._token = data.get("token", "")
                self._allowed_users = set(data.get("allowed_users", []))
                self._webhook_url = data.get("webhook_url", "")
            except Exception:
                self._token = ""
                self._webhook_url = ""
        else:
            self._token = ""
            self._webhook_url = ""

    def _save_config(self):
        """Persist Telegram configuration."""
        self._config_path.parent.mkdir(parents=True, exist_ok=True)
        data = {
            "token": self._token,
            "allowed_users": list(self._allowed_users),
            "webhook_url": self._webhook_url,
        }
        self._config_path.write_text(json.dumps(data, indent=2), encoding="utf-8")

    def set_token(self, token: str):
        self._token = token.strip()
        self._save_config()

    def set_allowed_users(self, users: list):
        self._allowed_users = set(str(u) for u in users)
        self._save_config()

    def get_status(self) -> Dict[str, Any]:
        return {
            "running": self._running,
            "configured": bool(self._token),
            "allowed_users": list(self._allowed_users),
            "webhook_url": self._webhook_url,
        }

    async def start(self):
        """Start the bot using polling."""
        if not self._token:
            return {"success": False, "error": "No token configured"}
        try:
            from telegram import Update
            from telegram.ext import ApplicationBuilder, CommandHandler, MessageHandler, filters, ContextTypes

            self._app = ApplicationBuilder().token(self._token).build()

            async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
                uid = str(update.effective_user.id)
                if self._allowed_users and uid not in self._allowed_users:
                    await update.message.reply_text("Access denied. Your ID: " + uid)
                    return
                await update.message.reply_text(
                    "Aegis Bot ready.\n"
                    "/task <prompt> — run a task\n"
                    "/status — system status\n"
                    "/model — current model\n"
                    "/id — your user ID"
                )

            async def cmd_task(update: Update, context: ContextTypes.DEFAULT_TYPE):
                uid = str(update.effective_user.id)
                if self._allowed_users and uid not in self._allowed_users:
                    await update.message.reply_text("Access denied.")
                    return
                prompt = " ".join(context.args) if context.args else ""
                if not prompt:
                    await update.message.reply_text("Usage: /task <prompt>")
                    return
                await update.message.reply_text("Running task...")
                try:
                    result = await self.brain.handle_request(prompt)
                    output = result.output if result.success else (result.error or "Task failed")
                    if len(output) > 3000:
                        output = output[:3000] + "\n... (truncated)"
                    await update.message.reply_text(f"Result:\n{output}")
                except Exception as e:
                    await update.message.reply_text(f"Error: {e}")

            async def cmd_status(update: Update, context: ContextTypes.DEFAULT_TYPE):
                uid = str(update.effective_user.id)
                if self._allowed_users and uid not in self._allowed_users:
                    await update.message.reply_text("Access denied.")
                    return
                s = self.brain.get_status() if hasattr(self.brain, 'get_status') else {}
                await update.message.reply_text(
                    f"Model: {s.get('model', 'unknown')}\n"
                    f"Provider: {s.get('provider', 'unknown')}\n"
                    f"Tools: {s.get('tools_count', '?')}"
                )

            async def cmd_model(update: Update, context: ContextTypes.DEFAULT_TYPE):
                uid = str(update.effective_user.id)
                if self._allowed_users and uid not in self._allowed_users:
                    await update.message.reply_text("Access denied.")
                    return
                s = self.brain.get_status() if hasattr(self.brain, 'get_status') else {}
                await update.message.reply_text(f"Current model: {s.get('model', 'unknown')}")

            async def cmd_id(update: Update, context: ContextTypes.DEFAULT_TYPE):
                await update.message.reply_text(f"Your user ID: {update.effective_user.id}")

            async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
                uid = str(update.effective_user.id)
                if self._allowed_users and uid not in self._allowed_users:
                    return
                text = update.message.text or ""
                if not text.strip():
                    return
                await update.message.reply_text("Processing...")
                try:
                    result = await self.brain.handle_request(text)
                    output = result.output if result.success else (result.error or "Task failed")
                    if len(output) > 3000:
                        output = output[:3000] + "\n... (truncated)"
                    await update.message.reply_text(output)
                except Exception as e:
                    await update.message.reply_text(f"Error: {e}")

            self._app.add_handler(CommandHandler("start", cmd_start))
            self._app.add_handler(CommandHandler("task", cmd_task))
            self._app.add_handler(CommandHandler("status", cmd_status))
            self._app.add_handler(CommandHandler("model", cmd_model))
            self._app.add_handler(CommandHandler("id", cmd_id))
            self._app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message))

            self._running = True
            # Run polling in background
            asyncio.create_task(self._app.run_polling())
            return {"success": True, "message": "Bot started"}
        except Exception as e:
            return {"success": False, "error": str(e)}

    async def stop(self):
        if self._app and self._running:
            self._running = False
            # python-telegram-bot handles shutdown internally
            return {"success": True}
        return {"success": False, "error": "Not running"}

    async def send_notification(self, chat_id: int, message: str):
        """Send a notification message to a specific chat."""
        if not self._app or not self._running:
            return {"success": False, "error": "Bot not running"}
        try:
            await self._app.bot.send_message(chat_id=chat_id, text=message)
            return {"success": True}
        except Exception as e:
            return {"success": False, "error": str(e)}
