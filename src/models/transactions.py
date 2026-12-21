"""Pydantic models untuk ERP transactions dengan validasi ketat.

Models ini mencakup:
- Stock mutations (adjustment, transfer, write-off)
- Order operations (create, cancel, modify)
- Approval workflow states
- Audit trail entries
"""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator


class TransactionType(str, Enum):
    """Tipe transaksi ERP yang didukung."""

    STOCK_ADJUSTMENT = "stock_adjustment"
    STOCK_TRANSFER = "stock_transfer"
    STOCK_WRITE_OFF = "stock_write_off"
    ORDER_CREATE = "order_create"
    ORDER_CANCEL = "order_cancel"
    ORDER_MODIFY = "order_modify"
    PRICE_UPDATE = "price_update"


class ApprovalStatus(str, Enum):
    """Status approval transaksi."""

    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    ESCALATED = "escalated"
    AUTO_APPROVED = "auto_approved"


class Severity(str, Enum):
    """Tingkat keparahan risiko transaksi untuk gate approval."""

    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


class StockMutation(BaseModel):
    """Data mutasi stok dengan validasi bisnis."""

    sku_code: str = Field(..., min_length=5, max_length=50, description="Kode SKU terdaftar")
    warehouse_from: str | None = Field(None, max_length=20, description="Gudang asal (untuk transfer)")
    warehouse_to: str | None = Field(None, max_length=20, description="Gudang tujuan (untuk transfer, tapi wajib untuk adjustment yang bukan transfer)")
    quantity_delta: Decimal = Field(..., gt=-999999, lt=999999, description="Delta jumlah (+/-)")
    unit_cost: Decimal | None = Field(None, ge=0, description="Biaya unit (untuk write-off)")
    reason_code: str = Field(..., min_length=2, max_length=10, description="Kode alasan (mis. DAMA, THEF, EXPI)")
    reason_description: str = Field(..., min_length=3, max_length=500, description="Deskripsi alasan")
    effective_date: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    reference_document: str | None = Field(None, max_length=50, description="Referensi dokumen (GRN, DO, dll)")

    @field_validator("quantity_delta")
    @classmethod
    def validate_quantity_precision(cls, v: Decimal) -> Decimal:
        """Kuantitas harus tepat 2 desimal."""
        if v.as_tuple().exponent > -2 or v.as_tuple().exponent < -2:
            raise ValueError("Kuantitas harus memiliki 2 desimal")
        return v

    @model_validator(mode="after")
    def validate_transfer_logic(self) -> StockMutation:
        """Transfer warehouse logic.

        `warehouse_to` boleh diisi sendiri untuk adjustment/write-off di satu gudang.
        `warehouse_from` hanya untuk transfer dan wajib berpasangan dengan `warehouse_to`.
        """
        if self.warehouse_from:
            if not self.warehouse_to:
                raise ValueError("Transfer memerlukan warehouse_from dan warehouse_to keduanya")
            if self.warehouse_from == self.warehouse_to:
                raise ValueError("warehouse_from dan warehouse_to tidak boleh sama")
        return self


class OrderOperation(BaseModel):
    """Operasi pesanan dengan validasi."""

    order_id: str | None = Field(None, max_length=50, description="ID pesanan (untuk cancel/modify)")
    customer_code: str = Field(..., min_length=5, max_length=20, description="Kode pelanggan terdaftar")
    sku_lines: list[dict[str, Any]] = Field(..., min_length=1, description="Baris pesanan")
    payment_terms: str = Field(..., min_length=2, max_length=10, description="Syarat pembayaran")
    shipping_method: str = Field(..., max_length=50, description="Metode pengiriman")
    discount_percent: Decimal = Field(default=Decimal("0"), ge=0, le=100, description="Diskon persentase")
    notes: str = Field(default="", max_length=1000, description="Catatan pesanan")
    effective_date: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

    @field_validator("sku_lines")
    @classmethod
    def validate_lines(cls, v: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Validasi baris SKU."""
        for i, line in enumerate(v):
            if "sku_code" not in line or not isinstance(line["sku_code"], str):
                raise ValueError(f"Baris {i}: sku_code wajib string")
            if "quantity" not in line or not isinstance(line["quantity"], (int, Decimal)):
                raise ValueError(f"Baris {i}: quantity wajib angka")
            qty = Decimal(str(line["quantity"]))
            if qty <= 0:
                raise ValueError(f"Baris {i}: quantity harus > 0")
            if qty.as_tuple().exponent < -2:
                raise ValueError(f"Baris {i}: quantity maksimal 2 desimal")
        return v


class TransactionRequest(BaseModel):
    """Request transaksi lengkap dengan metadata auditor."""

    transaction_type: TransactionType
    request_id: str = Field(..., min_length=10, max_length=100, description="ID unik request")
    requested_by: str = Field(..., min_length=3, max_length=50, description="User requester")
    payload: StockMutation | OrderOperation
    priority: Literal["normal", "urgent", "critical"] = "normal"
    requires_approval: bool = True
    notes: str = Field(default="", max_length=1000, description="Catatan tambahan")

    @model_validator(mode="after")
    def validate_type_payload_match(self) -> TransactionRequest:
        """Pastikan payload sesuai dengan transaction type."""
        is_stock_type = self.transaction_type in {
            TransactionType.STOCK_ADJUSTMENT,
            TransactionType.STOCK_TRANSFER,
            TransactionType.STOCK_WRITE_OFF,
        }
        is_order_type = self.transaction_type in {
            TransactionType.ORDER_CREATE,
            TransactionType.ORDER_CANCEL,
            TransactionType.ORDER_MODIFY,
        }

        if is_stock_type and not isinstance(self.payload, StockMutation):
            raise ValueError("Payload harus StockMutation untuk operasi stok")
        if is_order_type and not isinstance(self.payload, OrderOperation):
            raise ValueError("Payload harus OrderOperation untuk operasi pesanan")

        return self


class TransactionResponse(BaseModel):
    """Response transaksi eksekusi."""

    request_id: str
    transaction_id: str | None = None
    status: Literal["success", "partial_failure", "failure"]
    approval_flow: list[dict[str, Any]] = Field(default_factory=list)
    audit_items: list[dict[str, Any]] = Field(default_factory=list)
    error_message: str | None = None
    executed_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class ApprovalGateResult(BaseModel):
    """Hasil evaluasi approval gate."""

    gate_name: str
    severity: Severity
    passed: bool
    reason: str
    requires_escalation: bool = False
    approver_role: str | None = None


class AuditLogEntry(BaseModel):
    """Entri log audit."""

    transaction_id: str | None = None
    event_type: str
    event_data: dict[str, Any]
    user_id: str
    timestamp: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    correlation_id: str | None = None
    severity: str = "INFO"
