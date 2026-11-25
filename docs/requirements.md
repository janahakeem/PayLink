## Problem Statement

PayLink is an Egyptian bill-payment company, similar to Fawry or Vodafone Cash. Customers pay electricity, water, mobile and internet bills from a digital wallet, either through the mobile app or at an agent's shop. Customers want to avoid queues. Billers (utility companies) want to be paid quickly and correctly.

The problem. PayLink holds customers' money, so mistakes are costly. A customer charged twice, or charged for a payment the biller never received, damages trust and may attract regulators. Today's system does not handle this well, and management wants a new backend that is:

- Correct with money. Every balance change is recorded in a ledger, and amounts use exact decimals.
- Safe when things fail. Billers can be slow, can refuse, or can reply late. The system must hold, release, retry or refund funds correctly, and it must never refund a payment whose outcome is still unknown.
- Easy to extend. A new biller, fee rule or notification channel should need only a new component and configuration, not changes to existing modules.
- Ready for peak load. It should sustain about 100 payments per second on the busiest days.

The goal is to build a secure, scalable, and flexible payment backend that manages digital wallets, processes bill payments accurately, handles failures, and integrates with different service providers while maintaining reliable financial records.

##PayLink System Stakeholders

1. Customers    Use PayLink to pay bills, manage wallets, view transactions, and receive notifications.
2. Agents    Process bill payments on behalf of customers and earn commissions.
3. System Administrators    Manage billers, services, fees, payment limits, and system configurations.
4. Billers (Service Providers)    Electricity, water, mobile, and internet companies that receive payments and provide billing information.
5. Customer Support Employees    Handle payment issues, investigate failed transactions, manage blocked accounts, and process refund requests.
6. PayLink Management    Oversee business operations, revenue, system performance, and financial reliability.
7. Development Team    Design, develop, test, deploy, and maintain the backend system.
8. Notification Providers    External SMS, email, and push notification services that deliver transaction updates.
9. Financial Regulators    Oversee compliance with financial regulations and customer fund protection.

---

### US-01 (FR-1) — Customer Registration

**Priority:** Must · **Acceptance Criteria:** 3

**User Story**

As a customer, I want to create a PayLink account so that I can use digital wallet and bill-payment services.

**Acceptance Criteria — Normal Scenarios**

| ID | Given | When | Then |
|---|---|---|---|
| N1 | a new customer | they register using a valid full name, phone number, national ID, and password | the system creates an account with Basic verification level and a daily payment limit of 5,000 EGP. |

**Acceptance Criteria — Exceptional Scenarios**

| ID | Given | When | Then |
|---|---|---|---|
| E1 | an already registered phone number or national ID | a customer attempts to register using either one | the system rejects the registration with a clear duplicate-account message. |
| E2 | missing information or invalid field formats | registration is submitted | the system rejects the request and displays the validation errors. |

### US-02 (FR-2) — Account Verification Upgrade

**Priority:** Should · **Acceptance Criteria:** 4

**User Story**

As a customer, I want to upgrade my account verification level so that I can make payments with higher daily limits.

**Acceptance Criteria — Normal Scenarios**

| ID | Given | When | Then |
|---|---|---|---|
| N1 | a customer with Basic verification | they submit their national ID and required verification documents | the system sends the request to an administrator or authorized employee for review. |
| N2 | a verification request | an authorized employee approves it | the account becomes Verified and the daily payment limit increases to 30,000 EGP. |

**Acceptance Criteria — Exceptional Scenarios**

| ID | Given | When | Then |
|---|---|---|---|
| E1 | a rejected verification request | the customer checks their account | the account remains Basic with a 5,000 EGP daily limit, and the rejection reason is displayed. |
| E2 | a rejected request | the customer submits corrected documents | the system allows a new verification request. |

### US-03 (FR-3) — View Wallet Balance and History

**Priority:** Must · **Acceptance Criteria:** 3

**User Story**

As a customer, I want to view my wallet balance and transaction history so that I can monitor my money and payments.

**Acceptance Criteria — Normal Scenarios**

| ID | Given | When | Then |
|---|---|---|---|
| N1 | a customer with an active wallet | they request wallet information | the system displays the available balance, held balance, and transaction history. |
| N2 | a payment of 350.00 EGP with a 2.50 EGP service fee | the payment reaches FundsHeld | the available balance decreases by 352.50 EGP and the held balance increases by 352.50 EGP. |
| N3 | any wallet transaction | balances are calculated | the system calculates available and held balances from their respective ledger entries using exact decimal EGP values without directly overwriting balances. |

**Acceptance Criteria — Exceptional Scenarios**

No exceptional scenario was separately specified in the supplied acceptance criteria.

### US-04 (FR-4) — Wallet Top-Up

**Priority:** Must · **Acceptance Criteria:** 5

**User Story**

As a customer, I want to add money to my wallet through a simulated card payment or an agent so that I can have enough funds to pay my bills.

**Acceptance Criteria — Normal Scenarios**

| ID | Given | When | Then |
|---|---|---|---|
| N1 | a valid simulated card top-up within the configured top-up limits | the customer submits the request | the top-up succeeds immediately and the full amount is credited to the wallet without a service fee. |
| N2 | a cash top-up through an agent | the agent confirms receiving the money | the system credits the full amount to the customer's available balance. |
| N3 | a successful top-up | the money is added | the system creates the appropriate ledger entry and audit record using exact decimal EGP values. |

**Acceptance Criteria — Exceptional Scenarios**

| ID | Given | When | Then |
|---|---|---|---|
| E1 | a top-up amount outside the separately configured minimum or maximum | the customer submits the request | the system rejects it with a clear limit-related message. |
| E2 | a failed or unconfirmed top-up | the operation is unsuccessful | no funds are credited to the wallet. |

### US-05 (FR-5) — Record Wallet Transactions in a Ledger

**Priority:** Must · **Acceptance Criteria:** 5

**User Story**

As a system administrator, I want all wallet money movements recorded in a ledger so that customer balances remain accurate and traceable.

**Acceptance Criteria — Normal Scenarios**

