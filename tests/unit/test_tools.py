"""Unit tests untuk ERP transaction tools."""

import pytest
from decimal import Decimal

from src.tools.erp_operations import (
    StockAdjustmentTool,
    StockTransferTool,
    StockWriteOffTool,
    OrderCreateTool,
    OrderCancelTool,
    get_mock_backend,
    MockERPBackend,
    get_tool_for_request,
    execute_transaction,
    _mock_backend,
)
from src.models.transactions import (
    TransactionRequest,
    TransactionType,
    StockMutation,
    OrderOperation,
)
from src.config import reset_settings


@pytest.fixture(autouse=True)
def reset_backend_after_test():
    """Reset mock backend sebelum setiap test."""
    global _mock_backend
    _mock_backend = None
    get_mock_backend()
    yield
    _mock_backend = None


class TestMockBackend:
    """Tests untuk MockERPBackend."""

    def test_backend_initialization(self):
        backend = get_mock_backend()

        assert hasattr(backend, "stock_levels")
        assert hasattr(backend, "orders")
        assert hasattr(backend, "transaction_history")

    def test_initial_sample_data(self):
        backend = get_mock_backend()

        assert backend.get_stock("SKU-ELC-8849-B", "MAIN") > 0
        assert backend.get_stock("SKU-PER-1234-A", "MAIN") > 0

    def test_stock_mutations(self):
        backend = get_mock_backend()
        initial = backend.get_stock("SKU-ELC-8849-B", "MAIN")

        backend.set_stock("SKU-ELC-8849-B", "MAIN", Decimal("100.00"))
        assert backend.get_stock("SKU-ELC-8849-B", "MAIN") == Decimal("100.00")


class TestStockAdjustmentTool:
    """Tests untuk StockAdjustmentTool."""

    @pytest.mark.asyncio
    async def test_successful_adjustment_increase(self):
        payload = StockMutation(
            sku_code="SKU-ELC-8849-B",
            warehouse_to="MAIN",
            quantity_delta=Decimal("50.00"),
            reason_code="ADJU",
            reason_description="Penambahan stok",
        )
        request = TransactionRequest(
            transaction_type=TransactionType.STOCK_ADJUSTMENT,
            request_id="REQ-TST-001",
            requested_by="user1",
            payload=payload,
        )

        backend = get_mock_backend()
        initial_stock = backend.get_stock("SKU-ELC-8849-B", "MAIN")

        tool = StockAdjustmentTool()
        response = await tool.execute(request)

        final_stock = backend.get_stock("SKU-ELC-8849-B", "MAIN")

        assert response.status == "success"
        assert response.transaction_id is not None
        assert final_stock == initial_stock + Decimal("50.00")
        assert len(response.audit_items) > 0

    @pytest.mark.asyncio
    async def test_successful_adjustment_decrease(self):
        payload = StockMutation(
            sku_code="SKU-ELC-8849-B",
            warehouse_to="MAIN",
            quantity_delta=Decimal("-25.00"),
            reason_code="DAMA",
            reason_description="Stok rusak",
        )
        request = TransactionRequest(
            transaction_type=TransactionType.STOCK_ADJUSTMENT,
            request_id="REQ-TST-002",
            requested_by="user1",
            payload=payload,
        )

        backend = get_mock_backend()
        initial_stock = backend.get_stock("SKU-ELC-8849-B", "MAIN")

        tool = StockAdjustmentTool()
        response = await tool.execute(request)

        final_stock = backend.get_stock("SKU-ELC-8849-B", "MAIN")

        assert response.status == "success"
        assert final_stock == initial_stock - Decimal("25.00")

    @pytest.mark.asyncio
    async def test_insufficient_stock_for_decrease(self):
        payload = StockMutation(
            sku_code="SKU-ELC-8849-B",
            warehouse_to="MAIN",
            quantity_delta=Decimal("-1000.00"),
            reason_code="DAMA",
            reason_description="Stok rusak banyak",
        )
        request = TransactionRequest(
            transaction_type=TransactionType.STOCK_ADJUSTMENT,
            request_id="REQ-TST-003",
            requested_by="user1",
            payload=payload,
        )

        tool = StockAdjustmentTool()
        response = await tool.execute(request)

        assert response.status == "failure"
        assert "tidak cukup" in response.error_message.lower()


