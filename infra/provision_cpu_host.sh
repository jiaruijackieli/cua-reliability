#!/usr/bin/env bash
# Launch a CPU-only runner for agents served by Bedrock (no GPU quota needed).
# It must live in the same VPC/subnet as the OSWorld client VMs, which it reaches by private IP.
# Run from your Mac: infra/provision_cpu_host.sh
set -euo pipefail
INFRA=$(cd "$(dirname "$0")" && pwd)
cd "$INFRA/../OSWorld"
set -a; source .env; set +a
export AWS_DEFAULT_REGION=$AWS_REGION
AWS=${AWS:-$HOME/.local/bin/aws}
INSTANCE_TYPE=${INSTANCE_TYPE:-c6i.2xlarge}   # 8 vCPU / 16GB, plenty for ~10 envs; m6i.4xlarge for 30+
KEY_NAME=${KEY_NAME:-osworld-host}
KEY_PATH=$HOME/.ssh/$KEY_NAME.pem

if [ -f "$INFRA/.host" ]; then
  echo "infra/.host already exists ($(cat "$INFRA/.host")). Terminate that host or delete the file first."
  exit 1
fi

if ! $AWS ec2 describe-key-pairs --key-names "$KEY_NAME" >/dev/null 2>&1; then
  $AWS ec2 create-key-pair --key-name "$KEY_NAME" --query KeyMaterial --output text > "$KEY_PATH"
  chmod 400 "$KEY_PATH"
  echo "Created key pair -> $KEY_PATH"
fi

AMI=$($AWS ssm get-parameter \
  --name /aws/service/canonical/ubuntu/server/24.04/stable/current/amd64/hvm/ebs-gp3/ami-id \
  --query Parameter.Value --output text)
echo "Ubuntu 24.04 AMI: $AMI"

IID=$($AWS ec2 run-instances --image-id "$AMI" --instance-type "$INSTANCE_TYPE" \
  --key-name "$KEY_NAME" --subnet-id "$AWS_SUBNET_ID" --security-group-ids "$AWS_SECURITY_GROUP_ID" \
  --associate-public-ip-address \
  --block-device-mappings 'DeviceName=/dev/sda1,Ebs={VolumeSize=50,VolumeType=gp3,DeleteOnTermination=true}' \
  --tag-specifications 'ResourceType=instance,Tags=[{Key=Name,Value=osworld-cpu-runner}]' \
  --query 'Instances[0].InstanceId' --output text)
echo "Launched $IID, waiting for it to run..."
$AWS ec2 wait instance-running --instance-ids "$IID"
IP=$($AWS ec2 describe-instances --instance-ids "$IID" \
  --query 'Reservations[0].Instances[0].PublicIpAddress' --output text)
echo "$IID $IP" > "$INFRA/.host"
echo "Host ready: ssh -i $KEY_PATH ubuntu@$IP"
echo "Terminate when done:  $AWS ec2 terminate-instances --instance-ids $IID && rm infra/.host"
