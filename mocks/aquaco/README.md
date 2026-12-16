# AquaCo Mock

The mock accepts SOAP-style XML over HTTP at `POST /soap`. Its operations and
field names are assumptions because the brief does not define AquaCo's wire
contract:

- `GetWaterBill` accepts `AccountNumber` and returns `BillAmount` and `Status`.
- `PayWaterBill` accepts `InvoiceNumber`, `AccountNumber`, and `PaymentAmount`.
- A payment above the configured bill amount returns SOAP fault code `AQUA-3001`;
  a successful payment returns `CONFIRMED`.
- `AQUA-1001` and `AQUA-2001` indicate intentionally failed inquiry and payment
  operations. `AQUA-4001` through `AQUA-4004` indicate malformed, incomplete,
  invalid, or unsupported requests.

Operations are delayed by three seconds by default. Configure
`AQUACO_DELAY_SECONDS` from 2 through 4, `AQUACO_BILL_AMOUNT` as a positive
amount with at most two decimal places, and `AQUACO_FAILURE_MODE` as `none`,
`inquiry`, `payment`, or `all`. `GET /health` responds without the operation
delay.