| ID | Given | When | Then |
|---|---|---|---|
| N1 | a wallet transaction involving a top-up, hold, charge, commission, or refund | money moves | the system creates the appropriate ledger entries using exact decimal EGP values. |
| N2 | a wallet with recorded transactions | its balance is requested | the available and held balances are calculated from their respective ledger entries instead of being directly overwritten. |
| N3 | two simultaneous payment requests from the same wallet | both arrive | the system queues them and processes them one at a time in the order received. |
| N4 | any financial movement | it is committed | the ledger movement and its audit record are saved atomically to prevent inconsistent records. |

**Acceptance Criteria — Exceptional Scenarios**

| ID | Given | When | Then |
|---|---|---|---|
| E1 | a wallet with 352.50 EGP available and two queued payments requiring 352.50 EGP each | the requests are processed | the first reserves the funds, the second becomes Rejected due to insufficient funds, and the available balance never becomes negative. |

### US-06 (FR-6) — Manage Billers and Services

**Priority:** Must · **Acceptance Criteria:** 5

**User Story**

As an administrator, I want to add, edit, and disable billers and their services so that PayLink can manage its payment providers.

**Acceptance Criteria — Normal Scenarios**

| ID | Given | When | Then |
|---|---|---|---|
| N1 | an authorized administrator | they add or update a biller or service | the system saves the configuration and makes the changes available. |
| N2 | an active biller | the administrator disables it | the system prevents new bill inquiries and payment requests for that biller. |
| N3 | any administrative change | the operation is performed | an audit record captures who made the change, when it occurred, and why. |

**Acceptance Criteria — Exceptional Scenarios**

| ID | Given | When | Then |
|---|---|---|---|
| E1 | a payment already being processed | its biller is disabled | the existing payment continues through its normal processing and confirmation stages. |
| E2 | a biller being disabled | the changes are saved | it remains visible in the catalog with an Unavailable status. |

### US-07 (FR-7) — View Available Billers

**Priority:** Must · **Acceptance Criteria:** 4

**User Story**

As a customer, I want to browse billers and their required information so that I can choose the correct payment service.

**Acceptance Criteria — Normal Scenarios**

| ID | Given | When | Then |
|---|---|---|---|
| N1 | a customer accessing the biller catalog | the list is requested | the system displays billers and their available services. |
| N2 | an active biller | the customer selects one of its services | the system displays the required input fields, such as a meter number or phone number. |

**Acceptance Criteria — Exceptional Scenarios**

| ID | Given | When | Then |
|---|---|---|---|
| E1 | a disabled biller | the customer views the catalog | the biller remains visible with an Unavailable status. |
| E2 | a disabled biller | the customer attempts to make a new inquiry or payment | the system rejects the request and displays a message explaining that the service is currently unavailable. |

---

## PayLink – Refactored User Stories (FR-8 to FR-14)

### US-08 (FR-8) — Bill Inquiry

**Priority:** Must · **Acceptance Criteria:** 5

**User Story**

As a customer, I want to check my outstanding bill before paying so that I know the amount I need to pay.

**Acceptance Criteria — Normal Scenarios**

| ID | Given | When | Then |
|---|---|---|---|
| N1 | a customer enters valid billing information | they request a bill inquiry | the system retrieves and displays the outstanding bill amount, applicable service fee, and total. |
| N2 | a biller does not support real-time inquiry | the customer wants to pay | the system allows payment without a live inquiry and informs the customer that the amount has not been verified. |
| N3 | a biller supports partial payments | the customer enters an amount different from the outstanding bill | the system follows that biller's payment rules. |

**Acceptance Criteria — Exceptional Scenarios**

| ID | Given | When | Then |
|---|---|---|---|
| E1 | a biller requires the exact outstanding amount | the customer enters a different amount | the system rejects the request with an appropriate message. |
| E2 | an unsuccessful inquiry | the biller returns an error | no wallet funds are reserved or deducted. |

### US-09 (FR-9) — Process Bill Payments

**Priority:** Must · **Acceptance Criteria:** 5

**User Story**

As a customer, I want to pay bills using my digital wallet so that I can complete payments securely and conveniently.

**Acceptance Criteria — Normal Scenarios**

| ID | Given | When | Then |
|---|---|---|---|
| N1 | a valid bill and sufficient available wallet funds | the customer starts a payment | the system reserves the bill amount plus the service fee before contacting the biller. |
| N2 | a payment of 350.00 EGP with a 2.50 EGP fee | the customer confirms payment | the system reserves exactly 352.50 EGP. |
| N3 | a customer is reviewing a payment | the payment confirmation screen appears | the bill amount, service fee, and total amount are displayed before confirmation. |
| N4 | the biller confirms successful payment | the response is received | the payment becomes Completed and the reserved funds are finalized through ledger entries. |

**Acceptance Criteria — Exceptional Scenarios**

| ID | Given | When | Then |
|---|---|---|---|
| E1 | insufficient available funds | the customer attempts payment | the request is rejected without contacting the biller or reserving money. |

### US-10 (FR-10) — Prevent Duplicate Payments

**Priority:** Must · **Acceptance Criteria:** 3

**User Story**

As a customer, I want repeated payment requests to be handled safely so that I am not charged more than once.

**Acceptance Criteria — Normal Scenarios**

| ID | Given | When | Then |
|---|---|---|---|
| N1 | an existing payment request with an idempotency key | the same request is submitted again using that key | the system returns the original payment result without creating another payment or contacting the biller again. |
| N2 | two identical requests arrive simultaneously | the system processes them | only one payment operation is created and only one wallet charge can occur. |

**Acceptance Criteria — Exceptional Scenarios**

| ID | Given | When | Then |
|---|---|---|---|
| E1 | an idempotency key has already been used with different payment details | another request uses that key | the system rejects the conflicting request. |

### US-11 (FR-11) — Manage Payment Life Cycle

**Priority:** Must · **Acceptance Criteria:** 7

**User Story**

As a system administrator, I want payments to follow a defined sequence of states so that transactions are processed consistently.

**Acceptance Criteria — Normal Scenarios**

| ID | Given | When | Then |
|---|---|---|---|
| N1 | a payment in FundsHeld | it is sent to the biller | it moves to SentToBiller. |

**Acceptance Criteria — Exceptional Scenarios**

