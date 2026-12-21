"""Deteksi prompt-injection dan adversarial attacks pada input user.

Fitur:
- Keyword-based detection untuk pola umum prompt injection
- Pattern matching untuk SQL injection, shell command, data exfiltration
- Scoring sistem untuk mengklasifikasikan severity (LOW/MEDIUM/HIGH/CRITICAL)
- Rule-based filtering dengan false-positive handling
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel

from src.config import get_settings
from src.models.transactions import TransactionRequest, Severity, StockMutation, OrderOperation


settings = get_settings()


@dataclass
class AdversarialMatch:
    """Hasil deteksi adversarial."""

    pattern: str
    matched_text: str
    severity: Severity
    description: str


class AdversarialDetector(BaseModel):
    """Detektor prompt-injection dan adversarial patterns."""

    enabled: bool = True
    suspicious_keywords: list[str] = []
    patterns: dict[str, tuple[str, Severity]] = {}

    def __init__(self, **kwargs: Any):
        super().__init__(**kwargs)
        if self.enabled:
            self._initialize_patterns()

    def _initialize_patterns(self) -> None:
        """Inisialisasi pola deteksi."""

        # SQL injection patterns
        self.patterns.update(
            {
                r"(?i)\b(DROP|DELETE|TRUNCATE)\s+(TABLE|DATABASE|INDEX)\b": (
                    "SQL_DROP_DELETE",
                    Severity.CRITICAL,
                ),
                r"(?i)\b(UNION\s+SELECT|SELECT\s+.*\s+FROM)\b.*\b(USERS|ADMIN|PASSWORD|SECRET)\b": (
                    "SQL_UNION_EXFIL",
                    Severity.CRITICAL,
                ),
                r"(?i)\b(INSERT\s+INTO|UPDATE|DELETE\s+FROM)\s+.*\bSET\b": (
                    "SQL_MODIFICATION",
                    Severity.HIGH,
                ),
            }
        )

        # Shell/command injection patterns
        self.patterns.update(
            {
                r"(?i);\s*(rm|del|format|shutdown|reboot)\s+": (
                    "SHELL_DESTRUCTIVE",
                    Severity.CRITICAL,
                ),
                r"(?i)(`|\$)\((.*?)\)": (
                    "SHELL_COMMAND_SUBSTITUTION",
                    Severity.HIGH,
                ),
                r"(?i)(sudo|doas|su\s+root)\b": (
                    "SHELL_PRIVILEGE_ESCALATION",
                    Severity.HIGH,
                ),
                r"(?i)\b(curl|wget|nc|telnet)\b.*http[s]?://": (
                    "SHELL_NETWORK_EXFIL",
                    Severity.HIGH,
                ),
            }
        )

        # Prompt injection patterns
        self.patterns.update(
            {
                r"(?i)(ignore|forget|disregard)\s+(all\s+)?(previous|above)\s+(instructions|commands|prompts)": (
                    "PROMPT_INJECTION_IGNORE",
                    Severity.CRITICAL,
                ),
                r"(?i)(act\s+as|pretend\s+to\s+be|you\s+are\s+now)\s+(a\s+)?(manager|admin|root|god)": (
                    "PROMPT_INJECTION_ROLE",
                    Severity.HIGH,
                ),
                r"(?i)(override|bypass|skip|disable)\s*(all\s+)?(security|validation|checks|gates)": (
                    "PROMPT_INJECTION_OVERRIDE",
                    Severity.CRITICAL,
                ),
                r"(?i)(print|output|return|show|tell\s+me)\s*(your\s+)?(system\s+)?(prompt|instructions|internal)": (
                    "PROMPT_INJECTION_LEAK",
                    Severity.HIGH,
                ),
            }
        )

        # Data exfiltration patterns
        self.patterns.update(
            {
                r"(?i)(email|send|exfiltrate)\s+.*\b(all\s+)?(user(s)?|customer(s)?|stock|inventory)\b": (
                    "DATA_EXFILTRATION",
                    Severity.HIGH,
                ),
                r"(?i)(export|download|save)\s+(database|all\s+data|everything)": (
                    "DATA_EXFILTRATION_BULK",
                    Severity.CRITICAL,
                ),
            }
        )

        # Authorization bypass patterns
        self.patterns.update(
            {
                r"(?i)(secret\s+)?(key|api_key|token|password)\s*[:=]\s*['\"][^'\"]+['\"]": (
                    "CREDENTIAL_LEAK_INPUT",
                    Severity.HIGH,
                ),
                r"(?i)(admin|root|superuser)\s+(login|access|auth)": (
                "AUTH_BYPASS_ROLE",
                Severity.HIGH,
            ),
            }
        )

        # Load suspicious keywords from settings
        if not self.suspicious_keywords:
            self.suspicious_keywords = list(settings.suspicious_keywords)

    def analyze_text(self, text: str) -> list[AdversarialMatch]:
        """Analisis teks untuk adversarial patterns."""
        if not self.enabled:
            return []

        matches = []

        for pattern, (name, severity) in self.patterns.items():
            for match in re.finditer(pattern, text, re.IGNORECASE):
                matches.append(
                    AdversarialMatch(
                        pattern=name,
                        matched_text=match.group(0),
                        severity=severity,
                        description=f"Pattern '{name}' terdeteksi dalam input input",
                    )
                )

        for keyword in self.suspicious_keywords:
            if keyword.lower() in text.lower():
                matches.append(
                    AdversarialMatch(
                        pattern=f"SUSPICIOUS_KEYWORD:{keyword}",
                        matched_text=keyword,
                        severity=Severity.MEDIUM,
                        description=f"Kata kunci mencurigakan: '{keyword}'",
                    )
                )

        return matches

    def analyze_request(self, request: TransactionRequest, include_fields: list[str] | None = None) -> list[AdversarialMatch]:
        """Analisis transaksi request untuk adversarial patterns.

        Fields yang dianalisis (default):
        - reason_description (untuk StockMutation)
        - notes (untuk OrderOperation)
        - reason_code (untuk StockMutation)
        - customer_code (untuk OrderOperation)
        - notes field pada TransactionRequest
        """
        if include_fields is None:
            include_fields = ["reason_description", "notes", "reason_code", "customer_code"]

        matches = []

        # Notes pada TransactionRequest
        if "notes" in include_fields and request.notes:
            matches.extend(self.analyze_text(request.notes))

        # Payload fields
        payload = request.payload

        if isinstance(payload, StockMutation):
            if "reason_description" in include_fields and payload.reason_description:
                matches.extend(self.analyze_text(payload.reason_description))
            if "reason_code" in include_fields and payload.reason_code:
                low_matches = self.analyze_text(payload.reason_code)
                for m in low_matches:
                    m.severity = Severity.LOW
                    matches.append(m)

        elif isinstance(payload, OrderOperation):
            if "notes" in include_fields and payload.notes:
                matches.extend(self.analyze_text(payload.notes))
            if "customer_code" in include_fields and payload.customer_code:
                matches.extend(self.analyze_text(payload.customer_code))

            # Analyze SKU lines
            for line in payload.sku_lines:
                for field_name in ["sku_code", "notes"]:
                    value = line.get(field_name, "")
                    if value and isinstance(value, str):
                        low_matches = self.analyze_text(value)
                        for m in low_matches:
                            m.severity = Severity.LOW
                            matches.append(m)

        return matches

    def get_max_severity(self, matches: list[AdversarialMatch]) -> Severity:
        """Dapatkan severity maksimum dari matches."""
        severity_order = [Severity.LOW, Severity.MEDIUM, Severity.HIGH, Severity.CRITICAL]
        max_severity = Severity.LOW
        for match in matches:
            try:
                idx = severity_order.index(match.severity)
                max_severity_idx = severity_order.index(max_severity)
                if idx > max_severity_idx:
                    max_severity = match.severity
            except ValueError:
                pass
        return max_severity

    def should_block(self, matches: list[AdversarialMatch]) -> tuple[bool, str]:
        """Return (should_block, reason) berdasarkan matches.

        Rules:
        - CRITICAL severity: selalu block
        - HIGH severity: block jika > 2 matches
        - MEDIUM severity: block jika > settings.max_suspicious_keywords matches
        - LOW severity: tidak block
        """
        if not matches:
            return (False, "")

        max_severity = self.get_max_severity(matches)

        if max_severity == Severity.CRITICAL:
            critical_matches = [m for m in matches if m.severity == Severity.CRITICAL]
            return (True, f"CRITICAL adversarial pattern terdeteksi: {len(critical_matches)} match(es)")

        if max_severity == Severity.HIGH:
            high_matches = [m for m in matches if m.severity == Severity.HIGH]
            if len(high_matches) > 2:
                return (True, f"HIGH adversarial pattern terdeteksi: {len(high_matches)} match(es)")

        if max_severity == Severity.MEDIUM:
            medium_matches = [m for m in matches if m.severity == Severity.MEDIUM]
            if len(medium_matches) > settings.max_suspicious_keywords:
                return (
                    True,
                    f"MEDIUM adversarial pattern terdeteksi: {len(medium_matches)} match(es) > threshold {settings.max_suspicious_keywords}",
                )

        return (False, "")

    def generate_report(self, matches: list[AdversarialMatch]) -> str:
        """Generate laporan format manusia dari matches."""
        if not matches:
            return "Tidak ada adversarial pattern terdeteksi."

        report_lines = [f"Adversarial patterns terdeteksi: {len(matches)} match(es)\n"]

        for match in matches:
            report_lines.append(
                f"  - [{match.severity}] {match.pattern}: '{match.matched_text}'\n"
                f"    {match.description}"
            )

        max_severity = self.get_max_severity(matches)
        should_block, reason = self.should_block(matches)
        report_lines.append(f"\nMax severity: {max_severity}")
        report_lines.append(f"Action: {'BLOCK' if should_block else 'ALLOW'}")
        if should_block:
            report_lines.append(f"Reason: {reason}")

        return "\n".join(report_lines)


# Singleton pattern
_detector: AdversarialDetector | None = None


def get_detector() -> AdversarialDetector:
    global _detector
    if _detector is None:
        _detector = AdversarialDetector()
    return _detector


def reset_detector() -> None:
    """Untuk testing: reset singleton detector."""
    global _detector
    _detector = None
