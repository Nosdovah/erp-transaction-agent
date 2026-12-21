"""Unit tests untuk approval gates."""

import pytest
from decimal import Decimal
from datetime import datetime, timezone, timedelta

from src.config import reset_settings, get_settings
from src.gates.approval import (
    AmountGate,
    SKUGate,
    ReasonGate,
    FrequencyGate,
    TimeGate,
    evaluate_all_gates,
    requires_human_approval,
    get_max_severity,
    reset_tracker,
    get_frequency_tracker,
)
from src.models.transactions import (
    TransactionRequest,
    TransactionType,
    StockMutation,
    OrderOperation,
    Severity,
)


@pytest.fixture(autouse=True)
def reset_settings_and_tracker():
    """Reset settings dan tracker sebelum setiap test."""
    reset_settings()
    # Tracker tidak export di approval.py, gunakan internal
    from src.gates.approval import GATES, get_frequency_tracker
    try:
        get_frequency_tracker().user_request_count.clear()
    except Exception:
        pass
    get_settings()


class TestAmountGate:
    """Tests untuk AmountGate."""

    @pytest.mark.asyncio
    async def test_auto_approve_low_value(self):
        payload = StockMutation(
            sku_code="SKU-ELC-8849-B",
            warehouse_to="MAIN",
            quantity_delta=Decimal("10.00"),
            unit_cost=Decimal("50000"),
            reason_code="ADJU",
            reason_description="Low value adjustment",
        )
        request = TransactionRequest(
            transaction_type=TransactionType.STOCK_ADJUSTMENT,
            request_id="REQ-LOW-001",
            requested_by="user1",
            payload=payload,
        )

        gate = AmountGate()
        result = await gate.evaluate(request)

        assert result.passed is True
        assert result.severity == Severity.LOW
        assert "auto-approve" in result.reason.lower()

    @pytest.mark.asyncio
    async def test_medium_value_requires_approval(self):
        settings = get_settings()
        payload = StockMutation(
            sku_code="SKU-ELC-8849-B",
            warehouse_to="MAIN",
            quantity_delta=Decimal("200.00"),
            unit_cost=Decimal("75000"),
            reason_code="ADJU",
            reason_description="Medium value adjustment",
        )
        request = TransactionRequest(
            transaction_type=TransactionType.STOCK_ADJUSTMENT,
            request_id="REQ-MED-001",
            requested_by="user1",
            payload=payload,
        )

        gate = AmountGate()
        result = await gate.evaluate(request)

        assert result.passed is False
        assert result.severity == Severity.MEDIUM
        assert result.approver_role == "supervisor"

    @pytest.mark.asyncio
    async def test_high_value_requires_escalation(self):
        settings = get_settings()
        payload = StockMutation(
            sku_code="SKU-ELC-8849-B",
            warehouse_to="MAIN",
            quantity_delta=Decimal("200.00"),
            unit_cost=Decimal("500000"),
            reason_code="ADJU",
            reason_description="High value adjustment",
        )
        request = TransactionRequest(
            transaction_type=TransactionType.STOCK_ADJUSTMENT,
            request_id="REQ-HIGH-001",
            requested_by="user1",
            payload=payload,
        )

        gate = AmountGate()
        result = await gate.evaluate(request)

        assert result.passed is False
        assert result.severity == Severity.HIGH
        assert result.requires_escalation is True
        assert result.approver_role == "senior_manager"