| ID | Given | When | Then |
|---|---|---|---|
| E1 | a payment in Initiated | funds and validation checks succeed | it moves to FundsHeld; otherwise, it moves to Rejected. |
| E2 | a payment in SentToBiller | the biller responds | the payment moves to Completed, Failed, or Unknown according to the response. |
| E3 | a payment in Unknown | its final result is confirmed | it moves to Completed or Failed. |
| E4 | a payment in Failed | the reserved funds are released | it moves to Refunded. |
| E5 | a payment in Completed, Rejected, or Refunded | another state transition is attempted | the system rejects the transition because these are final states. |
| E6 | a payment in Unknown | its outcome is not yet confirmed | the system never automatically refunds it. |

### US-12 (FR-12) — Manage Wallet Holds and Fund Availability

**Priority:** Must · **Acceptance Criteria:** 5

**User Story**

As a customer, I want payment funds reserved safely while transactions are processed so that my wallet cannot be charged incorrectly.

**Acceptance Criteria — Normal Scenarios**

| ID | Given | When | Then |
|---|---|---|---|
| N1 | a payment of 350.00 EGP with a 2.50 EGP fee | the payment is initiated | the system reserves the full 352.50 EGP from the available balance into the held balance. |
| N2 | any wallet operation | balances are calculated | available and held balances equal the sum of their respective ledger entries, using exact decimal EGP values. |

**Acceptance Criteria — Exceptional Scenarios**

| ID | Given | When | Then |
|---|---|---|---|
| E1 | two simultaneous payment requests requiring 352.50 EGP each and only 352.50 EGP available | both requests are processed | only one payment can reserve the funds and the other is rejected. |
| E2 | a payment fails and its failure is confirmed | its reserved funds are released | the full held amount returns to the available balance through ledger entries. |
| E3 | a payment is Unknown | its result remains unconfirmed | its reserved funds remain held. |

### US-13 (FR-13) — Handle Payment Timeouts and Retries

**Priority:** Must · **Acceptance Criteria:** 6

**User Story**

As a customer, I want delayed payment responses to be checked automatically so that I can receive the final result without being charged twice.

**Acceptance Criteria — Normal Scenarios**

| ID | Given | When | Then |
|---|---|---|---|
| N1 | a retry confirms successful payment | the result is received | the payment moves to Completed and the reserved funds are finalized once. |

**Acceptance Criteria — Exceptional Scenarios**

| ID | Given | When | Then |
|---|---|---|---|
| E1 | a payment in SentToBiller | the biller does not respond within 10 seconds | the payment changes to Unknown and the funds remain held. |
| E2 | a payment becomes Unknown | retry processing starts | the system retries after 1, 5, and 15 minutes, measured from the time the payment became Unknown. |
| E3 | a retry confirms payment failure | the result is received | the payment moves to Failed and follows the refund process. |
| E4 | all retries fail to establish the outcome | retry processing ends | the payment remains Unknown until reconciliation confirms its actual result. |
| E5 | a payment is Unknown | retries are performed | no additional charge or duplicate payment is created. |

### US-14 (FR-14) — Handle Asynchronous Biller Callbacks

**Priority:** Must · **Acceptance Criteria:** 5

**User Story**

As a customer, I want delayed payment confirmations from billers to be processed correctly so that my payment status remains accurate.

**Acceptance Criteria — Normal Scenarios**

| ID | Given | When | Then |
|---|---|---|---|
| N1 | a TopUpNet payment has been accepted but is awaiting confirmation | a valid success callback arrives | the payment becomes Completed and the reserved funds are finalized once. |

**Acceptance Criteria — Exceptional Scenarios**

| ID | Given | When | Then |
|---|---|---|---|
| E1 | a valid failure callback arrives | the payment is still awaiting confirmation | the payment becomes Failed and the reserved funds are released through the refund process. |
| E2 | the same callback is received more than once | the system processes the duplicate | it ignores and logs the duplicate without another biller call, wallet charge, or ledger movement. |
| E3 | a callback has already established a valid final result | a conflicting callback arrives | the system preserves the first valid result and flags the conflicting callback for investigation. |
| E4 | an unauthenticated callback | it is received | the system rejects it without changing the payment status or wallet balance. |

---

## PayLink – User Stories US-15 to US-21 Requirements pack – FR-15 to FR-21

### US-15 (FR-15) — Integrate Multiple Billers

**Priority:** Must · **Acceptance Criteria:** 5

**User Story**

As an administrator, I want PayLink to support at least three billers with different communication

**Acceptance Criteria — Normal Scenarios**

| ID | Given | When | Then |
|---|---|---|---|
| N1 | ElectroCo is active in the biller catalog | a customer pays an electricity bill | PayLink communicates with ElectroCo using REST and JSON. |
| N2 | TopUpNet is active in the biller catalog | a customer requests a mobile top-up | PayLink handles its initial “accepted” response and its later asynchronous callback. |
| N3 | ElectroCo, AquaCo and TopUpNet are all active | the integrations are configured | PayLink supports three billers with three different formats. |
| N4 | NetCo is configured as an optional batch biller | FR-15 is checked | NetCo is not counted among the three required billers. |

**Acceptance Criteria — Exceptional Scenarios**

| ID | Given | When | Then |
|---|---|---|---|
| E1 | AquaCo is active in the biller catalog | a customer pays a water bill | PayLink communicates with AquaCo using SOAP-style XML and maps its error codes to PayLink’s own failure reasons. |

### US-16 (FR-16) — Calculate Payment Service Fees

**Priority:** Must · **Acceptance Criteria:** 10

**User Story**

As a customer, I want the service fee calculated correctly, so that I know the exact total before

**Acceptance Criteria — Normal Scenarios**

