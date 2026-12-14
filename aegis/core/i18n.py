"""Multi-Language Support — UI localization for Arabic, English, and Chinese.

Provides translation strings and RTL/LTR layout switching.
"""
import json
import logging
from pathlib import Path
from typing import Optional, Dict, Any

logger = logging.getLogger(__name__)

# Translation dictionaries
TRANSLATIONS = {
    "en": {
        "app_title": "Aegis Operator Console",
        "nav_console": "Console",
        "nav_agent": "Agent",
        "nav_sessions": "Sessions",
        "nav_tools": "Tools",
        "nav_projects": "Projects",
        "nav_monitor": "Monitor",
        "nav_daemon": "Daemon",
        "nav_advanced": "Advanced",
        "nav_settings": "Settings",
        "btn_run": "RUN",
        "btn_new": "NEW",
        "btn_save": "Save",
        "btn_cancel": "Cancel",
        "btn_delete": "Delete",
        "btn_refresh": "Refresh",
        "btn_approve": "Approve",
        "btn_reject": "Reject",
        "btn_execute": "Execute",
        "btn_start": "Start",
        "btn_stop": "Stop",
        "placeholder_ask": "Ask Aegis to do something...",
        "status_online": "ONLINE",
        "status_offline": "OFFLINE",
        "status_running": "RUNNING",
        "status_completed": "COMPLETED",
        "status_failed": "FAILED",
        "mode_multiagent": "Multi-Agent",
        "mode_reasoning": "Reasoning",
        "mode_websearch": "Web Search",
        "mode_image": "Image",
        "mode_project": "Project",
        "section_active_provider": "ACTIVE PROVIDER",
        "section_api_keys": "SAVED API KEYS",
        "section_provider_health": "PROVIDER HEALTH",
        "section_mcp_servers": "MCP SERVERS",
        "section_telegram_bot": "TELEGRAM BOT",
        "section_mission_mode": "MISSION MODE",
        "section_analytics": "ANALYTICS",
        "section_git": "GIT INTEGRATION",
        "section_voice": "VOICE INTERFACE",
        "section_sandbox": "CODE SANDBOX",
        "section_workflows": "WORKFLOWS",
        "section_marketplace": "PLUGIN MARKETPLACE",
        "hint_destructive": "Destructive commands are denied from the console — use the CLI for those.",
        "empty_tasks": "No tasks yet. Try:",
        "lang_name": "English",
        "lang_code": "en",
    },
    "ar": {
        "app_title": "Aegis - لوحة التحكم",
        "nav_console": "الconsole",
        "nav_agent": "الوكيل",
        "nav_sessions": "الجلسات",
        "nav_tools": "الأدوات",
        "nav_projects": "المشاريع",
        "nav_monitor": "المراقبة",
        "nav_daemon": "الدايمون",
        "nav_advanced": "متقدم",
        "nav_settings": "الإعدادات",
        "btn_run": "تنفيذ",
        "btn_new": "جديد",
        "btn_save": "حفظ",
        "btn_cancel": "إلغاء",
        "btn_delete": "حذف",
        "btn_refresh": "تحديث",
        "btn_approve": "موافقة",
        "btn_reject": "رفض",
        "btn_execute": "تنفيذ",
        "btn_start": "بدء",
        "btn_stop": "إيقاف",
        "placeholder_ask": "اطلب من Aegis تنفيذ مهمة...",
        "status_online": "متصل",
        "status_offline": "غير متصل",
        "status_running": "قيد التنفيذ",
        "status_completed": "مكتمل",
        "status_failed": "فشل",
        "mode_multiagent": "وكيل متعدد",
        "mode_reasoning": "تفكير عميق",
        "mode_websearch": "بحث الإنترنت",
        "mode_image": "صورة",
        "mode_project": "مشروع",
        "section_active_provider": "مقدم الخدمة النشط",
        "section_api_keys": "مفاتيح API المحفوظة",
        "section_provider_health": "صحة مقدم الخدمة",
        "section_mcp_servers": "خوادم MCP",
        "section_telegram_bot": "بوت تيليجرام",
        "section_mission_mode": "وضع المهمة",
        "section_analytics": "التحليلات",
        "section_git": "تكامل Git",
        "section_voice": "الواجهة الصوتية",
        "section_sandbox": "بيئة التنفيذ الآمنة",
        "section_workflows": "سير العمل",
        "section_marketplace": "سوق الإضافات",
        "hint_destructive": "الأمرار الدمار مرفوضة من الconsole — استخدم CLI لذلك.",
        "empty_tasks": "لا توجد مهام بعد. جرب:",
        "lang_name": "العربية",
        "lang_code": "ar",
    },
    "zh": {
        "app_title": "Aegis 操作台",
        "nav_console": "控制台",
        "nav_agent": "代理",
        "nav_sessions": "会话",
        "nav_tools": "工具",
        "nav_projects": "项目",
        "nav_monitor": "监控",
        "nav_daemon": "守护进程",
        "nav_advanced": "高级",
        "nav_settings": "设置",
        "btn_run": "运行",
        "btn_new": "新建",
        "btn_save": "保存",
        "btn_cancel": "取消",
        "btn_delete": "删除",
        "btn_refresh": "刷新",
        "btn_approve": "批准",
        "btn_reject": "拒绝",
        "btn_execute": "执行",
        "btn_start": "启动",
        "btn_stop": "停止",
        "placeholder_ask": "让 Aegis 执行任务...",
        "status_online": "在线",
        "status_offline": "离线",
        "status_running": "运行中",
        "status_completed": "已完成",
        "status_failed": "失败",
        "mode_multiagent": "多代理",
        "mode_reasoning": "深度推理",
        "mode_websearch": "网络搜索",
        "mode_image": "图片",
        "mode_project": "项目",
        "section_active_provider": "当前提供商",
        "section_api_keys": "已保存的 API 密钥",
        "section_provider_health": "提供商健康状态",
        "section_mcp_servers": "MCP 服务器",
        "section_telegram_bot": "Telegram 机器人",
        "section_mission_mode": "任务模式",
        "section_analytics": "分析",
        "section_git": "Git 集成",
        "section_voice": "语音界面",
        "section_sandbox": "代码沙箱",
        "section_workflows": "工作流",
        "section_marketplace": "插件市场",
        "hint_destructive": "控制台拒绝破坏性命令 — 请使用 CLI。",
        "empty_tasks": "暂无任务。试试：",
        "lang_name": "中文",
        "lang_code": "zh",
    },
}