class TestSKUGate:
    """Tests untuk SKUGate."""

    @pytest.mark.asyncio
    async def test_valid_sku_passes(self):
        payload = StockMutation(
            sku_code="SKU-ELC-8849-B",
            warehouse_to="MAIN",
            quantity_delta=Decimal("10.00"),
            reason_code="ADJU",
            reason_description="Valid SKU",
        )
        request = TransactionRequest(
            transaction_type=TransactionType.STOCK_ADJUSTMENT,
            request_id="REQ-SKU-001",
            requested_by="user1",
            payload=payload,
        )

        gate = SKUGate()
        result = await gate.evaluate(request)

        assert result.passed is True
        assert result.severity == Severity.LOW

    @pytest.mark.asyncio
    async def test_invalid_sku_rejected(self):
        payload = StockMutation(
            sku_code="SKU-000",  # Format tidak valid (bukan SKU-XXX-NNNN-X)
            warehouse_to="MAIN",
            quantity_delta=Decimal("10.00"),
            reason_code="ADJU",
            reason_description="Invalid SKU",
        )
        request = TransactionRequest(
            transaction_type=TransactionType.STOCK_ADJUSTMENT,
            request_id="REQ-SKU-002",
            requested_by="user1",
            payload=payload,
        )

        gate = SKUGate()
        result = await gate.evaluate(request)

        assert result.passed is False
        assert "tidak valid" in result.reason.lower()

    @pytest.mark.asyncio
    async def test_protected_sku_requires_compliance_approval(self):
        payload = StockMutation(
            sku_code="VIP-PROD-9999-Y",
            warehouse_to="MAIN",
            quantity_delta=Decimal("5.00"),
            reason_code="ADJU",
            reason_description="Protected SKU",
        )
        request = TransactionRequest(
            transaction_type=TransactionType.STOCK_ADJUSTMENT,
            request_id="REQ-SKU-003",
            requested_by="user1",
            payload=payload,
        )

        gate = SKUGate()
        result = await gate.evaluate(request)

        assert result.passed is False
        assert result.severity == Severity.HIGH
        assert result.requires_escalation is True
        assert result.approver_role == "compliance"


class TestReasonGate:
    """Tests untuk ReasonGate."""

    @pytest.mark.asyncio
    async def test_valid_reason_passes(self):
        payload = StockMutation(
            sku_code="SKU-ELC-8849-B",
            warehouse_to="MAIN",
            quantity_delta=Decimal("10.00"),
            reason_code="DAMA",
            reason_description="Barang rusak karena kecelakaan",
        )
        request = TransactionRequest(
            transaction_type=TransactionType.STOCK_ADJUSTMENT,
            request_id="REQ-REA-001",
            requested_by="user1",
            payload=payload,
        )

        gate = ReasonGate()
        result = await gate.evaluate(request)

        assert result.passed is True

    @pytest.mark.asyncio
    async def test_invalid_reason_code_rejected(self):
        payload = StockMutation(
            sku_code="SKU-ELC-8849-B",
            warehouse_to="MAIN",
            quantity_delta=Decimal("10.00"),
            reason_code="XXXXX",
            reason_description="Unknown reason",
        )
        request = TransactionRequest(
            transaction_type=TransactionType.STOCK_ADJUSTMENT,
            request_id="REQ-REA-002",
            requested_by="user1",
            payload=payload,
        )

        gate = ReasonGate()
        result = await gate.evaluate(request)

        assert result.passed is False
        assert "tidak valid" in result.reason.lower()

    @pytest.mark.asyncio
    async def test_short_description_rejected(self):
        payload = StockMutation(
            sku_code="SKU-ELC-8849-B",
            warehouse_to="MAIN",
            quantity_delta=Decimal("10.00"),
            reason_code="DAMA",
            reason_description="Rusak",  # Terlalu pendek
        )
        request = TransactionRequest(
            transaction_type=TransactionType.STOCK_ADJUSTMENT,
            request_id="REQ-REA-003",
            requested_by="user1",
            payload=payload,
        )

        gate = ReasonGate()
        result = await gate.evaluate(request)

        assert result.passed is False
        assert "terlalu pendek" in result.reason.lower()


class TestFrequencyGate:
    """Tests untuk FrequencyGate."""

    @pytest.mark.asyncio
    async def test_normal_frequency_passes(self):
        payload = StockMutation(
            sku_code="SKU-ELC-8849-B",
            warehouse_to="MAIN",
            quantity_delta=Decimal("10.00"),
            reason_code="ADJU",
            reason_description="Test",
        )
        request = TransactionRequest(
            transaction_type=TransactionType.STOCK_ADJUSTMENT,
            request_id="REQ-FREQ-001",
            requested_by="user1",
            payload=payload,
        )

        gate = FrequencyGate()
        result = await gate.evaluate(request)

        assert result.passed is True

    @pytest.mark.asyncio
    async def test_excessive_frequency_requires_escalation(self):
        settings = get_settings()
        payload = StockMutation(
            sku_code="SKU-ELC-8849-B",
            warehouse_to="MAIN",
            quantity_delta=Decimal("10.00"),
            reason_code="ADJU",
            reason_description="Test",
        )

        gate = FrequencyGate()

        # Simulasi request yang banyak dalam waktu singkat
        for i in range(35):
            request = TransactionRequest(
                transaction_type=TransactionType.STOCK_ADJUSTMENT,
                request_id=f"REQ-FREQ-{i:03d}",
                requested_by="user2",
                payload=payload,
            )
            result = await gate.evaluate(request)

        # Hasil terakhir harus escalation
        assert result.passed is False
        assert result.severity in [Severity.HIGH, Severity.CRITICAL]