| ID | Given | When | Then |
|---|---|---|---|
| N1 | an electricity or water payment with no promotion | the fee is calculated | it is 2.50 EGP. |
| N2 | a top-up of 100.00 EGP | the fee is calculated | it is 1.50 EGP (1.5%). |
| N3 | a top-up of 33.33 EGP, where 1.5% is 0.49995 and rounds to 0.50 | the fee is calculated | the 1.00 EGP minimum applies and the fee is 1.00 EGP. |
| N4 | a top-up of 103.00 EGP, where 1.5% is 1.545 | the fee is calculated | it is rounded half up to 1.55 EGP. |
| N5 | an internet bill of up to and including 200.00 EGP | the fee is calculated | it is 2.00 EGP. |
| N6 | an internet bill of more than 200.00 EGP | the fee is calculated | it is 4.00 EGP. |
| N7 | a promotion for one biller from date A to date B (Africa/Cairo) | a payment is made for that biller at 00:00 on A or at 23:59:59 on B | the fee is 0 EGP. |
| N8 | the same promotion | a payment is made at 23:59:59 on the day before A, or at 00:00 on the day after B | the normal fee applies. |
| N9 | a promotion on one biller | another biller’s fee is calculated | its normal fee applies. |
| N10 | any fee or total calculation | it runs | exact decimal arithmetic is used, never floating point. |

**Acceptance Criteria — Exceptional Scenarios**

No exceptional scenario was separately specified in the supplied acceptance criteria.

### US-17 (FR-17) — Agent Payments and Commissions

**Priority:** Should · **Acceptance Criteria:** 9

**User Story**

As an agent, I want to pay bills on behalf of customers from my own wallet and earn commission, so

**Acceptance Criteria — Normal Scenarios**

| ID | Given | When | Then |
|---|---|---|---|
| N1 | an agent starts a payment for a customer | the agent submits it | the total (amount plus fee) is held and charged from the agent’s own wallet, never the customer’s. |
| N2 | an agent payment | it is created | the payment records both the agent and the customer it was made for, so support can search it (US-20). |
| N3 | an agent payment with a 2.50 EGP fee reaches Completed | commission is calculated | 1.00 EGP (40% of the fee) is credited to the agent’s wallet through a ledger entry. |
| N4 | a completed payment with a promotional fee of 0 EGP | commission is calculated | the commission is 0 EGP. |
| N5 | a commission with more than 2 decimals (40% of a 1.55 fee is 0.62) | it is calculated | it is rounded half up to 2 decimals. |

**Acceptance Criteria — Exceptional Scenarios**

| ID | Given | When | Then |
|---|---|---|---|
| E1 | the agent’s available balance is lower than the total | the payment is submitted | it is Rejected with an insufficient-funds reason. |
| E2 | a payment in Initiated, FundsHeld, SentToBiller, Unknown, Failed, Rejected or Refunded | commission eligibility is checked | no commission is credited. |
| E3 | a payment already Completed | a duplicate confirmation arrives | no extra commission is credited. |
| E4 | an agent payment that ends Failed | the hold is released | the full held amount returns to the agent’s wallet. |

### US-18 (FR-18) — Enforce Payment Limits

**Priority:** Must · **Acceptance Criteria:** 7

**User Story**

As a customer or agent, I want my payments checked against account limits, so that transactions

**Acceptance Criteria — Normal Scenarios**

| ID | Given | When | Then |
|---|---|---|---|
| N1 | amounts of exactly 5.00 and exactly 10,000.00 EGP | they are validated | they pass the single-payment check. |
| N2 | the day’s total would land exactly on the limit | the payment is validated | it passes the daily-limit check. |
| N3 | a payment made by an agent | limits are checked | the agent’s own verification level and daily total apply, not the customer’s. |

**Acceptance Criteria — Exceptional Scenarios**

| ID | Given | When | Then |
|---|---|---|---|
| E1 | a payment amount below 5.00 or above 10,000.00 EGP | it is submitted | it is Rejected with a single-payment-limit reason. |
| E2 | a Basic account (5,000 EGP daily) or a Verified account (30,000 EGP daily) | a payment would push the day’s total (Africa/Cairo day) above the limit | it is Rejected with a daily-limit reason. |
| E3 | earlier payments that are Completed, FundsHeld, SentToBiller or Unknown | the daily total is computed | they are counted. |
| E4 | earlier payments that are Failed, Rejected or Refunded | the daily total is computed | they are not counted. |

### US-19 (FR-19) — Detect Excessive Payment Activity

**Priority:** Should · **Acceptance Criteria:** 5

**User Story**

As a system administrator, I want excessive payment activity detected automatically, so that

**Acceptance Criteria — Normal Scenarios**

| ID | Given | When | Then |
|---|---|---|---|
| N1 | a request replayed with the same idempotency key | velocity is counted | it is not counted again and returns the original result. |
| N2 | the 10 minutes have passed | a new valid payment is submitted | the velocity block no longer stops it. |
| N3 | a payment made by an agent | velocity is counted | the agent’s own request counter is used, and a velocity block on the agent stops all of that agent’s payments. |

**Acceptance Criteria — Exceptional Scenarios**

| ID | Given | When | Then |
|---|---|---|---|
| E1 | an account with 5 requests in the last 60 seconds | a 6th reaches the fraud check | it is Rejected and the account gets a 10-minute velocity block. |
| E2 | an account under a velocity block | another payment is submitted | it is rejected without holding funds or calling a biller, and the block is not extended. |

### US-20 (FR-20) — Search and Review Payments

**Priority:** Must · **Acceptance Criteria:** 4

**User Story**

As a customer support employee, I want to search payments by reference, so that I can investigate

**Acceptance Criteria — Normal Scenarios**

| ID | Given | When | Then |
|---|---|---|---|
| N1 | an existing reference | authorized support searches | the payment details, current status and full state history are shown. |
| N2 | a payment with retries, callbacks or refunds | support opens its history | those events and the related ledger entries are visible. |

**Acceptance Criteria — Exceptional Scenarios**

| ID | Given | When | Then |
|---|---|---|---|
| E1 | a reference that does not exist | support searches | a clear not-found response is returned. |
| E2 | a user without the support role | they search | access is denied. |

### US-21 (FR-21) — Block and Unblock Accounts

**Priority:** Should · **Acceptance Criteria:** 7

**User Story**

As a support employee, I want to block and unblock customer and agent accounts, so that I can

**Acceptance Criteria — Normal Scenarios**

| ID | Given | When | Then |
|---|---|---|---|
| N1 | a manual block | authorized support unblocks it | payments are accepted again, subject to normal validation. |
| N2 | any manual block or unblock | it is saved | an audit entry records the employee, timestamp and reason. |

