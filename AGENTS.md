# ZERO Agent contributor instructions

- Write user-facing documentation in Korean. Keep external facts tied to exact source URLs and retrieval dates.
- Do not invent real users, payouts, successful refunds, benchmark results, API permissions, or current contest builder capabilities.
- Synthetic records are allowed only in isolated tests, clearly marked as test fixtures. Never seed them as live opportunities.
- Never commit .env, credentials, raw coupon barcodes, personal documents, local SQLite files, logs, or generated private artifacts.
- Use one shared opportunity model and workflow. Add data sources as adapters; do not fork entire agent products per domain.
- Monetary amounts use Decimal. Unknown eligibility, reward, payout probability, currency conversion, and provider cost remain unknown.
- External side effects require an explicit implementation, permission checks and idempotency. Approval is not proof of execution or payment.
- Tests must verify behavior (unknown handling, budgets, source failures, approvals, data provenance), not mirror implementation.
- Keep HTTP adapters injectable with httpx.MockTransport. Unit tests must not require API keys or network.
- Read docs/architecture.md and .env.example before changing configuration contracts.
