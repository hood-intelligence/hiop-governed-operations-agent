[CmdletBinding()]
param(
    [Parameter(Mandatory=$true)][string]$TaskRoleName,
    [Parameter(Mandatory=$true)][string]$BedrockModelArn,
    [Parameter(Mandatory=$true)][string]$CognitoIssuer,
    [Parameter(Mandatory=$true)][string]$CognitoAppClientId
)
$ErrorActionPreference = "Stop"
$Profile = "hood-intelligence-nonprod"
$Region = "us-east-1"
$Stack = "hiop-customer-bot-gateway-nonprod"

Write-Host "Verifying AWS identity for profile $Profile in $Region..."
$identity = aws sts get-caller-identity --profile $Profile --region $Region | ConvertFrom-Json
if (-not $identity.Account) { throw "AWS identity could not be verified." }
Write-Host ("AWS account verified: " + $identity.Account)

$template = Join-Path $PSScriptRoot "..\infra\customer-bot-gateway.yaml"
if (-not (Test-Path $template)) { throw "CloudFormation template not found: $template" }

aws cloudformation deploy --profile $Profile --region $Region --stack-name $Stack --template-file $template --capabilities CAPABILITY_IAM --parameter-overrides "TaskRoleName=$TaskRoleName" "BedrockModelArn=$BedrockModelArn" "CognitoIssuer=$CognitoIssuer" "CognitoAppClientId=$CognitoAppClientId"
if ($LASTEXITCODE -ne 0) { throw "Nonproduction CloudFormation deployment failed." }

aws cloudformation describe-stacks --profile $Profile --region $Region --stack-name $Stack --query "Stacks[0].Outputs" --output table
if ($LASTEXITCODE -ne 0) { throw "Unable to verify deployed stack outputs." }
