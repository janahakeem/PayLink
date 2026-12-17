# TopUpNet Mock

The REST/JSON mock accepts `POST /api/v1/payments` with `clientReference`,
`mobileNumber`, `topupAmount`, and `callbackUrl`. It responds with HTTP 202 and
`status: accepted`, then posts a callback containing the same client reference,
a unique `eventId`, and `status: success` or `failed`.

The field names and endpoint are assumptions because the brief does not define
TopUpNet's wire contract. The callback delay defaults to 250 ms. Configure
`TOPUPNET_CALLBACK_RESULT` as `success` or `failed`,
`TOPUPNET_DUPLICATE_CALLBACK` as `true` or `false`, and
`TOPUPNET_CALLBACK_DELAY_SECONDS` between greater than 0 and 60. Set
`TOPUPNET_FAILURE_MODE` to `accept` to fail before acceptance or `callback` to
accept and later send a failed callback; `all` fails before acceptance.
`GET /health` reports service health.

For authenticated callbacks, set `TOPUPNET_CALLBACK_SECRET` (or the shared
`BILLER_CALLBACK_SECRET` fallback) in the environment of both PayLink and the
mock. Docker Compose passes these settings to both services. The mock sends the
secret in `X-Callback-Secret` only to the trusted callback URL; a different
destination is rejected before acceptance. Compose uses
`http://app:8000/api/v1/payments/callbacks/TOPUPNET`; when running the mock
directly, set `TOPUPNET_TRUSTED_CALLBACK_URL` if the default local API URL
does not match your configuration. With no secret configured, callbacks remain
unauthenticated for the local demo; do not use this mode in production.
