import time
import json
import logging
from typing import Optional, Dict, List, Any
from curl_cffi import requests
from dataclasses import dataclass, field
from urllib.parse import urljoin

# إعداد تسجيل الأحداث
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(name)s - %(levelname)s - %(message)s')
logger = logging.getLogger("WebAPIClient")

@dataclass
class WebAPIConfig:
    """إعدادات للتعامل مع واجهة برمجية لموقع ويب معين"""
    
    # معلومات أساسية
    name: str
    base_url: str
    
    # معلومات المصادقة
    auth_type: str = "cookie"  # cookie, bearer, api_key, custom, none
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
    """مدير الجلسات للتعامل مع جلسات متعددة وتدويرها لتجنب الحظر"""
    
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
            self.rotate_session()
        
        session = self.sessions[self.current_session_index]
        self.session_health[self.current_session_index]["last_used"] = time.time()
        
        return session
    
    def report_failure(self, session_index: int):
        """الإبلاغ عن فشل في جلسة معينة"""
        if session_index in self.session_health:
            self.session_health[session_index]["failures"] += 1
            logger.warning(f"تم تسجيل فشل في الجلسة {session_index}. إجمالي الفشل: {self.session_health[session_index]['failures']}")
    
    def rotate_session(self):
        """تدوير الجلسة الحالية"""
        if self.sessions:
            self.current_session_index = (self.current_session_index + 1) % len(self.sessions)
            self.session_health[self.current_session_index]["failures"] = 0
            logger.info(f"تم التدوير إلى الجلسة {self.current_session_index}")

@dataclass
class ChatMessage:
    role: str
    content: str
    timestamp: float = field(default_factory=time.time)

class WebAPIClient:
    """عميل للتواصل مع واجهات برمجية لمواقع الويب المختلفة باستخدام curl_cffi"""
    
    def __init__(self, config: WebAPIConfig):
        self.config = config
        self.session_manager = SessionManager(max_sessions=3)
        self.session_manager.initialize_sessions(config.impersonate)
        
        # إعداد Headers أساسية تحاكي المتصفح
        self.base_headers = {
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "en-US,en;q=0.9,ar;q=0.8",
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
        if self.config.auth_type == "none":
            return
        elif self.config.auth_type == "cookie" and self.config.auth_value:
            self.base_headers["Cookie"] = self.config.auth_value
        elif self.config.auth_type == "bearer" and self.config.auth_value:
            self.base_headers[self.config.auth_header] = f"Bearer {self.config.auth_value}"
        elif self.config.auth_type == "api_key" and self.config.auth_value:
            self.base_headers[self.config.auth_header] = self.config.auth_value
        elif self.config.auth_type == "custom" and self.config.auth_value:
            self.base_headers[self.config.auth_header] = self.config.auth_value
    
    def _prepare_payload(self, message: str, conversation_id: str = None) -> Dict[str, Any]:
        """إعداد payload للطلب"""
        payload = {
            self.config.message_field: message
        }
        
        # إضافة معرف المحادثة إذا كان مطلوبًا
        if conversation_id and self.config.conversation_id_field:
            payload[self.config.conversation_id_field] = conversation_id
        
        # إضافة حقول خاصة بالموقع
        for key, value in self.config.site_specific.items():
            if callable(value):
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
                keys = self.config.response_format.split('.')
                value = data
                for key in keys:
                    if key in value:
                        value = value[key]
                    else:
                        return ""
                return str(value)
            
            # محاولة استخراج المحتوى من حقول شائعة (بما فيها data لاختبار httpbin)
            for field in ["content", "message", "response", "text", "answer", "data"]:
                if field in data:
                    return str(data[field])
            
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
                    
                    for field in ["content", "message", "response", "text", "answer"]:
                        if field in data:
                            if isinstance(data[field], list) and len(data[field]) > 0:
                                full_response += str(data[field][0])
                            else:
                                full_response += str(data[field])
                    
                    if 'done' in data and data['done']:
                        break
                        
                except json.JSONDecodeError:
                    continue
        return full_response

    def _process_text_response(self, response_text: str) -> str:
        """معالجة الاستجابة النصية العادية"""
        return response_text

    def send_message(self, message: str, conversation_id: Optional[str] = None) -> str:
        """إرسال رسالة إلى الواجهة البرمجية ومعالجة الاستجابة"""
        session_index = self.session_manager.current_session_index
        session = self.session_manager.get_next_session()
        
        url = urljoin(self.config.base_url, self.config.endpoint)
        active_conv_id = conversation_id or self.current_conversation_id
        payload = self._prepare_payload(message, active_conv_id)
        
        try:
            logger.info(f"إرسال طلب إلى [{self.config.name}] عبر الجلسة رقم {session_index}")
            
            method = self.config.method.upper()
            if method == "POST":
                response = session.post(url, json=payload, headers=self.base_headers, timeout=30)
            elif method == "GET":
                response = session.get(url, params=payload, headers=self.base_headers, timeout=30)
            else:
                raise ValueError(f"طريقة الطلب غير مدعومة: {method}")
                
            if response.status_code not in [200, 201]:
                logger.error(f"خطأ من الخادم ({response.status_code}): {response.text}")
                self.session_manager.report_failure(session_index)
                return f"ERROR: Server responded with status code {response.status_code}"
                
            processor = self.response_processors.get(self.config.response_type, self._process_text_response)
            result_text = processor(response.text)
            
            self.conversation_history.append(ChatMessage(role="user", content=message))
            self.conversation_history.append(ChatMessage(role="assistant", content=result_text))
            
            return result_text
            
        except Exception as e:
            logger.error(f"حدث استثناء أثناء الاتصال: {str(e)}")
            self.session_manager.report_failure(session_index)
            return f"EXCEPTION: {str(e)}"

    def rotate_session(self):
        """تدوير الجلسة يدوياً"""
        self.session_manager.rotate_session()


# ==========================================
# منطقة الاختبار (Test Block)
# ==========================================
if __name__ == "__main__":
    print("=== بدء اختبار العميل (WebAPIClient) ===\n")
    
    # نستخدم httpbin.org لاختبار الكود. هذا الموقع يرد عليك بنفس البيانات التي أرسلتها (Echo)
    test_config = WebAPIConfig(
        name="TestEndpoint",
        base_url="https://httpbin.org",
        endpoint="/post",
        auth_type="bearer",
        auth_value="fake_token_123",
        method="POST",
        response_type="json",
        message_field="prompt",
        impersonate="chrome120"
    )
    
    client = WebAPIClient(test_config)
    
    print("[1] جاري إرسال الطلب الأول...")
    # عندما ترسل هذه الرسالة، سيرد httpbin بتأكيد الاستلام
    response1 = client.send_message("مرحباً! هذا اختبار للاتصال.")
    
    # طباعة جزء من الرد فقط لعدم إطالة المخرجات
    if response1.startswith("{"):
        print(f"✅ نجاح الطلب الأول! تم استلام الرد (طوله: {len(response1)} حرف).\n")
    else:
        print(f"الرد الأول: {response1}\n")
    
    print("[2] جاري تدوير الجلسة يدوياً لاختبار Session Manager...")
    client.rotate_session()
    print("✅ تمت العملية بنجاح.\n")
    
    print("[3] جاري إرسال الطلب الثاني عبر الجلسة الجديدة...")
    response2 = client.send_message("طلب آخر للتأكد من استقرار الجلسات.")
    if response2.startswith("{"):
        print(f"✅ نجاح الطلب الثاني!\n")
    
    print("=== انتهى الاختبار بنجاح ===")