import uuid  ## generate unique identifiers for the system accounts

FEE_INCOME_USER_ID = uuid.UUID("00000000-0000-0000-0000-000000000001")
FEE_INCOME_WALLET_ID = uuid.UUID("00000000-0000-0000-0000-000000000101")

BILLER_SETTLEMENT_USER_ID = uuid.UUID("00000000-0000-0000-0000-000000000002")
BILLER_SETTLEMENT_WALLET_ID = uuid.UUID("00000000-0000-0000-0000-000000000102")

## the system accounts are used to manage the fee income and biller settlement transactions. These accounts are not associated with any real user, but are used to track the fees and settlements in the system.
