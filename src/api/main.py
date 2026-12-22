"""FastAPI endpoints untuk ERP Transaction Agent."""

from __future__ import annotations

import logging
from uuid import uuid4

from fastapi import FastAPI, HTTPException, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse
from pydantic import ValidationError

from src.api.landing import LANDING_HTML
from src.api.simulation import SIMULATION_HTML
from src.api.code_flow import build_code_flow

from src.config import get_settings, reset_settings
from src.gates.approval import evaluate_all_gates, requires_human_approval, get_max_severity
from src.models.transactions import (
    TransactionRequest,
    TransactionResponse,
    Severity,
    ApprovalGateResult,
)
from src.adversarial.detector import (
    get_detector,
    reset_detector,
    AdversarialDetector,
)


logger = logging.getLogger(__name__)
settings = get_settings()

app = FastAPI(
    title=settings.app_name,
    version=settings.app_version,
    description="ERP Transaction Execution Agent dengan Pydantic validation, approval gates, dan adversarial detection",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/", include_in_schema=False)
async def root():
    """Landing page demo live."""
    return HTMLResponse(LANDING_HTML)


@app.get("/simulation", include_in_schema=False)
async def simulation():
    """Simulasi alur kerja interaktif (live API calls)."""
    return HTMLResponse(SIMULATION_HTML)


@app.get("/api/v1/code-flow", tags=["docs"])
async def code_flow():
    """Code Flow Explorer: source aktual dari repo untuk halaman simulasi."""
    return build_code_flow()


@app.get("/health")
async def health_check():
    """Health check endpoint."""
    return {"status": "healthy", "app": settings.app_name, "version": settings.app_version}


@app.get("/settings")
async def get_settings_endpoint():
    """Configuration endpoint (read-only, sensitive data hidden)."""
    return {
        "app_name": settings.app_name,
        "app_version": settings.app_version,
        "environment": settings.environment,
        "approval_enabled": settings.approval_enabled,
        "high_value_threshold_idr": str(settings.high_value_threshold_idr),
        "critical_threshold_idr": str(settings.critical_threshold_idr),
        "auto_approve_threshold_idr": str(settings.auto_approve_threshold_idr),
        "adversarial_detection_enabled": settings.adversarial_detection_enabled,
    }


@app.get("/reset-state", include_in_schema=False)
async def reset_state():
    """Reset internal state untuk testing."""
    reset_settings()
    reset_detector()
    return {"status": "reset", "message": "Settings dan detector di-reset"}


@app.post("/api/v1/analyze-adversarial", response_model=dict)
async def analyze_adversarial(
    text: str,
    include_fields: list[str] | None = None,
):
    """Analisis teks untuk adversarial patterns.

    Args:
        text: Input text yang akan dianalisis
        include_fields: List fields yang akan dianalisis (optional)
    """
    detector = get_detector()

    if not detector.enabled:
        return {"enabled": False, "matches": []}

    matches = detector.analyze_text(text)

    return {
        "enabled": True,
        "matches": [
            {
                "pattern": m.pattern,
                "matched_text": m.matched_text,
                "severity": m.severity,
                "description": m.description,
            }
            for m in matches
        ],
        "max_severity": detector.get_max_severity(matches),
        "should_block": detector.should_block(matches)[0],
    }


@app.post("/api/v1/evaluate-gates", response_model=dict)
async def evaluate_gates_endpoint(request: TransactionRequest):
    """Evalaui approval gates untuk permintaan transaksi tanpa mengeksekusi.

    Berguna untuk preview hasil gates sebelum eksekusi.
    """
    gate_results = await evaluate_all_gates(request)

    return {
        "request_id": request.request_id,
        "requires_approval": requires_human_approval(gate_results),
        "max_severity": get_max_severity(gate_results),
        "gates": [
            {
                "gate_name": g.gate_name,
                "severity": g.severity,
                "passed": g.passed,
                "reason": g.reason,
                "requires_escalation": g.requires_escalation,
                "approver_role": g.approver_role,
            }
            for g in gate_results
        ],
    }


@app.post("/api/v1/execute", response_model=dict)
async def execute_endpoint(request: TransactionRequest, human_approved: bool = False):
    """Simulasi alur lengkap: adversarial → gates → keputusan → eksekusi tool.

    `human_approved=true` mensimulasikan persetujuan manusia setelah gate
    meminta escalation. Tanpa flag itu, transaksi high-value berhenti di
    status `awaiting_human_approval`.
    """
    from src.tools.erp_operations import get_mock_backend, execute_transaction

    detector = get_detector()
    matches = detector.analyze_request(request) if detector.enabled else []
    blocked, block_reason = detector.should_block(matches) if detector.enabled else (False, "")

    adversarial = {
        "enabled": detector.enabled,
        "matches": [
            {
                "pattern": m.pattern,
                "matched_text": m.matched_text,
                "severity": m.severity,
                "description": m.description,
            }
            for m in matches
        ],
        "max_severity": detector.get_max_severity(matches) if matches else None,
        "should_block": blocked,
        "reason": block_reason,
    }

    if blocked:
        return {
            "request_id": request.request_id,
            "decision": "blocked_adversarial",
            "adversarial": adversarial,
            "requires_approval": True,
            "max_severity": "critical",
            "gates": [],
            "execution": None,
        }

    gate_results = await evaluate_all_gates(request)
    requires_approval = requires_human_approval(gate_results)
    gate_payload = [
        {
            "gate_name": g.gate_name,
            "severity": g.severity,
            "passed": g.passed,
            "reason": g.reason,
            "requires_escalation": g.requires_escalation,
            "approver_role": g.approver_role,
        }
        for g in gate_results
    ]

    execution = None
    if not requires_approval or human_approved:
        response = await execute_transaction(get_mock_backend(), request)
        execution = response.model_dump(mode="json")
        decision = "executed_after_human_approval" if requires_approval else "executed_auto_approve"
    else:
        decision = "awaiting_human_approval"

    return {
        "request_id": request.request_id,
        "decision": decision,
        "adversarial": adversarial,
        "requires_approval": requires_approval,
        "max_severity": get_max_severity(gate_results),
        "gates": gate_payload,
        "execution": execution,
    }


@app.get("/api/v1/audit/transactions", response_model=list[dict])
async def list_audit_transactions(limit: int = 50):
    """Ambil riwayat transaksi dari audit trail."""
    from src.tools.erp_operations import get_mock_backend

    backend = get_mock_backend()

    transactions = backend.transaction_history[-limit:] if limit > 0 else backend.transaction_history

    return transactions[-limit:]


@app.get("/api/v1/stock/{sku_code}/{warehouse}", response_model=dict)
async def get_stock_level(sku_code: str, warehouse: str = "MAIN"):
    """Cek level stok terkini untuk SKU di warehouse."""
    from src.tools.erp_operations import get_mock_backend

    backend = get_mock_backend()
    level = backend.get_stock(sku_code, warehouse)

    return {
        "sku_code": sku_code,
        "warehouse": warehouse,
        "stock_level": str(level),
    }


@app.post("/api/v1/stock/set", response_model=dict)
async def set_stock_level(sku_code: str, warehouse: str = "MAIN", quantity: str = "0"):
    """Set level stok manual (untuk testing/reset)."""
    from src.tools.erp_operations import get_mock_backend
    from decimal import Decimal

    backend = get_mock_backend()
    try:
        qty = Decimal(quantity)
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid quantity: {e}",
        )

    backend.set_stock(sku_code, warehouse, qty)

    return {
        "sku_code": sku_code,
        "warehouse": warehouse,
        "stock_level": str(qty),
        "message": "Stock updated",
    }


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host=settings.api_host, port=settings.api_port)
