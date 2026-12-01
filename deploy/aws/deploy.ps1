<#
.SYNOPSIS
  Deploy LifeAnchor to AWS ECS Fargate + ECR + RDS PostgreSQL in your selected Region.
#>
param(
    [Parameter(Mandatory = $true)][string]$VpcId,
    [Parameter(Mandatory = $true)][string[]]$SubnetIds,
    [string]$StackName = "lifeanchor",
    [string]$Region = (aws configure get region),
    [string]$GmailMode = "unconfigured",
    [string]$GmailSecretArn = "",
    [string]$ElevenLabsSecretArn = "",
    [string]$N8nWebhookUrl = "",
    [string]$N8nSecretArn = ""
)

$ErrorActionPreference = "Stop"
if (-not $Region) {
    throw "No AWS Region configured. Run 'aws configure' or pass -Region <your-selected-region>."
}

$SubnetCsv = $SubnetIds -join ","
$Template = Join-Path $PSScriptRoot "cloudformation.yaml"

Write-Host "1/3 Provisioning ECR, RDS PostgreSQL, ALB, and ECS Cluster in $Region..."
aws cloudformation deploy `
    --region $Region `
    --template-file $Template `
    --stack-name $StackName `
    --capabilities CAPABILITY_IAM `
    --parameter-overrides `
        "VpcId=$VpcId" `
        "SubnetIds=$SubnetCsv" `
        "DesiredCount=0" `
        "GmailMode=$GmailMode" `
        "GmailSecretArn=$GmailSecretArn" `
        "ElevenLabsSecretArn=$ElevenLabsSecretArn" `
        "N8nWebhookUrl=$N8nWebhookUrl" `
        "N8nSecretArn=$N8nSecretArn"

$EcrUri = aws cloudformation describe-stacks `
    --region $Region `
    --stack-name $StackName `
    --query "Stacks[0].Outputs[?OutputKey=='ECRRepositoryUri'].OutputValue" `
    --output text
$Registry = $EcrUri.Split("/")[0]

Write-Host "2/3 Building and pushing linux/amd64 container image to $EcrUri..."
aws ecr get-login-password --region $Region | docker login --username AWS --password-stdin $Registry
docker build --platform linux/amd64 -t lifeanchor:latest (Resolve-Path (Join-Path $PSScriptRoot "..\.."))
docker tag lifeanchor:latest "${EcrUri}:latest"
docker push "${EcrUri}:latest"

Write-Host "3/3 Scaling ECS Fargate service to DesiredCount=1..."
aws cloudformation deploy `
    --region $Region `
    --template-file $Template `
    --stack-name $StackName `
    --capabilities CAPABILITY_IAM `
    --parameter-overrides `
        "VpcId=$VpcId" `
        "SubnetIds=$SubnetCsv" `
        "DesiredCount=1" `
        "GmailMode=$GmailMode" `
        "GmailSecretArn=$GmailSecretArn" `
        "ElevenLabsSecretArn=$ElevenLabsSecretArn" `
        "N8nWebhookUrl=$N8nWebhookUrl" `
        "N8nSecretArn=$N8nSecretArn"

$ServiceUrl = aws cloudformation describe-stacks `
    --region $Region `
    --stack-name $StackName `
    --query "Stacks[0].Outputs[?OutputKey=='ServiceURL'].OutputValue" `
    --output text
Write-Host "Deployment complete! Service URL: $ServiceUrl"
