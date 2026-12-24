from .models import Invoice

TOLERANCE = 0.02


def validate_invoice(inv: Invoice) -> list[str]:
    """Arithmetic + completeness checks. This is the production lesson:
    structured output gives you shape, validation gives you trust."""
    warnings: list[str] = []

    for field in ("vendor", "invoice_number", "issue_date", "due_date", "currency", "total"):
        if getattr(inv, field) in (None, ""):
            warnings.append(f"Missing field: {field}")

    if not inv.line_items:
        warnings.append("No line items extracted")

    for item in inv.line_items:
        expected = round(item.quantity * item.unit_price, 2)
        if abs(expected - item.amount) > TOLERANCE:
            warnings.append(
                f"Line item '{item.description}': quantity x unit_price = {expected:.2f}, "
                f"but amount is {item.amount:.2f}"
            )

    items_sum = round(sum(i.amount for i in inv.line_items), 2)
    if inv.subtotal is not None and inv.line_items and abs(items_sum - inv.subtotal) > TOLERANCE:
        warnings.append(
            f"Line items sum to {items_sum:.2f}, but subtotal says {inv.subtotal:.2f}"
        )

    if inv.subtotal is not None and inv.total is not None:
        expected_total = round(inv.subtotal + (inv.tax or 0), 2)
        if abs(expected_total - inv.total) > TOLERANCE:
            warnings.append(
                f"Subtotal + tax = {expected_total:.2f}, but total says {inv.total:.2f}"
            )

    return warnings
