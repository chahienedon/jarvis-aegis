import time
import json
import random
import logging
import re
from typing import Optional, Dict, List, Any, Callable
from curl_cffi import requests
from dataclasses import dataclass, field
from urllib.parse import urljoin, urlparse

# إعداد تسجيل الأحداث
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("WebAPIClient")

@dataclass
class WebAPIConfig:
    """إعدادات للتعامل مع واجهة برمجية لموقع ويب معين"""
    
    # معلومات أساسية
    name: str
    base_url: str
    
    # معلومات المصادقة
    auth_type: str = "cookie"  # cookie, bearer, api_key, custom
    auth_value: Optional[str] = None
    auth_header: str = "Authorization"
    
    # إعدادات الطلب
    method: str = "POST"
    endpoint: str = "/api/chat"
    headers: Dict[str, str] = field(default_factory=dict)
    
    # إعدادات الاستجابة
    response_type: str = "json"  # json, sse, text
    response_format: Optional[str] = None  # jsonpath للوصول للمحتوى
    
    # إعدادات payload
    message_field: str = "message"
    conversation_id_field: Optional[str] = "conversation_id"
    
    # إعدادات محاكاة المتصفح
    impersonate: str = "chrome120"
    
    # إعدادات خاصة بالموقع
    site_specific: Dict[str, Any] = field(default_factory=dict)

class SessionManager:
    """مدير الجلسات للتعامل مع جلسات متعددة وتدويرها"""
    
    def __init__(self, max_sessions: int = 3):
        self.sessions = []
        self.current_session_index = 0
        self.max_sessions = max_sessions
        self.session_health = {}  # لتتبع صحة كل جلسة
        
    def create_session(self, impersonate: str = "chrome120") -> requests.Session:
        """إنشاء جلسة جديدة مع محاكاة المتصفح المحدد"""
        session = requests.Session(impersonate=impersonate)
        session.timeout = 30
        return session
    
    def initialize_sessions(self, impersonate: str = "chrome120"):
        """تهيئة جميع الجلسات"""
        for i in range(self.max_sessions):
            session = self.create_session(impersonate)
            self.sessions.append(session)
            self.session_health[i] = {"last_used": time.time(), "failures": 0}
    
    def get_next_session(self) -> requests.Session:
        """الحصول على الجلسة التالية المتاحة"""
        if not self.sessions:
            self.initialize_sessions()
        
        # إذا كانت الجلسة الحالية بها فشلات كثيرة، انتقل للتالية
        if self.session_health[self.current_session_index]["failures"] > 3:
            self.current_session_index = (self.current_session_index + 1) % len(self.sessions)
            self.session_health[self.current_session_index]["failures"] = 0
        
        session = self.sessions[self.current_session_index]
        self.session_health[self.current_session_index]["last_used"] = time.time()
        
        return session
    
    def report_failure(self, session_index: int):
        """الإبلاغ عن فشل في جلسة معينة"""
        if session_index in self.session_health:
            self.session_health[session_index]["failures"] += 1
    
    def rotate_session(self):
        """تدوير الجلسة الحالية"""
        self.current_session_index = (self.current_session_index + 1) % len(self.sessions)
        logger.info(f"تم التدوير إلى الجلسة {self.current_session_index}")

@dataclass
class ChatMessage:
    role: str
    content: str
    timestamp: float = time.time()

