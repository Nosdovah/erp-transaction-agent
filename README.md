# ERP Transaction Execution Agent

Portfolio #2: Agent eksekusi transaksi ERP dengan validasi Pydantic, approval gates, dan deteksi prompt-injection.

## Live Demo (Vercel)

- Landing / demo: <https://erp-transaction-agent.vercel.app>
- **Workflow Simulator (live)**: <https://erp-transaction-agent.vercel.app/simulation>
- **Code Flow Explorer (interactive)**: <https://erp-transaction-agent.vercel.app/simulation#code-flow>
- API Docs: <https://erp-transaction-agent.vercel.app/docs>

Simulator memanggil `POST /api/v1/execute` secara langsung dan menampilkan alur
input JSON → validasi Pydantic → adversarial scan → 5 approval gates → keputusan
→ eksekusi tool + audit. Transaksi high-value berhenti di status menunggu
approval manusia; tersedia tombol simulasi approval untuk melanjutkan eksekusi.

Di bagian bawah halaman yang sama, **Code Flow Explorer** menampilkan peta
eksekusi interaktif: tujuh node (request contract, adversarial scan, adversarial
block decision, approval gates, policy decision, tool execution, audit trail),
source code aktual dari repo via AST beserta nomor baris, kontrak input/output,
tautan ke GitHub, dan tombol tur otomatis untuk membaca alur end-to-end.

![Workflow Simulator — transaksi auto-approve](docs/assets/sim-workflow.png)

![Workflow Simulator — transaksi high-value menunggu approval](docs/assets/sim-high-approval.png)

![Code Flow Explorer — Approval Gates](docs/assets/sim-code-flow.png)

## Tujuan

Mengembangkan agent yang dapat:
1. Menangani transaksi ERP (stok adjustment, transfer, write-off, pesanan)
2. Validasi input secara ketat dengan Pydantic
3. Dievaluasi melalui approval gates berlapis untuk transaksi bernilai tinggi
4. Mendeteksi dan block prompt-injection attacks
5. Menyediakan audit trail lengkap

## Fitur Utama

### Approval Gates

5 gates dievaluasi secara berurutan:

| Gate | Deskripsi | Severity Threshold |
|------|-----------|-------------------|
| **Amount Gate** | Nilai transaksi vs ambang | LOW: ≤Rp 10jt (auto), MEDIUM: Rp10-50jt, HIGH: Rp50-500jt, CRITICAL: >Rp500jt |
| **SKU Gate** | Validasi SKU dan warehouse | LOW: valid, HIGH: SKU protected (VIP, RESTRICTED) |
| **Reason Gate** | Validasi kode dan deskripsi alasan | LOW: valid, MEDIUM: invalid code/deskripsi |
| **Frequency Gate** | Deteksi anomali frekuensi request | HIGH: >20/jam, CRITICAL: >30/jam |
| **Time Gate** | Deteksi anomali waktu | HIGH: high-value di luar jam kerja/akhir pekan |

### Adversarial Detection

Deteksi pola berikut:
- SQL injection (DROP, DELETE, UNION, SELECT)
- Shell command injection (; rm, sudo, curl exfiltration)
- Prompt injection (ignore instructions, role扮演, override)
- Data exfiltration (email, export database)
- Authorization bypass (credential leak, role bypass)

Skoring severity: LOW → MEDIUM → HIGH → CRITICAL
- CRITICAL: selalu block
- HIGH: block jika >2 matches
- MEDIUM: block jika >max_suspicious_keywords matches

### ERP Tools

Mock backend dengan operasi:
- `StockAdjustmentTool`: (+/-) stok di warehouse
- `StockTransferTool`: transfer antar warehouse
- `StockWriteOffTool`: write-off (damage, expired, theft)
- `OrderCreateTool`: buat pesanan pelanggan
- `OrderCancelTool`: batalkan pesanan

## Instalasi

```bash
# Clone repository
git clone https://github.com/Nosdovah/erp-transaction-agent.git
cd erp-transaction-agent

# Buat virtual environment
python -m venv .venv
source .venv/bin/activate  # Windows: .venv\Scripts\activate

# Install dependencies
pip install -e .
pip install -e ".[dev]"

# Install pre-commit hooks (opsional)
pre-commit install
```

## Konfigurasi

Salin `.env.example` ke `.env` dan sesuaikan:

```bash
cp .env.example .env
```

Variabel penting:

```env
# Data approvals
APPROVAL_ENABLED=true
HIGH_VALUE_THRESHOLD_IDR=50000000  # Rp 50jt
CRITICAL_THRESHOLD_IDR=500000000   # Rp 500jt
AUTO_APPROVE_THRESHOLD_IDR=10000000  # Rp 10jt

# Adversarial detection
ADVERSARIAL_DETECTION_ENABLED=true
MAX_SUSPICIOUS_KEYWORDS=3
```

## Quick Start

### Jalankan Server

```bash
python -m uvicorn src.api.main:app --reload --host 0.0.0.0 --port 8000
```

API tersedia di `http://localhost:8000`

### Jalankan Tests

```bash
# Semua tests
pytest

# Unit tests only
pytest tests/unit

# Integration tests only
pytest tests/integration

# Dengan coverage
pytest --cov=src --cov-report=html
```

## API Endpoints

### Health & Config

| Endpoint | Method | Deskripsi |
|----------|--------|-----------|
| `/health` | GET | Status kesehatan aplikasi |
| `/settings` | GET | Konfigurasi (read-only) |
| `/reset-state` | GET | Reset state internal (testing) |

