# Customer AI and Bot Connectivity

## Scope in this increment

- AWS Bedrock is the configured Strands model provider; the deterministic demo model is no longer selected by default.
- Customer access tokens are verified against the configured Cognito issuer and app client.
- The tenant identifier is read only from the verified token claim; callers cannot select another tenant with a request field.
- Customer bot metadata is stored in DynamoDB. Bot credentials are stored in Secrets Manager and never returned by the API.
- REST bot endpoints must use HTTPS and resolve only to public IP addresses at registration.
- All outbound bot traffic is forced through `HIOP_BOT_EGRESS_PROXY`; direct egress is disabled. The proxy must enforce DNS resolution and deny private, loopback, link-local, multicast, reserved, and cloud metadata destinations on every connection, including redirects (redirects are disabled by the client).
- Connection tests are read-only GET requests to `/health`.
- Bot calls are currently restricted to registered `read:<tool>` capabilities. Side-effecting bot actions fail closed with `crushia_policy_required_for_side_effecting_bot_actions`. A declared capability is not authority.

## Required AWS configuration

- `AWS_REGION=us-east-1`
- `HIOP_BOT_REGISTRY_TABLE`: DynamoDB table with partition key `tenant_id` (String) and sort key `bot_id` (String), on-demand billing and encryption at rest.
- `HIOP_BOT_EGRESS_PROXY`: HTTPS URL for a managed egress proxy that enforces destination IP policy on every connection. This is mandatory; without it bot health checks and invocations fail closed. Do not point this at an unrestricted forward proxy.
- `HIOP_COGNITO_ISSUER`: exact Cognito user-pool issuer URL.
- `HIOP_COGNITO_APP_CLIENT_ID`: Cognito app client ID used for customer access tokens.
- `HIOP_COGNITO_TENANT_CLAIM`: tenant claim name; defaults to `custom:tenant_id`.

### Cognito access-token tenant claim (required)

The existing user pool must be configured to emit the tenant identifier in the **access token**, not only the ID token. Configure a Cognito Pre Token Generation trigger using event version `V2_0` (or a compatible supported version for access-token customization). In the trigger response, set `claimsAndScopeOverrideDetails.accessTokenGeneration.claimsToAddOrOverride` with the trusted server-side tenant mapping for the authenticated subject, for example `{ "custom:tenant_id": "tenant_123" }`. The tenant value must come from an authoritative user-to-tenant membership record; never copy it from a client request or user-editable sign-up attribute. Attach the trigger to the HIOP customer user pool and verify a freshly issued access token contains `token_use=access`, the expected `client_id`, and the tenant claim before enabling `/api/bots` or `/api/ai/chat`.
- `HIOP_BEDROCK_MODEL_ID`: approved Bedrock model ID available in the selected AWS region.
- IAM task role permissions: `dynamodb:GetItem`, `dynamodb:PutItem`, `dynamodb:Query`, `dynamodb:DeleteItem`, `dynamodb:UpdateItem` on the bot table; `secretsmanager:CreateSecret`, `GetSecretValue`, `DeleteSecret` scoped to `hiop/customer-bots/*`; Bedrock invoke permission scoped to the approved model.

## API

All routes require `Authorization: Bearer <Cognito access token>`.

- `POST /api/bots` — register a REST bot: `{name, endpoint, capabilities, credential}`.
- `GET /api/bots` — list bots in the caller's tenant.
- `POST /api/bots/{bot_id}/test` — test the bot's `/health` endpoint.
- `POST /api/bots/{bot_id}/invoke` — invoke a registered read-only capability: `{capability, input}`.
- `DELETE /api/bots/{bot_id}` — disconnect and delete the credential secret.

The customer credential is accepted only at registration and stored in Secrets Manager. It is never written to DynamoDB or returned in API responses.

## Not enabled by this increment

- Side-effecting bot invocation: requires a tenant-scoped CRUSHIA policy, fresh PERMIT, one-time dispatch token, and Fossil receipt.
- MCP transport, webhook subscriptions, and customer UI workflow.
- MCP transport, webhook subscriptions, and customer UI workflow.
- AWS resource creation/deployment and production activation. No production resources are changed by this code change.
