from pydantic import BaseModel, Field


class LineItem(BaseModel):
    description: str
    quantity: float = 1
    unit_price: float = 0
    amount: float = 0


class Invoice(BaseModel):
    vendor: str | None = None
    invoice_number: str | None = None
    issue_date: str | None = None
    due_date: str | None = None
    currency: str | None = None
    line_items: list[LineItem] = Field(default_factory=list)
    subtotal: float | None = None
    tax: float | None = None
    total: float | None = None


class ExtractRequest(BaseModel):
    text: str


class ExtractResponse(BaseModel):
    mode: str  # "demo" (rule-based, no API key) or "llm"
    invoice: Invoice
    confidence: dict[str, float]
    warnings: list[str]