**Acceptance Criteria — Exceptional Scenarios**

| ID | Given | When | Then |
|---|---|---|---|
| E1 | an active account | authorized support blocks it with a reason | a manual block is recorded and the account’s new payment requests are rejected. |
| E2 | an account with a velocity block | support tries to unblock it | the velocity block stays and the response says when it expires. |
| E3 | an account with both block types | support removes the manual block | payments stay rejected until the velocity block expires. |
| E4 | a blocked agent | the agent submits a payment for any customer | it is rejected, even if that customer’s own account is not blocked. |
| E5 | a blocked customer account | an agent submits a payment on that customer’s behalf | the payment is not rejected for that reason, because only the paying agent’s account is checked. |

### US-22 (FR-22) — Send Payment Notifications

**Priority:** Must · **Acceptance Criteria:** 5

**User Story**

As a customer, I want to receive SMS and push notifications about the final result of my payment so that I know whether it succeeded or failed.

**Acceptance Criteria — Normal Scenarios**

| ID | Given | When | Then |
|---|---|---|---|
| N1 | a payment reaches Completed | the final result is recorded | the system sends an SMS and a push notification confirming success. |
| N2 | any notification is sent | it is created | it uses the message template for its event type and channel. |

**Acceptance Criteria — Exceptional Scenarios**

| ID | Given | When | Then |
|---|---|---|---|
| E1 | a payment reaches Failed | the failure is confirmed | the system sends an SMS and a push notification stating a clear failure reason. |
| E2 | a payment is Completed | the SMS provider is unavailable | the payment stays Completed, the charge is not reversed, and the failed SMS is passed to the retry process (US-23). |
| E3 | a payment is Completed | the push provider is unavailable | the payment stays Completed and the failed push is passed to the retry process (US-23). |

### US-23 (FR-23) — Retry Failed Notifications

**Priority:** Should · **Acceptance Criteria:** 7

**User Story**

As a system administrator, I want failed notifications retried automatically so that temporary delivery problems do not stop customers from receiving important updates.

**Acceptance Criteria — Normal Scenarios**

| ID | Given | When | Then |
|---|---|---|---|
| N1 | a retry succeeds | successful delivery is confirmed by the notification provider | no further retries are performed for that notification channel and its status is marked Delivered. |

**Acceptance Criteria — Exceptional Scenarios**

| ID | Given | When | Then |
|---|---|---|---|
| E1 | an SMS, email or push notification delivery fails | the notification service handles the failure | it retries up to 3 times, after 10 seconds, 1 minute and 5 minutes (values stored in configuration). |
| E2 | the system runs under the test profile | a notification fails | retries use the configured test intervals (10 ms, 20 ms, 30 ms) instead of the production intervals, with no change to the retry logic itself. |
| E3 | a notification still fails after the 3rd retry | all retry attempts are exhausted | the notification channel is marked Undelivered and the final delivery outcome is logged. |
| E4 | a payment is already Completed | its notification delivery fails or becomes Undelivered | the payment remains Completed, no new charge is created, and no additional biller call is made. |
| E5 | one notification channel fails | retries are performed | each notification channel is handled independently, and failures in one channel do not block delivery or retries in other channels. |
| E6 | a notification delivery attempt fails | the failure is recorded | the system logs the notification channel, attempt number, failure reason, and delivery status. |

### US-24 (FR-24) — Update Fees and Limits

**Priority:** Should · **Acceptance Criteria:** 6

**User Story**

As an administrator, I want to update fees and limits at runtime without redeploying so that business rules can change quickly while old transactions stay correct.

**Acceptance Criteria — Normal Scenarios**

| ID | Given | When | Then |
|---|---|---|---|
| N1 | an authorized administrator | they update a fee or limit with a reason code | the change is saved and applies only to transactions started afterward, with no redeployment. |
| N2 | a transaction was created before a change | its fee, limit or commission is shown or recalculated | the values in force when it was created are used (historical calculations are preserved). |
| N3 | a successful change | it is saved | an audit entry records the administrator, time, reason code, and old and new values. |

**Acceptance Criteria — Exceptional Scenarios**

| ID | Given | When | Then |
|---|---|---|---|
| E1 | a fresh system start | it initializes | it is seeded with the brief's values (limits, fees, commission, velocity, timeouts) from configuration. |
| E2 | an invalid value (negative, non-decimal, or minimum above maximum) | an administrator submits it | it is rejected with a clear error and nothing is saved. |
| E3 | an unauthorized user | they try to change configuration | the change is rejected. |

### US-25 (FR-25) — Audit Financial and Administrative Actions

**Priority:** Must · **Acceptance Criteria:** 6

**User Story**

As a system administrator, I want every money movement and administrative action logged with who initiated it and why so that all actions can be traced and reviewed.

**Acceptance Criteria — Normal Scenarios**

| ID | Given | When | Then |
|---|---|---|---|
| N1 | any money movement (top-up, hold, final charge, release, refund, fee, commission) | it occurs | an audit record is created with the time, the initiator identity and a structured reason code. |
| N2 | an administrative action (fee change, biller disabled, account blocked or unblocked) | it occurs | the same audit details are recorded. |
| N3 | an action by a customer, agent or administrator | it is audited | "who" is that person's ID and role. |
| N4 | a financial operation | its audit coverage is checked | each ledger entry has a matching audit record (100% coverage). |

**Acceptance Criteria — Exceptional Scenarios**

| ID | Given | When | Then |
|---|---|---|---|
| E1 | an automated action (biller callback, retry job, reconciliation job) | it is audited | "who" is a system identity (e.g. SYSTEM:RetryScheduler, SYSTEM:BillerCallback:TopUpNet) and "why" is a reason code (e.g. BILLER_CONFIRMED, TIMEOUT_REQUERY). |
| E2 | an audit record exists | anyone tries to edit or delete it | the attempt is rejected (append-only). |

### US-26 (FR-26) — Generate Daily Reconciliation Reports

**Priority:** Should · **Acceptance Criteria:** 9

**User Story**

As a support employee, I want daily reconciliation reports so that I can find differences between PayLink's records and the billers' records, without funds being released on uncertain data.

