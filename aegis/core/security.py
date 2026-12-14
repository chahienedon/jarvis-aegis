"""Security Hardening — rate limiting, input sanitization, anomaly detection.

Provides security layers for the Aegis system.
"""
import re
import time
import hashlib
import logging
from pathlib import Path
from typing import Optional, Dict, Any, List, Set
from dataclasses import dataclass, field, asdict
from collections import defaultdict
from functools import wraps

logger = logging.getLogger(__name__)


@dataclass
class RateLimitEntry:
    endpoint: str = ""
    count: int = 0
    window_start: float = 0.0
    blocked: bool = False

    def to_dict(self) -> dict:
        return asdict(self)


class RateLimiter:
    """Token bucket rate limiter."""

    def __init__(self, max_requests: int = 60, window_seconds: int = 60):
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self._buckets: Dict[str, RateLimitEntry] = {}

    def check(self, key: str) -> bool:
        """Returns True if request is allowed."""
        now = time.time()
        bucket = self._buckets.get(key)
        if not bucket or (now - bucket.window_start) > self.window_seconds:
            self._buckets[key] = RateLimitEntry(
                endpoint=key, count=1, window_start=now
            )
            return True
        if bucket.count >= self.max_requests:
            bucket.blocked = True
            return False
        bucket.count += 1
        return True

    def get_remaining(self, key: str) -> int:
        bucket = self._buckets.get(key)
        if not bucket:
            return self.max_requests
        elapsed = time.time() - bucket.window_start
        if elapsed > self.window_seconds:
            return self.max_requests
        return max(0, self.max_requests - bucket.count)

    def get_status(self) -> Dict[str, Any]:
        return {
            "max_requests": self.max_requests,
            "window_seconds": self.window_seconds,
            "active_buckets": len(self._buckets),
        }


class InputSanitizer:
    """Sanitizes user input to prevent injection attacks."""

    DANGEROUS_PATTERNS = [
        (r'__import__', "Python import blocked"),
        (r'eval\s*\(', "eval() blocked"),
        (r'exec\s*\(', "exec() blocked"),
        (r'os\.system\s*\(', "os.system() blocked"),
        (r'subprocess\.', "subprocess blocked"),
        (r'__import__\s*\(', "__import__() blocked"),
        (r'rm\s+-rf', "recursive delete blocked"),
        (r'del\s+/', "root delete blocked"),
        (r'format\s*\(\s*[\"\'].*\{.*__class__', "format string attack blocked"),
    ]

    def __init__(self):
        self._compiled = [(re.compile(p), msg) for p, msg in self.DANGEROUS_PATTERNS]

    def sanitize(self, text: str) -> Dict[str, Any]:
        """Check text for dangerous patterns."""
        threats = []
        for pattern, msg in self._compiled:
            if pattern.search(text):
                threats.append(msg)
        return {
            "safe": len(threats) == 0,
            "threats": threats,
            "original_length": len(text),
        }

    def clean(self, text: str) -> str:
        """Remove potentially dangerous content."""
        result = text
        for pattern, _ in self._compiled:
            result = pattern.sub("", result)
        return result.strip()


class AnomalyDetector:
    """Detects anomalous behavior patterns."""

    def __init__(self):
        self._request_history: Dict[str, List[float]] = defaultdict(list)
        self._alert_threshold = 100
        self._alerts: List[Dict[str, Any]] = []

    def record_request(self, client_id: str, endpoint: str):
        key = f"{client_id}:{endpoint}"
        now = time.time()
        self._request_history[key].append(now)
        # Keep only last 5 minutes
        self._request_history[key] = [t for t in self._request_history[key] if now - t < 300]
        # Check for anomalies
        count = len(self._request_history[key])
        if count > self._alert_threshold:
            alert = {
                "type": "high_frequency",
                "client": client_id,
                "endpoint": endpoint,
                "count": count,
                "timestamp": now,
                "severity": "warning" if count < 200 else "critical",
            }
            self._alerts.append(alert)
            logger.warning(f"Anomaly detected: {client_id} hit {endpoint} {count} times in 5min")

    def get_alerts(self, limit: int = 20) -> List[Dict[str, Any]]:
        return list(reversed(self._alerts[-limit:]))

    def get_status(self) -> Dict[str, Any]:
        return {
            "tracked_keys": len(self._request_history),
            "total_alerts": len(self._alerts),
            "alert_threshold": self._alert_threshold,
        }


class SecurityManager:
    """Unified security manager combining all security components."""

    def __init__(self, base_dir: str | Path):
        self.base_dir = Path(base_dir)
        self.rate_limiter = RateLimiter()
        self.sanitizer = InputSanitizer()
        self.anomaly_detector = AnomalyDetector()
        self._blocked_ips: Set[str] = set()
        self._api_keys: Dict[str, str] = {}

    def check_rate_limit(self, client_ip: str) -> bool:
        return self.rate_limiter.check(client_ip)

    def sanitize_input(self, text: str) -> Dict[str, Any]:
        return self.sanitizer.sanitize(text)

    def record_request(self, client_ip: str, endpoint: str):
        self.anomaly_detector.record_request(client_ip, endpoint)

    def block_ip(self, ip: str):
        self._blocked_ips.add(ip)

    def unblock_ip(self, ip: str):
        self._blocked_ips.discard(ip)

    def is_blocked(self, ip: str) -> bool:
        return ip in self._blocked_ips

    def validate_api_key(self, key: str) -> bool:
        return key in self._api_keys

    def set_api_key(self, name: str, key: str):
        self._api_keys[name] = key

    def get_status(self) -> Dict[str, Any]:
        return {
            "rate_limiter": self.rate_limiter.get_status(),
            "anomaly_detector": self.anomaly_detector.get_status(),
            "blocked_ips": list(self._blocked_ips),
            "api_keys_count": len(self._api_keys),
        }
