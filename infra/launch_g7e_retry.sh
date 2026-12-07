#!/usr/bin/env bash
# Retry launching g7e.2xlarge pointer hosts until EC2 has capacity (InsufficientInstanceCapacity in 1b/1d, 2026-10-26).
# Usage: infra/launch_g7e_retry.sh AMI MINUTES HOST...   Tries every host each minute in us-east-1d then 1b; exits as
# soon as one launches (prints "LAUNCHED HOST INSTANCE AZ") so the caller can prepare it, or after MINUTES.
set -uo pipefail
cd "$(dirname "$0")/.."
set -a; source OSWorld/.env; set +a
AWS=~/.local/bin/aws
AMI=$1 MINUTES=$2; shift 2
end=$(( $(date +%s) + 60 * MINUTES ))
while [ "$(date +%s)" -lt "$end" ]; do
  for H in "$@"; do
    for SUB in ${AWS_SUBNET_IDS:?set AWS_SUBNET_IDS="subnet-a subnet-b"}; do
      out=$($AWS ec2 run-instances --image-id "$AMI" --instance-type g7e.2xlarge --key-name osworld-host \
        --subnet-id $SUB --security-group-ids "$AWS_SECURITY_GROUP_ID" \
        --block-device-mappings '[{"DeviceName":"/dev/sda1","Ebs":{"VolumeSize":300,"VolumeType":"gp3","Iops":3000,"Throughput":125,"DeleteOnTermination":true}}]' \
        --tag-specifications "ResourceType=instance,Tags=[{Key=Name,Value=osworld-pointer-$H}]" \
        "ResourceType=volume,Tags=[{Key=Name,Value=osworld-pointer-$H}]" \
        --query 'Instances[0].[InstanceId,Placement.AvailabilityZone]' --output text 2>&1)
      case $out in
        i-*) echo "LAUNCHED $H $out"; exit 0 ;;
        *InsufficientInstanceCapacity*) ;;
        *) echo "$(date -u +%T) $H: $out" ;;
      esac
    done
  done
  echo "$(date -u +%T) no capacity"
  sleep 60
done
echo "GAVE UP after $MINUTES min"
exit 1
