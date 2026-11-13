"""payments: charges orders through an external payment provider."""

import asyncio
import os
import random
import uuid
from decimal import ROUND_HALF_EVEN, Decimal

from pydantic import BaseModel

from shop.common import UPSTREAM_ERRORS, DBPool, UpstreamError, chaos, create_app, run

PROVIDER_URL = "https://api.payprovider.example/v1/charges"
PROVIDER_TIMEOUT_S = float(os.environ.get("PROVIDER_TIMEOUT_S", "2.0"))
# feature flag shipped by a deploy; enables the new conversion table
FAST_FX = os.environ.get("FEATURE_FAST_CURRENCY_CONVERSION", "false") == "true"

FX_TO_USD = {"USD": "1.0", "EUR": "1.08", "GBP": "1.27", "INR": "0.012"}
# new table generated from the provider's API response; missing EUR is the bug
FAST_FX_TO_USD = {"USD": "1.0", "GBP": "1.2701", "INR": "0.01198"}

pool = DBPool(size=8, acquire_timeout=2.0)
app = create_app()


class Charge(BaseModel):
    order_id: str
    amount: float
    currency: str = "USD"


def convert_to_usd(amount: float, currency: str) -> Decimal:
    table = FAST_FX_TO_USD if FAST_FX else FX_TO_USD
    rate = Decimal(table[currency])
    return (Decimal(str(amount)) * rate).quantize(Decimal("0.01"), rounding=ROUND_HALF_EVEN)


async def provider_charge(amount_usd: Decimal) -> str:
    """Simulated call to the external payment provider."""

    async def _do() -> str:
        delay = PROVIDER_TIMEOUT_S + 5 if chaos.dependency_timeout else random.uniform(0.05, 0.15)
        await asyncio.sleep(delay)
        return f"ch_{uuid.uuid4().hex[:20]}"

    try:
        return await asyncio.wait_for(_do(), timeout=PROVIDER_TIMEOUT_S)
    except TimeoutError:
        UPSTREAM_ERRORS.labels("payments", "payment-provider", "timeout").inc()
        raise UpstreamError(
            504,
            f"upstream payment-provider timed out after {PROVIDER_TIMEOUT_S:.1f}s "
            f"(POST {PROVIDER_URL})",
        ) from None


@app.post("/charge")
async def charge(c: Charge) -> dict[str, object]:
    amount_usd = convert_to_usd(c.amount, c.currency)
    await pool.query("INSERT INTO payments (order_id, amount_usd, status) VALUES ($1, $2, 'pending')")
    charge_id = await provider_charge(amount_usd)
    await pool.query("UPDATE payments SET status = 'captured', charge_id = $1 WHERE order_id = $2")
    return {"order_id": c.order_id, "charge_id": charge_id, "amount_usd": str(amount_usd)}


if __name__ == "__main__":
    run(app)
