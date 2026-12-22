"""Code-flow documentation untuk halaman `/simulation` Portfolio #2.

Endpoint membaca source code aktual dari repo via AST dan mengembalikan
7 node eksekusi: request contract → adversarial scan → block decision →
approval gates → decision → tool execution → audit trail.
"""

from __future__ import annotations

import ast
import textwrap
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
REPO_URL = "https://github.com/Nosdovah/erp-transaction-agent/blob/main"


def _extract_symbol(relative_path: str, symbol: str) -> dict[str, Any]:
    path = ROOT / relative_path
    source = path.read_text(encoding="utf-8")
    lines = source.splitlines()
    tree = ast.parse(source)

    body: list[ast.stmt] = tree.body
    node: ast.AST | None = None
    for part in symbol.split("."):
        found = None
        for item in body:
            if isinstance(item, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and item.name == part:
                found = item
                break
        if found is None:
            raise KeyError(f"symbol {symbol} tidak ditemukan di {relative_path}")
        node = found
        body = getattr(found, "body", [])

    if not isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
        raise KeyError(f"symbol {symbol} bukan code node")

    decorators = getattr(node, "decorator_list", [])
    start = min([node.lineno, *(d.lineno for d in decorators)]) - 1
    end = node.end_lineno or node.lineno
    code = textwrap.dedent("\n".join(lines[start:end]))
    return {
        "file": relative_path,
        "symbol": symbol,
        "start_line": start + 1,
        "end_line": end,
        "line_count": end - start,
        "code": code.rstrip(),
        "total_lines": len(lines),
    }


NODES: list[dict[str, Any]] = [
    {
        "id": "request-contract",
        "phase": "VALIDATION",
        "title": "Request Contract",
        "subtitle": "Pydantic menolak input sebelum menyentuh gate",
        "file": "src/models/transactions.py",
        "symbol": "TransactionRequest",
        "description": (
            "Body JSON divalidasi menjadi TransactionRequest: transaction_type harus enum yang "
            "dikenal, request_id dan requested_by dibatasi panjangnya, dan payload wajib cocok "
            "dengan tipe transaksi. StockMutation dipakai untuk operasi stok; OrderOperation "
            "untuk operasi pesanan. Validasi gagal menghasilkan HTTP 422 sebelum detector "
            "atau gate berjalan."
        ),
        "input": "JSON body: transaction_type, request_id, requested_by, payload, priority, notes",
        "output": "objek TransactionRequest tervalidasi + payload bertipe",
        "points": [
            "StockMutation memvalidasi quantity_delta tepat 2 desimal dan aturan warehouse_from/to.",
            "OrderOperation memvalidasi sku_lines: sku_code string dan quantity > 0.",
            "model_validator 'after' memastikan payload bukan tipe yang salah untuk transaction_type.",
        ],
        "related": [{"id": "adversarial-scan", "label": "Request valid → AdversarialDetector"}],
    },
    {
        "id": "adversarial-scan",
        "phase": "ADVERSARIAL",
        "title": "Adversarial Scan",
        "subtitle": "Regex + keyword pada field teks yang tidak dipercaya",
        "file": "src/adversarial/detector.py",
        "symbol": "AdversarialDetector.analyze_request",
        "description": (
            "Detector memindai field teks dari request: notes, reason_description, reason_code, "
            "customer_code, serta notes/SKU pada baris pesanan. Setiap match menghasilkan "
            "AdversarialMatch dengan pattern, matched_text, dan severity. reason_code dan SKU "
            "line diturunkan ke LOW agar kode bisnis tidak salah dianggap serangan."
        ),
        "input": "TransactionRequest + daftar field yang dipindai",
        "output": "list[AdversarialMatch] berisi pattern, matched_text, severity, description",
        "points": [
            "Pattern mencakup shell command, SQL, prompt injection, dan data exfiltration.",
            "Hanya teks yang dipindai; tidak ada eksekusi tool di tahap ini.",
            "Severity per match dipakai untuk keputusan blokir di node berikutnya.",
        ],
        "related": [
            {"id": "adversarial-block", "label": "matches → should_block()"},
            {"id": "decision", "label": "Hasil scan masuk ke response /execute"},
        ],
    },
    {
        "id": "adversarial-block",
        "phase": "ADVERSARIAL",
        "title": "Adversarial Block Decision",
        "subtitle": "CRITICAL selalu blokir; HIGH/MEDIUM pakai ambang",
        "file": "src/adversarial/detector.py",
        "symbol": "AdversarialDetector.should_block",
        "description": (
            "should_block mengubah daftar match menjadi keputusan boolean. CRITICAL selalu "
            "memblokir; HIGH memblokir bila lebih dari 2 match; MEDIUM memblokir bila jumlah "
            "match melebihi settings.max_suspicious_keywords; LOW tidak pernah memblokir. "
            "Jika diblokir, endpoint /execute mengembalikan blocked_adversarial dengan gates "
            "kosong dan execution null."
        ),
        "input": "list[AdversarialMatch]",
        "output": "tuple (should_block: bool, reason: str)",
        "points": [
            "Blokir terjadi sebelum approval gates dievaluasi.",
            "Alasan blokir disimpan di adversarial.reason untuk audit.",
            "Pattern LOW tetap menyimpan bukti matches tanpa menghentikan transaksi.",
        ],
        "related": [
            {"id": "decision", "label": "should_block=True → blocked_adversarial"},
            {"id": "approval-gates", "label": "Jika lolos → evaluate_all_gates()"},
        ],
    },
    {
        "id": "approval-gates",
        "phase": "GATES",
        "title": "Approval Gates",
        "subtitle": "AmountGate sebagai contoh; lima gate dijalankan berurutan",
        "file": "src/gates/approval.py",
        "symbol": "AmountGate",
        "description": (
            "evaluate_all_gates menjalankan GATES secara berurutan: AmountGate, SKUGate, "
            "ReasonGate, FrequencyGate, dan TimeGate. Kode yang ditampilkan adalah AmountGate, "
            "gate pertama: nilai transaksi dihitung dari quantity × unit_cost (atau total baris "
            "order), lalu dibandingkan threshold untuk menentukan severity dan approver. Setiap "
            "gate mengembalikan ApprovalGateResult berisi passed, severity, reason, "
            "requires_escalation, dan approver_role."
        ),
        "input": "TransactionRequest tervalidasi",
        "output": "ApprovalGateResult untuk tiap gate (list dari evaluate_all_gates)",
        "points": [
            "AmountGate: ≤ Rp10jt auto-approve; di atasnya naik ke supervisor/senior/direktur.",
            "requires_human_approval() bernilai true bila ada gate gagal dengan approver_role.",
            "SKUGate memeriksa format dan prefix PROTECTED/VIP/RESTRICTED; FrequencyGate mencatat request per user; TimeGate memeriksa jam eksekusi.",
        ],
        "related": [
            {"id": "decision", "label": "requires_human_approval() → keputusan"},
            {"id": "request-contract", "label": "Input berasal dari TransactionRequest"},
        ],
    },
    {
        "id": "decision",
        "phase": "DECISION",
        "title": "Policy Decision",
        "subtitle": "Satu endpoint, empat kemungkinan keputusan",
        "file": "src/api/main.py",
        "symbol": "execute_endpoint",
        "description": (
            "execute_endpoint mengatur urutan keseluruhan: adversarial analyze_request dan "
            "should_block, lalu evaluate_all_gates. Jika tidak butuh approval atau "
            "human_approved=true, tool dijalankan; jika butuh approval dan belum disetujui, "
            "decision menjadi awaiting_human_approval dan execution tetap null. Respons "
            "memuat adversarial, gates, requires_approval, max_severity, decision, execution."
        ),
        "input": "TransactionRequest + query param human_approved (default false)",
        "output": "dict decision, adversarial, gates, execution, max_severity, requires_approval",
        "points": [
            "Decision: blocked_adversarial, awaiting_human_approval, executed_auto_approve, executed_after_human_approval.",
            "human_approved=true tidak melewati gates; hanya melanjutkan eksekusi setelah gate meminta approval.",
            "Jika blocked, gates=[] dan execution=null; tidak ada tool yang dipanggil.",
        ],
        "related": [
            {"id": "adversarial-block", "label": "should_block()"},
            {"id": "approval-gates", "label": "evaluate_all_gates()"},
            {"id": "tool-execution", "label": "execute_transaction()"},
        ],
    },
    {
        "id": "tool-execution",
        "phase": "EXECUTION",
        "title": "Tool Execution",
        "subtitle": "Registry → StockAdjustmentTool.execute() → MockERPBackend",
        "file": "src/tools/erp_operations.py",
        "symbol": "StockAdjustmentTool.execute",
        "description": (
            "execute_transaction memilih kelas tool lewat registry TOOLS berdasarkan "
            "transaction_type, lalu memanggil await tool.execute(request). Contoh yang "
            "ditampilkan adalah StockAdjustmentTool.execute: cek stok saat ini, tolak jika "
            "stok menjadi negatif, set stok baru, buat transaction_id dan audit_items, lalu "
            "record_transaction()."
        ),
        "input": "TransactionRequest (payload StockMutation untuk contoh ini)",
        "output": "TransactionResponse (transaction_id, status, audit_items, executed_at)",
        "points": [
            "Registry memetakan StockAdjustment, StockTransfer, StockWriteOff, OrderCreate, dan OrderCancel ke kelas tool masing-masing.",
            "Tool dipilih lewat registry, bukan percabangan if/else di endpoint.",
            "Backend mock bersifat in-memory; tool hanya dipanggil setelah lolos gate atau human_approved=true.",
        ],
        "related": [
            {"id": "decision", "label": "Dipanggil dari execute_endpoint()"},
            {"id": "audit-trail", "label": "Tool menulis ke MockERPBackend"},
        ],
    },
    {
        "id": "audit-trail",
        "phase": "AUDIT",
        "title": "Audit Trail",
        "subtitle": "Setiap eksekusi menghasilkan jejak transaksi",
        "file": "src/tools/erp_operations.py",
        "symbol": "MockERPBackend.record_transaction",
        "description": (
            "Setelah tool selesai, record_transaction menambahkan request dan response ke "
            "transaction_history di MockERPBackend. Endpoint /api/v1/audit/transactions membaca "
            "history tersebut; audit_items dari TransactionResponse juga dikembalikan ke klien. "
            "Pada demo ini penyimpanan bersifat in-memory, bukan database produksi."
        ),
        "input": "TransactionRequest + TransactionResponse",
        "output": "entri baru di transaction_history (riwayat audit in-memory)",
        "points": [
            "Audit menyimpan request_id, tipe transaksi, status, dan timestamp eksekusi.",
            "Audit trail dapat dibaca lewat GET /api/v1/audit/transactions?limit=N.",
            "Kegagalan gate tidak mengeksekusi tool; keputusan tetap terlihat di response.",
        ],
        "related": [
            {"id": "tool-execution", "label": "Dipanggil dari tool.execute()"},
            {"id": "decision", "label": "Kembali ke response /execute"},
        ],
    },
]


def build_code_flow() -> dict[str, Any]:
    """Bangun payload Code Flow Explorer dari source code aktual."""
    nodes: list[dict[str, Any]] = []
    for index, node in enumerate(NODES):
        extracted = _extract_symbol(node["file"], node["symbol"])
        nodes.append(
            {
                **node,
                **extracted,
                "github_url": f"{REPO_URL}/{extracted['file']}#L{extracted['start_line']}-L{extracted['end_line']}",
                "index": index,
            }
        )
    return {
        "project": "erp-transaction-agent",
        "generated_from": "live source files via AST",
        "flow": "POST /api/v1/execute → TransactionRequest → analyze_request() → should_block() → evaluate_all_gates() → execute_transaction() → record_transaction()",
        "nodes": nodes,
    }
