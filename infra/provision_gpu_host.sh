#!/usr/bin/env bash
# Launch the GPU host that runs both vLLM (EvoCUA) and the OSWorld orchestrator.
# Run from your Mac: infra/provision_gpu_host.sh
set -euo pipefail
INFRA=$(cd "$(dirname "$0")" && pwd)
cd "$INFRA/../OSWorld"
set -a; source .env; set +a
export AWS_DEFAULT_REGION=$AWS_REGION
AWS=${AWS:-$HOME/.local/bin/aws}
INSTANCE_TYPE=${INSTANCE_TYPE:-g6e.12xlarge}   # 4x L40S 48GB, 48 vCPU (EvoCUA-32B, 30 envs); g6e.2xlarge for 8B
KEY_NAME=${KEY_NAME:-osworld-host}
KEY_PATH=$HOME/.ssh/$KEY_NAME.pem

# GPU quota (vCPUs for "Running On-Demand G and VT instances") must cover the instance
need=$($AWS ec2 describe-instance-types --instance-types "$INSTANCE_TYPE" \
  --query 'InstanceTypes[0].VCpuInfo.DefaultVCpus' --output text)
quota=$($AWS service-quotas get-service-quota --service-code ec2 --quota-code L-DB2E81BA \
  --query Quota.Value --output text)
echo "G/VT on-demand vCPU quota: $quota (need $need for $INSTANCE_TYPE)"
if [ "${quota%.*}" -lt "$need" ]; then
  echo "Quota too low. Request an increase (takes hours to days):"
  echo "  $AWS service-quotas request-service-quota-increase --service-code ec2 --quota-code L-DB2E81BA --desired-value $need"
  exit 1
fi

if ! $AWS ec2 describe-key-pairs --key-names "$KEY_NAME" >/dev/null 2>&1; then
  $AWS ec2 create-key-pair --key-name "$KEY_NAME" --query KeyMaterial --output text > "$KEY_PATH"
  chmod 400 "$KEY_PATH"
  echo "Created key pair -> $KEY_PATH"
fi

AMI=$($AWS ssm get-parameter \
  --name /aws/service/deeplearning/ami/x86_64/base-oss-nvidia-driver-gpu-ubuntu-24.04/latest/ami-id \
  --query Parameter.Value --output text)
echo "Deep Learning Base AMI: $AMI"

IID=$($AWS ec2 run-instances --image-id "$AMI" --instance-type "$INSTANCE_TYPE" \
  --key-name "$KEY_NAME" --subnet-id "$AWS_SUBNET_ID" --security-group-ids "$AWS_SECURITY_GROUP_ID" \
  --associate-public-ip-address \
  --block-device-mappings 'DeviceName=/dev/sda1,Ebs={VolumeSize=200,VolumeType=gp3,DeleteOnTermination=true}' \
  --tag-specifications 'ResourceType=instance,Tags=[{Key=Name,Value=osworld-gpu-host}]' \
  --query 'Instances[0].InstanceId' --output text)
echo "Launched $IID, waiting for it to run..."
$AWS ec2 wait instance-running --instance-ids "$IID"
IP=$($AWS ec2 describe-instances --instance-ids "$IID" \
  --query 'Reservations[0].Instances[0].PublicIpAddress' --output text)
echo "$IID $IP" > "$INFRA/.host"
echo "Host ready: ssh -i $KEY_PATH ubuntu@$IP"
echo "Stop when idle:  $AWS ec2 stop-instances --instance-ids $IID"
