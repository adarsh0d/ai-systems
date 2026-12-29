"""Sample corpus + golden queries.

Same documents and same queries for every strategy -- that is what makes the
comparison fair. Documents are support/policy markdown with headings, a table
and a code block, because real corpora have all three and chunkers break on
them in different ways.

Each golden query names the exact evidence span that must appear, whole, in a
retrieved chunk for the retrieval to count as a hit. A chunk that cuts the
span in half does not count, even if it is "about" the right section: the
downstream model cannot quote evidence it was never given.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Document:
    doc_id: str
    title: str
    text: str  # markdown


@dataclass(frozen=True)
class GoldenQuery:
    query: str
    doc_id: str
    section: str
    evidence: str  # exact span that must survive chunking + retrieval


DOCUMENTS: list[Document] = [
    Document(
        "refund-policy",
        "Refund Policy",
        """# Refund Policy

## Eligibility
You may request a refund within 30 days of delivery. The item must be unused
and in its original packaging. Proof of purchase is required, and the order
number must match the account that placed the order. Items returned without
an approved return label are sent back to the customer at their expense.

## Exceptions
Some products cannot be returned once opened, including earphones and
software licences. Gift cards are not refundable and cannot be exchanged for
cash. Final-sale items are marked at checkout and are excluded from returns
unless they arrive damaged or defective.

## How to request
Open the order in your account, choose the item, and describe the problem.
Attach clear photos if the item is damaged. Our team reviews the request and
emails a prepaid return label when the return is approved. Keep the tracking
receipt until the refund lands in your account.

## Processing time
Approved refunds are issued to the original payment method within 5 to 10
business days after the returned item passes inspection. Banks may take
longer to post the credit. You will receive an email when the refund is sent,
with the amount and the last four digits of the card used.
""",
    ),
    Document(
        "account-security",
        "Password and Account Security",
        """# Password and Account Security

## Password expiry
Passwords expire after 90 days and must be changed at the next sign-in. A new
password cannot repeat any of the previous five passwords. Use at least
twelve characters with a mix of letters, numbers and symbols. Never share
your password with support staff; we will never ask for it.

## Multi-factor authentication
Enable an authenticator app or a hardware key for a second factor. If you
lose your second factor, recovery codes can be used once each. Store recovery
codes offline. Resetting multi-factor authentication requires identity
verification and takes one business day for security review.

## Session timeout
Sessions end after 30 minutes of inactivity, and you must sign in again.
Signing in on a new device signs out older sessions on shared computers.
Remember-me cookies last fourteen days on personal devices only and are
revoked when the password changes.

## Locked accounts
An account is locked for 15 minutes after 5 failed sign-in attempts. After
three lockouts in one day, only a password reset by email can unlock the
account. Support cannot remove a lockout early, even for verified owners.
""",
    ),
    Document(
        "shipping-delivery",
        "Shipping and Delivery",
        """# Shipping and Delivery

## Standard delivery
Standard delivery takes 3 to 5 business days and is free on orders over $75.
Orders placed before 2 pm local time leave the warehouse the same day.
Tracking is emailed when the parcel is collected by the carrier. Weekend
orders are processed on the next business day.

## Express delivery
Express delivery arrives the next business day for orders placed before noon.
The express fee is shown at checkout and is not refunded if the carrier
attempts delivery and nobody is available. A signature is required for
express parcels worth more than five hundred dollars.

## International orders
International customers pay import duties and local taxes on delivery. Delivery
estimates exclude customs inspection, which can add several days. Some
products cannot be shipped to certain countries because of local regulations
on batteries and radio equipment.

## Damaged in transit
Report a damaged parcel within 48 hours of delivery and keep all packaging
until the claim is settled. Photograph the outer box, the shipping label and
the damaged item. We will replace the item or refund it once the carrier
confirms the damage report.
""",
    ),
    Document(
        "data-retention",
        "Data Retention and Privacy",
        """# Data Retention and Privacy

## Retention periods
We keep personal data only as long as the purpose requires. The table below
is the authoritative schedule; support agents must not promise earlier
deletion than the schedule allows.

