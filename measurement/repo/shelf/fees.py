import settings


def late_fee_cents(due_day, day_back):
    days_late = max(0, day_back - due_day)
    return min(days_late * settings.LATE_FEE_CENTS_PER_DAY, settings.FEE_CAP_CENTS)