**Acceptance Criteria — Normal Scenarios**

| ID | Given | When | Then |
|---|---|---|---|
| N1 | a biller's daily settlement file | reconciliation runs | the file is validated first (all records parsed, totals match, file date is correct). |
| N2 | the file is complete and valid | reconciliation runs | it is treated as authoritative, compared with PayLink's transactions, and a difference report is generated. |

**Acceptance Criteria — Exceptional Scenarios**

| ID | Given | When | Then |
|---|---|---|---|
| E1 | the file is incomplete, corrupt or has mismatched totals or date | reconciliation runs | it is flagged for support, no payment state changes, and no held funds are released. |
| E2 | a payment is Failed in PayLink but listed as received in a valid file | reconciliation runs | the mismatch is flagged for support and the payment state is not changed. |
| E3 | a payment is listed in a valid file but not found in PayLink | reconciliation runs | it is flagged as an unmatched biller record. |
| E4 | a payment is Unknown | a valid file shows the biller received it | it moves to Completed and the hold is finalized. |
| E5 | a payment is Unknown | a valid file shows no payment was received | it moves to Failed, and the held funds are released through the Failed-to-Refunded transition. |
| E6 | a payment is Unknown | no valid file is available | it stays Unknown with the funds still held. |
| E7 | the same file is submitted twice | reconciliation runs again | no duplicate state changes or ledger entries occur. |

### US-27 (FR-27) — Request Refunds for Completed Payments

**Priority:** Could · **Acceptance Criteria:** 8

**User Story**

As a customer, I want to request a refund for a completed payment so that I can recover the bill amount when a refund is justified and approved.

**Acceptance Criteria — Normal Scenarios**

| ID | Given | When | Then |
|---|---|---|---|
| N1 | a Pending request | an authorized support employee approves it | the full bill amount (excluding the service fee) is credited to the customer's wallet through separate compensating ledger entries, with an audit record. |
| N2 | a refund is approved | it is recorded | the payment stays Completed and the refund is tracked as a separate financial operation (no Completed-to-Refunded transition). |

**Acceptance Criteria — Exceptional Scenarios**

| ID | Given | When | Then |
|---|---|---|---|
| E1 | a payment is Completed | the customer submits a refund request | the request is recorded as Pending for support review and no money moves. |
| E2 | a payment already has a refund request (any status) | the customer submits another | it is rejected (one request per payment). |
| E3 | a payment is not Completed | a refund request is submitted | it is rejected. |
| E4 | a refund is approved | it is processed | the service fee already earned by PayLink and any agent commission already credited are not reversed. |
| E5 | a Pending request | support rejects it with a reason | the customer is informed, no wallet credit is made, and the decision is audited. |
| E6 | an unauthorized user | they try to approve or reject a request | the action is denied. |

### US-28 (FR-28) — View Daily Financial Statistics

**Priority:** Could · **Acceptance Criteria:** 5

**User Story**

As an administrator, I want to view daily payment and financial statistics so that I can monitor PayLink's performance.

**Acceptance Criteria — Normal Scenarios**

| ID | Given | When | Then |
|---|---|---|---|
| N1 | a selected date | the report is generated | the reporting day is the Egypt-local day (Africa/Cairo, 00:00:00 to 23:59:59). |
| N2 | recorded transactions for that day | an authorized administrator opens the report | it shows service fees earned, commissions paid and totals grouped by biller. |
| N3 | the report is generated | monetary totals are calculated | they use exact decimal EGP values and match the ledger. |

**Acceptance Criteria — Exceptional Scenarios**

| ID | Given | When | Then |
|---|---|---|---|
| E1 | transactions in different states | totals are calculated | Completed, Pending (including Unknown), Failed and Refunded are reported as separate metrics, and Pending and Refunded amounts are not mixed into the Completed totals. |
| E2 | an unauthorized user | they request the report | access is denied. |

---

## PayLink Non-Functional Requirements (NFR-1 to NFR-8)

Phase 1 requirements pack: measurable non-functional requirements for the PayLink bill-payment backend.

| ID | Quality | Measurable requirement | Metric and target | How you measure it |
|---|---|---|---|---|
| NFR-1 | Correctness | Under concurrent and duplicate requests, no money is charged twice and no wallet goes negative. | Duplicate charges = 0. Negative balances = 0. Wallets where the balance does not equal the sum of ledger entries = 0. | Send 200 identical requests with the same idempotency key, and 50 simultaneous payments against a wallet that covers only one. Check the database afterwards. |
| NFR-2 | Performance | The payment API stays fast and reliable under sustained load. | At 100 payments/second for 60 seconds: p95 response time ≤ 1,000 ms and error rate < 1%. | Load test with k6 or JMeter against the mock billers, run in CI or locally. Save the report. |
| NFR-3 | Resilience | An outage at one biller does not stop payments to others. | During a 2-minute ElectroCo outage under load, payments to AquaCo and TopUpNet succeed ≥ 99%. Payments to ElectroCo become Unknown or Failed within 10.5 s (10 s timeout plus margin). | Stop or slow the ElectroCo mock during a load run and measure success rates per biller. |
| NFR-4 | Modifiability | Adding a biller changes only the Biller Integration module and configuration. | Files changed outside the Biller Integration module and configuration = 0 when adding a test biller. | Add a dummy biller in a separate commit, then check the changed files with git diff --name-only. Repeat for the ElectroCo v2 change in Phase 2. |
| NFR-5 | Auditability | Every money movement and admin action has an audit record. | Ledger entries or admin actions without an audit record = 0. Each audit record has actor, timestamp, and reason, with none empty. | After a test run of 1,000 payments and admin actions, run a query that joins ledger and audit tables and expect zero rows. First confirm the query catches a planted row. |
| NFR-6 | Testability | Domain logic is covered well enough to trust changes. | Line coverage ≥ 70% on domain packages. The CI build fails below this. All 8 hard-case tests pass. | JaCoCo, coverage.py, or Istanbul (depending on your stack), run in the pipeline. Show the report and the test results. |
| NFR-7 | Reconciliation accuracy | Every line in a nightly settlement file is compared with PayLink's records, and every mismatch appears in the daily report. | Lines compared = 100% of lines in the file. Mismatches missing from the report = 0. | Generate a settlement file with 1,000 payments and plant 10 differences (wrong amount, missing payment, and a payment PayLink marks Failed but the biller lists as paid). Run reconciliation and check that the report lists exactly those 10 and no others. |
| NFR-8 | Notification reliability | A failed SMS or email is retried exactly 3 times, then marked undelivered. | Retry attempts = 3 after the first failure. Final status = undelivered for 100% of permanently failing messages. | Configure a mock SMS provider that always returns an error. Send 20 notifications and count the provider calls per message (expect 4: one attempt plus 3 retries). Check that all 20 end as undelivered. |

