import random
from decimal import Decimal


def balanced_amounts(account_id: int, seed: int) -> list[Decimal]:
    """Return 4 to 8 signed amounts in [-400.00, 400.00] whose running balance never drops below zero.

    Pure: the result depends only on the arguments (a local Random keyed by seed and account).
    """
    rng = random.Random(seed * 1_000_003 + account_id)
    balance = 0
    amounts = []
    for _ in range(rng.randint(4, 8)):
        cents = rng.randint(max(-40000, -balance), 40000)
        balance += cents
        amounts.append((Decimal(cents) / 100).quantize(Decimal("0.01")))
    return amounts
