#!/usr/bin/env bash
# Launch an Ubuntu EC2 instance with Docker, as in DS2022 class 09.
# Run on your computer after starting the Learner Lab and updating ~/.aws/credentials.
#   bash cloud/launch_ec2.sh
set -euo pipefail
cd "$(dirname "$0")"

AMI=ami-0b6d9d3d33ba97d99   # Ubuntu Server 26.04 LTS, us-east-1 (class 07/09)
REGION=${AWS_REGION:-us-east-1}
SG_NAME=launch-wizard-1

SG_ID=$(aws ec2 describe-security-groups --region "$REGION" \
  --filters "Name=group-name,Values=$SG_NAME" \
  --query 'SecurityGroups[0].GroupId' --output text 2>/dev/null || true)
if [ -z "$SG_ID" ] || [ "$SG_ID" = "None" ]; then
  SG_ID=$(aws ec2 create-security-group --region "$REGION" --group-name "$SG_NAME" \
    --description "SSH from anywhere" --query GroupId --output text)
  aws ec2 authorize-security-group-ingress --region "$REGION" --group-id "$SG_ID" \
    --protocol tcp --port 22 --cidr 0.0.0.0/0 >/dev/null
fi

IID=$(aws ec2 run-instances --region "$REGION" \
  --image-id "$AMI" --instance-type t3.micro --key-name vockey \
  --security-group-ids "$SG_ID" \
  --iam-instance-profile Name=LabInstanceProfile \
  --metadata-options "HttpTokens=required,HttpPutResponseHopLimit=2,HttpEndpoint=enabled" \
  --block-device-mappings 'DeviceName=/dev/sda1,Ebs={VolumeSize=20,VolumeType=gp3}' \
  --user-data file://user_data_docker.sh \
  --tag-specifications 'ResourceType=instance,Tags=[{Key=Name,Value=airports-etl}]' \
  --query 'Instances[0].InstanceId' --output text)
aws ec2 wait instance-running --region "$REGION" --instance-ids "$IID"
IP=$(aws ec2 describe-instances --region "$REGION" --instance-ids "$IID" \
  --query 'Reservations[0].Instances[0].PublicIpAddress' --output text)

echo "Instance: $IID   Public IP: $IP"
echo "Run the pipeline:  bash cloud/deploy.sh $IP"
echo "Connect:           ssh -i ~/.ssh/labsuser.pem ubuntu@$IP"
echo "Terminate:         aws ec2 terminate-instances --region $REGION --instance-ids $IID"