class I18n:
    """Internationalization manager."""

    def __init__(self, base_dir: str | Path):
        self.base_dir = Path(base_dir)
        self._config_file = self.base_dir / "memory" / "i18n.json"
        self._current_lang = "en"
        self._load_config()

    def _load_config(self):
        if self._config_file.exists():
            try:
                data = json.loads(self._config_file.read_text(encoding="utf-8"))
                self._current_lang = data.get("language", "en")
            except Exception:
                pass

    def set_language(self, lang: str) -> bool:
        if lang not in TRANSLATIONS:
            return False
        self._current_lang = lang
        self._config_file.parent.mkdir(parents=True, exist_ok=True)
        self._config_file.write_text(json.dumps({"language": lang}, indent=2), encoding="utf-8")
        return True

    def t(self, key: str) -> str:
        """Translate a key."""
        lang_dict = TRANSLATIONS.get(self._current_lang, TRANSLATIONS["en"])
        return lang_dict.get(key, TRANSLATIONS["en"].get(key, key))

    def get_language(self) -> str:
        return self._current_lang

    def get_available_languages(self) -> list:
        return [
            {"code": code, "name": data["lang_name"]}
            for code, data in TRANSLATIONS.items()
        ]

    def is_rtl(self) -> bool:
        return self._current_lang == "ar"

    def get_ui_config(self) -> Dict[str, Any]:
        return {
            "language": self._current_lang,
            "rtl": self.is_rtl(),
            "translations": TRANSLATIONS.get(self._current_lang, {}),
        }
