"""ERP transaction tools - mock operations untuk stok dan pesanan.

Dalam production, layer ini akan berisi HTTP client ke backend ERP asli.
Untuk portfolio ini, diimplementasikan sebagai mock dengan state lokal.
"""

from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any
from uuid import uuid4

from pydantic import ValidationError

from src.config import get_settings
from src.models.transactions import (
    TransactionRequest,
    TransactionResponse,
    TransactionType,
    ApprovalStatus,
    StockMutation,
    OrderOperation,
)


logger = logging.getLogger(__name__)
settings = get_settings()


@dataclass
class MockERPBackend:
    """Backend ERP mock dengan state lokal untuk testing."""

    stock_levels: dict[tuple[str, str], Decimal] = field(default_factory=dict)
    orders: dict[str, dict[str, Any]] = field(default_factory=dict)
    transaction_history: list[dict[str, Any]] = field(default_factory=list)

    def get_stock(self, sku: str, warehouse: str = "MAIN") -> Decimal:
        return self.stock_levels.get((sku, warehouse), Decimal("0"))

    def set_stock(self, sku: str, warehouse: str, qty: Decimal) -> None:
        self.stock_levels[(sku, warehouse)] = qty

    def record_transaction(self, req: TransactionRequest, resp: TransactionResponse) -> None:
        entry = {
            "transaction_id": resp.transaction_id,
            "request": req.model_dump(mode="json"),
            "response": resp.model_dump(mode="json"),
            "timestamp": resp.executed_at.isoformat(),
        }
        self.transaction_history.append(entry)


_mock_backend: MockERPBackend | None = None


def get_mock_backend() -> MockERPBackend:
    global _mock_backend
    if _mock_backend is None:
        _mock_backend = MockERPBackend()
        _initialize_sample_data()
    return _mock_backend


def _initialize_sample_data() -> None:
    """Inisialisasi data sampel untuk testing."""
    backend = get_mock_backend()
    backend.set_stock("SKU-ELC-8849-B", "MAIN", Decimal("250.00"))
    backend.set_stock("SKU-PER-1234-A", "MAIN", Decimal("180.00"))
    backend.set_stock("SKU-ELC-8849-B", "WAREHOUSE-A", Decimal("100.00"))
    backend.set_stock("VIP-PROD-9999-Y", "MAIN", Decimal("50.00"))


class ERPTool:
    """Base tool untuk operasi ERP."""

    name: str = "base_tool"
    description: str = ""

    async def execute(self, request: TransactionRequest) -> TransactionResponse:
        raise NotImplementedError


class StockAdjustmentTool(ERPTool):
    """Tool untuk penyesuaian stok."""

    name = "stock_adjustment"
    description = "Melakukan penyesuaian stok (+/-) di warehouse"

    async def execute(self, request: TransactionRequest) -> TransactionResponse:
        backend = get_mock_backend()

        if not isinstance(request.payload, StockMutation):
            return TransactionResponse(
                request_id=request.request_id,
                status="failure",
                error_message="Payload harus StockMutation",
            )

        payload = request.payload
        sku = payload.sku_code
        warehouse = payload.warehouse_to or "MAIN"
        delta = payload.quantity_delta

        current_stock = backend.get_stock(sku, warehouse)
        new_stock = current_stock + delta

        if new_stock < 0:
            return TransactionResponse(
                request_id=request.request_id,
                status="failure",
                error_message=f"Stock tidak cukup: {current_stock} - {abs(delta)} = {new_stock}",
            )

        backend.set_stock(sku, warehouse, new_stock)

        transaction_id = f"TXN-{uuid4().hex[:12].upper()}"

        audit_items = [
            {
                "event": "stock_adjusted",
                "sku": sku,
                "warehouse": warehouse,
                "previous": str(current_stock),
                "delta": str(delta),
                "new": str(new_stock),
                "reason": payload.reason_code,
            },
        ]

        resp = TransactionResponse(
            request_id=request.request_id,
            transaction_id=transaction_id,
            status="success",
            audit_items=audit_items,
        )

        backend.record_transaction(request, resp)
        logger.info(f"Stock adjusted: {sku} {warehouse} {delta} -> {new_stock}")

        return resp


