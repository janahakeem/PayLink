# ElectroCo Mock v1

The mock exposes a synchronous REST/JSON contract:

- `POST /api/v1/inquiries` with `meter_number` returns a configured `bill_amount`.
- `POST /api/v1/payments` with `payment_reference`, `meter_number`, and a decimal `amount` immediately returns `confirmed`.
- `GET /health` reports service health.

Set `ELECTROCO_BILL_AMOUNT` to change the inquiry amount. Set
`ELECTROCO_FAILURE_MODE` to `inquiry`, `payment`, or `all` to make the
corresponding operation return HTTP 503; the default is `none`.

The REST paths and JSON field names are the mock's v1 contract. Payment
responses are immediate; no artificial delay is added.