| Record type | Retention |
| --- | --- |
| Support tickets | 2 years |
| Invoices and tax records | 7 years |
| Application logs | 90 days |
| Marketing consent records | 3 years |

## Deletion requests
You may ask us to delete your personal data at any time. Verified deletion
requests are completed within 30 days of identity verification. Some records
must be kept for tax and fraud-prevention law even after a deletion request,
and we will explain which records those are in our reply.

## Backups
Encrypted backups are retained for 35 days and then overwritten. Deleted data
may remain in backups until the backup cycle completes, but it is not restored
to production except during a disaster recovery, after which deletions are
re-applied before the service reopens.
""",
    ),
    Document(
        "api-limits",
        "API Rate Limits and Webhooks",
        """# API Rate Limits and Webhooks

## Rate limits
Each API key may make 600 requests per minute. When the limit is exceeded the
API returns HTTP 429 with a Retry-After header telling the client how many
seconds to wait. Clients must honour Retry-After and add jitter; hammering
the API during a limit window extends the window.

```python
response = client.get("/v1/orders")
if response.status_code == 429:
    wait = int(response.headers["Retry-After"])
    time.sleep(wait + random.uniform(0, 1))
```

## Webhook retries
Webhooks are delivered at least once. Failed deliveries are retried with
exponential backoff for 5 attempts over 24 hours. Your endpoint must return a
2xx response within ten seconds and must be idempotent, because the same
event can arrive twice. Events older than a day are available from the
events API for reconciliation.

## Idempotency keys
Send an Idempotency-Key header on every POST that creates a resource. Keys
are remembered for 24 hours; repeating a request with the same key returns
the original response instead of creating a duplicate. Reusing a key with a
different request body returns a 422 error.

## Signing secret rotation
Rotate webhook signing secrets from the dashboard at any time. The old secret
keeps working for seven days after rotation so receivers can deploy the new
secret without downtime. Verify the signature over the raw request body, not
over re-serialised JSON.
""",
    ),
]

GOLDEN_QUERIES: list[GoldenQuery] = [
    GoldenQuery("How long do I have to request a refund after delivery?",
                "refund-policy", "Eligibility", "within 30 days of delivery"),
    GoldenQuery("Can I get a refund for a gift card?",
                "refund-policy", "Exceptions", "Gift cards are not refundable"),
    GoldenQuery("How long until an approved refund reaches my card?",
                "refund-policy", "Processing time",
                "within 5 to 10\nbusiness days"),
    GoldenQuery("How often does my password expire?",
                "account-security", "Password expiry", "Passwords expire after 90 days"),
    GoldenQuery("What happens after too many failed sign-in attempts?",
                "account-security", "Locked accounts",
                "locked for 15 minutes after 5 failed"),
    GoldenQuery("How long before an idle session signs me out?",
                "account-security", "Session timeout", "30 minutes of inactivity"),
    GoldenQuery("When is standard shipping free?",
                "shipping-delivery", "Standard delivery", "free on orders over $75"),
    GoldenQuery("How soon must I report a parcel damaged in transit?",
                "shipping-delivery", "Damaged in transit",
                "within 48 hours of delivery"),
    GoldenQuery("How long are support tickets retained?",
                "data-retention", "Retention periods", "Support tickets | 2 years"),
    GoldenQuery("How long does a verified data deletion request take?",
                "data-retention", "Deletion requests",
                "within 30 days of identity verification"),
    GoldenQuery("How long are encrypted backups kept?",
                "data-retention", "Backups", "backups are retained for 35 days"),
    GoldenQuery("What should my client do when the API rate limit is hit?",
                "api-limits", "Rate limits", "429 with a Retry-After header"),
    GoldenQuery("How many times are failed webhooks retried?",
                "api-limits", "Webhook retries", "5 attempts over 24 hours"),
    GoldenQuery("How long is an idempotency key remembered?",
                "api-limits", "Idempotency keys", "Keys\nare remembered for 24 hours"),
]