class TestTimeGate:
    """Tests untuk TimeGate."""

    @pytest.mark.asyncio
    async def test_normal_hours_passes(self):
        setting = get_settings()
        weekday = datetime.now(timezone.utc).weekday()

        if weekday >= 5:
            pytest.skip("Skip weekend test")

        hour = 10  # Normal business hours

        payload = StockMutation(
            sku_code="SKU-ELC-8849-B",
            warehouse_to="MAIN",
            quantity_delta=Decimal("10.00"),
            unit_cost=Decimal("10000"),  # Low value
            reason_code="ADJU",
            reason_description="Test",
        )
        # Set effective date ke jam normal
        now = datetime.now(timezone.utc).replace(hour=hour, minute=0, second=0)
        payload.effective_date = now

        request = TransactionRequest(
            transaction_type=TransactionType.STOCK_ADJUSTMENT,
            request_id="REQ-TIME-001",
            requested_by="user1",
            payload=payload,
        )

        gate = TimeGate()
        result = await gate.evaluate(request)

        assert result.passed is True

    @pytest.mark.asyncio
    async def test_after_hours_high_value_escalation(self):
        payload = StockMutation(
            sku_code="SKU-ELC-8849-B",
            warehouse_to="MAIN",
            quantity_delta=Decimal("200.00"),
            unit_cost=Decimal("500000"),  # High value
            reason_code="ADJU",
            reason_description="After hours high value",
        )

        # Set effective date ke jam di luar business hours
        hour = 23
        now = datetime.now(timezone.utc).replace(hour=hour, minute=0, second=0)
        payload.effective_date = now

        request = TransactionRequest(
            transaction_type=TransactionType.STOCK_ADJUSTMENT,
            request_id="REQ-TIME-002",
            requested_by="user1",
            payload=payload,
        )

        gate = TimeGate()
        result = await gate.evaluate(request)

        assert result.passed is False
        assert result.requires_escalation is True


class TestGatePipeline:
    """Tests untuk gate pipeline functions."""

    @pytest.mark.asyncio
    async def test_all_gates_evaluated(self):
        payload = StockMutation(
            sku_code="SKU-ELC-8849-B",
            warehouse_to="MAIN",
            quantity_delta=Decimal("10.00"),
            unit_cost=Decimal("50000"),
            reason_code="DAMA",
            reason_description="Barang rusak di gudang main",
        )
        request = TransactionRequest(
            transaction_type=TransactionType.STOCK_ADJUSTMENT,
            request_id="REQ-PIPE-001",
            requested_by="user1",
            payload=payload,
        )

        results = await evaluate_all_gates(request)

        assert len(results) == 5  # Ada 5 gates

    @pytest.mark.asyncio
    async def test_requires_human_approval_calculation(self):
        payload = StockMutation(
            sku_code="SKU-ELC-8849-B",
            warehouse_to="MAIN",
            quantity_delta=Decimal("200.00"),
            unit_cost=Decimal("500000"),  # High value
            reason_code="DAMA",
            reason_description="Barang rusak",
        )
        request = TransactionRequest(
            transaction_type=TransactionType.STOCK_ADJUSTMENT,
            request_id="REQ-PIPE-002",
            requested_by="user1",
            payload=payload,
        )

        results = await evaluate_all_gates(request)
        requires_approval = requires_human_approval(results)

        assert requires_approval is True

    @pytest.mark.asyncio
    async def test_get_max_severity(self):
        payload = StockMutation(
            sku_code="SKU-ELC-8849-B",
            warehouse_to="MAIN",
            quantity_delta=Decimal("10.00"),
            unit_cost=Decimal("50000"),
            reason_code="DAMA",
            reason_description="Test severity",
        )
        request = TransactionRequest(
            transaction_type=TransactionType.STOCK_ADJUSTMENT,
            request_id="REQ-PIPE-003",
            requested_by="user1",
            payload=payload,
        )

        results = await evaluate_all_gates(request)
        max_severity = get_max_severity(results)

        assert max_severity in [Severity.LOW, Severity.MEDIUM, Severity.HIGH, Severity.CRITICAL]
