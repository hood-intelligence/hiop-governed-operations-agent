# Customer AI and Bot Connectivity

## Scope in this increment

- AWS Bedrock is the configured Strands model provider; the deterministic demo model is no longer selected by default.
- Customer access tokens are verified against the configured Cognito issuer and app client.
- The tenant identifier is read only from the verified token claim; callers cannot select another tenant with a request field.
- Customer bot metadata is stored in DynamoDB. Bot credentials are stored in Secrets Manager and never returned by the API.
- REST bot endpoints must use HTTPS and resolve only to public IP addresses.
- Connection tests are read-only GET requests to `/health`.
- Bot calls are currently restricted to registered `read:<tool>` capabilities. Side-effecting bot actions fail closed with `crushia_policy_required_for_side_effecting_bot_actions`. A declared capability is not authority.

## Required AWS configuration

- `AWS_REGION=us-east-1`
- `HIOP_BOT_REGISTRY_TABLE`: DynamoDB table with partition key `tenant_id` (String) and sort key `bot_id` (String), on-demand billing and encryption at rest.
- `HIOP_COGNITO_ISSUER`: exact Cognito user-pool issuer URL.
- `HIOP_COGNITO_APP_CLIENT_ID`: Cognito app client ID used for customer access tokens.
- `HIOP_COGNITO_TENANT_CLAIM`: tenant claim name; defaults to `custom:tenant_id`.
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
- AWS resource creation/deployment and production activation. No production resources are changed by this code change.