class WebAPIClient:
    """عميل للتواصل مع واجهات برمجية لمواقع الويب المختلفة"""
    
    def __init__(self, config: WebAPIConfig):
        self.config = config
        self.session_manager = SessionManager(max_sessions=3)
        self.session_manager.initialize_sessions(config.impersonate)
        
        # إعداد Headers أساسية
        self.base_headers = {
            "Accept": "*/*",
            "Accept-Language": "en-US,en;q=0.9",
            "Cache-Control": "no-cache",
            "Content-Type": "application/json",
            "Origin": self.config.base_url,
            "Pragma": "no-cache",
            "Referer": self.config.base_url,
            "Sec-Ch-Ua": '"Not_A Brand";v="8", "Chromium";v="120", "Google Chrome";v="120"',
            "Sec-Ch-Ua-Mobile": "?0",
            "Sec-Ch-Ua-Platform": '"Windows"',
            "Sec-Fetch-Dest": "empty",
            "Sec-Fetch-Mode": "cors",
            "Sec-Fetch-Site": "same-origin",
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
        }
        
        # دمج Headers المخصصة
        self.base_headers.update(self.config.headers)
        
        # إضافة معلومات المصادقة
        self._setup_authentication()
        
        self.conversation_history: List[ChatMessage] = []
        self.current_conversation_id = None
        
        # معالجات خاصة بالاستجابة
        self.response_processors = {
            "json": self._process_json_response,
            "sse": self._process_sse_response,
            "text": self._process_text_response
        }
        
    def _setup_authentication(self):
        """إعداد المصادقة حسب النوع المحدد في الإعدادات"""
        if self.config.auth_type == "cookie" and self.config.auth_value:
            self.base_headers["Cookie"] = self.config.auth_value
        elif self.config.auth_type == "bearer" and self.config.auth_value:
            self.base_headers[self.config.auth_header] = f"Bearer {self.config.auth_value}"
        elif self.config.auth_type == "api_key" and self.config.auth_value:
            self.base_headers[self.config.auth_header] = self.config.auth_value
        elif self.config.auth_type == "custom" and self.config.auth_value:
            # للمصادقة المخصصة، نستخدم القيمة كما هي
            self.base_headers[self.config.auth_header] = self.config.auth_value
    
    def _prepare_payload(self, message: str, conversation_id: str = None) -> Dict[str, Any]:
        """إعداد payload للطلب"""
        timestamp = int(time.time() * 1000)
        
        # payload أساسي
        payload = {
            self.config.message_field: message
        }
        
        # إضافة معرف المحادثة إذا كان مطلوبًا
        if conversation_id and self.config.conversation_id_field:
            payload[self.config.conversation_id_field] = conversation_id
        
        # إضافة حقول خاصة بالموقع
        for key, value in self.config.site_specific.items():
            if callable(value):
                # إذا كانت القيمة دالة، استدعها مع تمرير الرسالة ومعرف المحادثة
                payload[key] = value(message, conversation_id)
            else:
                payload[key] = value
        
        return payload
    
    def _process_json_response(self, response_text: str) -> str:
        """معالجة استجابة JSON"""
        try:
            data = json.loads(response_text)
            
            # إذا كان هناك تنسيق محدد للاستجابة
            if self.config.response_format:
                # استخدام تنسيق بسيط للوصول للبيانات المتداخلة
                keys = self.config.response_format.split('.')
                value = data
                for key in keys:
                    if key in value:
                        value = value[key]
                    else:
                        return ""
                
                return str(value)
            
            # محاولة استخراج المحتوى من حقول شائعة
            for field in ["content", "message", "response", "text", "answer"]:
                if field in data:
                    return str(data[field])
            
            # إذا لم يتم العثور على حقل معروف، إرجاع النص الكامل
            return response_text
            
        except json.JSONDecodeError:
            return response_text
    
    def _process_sse_response(self, response_text: str) -> str:
        """معالجة استجابة SSE (Server-Sent Events)"""
        full_response = ""
        
        for line in response_text.split('\n'):
            if line.startswith('data: '):
                try:
                    data = json.loads(line[6:])
                    
                    # استخراج المحتوى من حقول شائعة
                    for field in ["content", "message", "response", "text", "answer"]:
                        if field in data:
                            if isinstance(data[field], list) and len(data[field]) > 0:
                                full_response += data[field][0]
                            else:
                                full_response += str(data[field])
                    
                    # التحقق من انتهاء الاستجابة
                    if 'done' in data and data['done']:
                        break
                except json.JSONDecodeError:
                    continue
        
        return full_response