### How to make a requirement measurable:

Each requirement needs four parts: what is measured (metric), the threshold (target), the conditions (load, outage, number of requests), and how it is checked (test, tool, or query). If you can't name the test or tool that proves it, the requirement is still vague. "The system should be fast" is not measurable. "p95 ≤ 1,000 ms at 100 requests/second for 60 seconds" is.

p95 (95th percentile response time) is the response time that 95% of requests finish within. The slowest 5% can take longer.

For example, if NFR-2 says "p95 ≤ 1,000 ms," then 95 out of every 100 payment requests must finish in 1 second or less. The remaining 5% may be slower.

**Illustration for NFR-5 in how you measure it:**

We expect zero rows because the query looks for missing audit records. Each row it returns is a money movement or admin action that has no audit trail, which violates NFR-5.

The query typically works like this:

```sql
SELECT l.id
FROM ledger_entries l
LEFT JOIN audit_log a ON a.entity_id = l.id
WHERE a.id IS NULL;
```

A LEFT JOIN keeps every ledger entry, and WHERE a.id IS NULL keeps only the ones with no matching audit row. If the system works, every entry has an audit record, so the result is empty.

---

## Functional Requirements FR-1 to FR-25

A consolidated, consistently formatted reference of the clarification questions and decisions recorded in the supplied list.

Formatting note: Repeated questions have been consolidated under their relevant requirement. Requirements with no related question in the supplied source are identified explicitly.

### FR-1 — Customer Registration

| Question | Decision |
|---|---|
| Q1. What information should customers provide when registering? | Customers must provide their full name, phone number, national ID, and password. |
| Q2. How should the system prevent duplicate accounts? | Both the phone number and national ID must be unique. |
| Q3. Should the system verify the customer's phone number and national ID during registration, or only check that the information is provided and unique? | The system validates required fields and their formats and checks uniqueness. Additional identity verification is handled through the account verification process. |

### FR-2 — Account Verification Upgrade

| Question | Decision |
|---|---|
| Q4. How should a customer upgrade from Basic to Verified? | The customer must submit their national ID and verification documents. |
| Q5. Who should approve the verification upgrade? | An administrator or authorized employee must approve the upgrade. |
| Q6. What happens if an administrator rejects a customer's verification documents? | The customer remains at Basic level, retains the 5,000 EGP daily limit, receives the rejection reason, and can resubmit corrected documents. |

### FR-3 — No clarification question recorded

No clarification question or decision for this requirement was found in the supplied list.

### FR-4 — Wallet Top-Up

| Question | Decision |
|---|---|
| Q7. What should be the minimum and maximum amount customers can add to their wallets? | Wallet top-up limits must be configured separately. The exact minimum and maximum values are still to be determined. |
| Q8. Should adding money to a PayLink wallet have a service fee, or should the entire deposited amount be credited to the wallet? | Wallet funding has no service fee. The full deposited amount is credited to the customer's wallet. |
| Q9. How should wallet top-ups be confirmed? | Simulated card top-ups succeed immediately. Agent cash top-ups require the agent to confirm receipt of the cash. The wallet is credited only after the appropriate confirmation. |

### FR-5 — Wallet Ledger and Transactions

| Question | Decision |
|---|---|
| Q10. How should wallet balances be recorded and calculated? | Use separate available and held ledger entries. Balances are calculated from ledger entries using exact decimal EGP values and must never be directly overwritten. |
| Q11. How should the system handle two simultaneous payments that could exceed the wallet balance? | Queue payments and process them one at a time. Recheck available funds before each hold and commit ledger movements atomically. Only payments with sufficient available funds can reserve money; the available balance must never become negative. |
| Q12. If several payments are queued for the same wallet, should the system process them in the order received? | Yes. Process requests in first-in, first-out (FIFO) order for each wallet, checking available funds before each payment. |

### FR-6 — Biller Management

| Question | Decision |
|---|---|
| Q13. What should happen to payments already in progress when an administrator disables a biller? | Disabling a biller affects new transactions only. Existing payments continue through their normal processing and reconciliation stages. |
| Q14. Should disabling a biller also remove it from the customer-facing catalog? | No. Keep the biller visible, show it as Unavailable, and disable new payments. |
| Q15. Should customers still be able to inquire about bills when a biller is disabled, or should both inquiries and payments be unavailable? | Disabled billers remain visible with an Unavailable status. Customers cannot make new inquiries or payments through them until reactivation. Existing payments continue. |

### FR-7 — No clarification question recorded

No clarification question or decision for this requirement was found in the supplied list.

### FR-8 — Bill Inquiry

| Question | Decision |
|---|---|
| What should be displayed after an inquiry? | Display the bill amount, fee, and total. |
| What if the biller does not support real-time inquiry? | Allow payment, but warn the customer that the amount has not been verified. |
| Are partial payments allowed? | Allow partial payments only if the biller supports them. |
| What if the biller requires an exact amount? | Reject any amount that differs from the required exact amount. |
| What if the inquiry fails? | Do not reserve or deduct any money. |

### FR-9 — Process Bill Payments

| Question | Decision |
|---|---|
| When should funds be reserved? | Reserve funds before contacting the biller. |
| Should the fee be included in the reserved amount? | Yes. Reserve the bill amount plus the fee. |
| Should customers see the total before confirming? | Yes. Display the total before the customer confirms the payment. |
| What if the wallet has insufficient funds? | Reject the payment without contacting the biller. |

### FR-10 — Prevent Duplicate Payments

