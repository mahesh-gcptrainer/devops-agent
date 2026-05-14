# Deploys the devops-agent as a 2nd-gen Cloud Function with a Pub/Sub trigger.
#
# Prereqs:
#   - gcloud CLI authenticated (`gcloud auth login`)
#   - Default project set or pass -ProjectId
#   - A Pub/Sub topic that Cloud Monitoring publishes uptime alerts to
#   - A service account with: roles/compute.instanceAdmin.v1,
#       roles/compute.securityAdmin, roles/aiplatform.user

param(
    [Parameter(Mandatory=$true)][string]$ProjectId,
    [Parameter(Mandatory=$true)][string]$PubSubTopic,
    [Parameter(Mandatory=$true)][string]$ServiceAccount,
    [string]$Region = "us-central1",
    [string]$FunctionName = "devops-agent",
    [string]$GeminiModel = "gemini-2.5-flash",
    [int]$MaxTurns = 10
)

$ErrorActionPreference = "Stop"

$envVars = @(
    "GCP_PROJECT_ID=$ProjectId",
    "GCP_LOCATION=$Region",
    "GEMINI_MODEL=$GeminiModel",
    "MAX_AGENT_TURNS=$MaxTurns"
) -join ","

Write-Host "Deploying $FunctionName to $ProjectId/$Region..." -ForegroundColor Cyan

gcloud functions deploy $FunctionName `
    --gen2 `
    --project=$ProjectId `
    --region=$Region `
    --runtime=python312 `
    --source=. `
    --entry-point=on_uptime_alert `
    --trigger-topic=$PubSubTopic `
    --service-account=$ServiceAccount `
    --set-env-vars=$envVars `
    --memory=512Mi `
    --timeout=300s

if ($LASTEXITCODE -ne 0) { throw "gcloud deploy failed (exit $LASTEXITCODE)" }

Write-Host "Deployed. Tail logs with:" -ForegroundColor Green
Write-Host "  gcloud functions logs read $FunctionName --gen2 --region=$Region --project=$ProjectId"