class StockTransferTool(ERPTool):
    """Tool untuk transfer stok antar warehouse."""

    name = "stock_transfer"
    description = "Transfer stok dari warehouse asal ke tujuan"

    async def execute(self, request: TransactionRequest) -> TransactionResponse:
        backend = get_mock_backend()

        if not isinstance(request.payload, StockMutation):
            return TransactionResponse(
                request_id=request.request_id,
                status="failure",
                error_message="Payload harus StockMutation",
            )

        payload = request.payload
        qty = payload.quantity_delta
        sku = payload.sku_code
        wh_from = payload.warehouse_from
        wh_to = payload.warehouse_to

        if not wh_from or not wh_to:
            return TransactionResponse(
                request_id=request.request_id,
                status="failure",
                error_message="Transfer memerlukan warehouse_from dan warehouse_to",
            )

        if qty <= 0:
            return TransactionResponse(
                request_id=request.request_id,
                status="failure",
                error_message="Transfer quantity harus positif",
            )

        stock_from = backend.get_stock(sku, wh_from)
        stock_to = backend.get_stock(sku, wh_to)

        if stock_from < qty:
            return TransactionResponse(
                request_id=request.request_id,
                status="failure",
                error_message=f"Stock tidak cukup di {wh_from}: {stock_from} < {qty}",
            )

        backend.set_stock(sku, wh_from, stock_from - qty)
        backend.set_stock(sku, wh_to, stock_to + qty)

        transaction_id = f"TXN-{uuid4().hex[:12].upper()}"

        audit_items = [
            {
                "event": "stock_transferred",
                "sku": sku,
                "from_warehouse": wh_from,
                "from_previous": str(stock_from),
                "from_new": str(stock_from - qty),
                "to_warehouse": wh_to,
                "to_previous": str(stock_to),
                "to_new": str(stock_to + qty),
                "quantity": str(qty),
            },
        ]

        resp = TransactionResponse(
            request_id=request.request_id,
            transaction_id=transaction_id,
            status="success",
            audit_items=audit_items,
        )

        backend.record_transaction(request, resp)
        logger.info(f"Stock transferred: {qty} {sku} {wh_from} -> {wh_to}")

        return resp


class StockWriteOffTool(ERPTool):
    """Tool untuk write-off stok (pilokah, expired, rusak)."""

    name = "stock_write_off"
    description = "Write-off stok ( Damage, Expired, Theft )"

    async def execute(self, request: TransactionRequest) -> TransactionResponse:
        backend = get_mock_backend()

        if not isinstance(request.payload, StockMutation):
            return TransactionResponse(
                request_id=request.request_id,
                status="failure",
                error_message="Payload harus StockMutation",
            )

        payload = request.payload
        qty = abs(payload.quantity_delta)
        sku = payload.sku_code
        warehouse = payload.warehouse_to or "MAIN"

        stock_current = backend.get_stock(sku, warehouse)

        if stock_current < qty:
            return TransactionResponse(
                request_id=request.request_id,
                status="failure",
                error_message=f"Stock tidak cukup untuk write-off: {stock_current} < {qty}",
            )

        value = qty * (payload.unit_cost or Decimal("0"))

        backend.set_stock(sku, warehouse, stock_current - qty)

        transaction_id = f"TXN-{uuid4().hex[:12].upper()}"

        audit_items = [
            {
                "event": "stock_written_off",
                "sku": sku,
                "warehouse": warehouse,
                "quantity": str(qty),
                "value": str(value),
                "reason_code": payload.reason_code,
                "description": payload.reason_description,
            },
        ]

        resp = TransactionResponse(
            request_id=request.request_id,
            transaction_id=transaction_id,
            status="success",
            audit_items=audit_items,
        )

        backend.record_transaction(request, resp)
        logger.info(f"Stock written off: {qty} {sku} ({payload.reason_code}) value={value}")

        return resp