| Question | Decision |
|---|---|
| What if the same request is submitted twice? | Return the original result without creating another payment. |
| What if the same idempotency key is used with different details? | Reject the request. |
| What if identical requests arrive simultaneously? | Process only one payment. |

### FR-11 — Manage Payment Life Cycle

| Question | Decision |
|---|---|
| Which payment statuses should be used? | Use Initiated, FundsHeld, SentToBiller, Completed, Failed, Unknown, Rejected, and Refunded. |
| Can Unknown payments be refunded automatically? | No. Wait for confirmation. |
| Which statuses are final? | Completed, Rejected, and Refunded. |
| What happens after a confirmed failure? | Move the payment to Failed, then to Refunded when the held funds are released. |

### FR-12 — Manage Wallet Holds and Fund Availability

| Question | Decision |
|---|---|
| How are funds reserved? | Move the amount from available funds to held funds. |
| What if two payments happen simultaneously? | Allow only payments covered by the available funds. |
| What happens after a confirmed failure? | Release the held funds back to available funds. |
| What happens when the payment status is Unknown? | Keep the funds held. |
| How are wallet balances calculated? | Calculate balances from ledger entries, using exact EGP decimal values. |

### FR-13 — Handle Payment Timeouts and Retries

| Question | Decision |
|---|---|
| When does a payment become Unknown? | After 10 seconds without a response from the biller. |
| When should retries happen? | Retry after 1 minute, 5 minutes, and 15 minutes. |
| What if a retry confirms success? | Complete the payment and finalize the hold once. |
| What if all retries fail to confirm the result? | Keep the payment Unknown until reconciliation. |
| Should retries create new payments? | No. Retries must not create new payment records. |

### FR-14 — Handle Asynchronous Biller Callbacks

| Question | Decision |
|---|---|
| What happens after a success callback? | Complete the payment and finalize the hold once. |
| What happens after a failure callback? | Mark the payment Failed and release the held funds. |
| What happens with duplicate callbacks? | Ignore and log duplicate callbacks. |
| What if callbacks conflict? | Keep the first valid result and flag the conflict. |
| What if a callback is unauthenticated? | Reject it without changing the payment or wallet status. |

### FR-15 — Biller Coverage / NetCo

| Question | Decision |
|---|---|
| Does NetCo count as one of the three billers in FR-15 if it has no live inquiry? | No. NetCo is optional and batch-only; it is not counted in FR-15's “three billers”. |

### FR-16 — Mobile Top-Up Fee and Promotions

| Question | Decision |
|---|---|
| How should the 1.5% top-up fee be rounded? | Round half up to 2 decimal places, then apply the minimum fee of 1.00 EGP. |
| What timezone and boundaries should apply to promotions? | Use Africa/Cairo time. The promotion starts at 00:00 inclusive and ends at 23:59:59 inclusive on the specified dates. |

### FR-17 — Agent Payments and Commission

| Question | Decision |
|---|---|
| Which wallet does an agent payment come from? | The payment comes from the agent's own wallet. Commission is credited to the agent's wallet only after the payment reaches Completed. |
| Whose limits, velocity checks, and block status apply to an agent payment? | Apply these checks to the owner of the debited wallet, which is the agent. The customer's block status is ignored when the agent pays for them. |
| How should agent commission be rounded? | Round commission half up to 2 decimal places, like fees. |
| Is customer consent required for an agent payment? | No. A customer consent step is not required because the customer's wallet is never debited. |

### FR-18 — Daily Payment Limits

| Question | Decision |
|---|---|
| Which payments count toward the daily limit? | Count Completed payments and in-progress payments (FundsHeld, SentToBiller, and Unknown). Failed, Rejected, and Refunded payments do not count. |
| How is a day defined for the daily limit? | Use the Africa/Cairo calendar day. |
| Do daily limits apply to the bill amount or the bill amount plus fee? | Limits apply to the bill amount, not the fee. |
| Whose limit applies to an agent payment? | Apply the limit of the owner of the debited wallet, which is the agent. |

### FR-19 — Fraud / Velocity Checks

| Question | Decision |
|---|---|
| What counts toward “more than 5 payments in 60 seconds”? | Count every request that reaches the fraud check. A duplicate replay using the same idempotency key is not counted again. |
| What time window is used for the velocity check? | Use a sliding 60-second window. |
| Do requests rejected during a block extend the block? | No. Requests rejected during a block do not extend it. |
| Whose velocity check applies to an agent payment? | Apply the velocity check to the owner of the debited wallet, which is the agent. |

### FR-20 — No clarification question recorded

No clarification question or decision for this requirement was found in the supplied list.

### FR-21 — Payment Blocking

| Question | Decision |
|---|---|
| How do manual and automatic blocks interact? | Treat them as two separate block types. Either type rejects payments, and each is removed only through its own removal process. |
| Who can lift each type of block? | Support can lift manual blocks only. A velocity block expires automatically after 10 minutes. |
| Whose block status applies to an agent payment? | Use the block status of the owner of the debited wallet, which is the agent. The customer's block status is ignored when an agent pays for them. |

### FR-22 — Push Notifications

| Question | Decision |
|---|---|
| How should push notification failures behave? | Retry push notifications 3 times, like SMS and email. After the retries are exhausted, mark the notification Undelivered. |

### FR-23 — Notification Retry Timing

| Question | Decision |
|---|---|
| What should the delay be between notification retries? | In production, retry after 10 seconds, then 1 minute, then 5 minutes. In the test profile, use 10 ms, then 20 ms, then 30 ms. Both schedules are configurable. |

### FR-24 — Business Values and Administration

| Question | Decision |
|---|---|
| The brief describes business values as both “fixed” and “editable by admins”. How should this be reconciled? | Seed the values at startup. Authorized administrators can edit them at runtime without redeployment. Past transactions retain the fee and limit values that were in force when they were created. |

### FR-25 — Audit Trail — Actor and Reason

| Question | Decision |
|---|---|
| What do “who” and “why” mean for automated actions such as callbacks, retries, and scheduled jobs? | “Who” is a customer, agent, administrator, or system identity (for example, SYSTEM:RetryScheduler). “Why” is a structured reason code. |