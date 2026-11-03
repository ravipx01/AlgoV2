#!/usr/bin/env bash
# EC2 on/off schedule for the AlgoV2 prod server (cost saving).
#
# Runs the server only Mon-Fri 07:55 -> 19:30 IST; off nights + weekends.
# Uses EventBridge Scheduler (free tier: 14M invocations/mo) calling
# EC2 StartInstances / StopInstances directly. No Lambda.
#
# Why 07:55-19:30 (not earlier stop): cron on the server runs jobs from
# 08:30 (token refresh) to 18:45 Fri (walk_forward, ~10 min). Live
# momentum_atr trades at 09:17 and late-fill checks run 09:40/10:15/11:15/13:15;
# main runner 14:55; GTT/health 15:35-15:45; backup 16:30; shadow 17:15;
# universe 18:05 (+18:30 Fri). Stopping earlier silently skips these.
#
# Run from AWS CloudShell (ap-south-1) or any machine with admin AWS CLI:
#   bash ec2_schedule.sh            # create/update schedules
#   bash ec2_schedule.sh --remove   # delete schedules (server back to 24x7)
#   bash ec2_schedule.sh --status   # show schedules + instance state
set -euo pipefail

REGION="ap-south-1"
INSTANCE_ID="i-0e1095825d0cf2817"
PUBLIC_IP="3.109.104.170"
TZ_NAME="Asia/Kolkata"
START_CRON="cron(55 7 ? * MON-FRI *)"
STOP_CRON="cron(30 19 ? * MON-FRI *)"
ROLE_NAME="AlgoV2Ec2SchedulerRole"
START_NAME="algov2-ec2-start"
STOP_NAME="algov2-ec2-stop"

aws_() { aws --region "$REGION" "$@"; }

if [[ "${1:-}" == "--remove" ]]; then
  aws_ scheduler delete-schedule --name "$START_NAME" || true
  aws_ scheduler delete-schedule --name "$STOP_NAME" || true
  echo "Schedules removed. Start the server manually if it is stopped:"
  echo "  aws --region $REGION ec2 start-instances --instance-ids $INSTANCE_ID"
  exit 0
fi

if [[ "${1:-}" == "--status" ]]; then
  for n in "$START_NAME" "$STOP_NAME"; do
    aws_ scheduler get-schedule --name "$n" \
      --query '{Name:Name,State:State,Cron:ScheduleExpression,TZ:ScheduleExpressionTimezone}' \
      --output table || echo "$n: not found"
  done
  aws_ ec2 describe-instances --instance-ids "$INSTANCE_ID" \
    --query 'Reservations[0].Instances[0].{State:State.Name,PublicIp:PublicIpAddress}' --output table
  exit 0
fi

# Safety: a non-Elastic public IP changes on every stop/start, which breaks
# the broker static-IP whitelist and every SSH/deploy note. Refuse to proceed.
if ! aws_ ec2 describe-addresses --public-ips "$PUBLIC_IP" \
     --query "Addresses[0].InstanceId" --output text 2>/dev/null | grep -q "$INSTANCE_ID"; then
  echo "ABORT: $PUBLIC_IP is not an Elastic IP attached to $INSTANCE_ID."
  echo "Stop/start would change the server IP. Allocate + associate an Elastic IP first."
  exit 1
fi

ACCOUNT_ID=$(aws sts get-caller-identity --query Account --output text)
INSTANCE_ARN="arn:aws:ec2:${REGION}:${ACCOUNT_ID}:instance/${INSTANCE_ID}"

if ! aws iam get-role --role-name "$ROLE_NAME" >/dev/null 2>&1; then
  aws iam create-role --role-name "$ROLE_NAME" --assume-role-policy-document '{
    "Version": "2012-10-17",
    "Statement": [{"Effect": "Allow",
                   "Principal": {"Service": "scheduler.amazonaws.com"},
                   "Action": "sts:AssumeRole",
                   "Condition": {"StringEquals": {"aws:SourceAccount": "'"$ACCOUNT_ID"'"}}}]
  }' >/dev/null
  echo "Created role $ROLE_NAME"
fi
aws iam put-role-policy --role-name "$ROLE_NAME" --policy-name ec2-start-stop --policy-document '{
  "Version": "2012-10-17",
  "Statement": [{"Effect": "Allow",
                 "Action": ["ec2:StartInstances", "ec2:StopInstances"],
                 "Resource": "'"$INSTANCE_ARN"'"}]
}'
ROLE_ARN="arn:aws:iam::${ACCOUNT_ID}:role/${ROLE_NAME}"
sleep 10  # IAM propagation

upsert() {  # name cron api
  local name=$1 cron=$2 api=$3 verb
  local target='{"Arn":"arn:aws:scheduler:::aws-sdk:ec2:'"$api"'","RoleArn":"'"$ROLE_ARN"'","Input":"{\"InstanceIds\":[\"'"$INSTANCE_ID"'\"]}","RetryPolicy":{"MaximumRetryAttempts":3,"MaximumEventAgeInSeconds":900}}'
  if aws_ scheduler get-schedule --name "$name" >/dev/null 2>&1; then verb=update-schedule; else verb=create-schedule; fi
  aws_ scheduler "$verb" --name "$name" \
    --schedule-expression "$cron" --schedule-expression-timezone "$TZ_NAME" \
    --flexible-time-window Mode=OFF --target "$target" --state ENABLED >/dev/null
  echo "$verb $name: $cron $TZ_NAME"
}

upsert "$START_NAME" "$START_CRON" startInstances
upsert "$STOP_NAME"  "$STOP_CRON"  stopInstances
echo "Done. Verify: bash $0 --status"