class TestStockTransferTool:
    """Tests untuk StockTransferTool."""

    @pytest.mark.asyncio
    async def test_successful_transfer(self):
        payload = StockMutation(
            sku_code="SKU-ELC-8849-B",
            warehouse_from="WAREHOUSE-A",
            warehouse_to="MAIN",
            quantity_delta=Decimal("30.00"),
            reason_code="TRAN",
            reason_description="Transfer antar gudang",
        )
        request = TransactionRequest(
            transaction_type=TransactionType.STOCK_TRANSFER,
            request_id="REQ-TST-004",
            requested_by="user1",
            payload=payload,
        )

        backend = get_mock_backend()
        from_initial = backend.get_stock("SKU-ELC-8849-B", "WAREHOUSE-A")
        to_initial = backend.get_stock("SKU-ELC-8849-B", "MAIN")

        tool = StockTransferTool()
        response = await tool.execute(request)

        from_final = backend.get_stock("SKU-ELC-8849-B", "WAREHOUSE-A")
        to_final = backend.get_stock("SKU-ELC-8849-B", "MAIN")

        assert response.status == "success"
        assert from_final == from_initial - Decimal("30.00")
        assert to_final == to_initial + Decimal("30.00")

    @pytest.mark.asyncio
    async def test_transfer_requires_both_warehouses(self):
        payload = StockMutation(
            sku_code="SKU-ELC-8849-B",
            warehouse_from="WAREHOUSE-A",
            quantity_delta=Decimal("10.00"),
            reason_code="TRAN",
            reason_description="Transfer",
        )
        request = TransactionRequest(
            transaction_type=TransactionType.STOCK_TRANSFER,
            request_id="REQ-TST-005",
            requested_by="user1",
            payload=payload,
        )

        tool = StockTransferTool()
        response = await tool.execute(request)

        assert response.status == "failure"

    @pytest.mark.asyncio
    async def test_negative_quantity_rejected(self):
        payload = StockMutation(
            sku_code="SKU-ELC-8849-B",
            warehouse_from="WAREHOUSE-A",
            warehouse_to="MAIN",
            quantity_delta=Decimal("-10.00"),
            reason_code="TRAN",
            reason_description="Negatif to transfer",
        )
        request = TransactionRequest(
            transaction_type=TransactionType.STOCK_TRANSFER,
            request_id="REQ-TST-006",
            requested_by="user1",
            payload=payload,
        )

        tool = StockTransferTool()
        response = await tool.execute(request)

        assert response.status == "failure"


class TestStockWriteOffTool:
    """Tests untuk StockWriteOffTool."""

    @pytest.mark.asyncio
    async def test_successful_write_off(self):
        payload = StockMutation(
            sku_code="SKU-ELC-8849-B",
            warehouse_to="MAIN",
            quantity_delta=Decimal("-50.00"),
            unit_cost=Decimal("50000.00"),
            reason_code="EXPI",
            reason_description="Kedaluwarsa",
        )
        request = TransactionRequest(
            transaction_type=TransactionType.STOCK_WRITE_OFF,
            request_id="REQ-TST-007",
            requested_by="user1",
            payload=payload,
        )

        backend = get_mock_backend()
        initial_stock = backend.get_stock("SKU-ELC-8849-B", "MAIN")

        tool = StockWriteOffTool()
        response = await tool.execute(request)

        final_stock = backend.get_stock("SKU-ELC-8849-B", "MAIN")

        assert response.status == "success"
        assert final_stock == initial_stock - Decimal("50.00")
        assert any("value" in item for item in response.audit_items)

    @pytest.mark.asyncio
    async def test_insufficient_stock_for_write_off(self):
        payload = StockMutation(
            sku_code="SKU-ELC-8849-B",
            warehouse_to="MAIN",
            quantity_delta=Decimal("-500.00"),
            unit_cost=Decimal("50000.00"),
            reason_code="EXPI",
            reason_description="Kedaluwarsa banyak",
        )
        request = TransactionRequest(
            transaction_type=TransactionType.STOCK_WRITE_OFF,
            request_id="REQ-TST-008",
            requested_by="user1",
            payload=payload,
        )

        tool = StockWriteOffTool()
        response = await tool.execute(request)

        assert response.status == "failure"


class TestOrderCreateTool:
    """Tests untuk OrderCreateTool."""

    @pytest.mark.asyncio
    async def test_successful_order_create(self):
        payload = OrderOperation(
            order_id=None,
            customer_code="CUST-00123",
            sku_lines=[{"sku_code": "SKU-ELC-8849-B", "quantity": 5}],
            payment_terms="NET30",
            shipping_method="JNE Regular",
        )
        request = TransactionRequest(
            transaction_type=TransactionType.ORDER_CREATE,
            request_id="REQ-TST-009",
            requested_by="user1",
            payload=payload,
        )

        backend = get_mock_backend()
        initial_order_count = len(backend.orders)

        tool = OrderCreateTool()
        response = await tool.execute(request)

        final_order_count = len(backend.orders)

        assert response.status == "success"
        assert response.transaction_id is not None
        assert final_order_count == initial_order_count + 1