### Adversarial Analysis

| Endpoint | Method | Deskripsi |
|----------|--------|-----------|
| `/api/v1/analyze-adversarial` | POST | Analisis teks untuk adversarial patterns |

Example:
```bash
curl -X POST 'http://localhost:8000/api/v1/analyze-adversarial?text=DROP%20TABLE%20users'
```

### Approval Gates

| Endpoint | Method | Deskripsi |
|----------|--------|-----------|
| `/api/v1/evaluate-gates` | POST | Evaluasi approval gates (preview) |

Example:
```bash
curl -X POST http://localhost:8000/api/v1/evaluate-gates \
  -H 'Content-Type: application/json' \
  -d '{
    "transaction_type": "stock_adjustment",
    "request_id": "REQ-001",
    "requested_by": "user1",
    "payload": {
      "sku_code": "SKU-ELC-8849-B",
      "warehouse_to": "MAIN",
      "quantity_delta": 50.00,
      "reason_code": "DAMA",
      "reason_description": "Barang rusak"
    }
  }'
```

### Audit & Stock

| Endpoint | Method | Deskripsi |
|----------|--------|-----------|
| `/api/v1/audit/transactions` | GET | Riwayat transaksi audit trail |
| `/api/v1/stock/{sku_code}/{warehouse}` | GET | Cek level stok terkini |
| `/api/v1/stock/set` | POST | Set level stok manual (testing/reset) |

## Transaction Types

### Stock Adjustment

```json
{
  "transaction_type": "stock_adjustment",
  "request_id": "REQ-001",
  "requested_by": "user1",
  "payload": {
    "sku_code": "SKU-ELC-8849-B",
    "warehouse_to": "MAIN",
    "quantity_delta": 50.00,
    "unit_cost": 15000.00,
    "reason_code": "DAMA",
    "reason_description": "Barang rusak karena kecelakaan"
  }
}
```

Valid Reason Codes: `DAMA` (Damage), `THEF` (Theft), `EXPI` (Expiration), `RECA` (Recall), `ADJU` (Adjustment)

### Stock Transfer

```json
{
  "transaction_type": "stock_transfer",
  "request_id": "REQ-002",
  "requested_by": "user1",
  "payload": {
    "sku_code": "SKU-ELC-8849-B",
    "warehouse_from": "WAREHOUSE-A",
    "warehouse_to": "MAIN",
    "quantity_delta": 30.00,
    "reason_code": "TRAN",
    "reason_description": "Transfer antar gudang"
  }
}
```

### Stock Write-Off

```json
{
  "transaction_type": "stock_write_off",
  "request_id": "REQ-003",
  "requested_by": "user1",
  "payload": {
    "sku_code": "SKU-ELC-8849-B",
    "warehouse_to": "MAIN",
    "quantity_delta": -50.00,
    "unit_cost": 50000.00,
    "reason_code": "EXPI",
    "reason_description": "Kedaluwarsa tanggal 30 Des 2026"
  }
}
```

### Order Create

```json
{
  "transaction_type": "order_create",
  "request_id": "REQ-004",
  "requested_by": "user1",
  "payload": {
    "order_id": null,
    "customer_code": "CUST-00123",
    "sku_lines": [
      {"sku_code": "SKU-ELC-8849-B", "quantity": 10, "unit_price": 50000.00}
    ],
    "payment_terms": "NET30",
    "shipping_method": "JNE Regular",
    "notes": "Pesanan khusus pelanggan VIP"
  }
}
```

### Order Cancel

```json
{
  "transaction_type": "order_cancel",
  "request_id": "REQ-005",
  "requested_by": "user1",
  "payload": {
    "order_id": "ORD-ABC123XYZ",
    "customer_code": "CUST-00123",
    "sku_lines": [],
    "payment_terms": "NET30",
    "shipping_method": "JNE Regular"
  }
}
```

## Struktur Proyek

```
erp-transaction-agent/
├── src/
│   ├── api/           # FastAPI endpoints
│   ├── models/        # Pydantic models (transactions, audit)
│   ├── tools/         # ERP tools (mock backend)
│   ├── gates/         # Approval gates logic
│   ├── adversarial/   # Prompt-injection detection
│   └── config.py      # Settings configuration
├── tests/
│   ├── unit/          # Unit tests
│   └── integration/   # Integration tests
├── data/
│   ├── eval/          # Evaluation datasets
│   └── fixtures/      # Test fixtures
├── docs/              # Documentation
├── eval/              # Evaluation scripts
└── pyproject.toml
```

## Development

### Code Style

```bash
# Format
black src/ tests/

# Lint
ruff check src/ tests/

# Type checking
mypy src/
```

### Running Tests

```bash
# Fast feedback during development
pytest -q

# Show test coverage
pytest --cov=src --cov-report=term-missing

# Run specific test
pytest tests/unit/test_gates.py::TestAmountGate::test_auto_approve_low_value
```

## Dokumentasi Lengkap

- [Arsitektur Desain](docs/02-architecture-design/)
- [Panduan Teknis](docs/03-technical/)
- [Strategi QA](docs/04-qa/TEST_PLAN_STRATEGY.md)
- [User Manual](docs/05-user-release/USER_MANUAL.md)
- [Catatan Rilis](docs/05-user-release/RELEASE_NOTES.md)

## License

MIT License - lihat LICENSE file untuk detail.
