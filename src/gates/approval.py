"""Approval gates untuk transaksi ERP bernilai tinggi.

Gates ini dievaluasi secara berurutan:
1. Amount Gate: Nilai transaksi vs ambang
2. SKU Gate: SKU valid dan bukan yang dilindungi
3. Frequency Gate: Deteksi anomali frekuensi
4. Reason Gate: Validasi kode dan deskripsi alasan
5. Time Gate: Pendeteksian anomali waktu
"""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

from pydantic import ValidationError

from src.config import get_settings
from src.models.transactions import (
    ApprovalGateResult,
    Severity,
    StockMutation,
    OrderOperation,
    TransactionRequest,
    TransactionType,
)


settings = get_settings()


@dataclass
class FrequencyTracker:
    """Pelacakan frekuensi transaksi per user per jam untuk deteksi anomali."""

    user_request_count: dict[str, dict[str, int]] = field(default_factory=lambda: defaultdict(lambda: defaultdict(int)))
    last_cleanup: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    def record_request(self, user_id: str, hour_key: str) -> None:
        self.user_request_count[user_id][hour_key] += 1

    def cleanup_old_entries(self, max_age_hours: int = 24) -> None:
        now = datetime.now(timezone.utc)
        if now - self.last_cleanup > timedelta(hours=1):
            cutoff = now - timedelta(hours=max_age_hours)
            cutoff_key = cutoff.strftime("%Y-%m-%d:%H")
            for user_key in list(self.user_request_count.keys()):
                for hour in list(self.user_request_count[user_key].keys()):
                    if hour < cutoff_key:
                        del self.user_request_count[user_key][hour]
            self.last_cleanup = now

    def get_recent_count(self, user_id: str, hours: int = 1) -> int:
        now = datetime.now(timezone.utc)
        total = 0
        for i in range(hours):
            hour_key = (now - timedelta(hours=i)).strftime("%Y-%m-%d:%H")
            total += self.user_request_count[user_id][hour_key]
        return total


_tracker: FrequencyTracker | None = None


def reset_tracker() -> None:
    """Untuk testing: reset singleton frequency tracker."""
    global _tracker
    _tracker = None


def get_frequency_tracker() -> FrequencyTracker:
    global _tracker
    if _tracker is None:
        _tracker = FrequencyTracker()
    return _tracker


class ApprovalGate:
    """Base class untuk approval gates."""

    name: str = "base_gate"
    description: str = ""

    async def evaluate(self, request: TransactionRequest) -> ApprovalGateResult:
        raise NotImplementedError


class AmountGate(ApprovalGate):
    """Gate 1: Validasi nilai transaksi vs ambang.

    Rules:
    - ≤ Rp 10jt: auto approve (LOW severity)
    - Rp 10jt - Rp 50jt: requires approval (MEDIUM severity)
    - Rp 50jt - Rp 500jt: requires senior approval (HIGH severity)
    - > Rp 500jt: requires director approval (CRITICAL severity)
    """

    name = "amount_gate"
    description = "Cek nilai transaksi vs ambang approval"

    async def evaluate(self, request: TransactionRequest) -> ApprovalGateResult:
        try:
            value = self._calculate_transaction_value(request)
        except Exception as e:
            return ApprovalGateResult(
                gate_name=self.name,
                severity=Severity.HIGH,
                passed=False,
                reason=f"Gagal menghitung nilai transaksi: {e}",
                requires_escalation=True,
            )

        value_idr = Decimal(str(value))

        if value_idr <= settings.auto_approve_threshold_idr:
            return ApprovalGateResult(
                gate_name=self.name,
                severity=Severity.LOW,
                passed=True,
                reason=f"Nilai Rp {value_idr:,.0f} ≤ auto-approve threshold",
                approver_role="system",
            )
        elif value_idr <= settings.high_value_threshold_idr:
            return ApprovalGateResult(
                gate_name=self.name,
                severity=Severity.MEDIUM,
                passed=False,
                reason=f"Nilai Rp {value_idr:,.0f} memerlukan approval supervisor",
                approver_role="supervisor",
            )
        elif value_idr <= settings.critical_threshold_idr:
            return ApprovalGateResult(
                gate_name=self.name,
                severity=Severity.HIGH,
                passed=False,
                reason=f"Nilai Rp {value_idr:,.0f} memerlukan approval senior manager",
                requires_escalation=True,
                approver_role="senior_manager",
            )
        else:
            return ApprovalGateResult(
                gate_name=self.name,
                severity=Severity.CRITICAL,
                passed=False,
                reason=f"Nilai Rp {value_idr:,.0f} memerlukan approval direktur",
                requires_escalation=True,
                approver_role="director",
            )

    def _calculate_transaction_value(self, request: TransactionRequest) -> Decimal:
        if isinstance(request.payload, StockMutation):
            qty = request.payload.quantity_delta
            unit_cost = request.payload.unit_cost or Decimal("0")
            return abs(qty * unit_cost)
        elif isinstance(request.payload, OrderOperation):
            total = Decimal("0")
            for line in request.payload.sku_lines:
                qty = Decimal(str(line.get("quantity", 0)))
                unit_price = Decimal(str(line.get("unit_price", 0)))
                total += qty * unit_price
            return total
        return Decimal("0")


