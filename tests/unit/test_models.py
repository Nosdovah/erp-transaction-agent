"""Unit tests untuk model transaksi Pydantic."""

import pytest
from decimal import Decimal
from datetime import datetime, timezone
from pydantic import ValidationError

from src.models.transactions import (
    StockMutation,
    OrderOperation,
    TransactionRequest,
    TransactionType,
    TransactionResponse,
    ApprovalGateResult,
    Severity,
    ApprovalStatus,
)


class TestStockMutation:
    """Tests untuk StockMutation model."""

    def test_valid_stock_adjustment(self):
        mutation = StockMutation(
            sku_code="SKU-ELC-8849-B",
            warehouse_to="MAIN",
            quantity_delta=Decimal("50.00"),
            unit_cost=Decimal("15000.00"),
            reason_code="ADJU",
            reason_description="Penyesuaian hasil opname",
        )
        assert mutation.sku_code == "SKU-ELC-8849-B"
        assert mutation.quantity_delta == Decimal("50.00")
        assert mutation.reason_code == "ADJU"

    def test_quantity_precision_validation(self):
        with pytest.raises(ValueError, match="2 desimal"):
            StockMutation(
                sku_code="SKU-ELC-8849-B",
                warehouse_to="MAIN",
                quantity_delta=Decimal("50.123"),
                reason_code="ADJU",
                reason_description="Invalid precision",
            )

    def test_transfer_requires_both_warehouses(self):
        with pytest.raises(ValueError, match="warehouse_from dan warehouse_to"):
            StockMutation(
                sku_code="SKU-ELC-8849-B",
                warehouse_from="WAREHOUSE-A",
                quantity_delta=Decimal("-10.00"),
                reason_code="TRAN",
                reason_description="Transfer tanpa tujuan",
            )

    def test_duplicate_warehouse_rejected(self):
        with pytest.raises(ValueError, match="tidak boleh sama"):
            StockMutation(
                sku_code="SKU-ELC-8849-B",
                warehouse_from="MAIN",
                warehouse_to="MAIN",
                quantity_delta=Decimal("50.00"),
                reason_code="TRAN",
                reason_description="Same warehouse",
            )

    def test_negative_quantityALLOWED(self):
        mutation = StockMutation(
            sku_code="SKU-ELC-8849-B",
            warehouse_to="MAIN",
            quantity_delta=Decimal("-25.00"),
            reason_code="DAMA",
            reason_description="Damage write-off",
        )
        assert mutation.quantity_delta == Decimal("-25.00")


class TestOrderOperation:
    """Tests untuk OrderOperation model."""

    def test_valid_order_create(self):
        order = OrderOperation(
            customer_code="CUST-00123",
            sku_lines=[
                {"sku_code": "SKU-ELC-8849-B", "quantity": 10, "unit_price": Decimal("50000")},
            ],
            payment_terms="NET30",
            shipping_method="JNE Regular",
        )
        assert order.customer_code == "CUST-00123"
        assert len(order.sku_lines) == 1

    def test_empty_lines_rejected(self):
        with pytest.raises(ValueError, match="least 1"):
            OrderOperation(
                customer_code="CUST-00123",
                sku_lines=[],
                payment_terms="NET30",
                shipping_method="JNE Regular",
            )

    def test_invalid_line_structure_rejected(self):
        with pytest.raises(ValueError, match="sku_code"):
            OrderOperation(
                customer_code="CUST-00123",
                sku_lines=[{"quantity": 10}],
                payment_terms="NET30",
                shipping_method="JNE Regular",
            )

    def test_negative_quantity_rejected(self):
        with pytest.raises(ValueError, match="harus > 0"):
            OrderOperation(
                customer_code="CUST-00123",
                sku_lines=[{"sku_code": "SKU-ELC-8849-B", "quantity": -5}],
                payment_terms="NET30",
                shipping_method="JNE Regular",
            )


class TestTransactionRequest:
    """Tests untuk TransactionRequest model."""

    def test_valid_stock_adjustment_request(self):
        payload = StockMutation(
            sku_code="SKU-ELC-8849-B",
            warehouse_to="MAIN",
            quantity_delta=Decimal("50.00"),
            reason_code="ADJU",
            reason_description="Test adjustment",
        )
        request = TransactionRequest(
            transaction_type=TransactionType.STOCK_ADJUSTMENT,
            request_id="REQ-TEST-001",
            requested_by="test_user",
            payload=payload,
        )
        assert request.transaction_type == TransactionType.STOCK_ADJUSTMENT
        assert isinstance(request.payload, StockMutation)

    def test_mismatch_type_payload_rejected(self):
        payload = StockMutation(
            sku_code="SKU-ELC-8849-B",
            warehouse_to="MAIN",
            quantity_delta=Decimal("50.00"),
            reason_code="ADJU",
            reason_description="Test",
        )
        with pytest.raises(ValueError, match="OrderOperation"):
            TransactionRequest(
                transaction_type=TransactionType.ORDER_CREATE,
                request_id="REQ-TEST-002",
                requested_by="test_user",
                payload=payload,
            )

    def test_request_id_min_length(self):
        payload = StockMutation(
            sku_code="SKU-ELC-8849-B",
            warehouse_to="MAIN",
            quantity_delta=Decimal("50.00"),
            reason_code="ADJU",
            reason_description="Test",
        )
        with pytest.raises(ValidationError):
            TransactionRequest(
                transaction_type=TransactionType.STOCK_ADJUSTMENT,
                request_id="SHORT",
                requested_by="test_user",
                payload=payload,
            )


class TestTransactionResponse:
    """Tests untuk TransactionResponse model."""

    def test_successful_response(self):
        response = TransactionResponse(
            request_id="REQ-001",
            transaction_id="TXN-123ABC",
            status="success",
            audit_items=[{"event": "stock_adjusted", "qty": 10}],
        )
        assert response.status == "success"
        assert response.transaction_id == "TXN-123ABC"

    def test_failure_response(self):
        response = TransactionResponse(
            request_id="REQ-TEST-002",
            status="failure",
            error_message="Insufficient stock",
        )
        assert response.status == "failure"
        assert response.error_message == "Insufficient stock"
        assert response.transaction_id is None


class TestApprovalGateResult:
    """Tests untuk ApprovalGateResult model."""

    def test_passed_gate(self):
        result = ApprovalGateResult(
            gate_name="test_gate",
            severity=Severity.LOW,
            passed=True,
            reason="All checks passed",
        )
        assert result.passed is True
        assert result.severity == Severity.LOW

    def test_failed_gate_with_escalation(self):
        result = ApprovalGateResult(
            gate_name="amount_gate",
            severity=Severity.HIGH,
            passed=False,
            reason="High value transaction",
            requires_escalation=True,
            approver_role="manager",
        )
        assert result.passed is False
        assert result.requires_escalation is True
        assert result.approver_role == "manager"
