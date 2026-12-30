# Hear for Alexa

The Python backend of the Hear Alexa skill. Hear lets people find and play audio from
independent creators and talking newspapers using only their voice.

The skill runs on AWS Lambda as a container image, supports the `en-GB` locale, and is
deployed with AWS SAM through GitHub Actions.

- [What listeners can do](#what-listeners-can-do)
- [Quick start](#quick-start)
- [How it works](#how-it-works)
- [Project layout](#project-layout)
- [Tests and checks](#tests-and-checks)
- [Configuration](#configuration)
- [Deployment](#deployment)
- [Troubleshooting](#troubleshooting)

## What listeners can do

| Feature | Example phrases |
|---|---|
| Search | "find content about the Roman Empire", "play the latest sport" |
| Choose a source | "play from a talking newspaper", "find creators in York" |
| Discover | "what's trending", "play recommendations", "play local content" |
| Control playback | "speed up", "rewind", "fast forward", "start over" |
| Learn more | "what's this about", "who made this" |
| Follow | "follow this creator", "unfollow this creator" |
| Respond | "rate this recording", "report this content" |
| Get updates | "check my updates", "turn on notifications" |
| Personalise | "change my location to Dorking", "set up my account" |

The invocation name is "hear media service" in production and "test development" in
development. Every intent and sample phrase is in [`en-GB.json`](en-GB.json).

## Quick start

You need Python 3.12, the version used by CI and the Lambda image.

```sh
python3.12 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt pytest pytest-asyncio ruff mypy vulture "boto3-stubs[essential]"
cp .env.example .env
python -m pytest -q
```

The tests need no API keys or AWS access.

To see the skill answer a launch request without calling the Hear API, run:

```sh
HEAR_API_URL= python - <<'PY'
import asyncio, json
from src.application import Application

user = {"userId": "local-user"}
app = {"applicationId": "local-skill"}
event = {
    "version": "1.0",
    "session": {"new": True, "sessionId": "local", "application": app, "user": user},
    "context": {"System": {"application": app, "user": user, "device": {"deviceId": "local"}}},
    "request": {
        "type": "LaunchRequest",
        "requestId": "local",
        "timestamp": "2026-01-01T00:00:00Z",
        "locale": "en-GB",
    },
}
print(json.dumps(asyncio.run(Application.build_skill().invoke(event, None)), indent=2))
PY
```

Warnings about the listener lookup and the unset DynamoDB table are expected. State is
kept in memory while `HEAR_DDB_TABLE` is empty.

To call the real services, set `HEAR_API_KEY` in `.env` and drop `HEAR_API_URL=` from the
command. **Development and production share the same Hear backend**, so use a test
listener. Never commit `.env`.

## How it works

```mermaid
flowchart LR
    Alexa <--> Skill[Skill Lambda]
    Skill --> Resolver[Resolver API]
    Skill --> Hear[Hear API]
    Skill <--> DB[(DynamoDB)]
    DB -- stream --> Relay[Outbox relay Lambda]
    DB -- every 5 minutes --> Recovery[Outbox recovery Lambda]
    Relay --> Queue[[SQS]]
    Recovery --> Queue
    Queue --> Consumer[Outbound Lambda]
    Consumer --> Webhook[Hear backend webhook]
```

### Handling a request

1. **Interceptors** set the time limit, identify the listener, load their state, and send
   search phrases to the resolver, which turns speech into topics, sources, and places.
2. **Gates** get the first chance to answer. They handle unfinished conversations, such as
   onboarding, feedback, or a search waiting for a yes or no.
3. **Controllers** handle everything else, one class per kind of request.
4. The listener's state is saved before the response goes back to Alexa.

[`src/registry.py`](src/registry.py) sets the order. Order matters: the first handler that
accepts a request handles it.

### Lambda functions

All four functions use the same image with a different handler from
[`main.py`](main.py). `<stage>` is `dev` or `prod`.

| Function | Handler | Purpose |
|---|---|---|
| `Hear-Python-<stage>` | `main.handler` | Answers Alexa |
| `Hear-Outbox-Relay-Python-<stage>` | `main.outbox_relay_handler` | Moves new events from DynamoDB to SQS |
| `Hear-Outbox-Recovery-Python-<stage>` | `main.outbox_recovery_handler` | Retries events that were not relayed |
| `Hear-Outbound-Python-<stage>` | `main.outbound_handler` | Sends events from SQS to the backend webhook |

### External APIs

All calls are `POST` requests with an `X-Api-Key` header. Hear API paths are relative to
`HEAR_API_URL` and start with `HEAR_API_PATH_PREFIX`, which is `alexa` by default in every
deployment.

| Path | Used for |
|---|---|
| `/alexa/search` | Finding content |
| `/alexa/availability` | Finding sources and what they have published |
| `/alexa/listeners/resolve`, `/sync`, `/register` | Listener identity and profile |
| `/alexa/listeners/follows/check` | Checking whether a listener follows a source |
| `/alexa/notification` | Reading and updating the notification inbox |
| `/resolve` on `HEAR_RESOLVER_URL` | Understanding search phrases |

This service does not send push notifications. It only records the listener's preference
and reads their inbox.

### Listener state

DynamoDB holds one item per listener and scope, so each kind of state expires separately:

| Scope | Holds | Default lifetime |
|---|---|---|
| `CORE` | Location, onboarding, and preferences | 180 days |
| `PLAYBACK` | Current recording and queue | 30 days |
| `DIALOG` | The question the listener is answering | 24 hours |
| `CACHE` | Recent listening history | 90 days |

### Events

Events are written to an outbox in the listener state table and delivered in the
background, so a slow backend does not delay the reply to the listener.

| Group | Events |
|---|---|
| Playback | `playback.started`, `.progress`, `.nearly_finished`, `.paused`, `.resumed`, `.stopped`, `.finished`, `.failed` |
| Feedback | `feedback.given` |
| Follows | `user.followed_creator`, `user.unfollowed_creator`, `user.followed_organization`, `user.unfollowed_organization` |
| Reports | `user.reported_content`, `user.reported_creator` |
| Notifications | `notifications.enabled`, `notifications.disabled` |

An event can be delivered more than once, so the receiver must ignore an `eventId` it has
already processed. Requests are signed in `x-webhook-signature` as `t=<timestamp>,v1=<hash>`,
where the hash is the HMAC-SHA256 of `<timestamp>.<body>` using `WEBHOOK_OUTBOUND_SECRET`.
The payload is defined in
[`schemas/backend-event.schema.json`](schemas/backend-event.schema.json).

## Project layout

```text
main.py            Lambda entry points
config/            Settings and Alexa permission scopes
src/
  application.py   Builds the skill
  container.py     Creates and connects dependencies
  registry.py      Handler and interceptor order
  controllers/     Alexa intent and AudioPlayer handlers
  middleware/      Interceptors and conversation gates
  alexa/           Dialogue, speech, and playback workflows
  models/          Domain models and rules
  services/        Identity, listener sync, events, outbox, and logging
  clients/         HTTP and SQS clients
  database/        DynamoDB and in-memory storage
  constants/       Shared values
  utils/           Helpers
tests/             Unit tests, shared fixtures, and helpers
en-GB.json         Alexa interaction model
schemas/           JSON schemas for requests and events
scripts/           Deployment and verification scripts
deploy/            IAM policies
template.yaml      AWS SAM stack
samconfig.toml     SAM settings for each environment
```

To add a voice command, add the intent and its phrases to `en-GB.json`, write a handler in
`src/controllers/`, register it in `src/registry.py`, and add tests.

## Tests and checks

CI runs these before every deployment:

```sh
python -m compileall -q main.py src config
python -m ruff check src tests scripts --select E4,E7,E9,F,I
python -m vulture src --min-confidence 80
python -m mypy --follow-imports=skip src
python -m pytest -q
```

Unit tests cannot reach the network; the fixtures in `tests/conftest.py` block it.

## Configuration

[`config/__init__.py`](config/__init__.py) defines every setting and its default.
[`.env.example`](.env.example) lists the values for local use. Code in `src/` reads settings
from there, not from the environment.

| Variables | Purpose |
|---|---|
| `HEAR_API_*` | Hear API URL, key, path prefix, timeout, and retries |
| `HEAR_RESOLVER_*` | Resolver URL, timeout, locale, and cache |
| `HEAR_HTTP_*` | Connection pool and circuit breaker |
| `HEAR_DDB_*`, `HEAR_PERSISTENCE_*` | Listener state storage |
| `HEAR_IDENTITY_*`, `HEAR_CANONICAL_IDENTITY_ENABLED` | Listener identity lookup |
| `SQS_OUT_QUEUE_URL`, `HEAR_OUTBOX_*`, `WEBHOOK_OUTBOUND_*` | Outbound events |
| `HEAR_FEEDBACK_*`, `HEAR_PLAYBACK_*`, `HEAR_*_STEP_MS` | Feedback and playback behaviour |
| `SENTRY_*`, `POWERTOOLS_*`, `HEAR_LOGGING_ENABLED` | Diagnostics |

The skill does not start in AWS unless these are set: `HEAR_API_URL`, `HEAR_API_KEY`,
`HEAR_DDB_TABLE`, `WEBHOOK_OUTBOUND_URL`, `WEBHOOK_OUTBOUND_SECRET`, and
`SQS_OUT_QUEUE_URL`. The SAM stack fills in the table and queue.

## Deployment

> [!WARNING]
> Every push to `main` deploys to production once the checks pass.

| Workflow | Runs on | Result |
|---|---|---|
| [`deploy-main.yml`](.github/workflows/deploy-main.yml) | Pull request to `main` | Checks only |
| [`deploy-main.yml`](.github/workflows/deploy-main.yml) | Push to `main`, or manually from `main` | Deploys production |
| [`deploy-develop.yml`](.github/workflows/deploy-develop.yml) | Manually from `main` | Deploys development and runs live checks |

A production push uploads the Alexa interaction model only when `en-GB.json` has changed.
Manual runs and development deployments always upload it.

### GitHub configuration

Create GitHub environments named `development` and `production`. Names end in `_DEV`
or `_PROD`.

| Type | Name | Notes |
|---|---|---|
| Secret | `AWS_DEPLOY_ROLE_ARN_DEV`, `AWS_DEPLOY_ROLE_ARN_PROD` | Role created by `scripts/setup-github-oidc.sh` |
| Secret | `ALEXA_LWA_CLIENT_ID_*`, `ALEXA_LWA_CLIENT_SECRET_*`, `ALEXA_REFRESH_TOKEN_*` | Used to upload the interaction model |
| Secret | `HEAR_API_KEY_PROD`, `WEBHOOK_OUTBOUND_SECRET_PROD` | Required in production |
| Secret | `SENTRY_DSN_PROD` | Optional |
| Variable | `ALEXA_SKILL_ID_*` | Required |
| Variable | `ALEXA_SKILL_ID_PROD_LEGACY` | Optional; keeps a previous skill authorised during a switch |
| Variable | `STACK_NAME_*`, `SHORT_STAGE_*` | Required for development; production defaults to `hear-py-prod` and `prod` |
| Variable | `AWS_REGION_*`, `ECR_REPO_*`, `HEAR_API_URL_*`, `HEAR_API_PATH_PREFIX_*`, `WEBHOOK_OUTBOUND_URL_*`, `HEAR_LOGGING_ENABLED_*`, `CANONICAL_IDENTITY_ENABLED_*`, `PROVISIONED_CONCURRENCY_*` | Optional; defaults are in the workflows |

Development reads `HEAR_API_KEY`, `WEBHOOK_OUTBOUND_SECRET`, and `SENTRY_DSN` from
encrypted SSM parameters under `/hear/development/`. Set `SSM_PARAMETER_PREFIX_DEV` to
use another prefix.

The deployment itself does not fail if `WEBHOOK_OUTBOUND_SECRET` is missing, but the skill
will not start without it.

### Manual deployment

`scripts/deploy-live.ps1` builds the current checkout, deploys it, and runs the
resolver health check. It needs PowerShell, Docker, the AWS CLI, the SAM CLI, and the
secrets above in SSM under `/hear/<environment>/`.

```powershell
./scripts/deploy-live.ps1 -Environment development -AlexaSkillId "<skill-id>"
./scripts/deploy-live.ps1 -Environment production -AlexaSkillId "<skill-id>" -ConfirmProduction
```

## Troubleshooting

| Problem | What to check |
|---|---|
| `Invalid runtime configuration` in the logs | The message names each missing or invalid setting |
| `A durable DynamoDB table is required` | `HEAR_DDB_TABLE` is empty, or the driver is `memory`, in a deployed environment |
| Searches fail or are misunderstood | Run the resolver check below |
| Events do not reach the backend | Look for messages in `hear-outbox-relay-<environment>-dlq` and `hear-alexa-events-<environment>-dlq` |
| A test fails with `Live network access is forbidden` | Replace the real call with a stub |

Check that a deployed skill can reach the resolver. A healthy skill returns `"ok": true`:

```sh
aws lambda invoke --function-name Hear-Python-dev --region eu-west-1 \
  --cli-binary-format raw-in-base64-out \
  --payload '{"diagnostic":"resolver"}' /dev/stdout
```

Logs for each function are in CloudWatch under `/aws/lambda/<function name>`.
`template.yaml` also defines CloudWatch alarms for errors, throttling, slow responses, and
stuck events.