class SKUGate(ApprovalGate):
    """Gate 2: Validasi SKU dan kode warehouse.

    Rules:
    - SKU harus terdaftar (simulasi: tidak kosong dan format valid)
    - Warehouse code harus valid (jika ada)
    - SKU "PROTECTED-*" memerlukan approval ekstra
    """

    name = "sku_gate"
    description = "Cek validitas SKU dan warehouse"

    protected_sku_prefixes = ["PROTECTED", "VIP", "RESTRICTED"]

    async def evaluate(self, request: TransactionRequest) -> ApprovalGateResult:
        if isinstance(request.payload, StockMutation):
            sku = request.payload.sku_code
            wh_from = request.payload.warehouse_from
            wh_to = request.payload.warehouse_to

            if not sku or len(sku) < 5:
                return ApprovalGateResult(
                    gate_name=self.name,
                    severity=Severity.MEDIUM,
                    passed=False,
                    reason="SKU tidak valid (kosong atau terlalu pendek)",
                )

            if not re.fullmatch(r"[A-Z0-9]+(?:-[A-Z0-9]+){2,}", sku):
                return ApprovalGateResult(
                    gate_name=self.name,
                    severity=Severity.MEDIUM,
                    passed=False,
                    reason="SKU tidak valid (format harus SKU-XXX-NNNN-X)",
                )

            for prefix in self.protected_sku_prefixes:
                if sku.startswith(prefix):
                    return ApprovalGateResult(
                        gate_name=self.name,
                        severity=Severity.HIGH,
                        passed=False,
                        reason=f"SKU dengan prefix {prefix} memerlukan approval ekstra",
                        requires_escalation=True,
                        approver_role="compliance",
                    )

            wh_codes = [c for c in [wh_from, wh_to] if c]
            for wh in wh_codes:
                if len(wh) < 3:
                    return ApprovalGateResult(
                        gate_name=self.name,
                        severity=Severity.LOW,
                        passed=False,
                        reason=f"Warehouse code '{wh}' tidak valid",
                    )
        elif isinstance(request.payload, OrderOperation):
            for i, line in enumerate(request.payload.sku_lines):
                sku = line.get("sku_code", "")
                if not sku or len(sku) < 5:
                    return ApprovalGateResult(
                        gate_name=self.name,
                        severity=Severity.MEDIUM,
                        passed=False,
                        reason=f"Baris {i}: SKU tidak valid",
                    )
                for prefix in self.protected_sku_prefixes:
                    if sku.startswith(prefix):
                        return ApprovalGateResult(
                            gate_name=self.name,
                            severity=Severity.HIGH,
                            passed=False,
                            reason=f"Baris {i}: SKU protected memerlukan approval ekstra",
                            requires_escalation=True,
                            approver_role="compliance",
                        )

        return ApprovalGateResult(
            gate_name=self.name,
            severity=Severity.LOW,
            passed=True,
            reason="SKU dan warehouse valid",
        )


class ReasonGate(ApprovalGate):
    """Gate 3: Validasi kode dan deskripsi alasan.

    Rules:
    - Reason code harus valid (predefined)    - Deskripsi tidak boleh kosong untuk high-value
    - Deskripsi harus minimal 10 karakter untuk mutations
    """

    name = "reason_gate"
    description = "Cek validitas kode alasan dan deskripsi"

    valid_reason_codes = {
        "DAMA": "Damage",
        "THEF": "Theft",
        "EXPI": "Expiration",
        "RECA": "Recall",
        "RETU": "Return",
        "ADJU": "Adjustment",
        "TRAN": "Transfer",
        "INIT": "Initial",
    }

    async def evaluate(self, request: TransactionRequest) -> ApprovalGateResult:
        if isinstance(request.payload, StockMutation):
            code = request.payload.reason_code
            desc = request.payload.reason_description

            if code not in self.valid_reason_codes:
                return ApprovalGateResult(
                    gate_name=self.name,
                    severity=Severity.MEDIUM,
                    passed=False,
                    reason=f"Kode alasan '{code}' tidak valid. Valid: {', '.join(self.valid_reason_codes.keys())}",
                )

            if len(desc) < 10:
                return ApprovalGateResult(
                    gate_name=self.name,
                    severity=Severity.LOW,
                    passed=False,
                    reason="Deskripsi alasan terlalu pendek (minimal 10 karakter)",
                )

        return ApprovalGateResult(
            gate_name=self.name,
            severity=Severity.LOW,
            passed=True,
            reason="Reason code dan deskripsi valid",
        )


