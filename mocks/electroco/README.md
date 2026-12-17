# ElectroCo v2 Mock

The REST/JSON mock implements the signed v2 endpoints used by
`ElectroCoAdapter`:

- `POST /api/v2/inquiries` accepts `subscriberMeter` and returns
  `billAmountPiasters` as an integer.
- `POST /api/v2/payments` accepts `transactionRef`, `subscriberMeter`, and
  positive integer `amountPiasters`. A successful request is confirmed
  immediately.
- `GET /api/v2/payments/{transactionRef}` returns the recorded payment status.
- `GET /health` reports service health.

Every v2 request must include `X-ElectroCo-Timestamp` and
`X-ElectroCo-Signature`. The signature is the lowercase HMAC-SHA256 hex digest
of `timestamp + "." + raw_request_body`, keyed by `ELECTROCO_SIGNING_SECRET`.
The mock and PayLink app must use the same secret, supplied through the
environment; no secret is stored in the checked-in JSON configuration.

Set `ELECTROCO_SIGNING_SECRET` in the shell or an untracked local `.env` file
before starting Compose. Set `ELECTROCO_BILL_AMOUNT` to a positive decimal
amount with at most two fractional digits. Set `ELECTROCO_FAILURE_MODE` to
`none`, `inquiry`, `payment`, or `all` to simulate failures. The service
responds immediately and confirms successful payments.
