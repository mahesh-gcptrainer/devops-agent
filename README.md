# GCP VM DevOps Agent

A Gemini-powered remediation agent that runs as a 2nd-gen Cloud Function.
When a Cloud Monitoring uptime alert is published to a Pub/Sub topic, the
agent:

1. Parses the alert to identify the affected VM.
2. Checks the VM's status via the Compute Engine API.
3. If the VM is `TERMINATED`/`STOPPED`/`STOPPING`, starts it.
4. Audits firewall rules targeting the VM's network tags. Any rule with
   `disabled: true` is re-enabled.
5. Logs a short summary of observations and actions taken.

## Architecture

```
Cloud Monitoring uptime check (failed)
        │
        ▼
Notification channel (Pub/Sub)
        │
        ▼
Pub/Sub topic  ──── triggers ────►  Cloud Function (this code)
                                          │
                                          ▼
                                    Gemini (Vertex AI)
                                          │
                              function calling loop
                                          │
                                          ▼
                              Compute Engine REST API
                                (start VM, patch firewall)
```

## Files

| File | Purpose |
| --- | --- |
| `main.py` | Cloud Function entry point; decodes Pub/Sub event, calls the agent. |
| `agent.py` | Gemini agent loop with tool-calling and the system prompt. |
| `gcp_tools.py` | Compute Engine operations exposed as tools. |
| `requirements.txt` | Python dependencies. |
| `deploy.ps1` | Deploy helper (PowerShell). |
| `.env.example` | Documented environment variables. |

## Setup

### 1. Enable APIs

```powershell
gcloud services enable `
  compute.googleapis.com `
  aiplatform.googleapis.com `
  cloudfunctions.googleapis.com `
  run.googleapis.com `
  pubsub.googleapis.com `
  --project=YOUR_PROJECT_ID
```

### 2. Create a Pub/Sub topic for alerts

```powershell
gcloud pubsub topics create uptime-alerts --project=YOUR_PROJECT_ID
```

### 3. Create a Cloud Monitoring notification channel of type Pub/Sub pointing
at the topic above, then attach it to your uptime alert policy.

### 4. Service account

The function's runtime service account needs:

- `roles/compute.instanceAdmin.v1` — start VMs
- `roles/compute.securityAdmin` — patch firewall rules
- `roles/aiplatform.user` — call Gemini via Vertex AI
- `roles/logging.logWriter` — write logs
- `roles/eventarc.eventReceiver` — required for 2nd-gen Pub/Sub triggers
- `roles/run.invoker` — Eventarc invokes the underlying Cloud Run service

```powershell
$PROJECT = "YOUR_PROJECT_ID"
$SA = "devops-agent@$PROJECT.iam.gserviceaccount.com"

gcloud iam service-accounts create devops-agent --project=$PROJECT
foreach ($role in "roles/compute.instanceAdmin.v1","roles/compute.securityAdmin","roles/aiplatform.user","roles/logging.logWriter") {
    gcloud projects add-iam-policy-binding $PROJECT --member="serviceAccount:$SA" --role=$role
}
```

### 5. Deploy

For this project:

```powershell
.\deploy.ps1 `
  -ProjectId "project-e58cf72c-1408-48f1-9a6" `
  -PubSubTopic "devops-agent-topic" `
  -ServiceAccount "devops-agent@project-e58cf72c-1408-48f1-9a6.iam.gserviceaccount.com"
```

## Configuration

All configuration is via environment variables (see `.env.example`):

| Variable | Default | Purpose |
| --- | --- | --- |
| `GCP_PROJECT_ID` | _required_ | Project the agent acts on. |
| `GCP_LOCATION` | `us-central1` | Vertex AI region for Gemini. |
| `GEMINI_MODEL` | `gemini-2.5-flash` | Vertex AI Gemini model id. |
| `MAX_AGENT_TURNS` | `10` | Safety cap on tool-call iterations. |

## Local testing

```powershell
$env:GCP_PROJECT_ID = "project-e58cf72c-1408-48f1-9a6"
$env:GCP_LOCATION = "us-central1"
$env:GEMINI_MODEL = "gemini-2.5-flash"
gcloud auth application-default login

# Use functions-framework to serve locally
functions-framework --target=on_uptime_alert --signature-type=cloudevent
```

In another terminal, publish a synthetic CloudEvent that mimics a
Cloud Monitoring alert. The agent will run end-to-end against real GCP
resources — be careful which project you point it at.

## Safety notes

- The agent **only starts** VMs and **only re-enables** firewall rules. It
  never stops VMs or disables rules. This is enforced both by the system
  prompt and by the tool surface — no `stop_instance` or `disable_firewall`
  tool exists.
- The agent is scoped to a single project via `GCP_PROJECT_ID`.
- For tighter blast radius, narrow the service-account permissions to a
  specific VM or firewall set with a custom role or condition.