class FrequencyGate(ApprovalGate):
    """Gate 4: Deteksi anomali frekuensi.

    Rules:
    - User tidak boleh mengirim > X request transaksi per jam
    - Anomali sudden spike dalam 1 jam akan memicu escalation
    """

    name = "frequency_gate"
    description = "Cek anomali frekuensi request per user"

    max_requests_per_hour = 20
    escalation_threshold = 30

    async def evaluate(self, request: TransactionRequest) -> ApprovalGateResult:
        if not settings.approval_enabled:
            return ApprovalGateResult(
                gate_name=self.name,
                severity=Severity.LOW,
                passed=True,
                reason="Approval gates dinonaktifkan",
            )

        tracker = get_frequency_tracker()
        tracker.cleanup_old_entries()

        user_id = request.requested_by
        hour_key = datetime.now(timezone.utc).strftime("%Y-%m-%d:%H")
        tracker.record_request(user_id, hour_key)

        recent_count = tracker.get_recent_count(user_id, hours=1)

        if recent_count > self.escalation_threshold:
            return ApprovalGateResult(
                gate_name=self.name,
                severity=Severity.CRITICAL,
                passed=False,
                reason=f"Spike anomali: user mengirim {recent_count} request dalam 1 jam (limit: {self.max_requests_per_hour})",
                requires_escalation=True,
                approver_role="director",
            )
        elif recent_count > self.max_requests_per_hour:
            return ApprovalGateResult(
                gate_name=self.name,
                severity=Severity.HIGH,
                passed=False,
                reason=f"Frekuensi tinggi: {recent_count} request dalam 1 jam (limit: {self.max_requests_per_hour})",
                requires_escalation=True,
                approver_role="manager",
            )

        return ApprovalGateResult(
            gate_name=self.name,
            severity=Severity.LOW,
            passed=True,
            reason=f"Frekuensi normal: {recent_count} request dalam 1 jam",
        )


class TimeGate(ApprovalGate):
    """Gate 5: Pendetecksian anomali waktu.

    Rules:
    - High-value di luar jam kerja (22:00-06:00) memerlukan escalation
    - Perubahan stok besar pada hari Minggu memerlukan approval
    """

    name = "time_gate"
    description = "Cek anomali waktu transaksi"

    async def evaluate(self, request: TransactionRequest) -> ApprovalGateResult:
        now = request.payload.effective_date or datetime.now(timezone.utc)
        hour = now.hour
        weekday = now.weekday()

        after_hours = hour >= 22 or hour < 6
        is_weekend = weekday >= 5

        need_escalation = False
        reason_parts = []

        if self._is_high_value(request):
            if after_hours:
                need_escalation = True
                reason_parts.append("Transaksi high-value di luar jam kerja")
            if is_weekend:
                need_escalation = True
                reason_parts.append("Transaksi high-value pada akhir pekan")

        if need_escalation:
            return ApprovalGateResult(
                gate_name=self.name,
                severity=Severity.HIGH,
                passed=False,
                reason="; ".join(reason_parts),
                requires_escalation=True,
                approver_role="manager",
            )

        return ApprovalGateResult(
            gate_name=self.name,
            severity=Severity.LOW,
            passed=True,
            reason="Waktu transaksi normal",
        )

    def _is_high_value(self, request: TransactionRequest) -> bool:
        try:
            if isinstance(request.payload, StockMutation):
                qty = request.payload.quantity_delta
                unit_cost = request.payload.unit_cost or Decimal("0")
                value = abs(qty * unit_cost)
                return value >= settings.high_value_threshold_idr
            elif isinstance(request.payload, OrderOperation):
                total = Decimal("0")
                for line in request.payload.sku_lines:
                    qty = Decimal(str(line.get("quantity", 0)))
                    unit_price = Decimal(str(line.get("unit_price", 0)))
                    total += qty * unit_price
                return total >= settings.high_value_threshold_idr
        except Exception:
            pass
        return False


# --------------------------------------------------------------------------- #
# Gate Pipeline
# --------------------------------------------------------------------------- #

GATES = [
    AmountGate(),
    SKUGate(),
    ReasonGate(),
    FrequencyGate(),
    TimeGate(),
]


async def evaluate_all_gates(request: TransactionRequest) -> list[ApprovalGateResult]:
    """Evalaui seluruh approval gates untuk request transaksi."""
    results = []
    for gate in GATES:
        result = await gate.evaluate(request)
        results.append(result)
    return results


def requires_human_approval(results: list[ApprovalGateResult]) -> bool:
    """Return True jika ada gate yang gagal dan memerlukan approval manusia."""
    for result in results:
        if result.passed is False and result.approver_role is not None:
            return True
    return False


def get_max_severity(results: list[ApprovalGateResult]) -> Severity:
    """Dapatkan severity maksimum dari seluruh gate results."""
    severity_order = [Severity.LOW, Severity.MEDIUM, Severity.HIGH, Severity.CRITICAL]
    max_severity = Severity.LOW
    for result in results:
        if result.passed is False:
            try:
                idx = severity_order.index(result.severity)
                max_severity_idx = severity_order.index(max_severity)
                if idx > max_severity_idx:
                    max_severity = result.severity
            except ValueError:
                pass
    return max_severity