class TestOrderCancelTool:
    """Tests untuk OrderCancelTool."""

    @pytest.mark.asyncio
    async def test_successful_order_cancel(self):
        # First create an order
        create_payload = OrderOperation(
            order_id=None,
            customer_code="CUST-99999",
            sku_lines=[{"sku_code": "SKU-ELC-8849-B", "quantity": 10}],
            payment_terms="NET30",
            shipping_method="JNE Regular",
        )
        create_request = TransactionRequest(
            transaction_type=TransactionType.ORDER_CREATE,
            request_id="REQ-TST-CREATE",
            requested_by="user1",
            payload=create_payload,
        )

        create_tool = OrderCreateTool()
        create_response = await create_tool.execute(create_request)

        # Get the order_id
        order_id = None
        for item in create_response.audit_items:
            if "order_id" in item:
                order_id = item["order_id"]
                break

        assert order_id is not None

        # Now cancel the order
        cancel_payload = OrderOperation(
            order_id=order_id,
            customer_code="CUST-99999",
            sku_lines=[{"sku_code": "SKU-ELC-8849-B", "quantity": 10}],
            payment_terms="NET30",
            shipping_method="JNE Regular",
        )
        cancel_request = TransactionRequest(
            transaction_type=TransactionType.ORDER_CANCEL,
            request_id="REQ-TST-CANCEL",
            requested_by="user1",
            payload=cancel_payload,
        )

        cancel_tool = OrderCancelTool()
        cancel_response = await cancel_tool.execute(cancel_request)

        assert cancel_response.status == "success"

    @pytest.mark.asyncio
    async def test_cancel_nonexistent_order(self):
        payload = OrderOperation(
            order_id="ORD-NONEXISTENT",
            customer_code="CUST-00000",
            sku_lines=[{"sku_code": "SKU-ELC-8849-B", "quantity": 10}],
            payment_terms="NET30",
            shipping_method="JNE Regular",
        )
        request = TransactionRequest(
            transaction_type=TransactionType.ORDER_CANCEL,
            request_id="REQ-TST-010",
            requested_by="user1",
            payload=payload,
        )

        tool = OrderCancelTool()
        response = await tool.execute(request)

        assert response.status == "failure"
        assert "not found" in response.error_message.lower()


class TestToolRegistry:
    """Tests untuk tool registry dan helper functions."""

    def test_get_tool_for_stock_adjustment(self):
        request = TransactionRequest(
            transaction_type=TransactionType.STOCK_ADJUSTMENT,
            request_id="TEST",
            requested_by="user",
            payload=StockMutation(
                sku_code="SKU-001",
                warehouse_to="MAIN",
                quantity_delta=Decimal("10"),
                reason_code="DAMA",
                reason_description="Test",
            ),
        )

        tool = get_tool_for_request(request)

        assert isinstance(tool, StockAdjustmentTool)

    def test_get_tool_for_transfer(self):
        request = TransactionRequest(
            transaction_type=TransactionType.STOCK_TRANSFER,
            request_id="TEST",
            requested_by="user",
            payload=StockMutation(
                sku_code="SKU-001",
                warehouse_from="A",
                warehouse_to="B",
                quantity_delta=Decimal("10"),
                reason_code="TRAN",
                reason_description="Test",
            ),
        )

        tool = get_tool_for_request(request)

        assert isinstance(tool, StockTransferTool)

    def test_get_tool_for_order_create(self):
        request = TransactionRequest(
            transaction_type=TransactionType.ORDER_CREATE,
            request_id="TEST",
            requested_by="user",
            payload=OrderOperation(
                order_id=None,
                customer_code="CUST-001",
                sku_lines=[{"sku_code": "SKU-001", "quantity": 10}],
                payment_terms="NET30",
                shipping_method="JNE",
            ),
        )

        tool = get_tool_for_request(request)

        assert isinstance(tool, OrderCreateTool)

    def test_get_tool_for_unsupported_type_raises(self):
        request = TransactionRequest(
            transaction_type=TransactionType.ORDER_MODIFY,
            request_id="TEST",
            requested_by="user",
            payload=OrderOperation(
                order_id="ORD-001",
                customer_code="CUST-001",
                sku_lines=[{"sku_code": "SKU-001", "quantity": 10}],
                payment_terms="NET30",
                shipping_method="JNE",
            ),
        )

        with pytest.raises(ValueError, match="Tidak ada tool"):
            get_tool_for_request(request)