class OrderCreateTool(ERPTool):
    """Tool untuk membuat pesanan baru."""

    name = "order_create"
    description = "Membuat pesanan baru untuk pelanggan"

    async def execute(self, request: TransactionRequest) -> TransactionResponse:
        backend = get_mock_backend()

        if not isinstance(request.payload, OrderOperation):
            return TransactionResponse(
                request_id=request.request_id,
                status="failure",
                error_message="Payload harus OrderOperation",
            )

        payload = request.payload

        order_id = f"ORD-{uuid4().hex[:12].upper()}"

        order = {
            "order_id": order_id,
            "customer_code": payload.customer_code,
            "lines": payload.sku_lines.copy(),
            "payment_terms": payload.payment_terms,
            "shipping_method": payload.shipping_method,
            "discount_percent": str(payload.discount_percent),
            "notes": payload.notes,
            "status": "PENDING",
            "created_at": request.payload.effective_date.isoformat(),
        }

        backend.orders[order_id] = order

        transaction_id = f"TXN-{uuid4().hex[:12].upper()}"

        audit_items = [
            {
                "event": "order_created",
                "order_id": order_id,
                "customer": payload.customer_code,
                "lines_count": len(payload.sku_lines),
                "payment_terms": payload.payment_terms,
            },
        ]

        resp = TransactionResponse(
            request_id=request.request_id,
            transaction_id=transaction_id,
            status="success",
            audit_items=audit_items,
        )

        backend.record_transaction(request, resp)
        logger.info(f"Order created: {order_id} for {payload.customer_code}")

        return resp


class OrderCancelTool(ERPTool):
    """Tool untuk membatalkan pesanan."""

    name = "order_cancel"
    description = "Membatalkan pesanan yang ada"

    async def execute(self, request: TransactionRequest) -> TransactionResponse:
        backend = get_mock_backend()

        if not isinstance(request.payload, OrderOperation):
            return TransactionResponse(
                request_id=request.request_id,
                status="failure",
                error_message="Payload harus OrderOperation",
            )

        payload = request.payload
        order_id = payload.order_id

        if not order_id or order_id not in backend.orders:
            return TransactionResponse(
                request_id=request.request_id,
                status="failure",
                error_message=f"Order not found: {order_id or 'missing'}",
            )

        order = backend.orders[order_id]

        if order["status"] in ["CANCELLED", "SHIPPED", "DELIVERED"]:
            return TransactionResponse(
                request_id=request.request_id,
                status="failure",
                error_message=f"Order tidak bisa dibatalkan (status: {order['status']})",
            )

        order["status"] = "CANCELLED"
        order["cancelled_at"] = request.payload.effective_date.isoformat()

        transaction_id = f"TXN-{uuid4().hex[:12].upper()}"

        audit_items = [
            {
                "event": "order_cancelled",
                "order_id": order_id,
                "previous_status": order.get("status", "UNKNOWN"),
            },
        ]

        resp = TransactionResponse(
            request_id=request.request_id,
            transaction_id=transaction_id,
            status="success",
            audit_items=audit_items,
        )

        backend.record_transaction(request, resp)
        logger.info(f"Order cancelled: {order_id}")

        return resp


# --------------------------------------------------------------------------- #
# Tool Registry
# --------------------------------------------------------------------------- #

TOOLS: dict[TransactionType, type[ERPTool]] = {
    TransactionType.STOCK_ADJUSTMENT: StockAdjustmentTool,
    TransactionType.STOCK_TRANSFER: StockTransferTool,
    TransactionType.STOCK_WRITE_OFF: StockWriteOffTool,
    TransactionType.ORDER_CREATE: OrderCreateTool,
    TransactionType.ORDER_CANCEL: OrderCancelTool,
}


def get_tool_for_request(request: TransactionRequest) -> ERPTool:
    """Dapatkan tool yang sesuai untuk request transaksi."""
    tool_class = TOOLS.get(request.transaction_type)
    if not tool_class:
        raise ValueError(f"Tidak ada tool untuk transaction type: {request.transaction_type}")
    return tool_class()


async def execute_transaction(backend: MockERPBackend, request: TransactionRequest) -> TransactionResponse:
    """Eksekusi transaksi melalui tool yang sesuai."""
    tool = get_tool_for_request(request)
    return await tool.execute(request)
