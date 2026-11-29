#!/bin/bash

# Creates everything needed for the deployment from AWS CloudShell
# (the terminal at the bottom of the AWS console), in the region selected in the console:
#   1. a key pair for SSH (saved as ~/online-cinema-key.pem in CloudShell);
#   2. a security group: port 80 for everyone, port 22 only for EC2 Instance Connect;
#   3. an Ubuntu 24.04 t3.small instance with a 30 GB disk, which runs
#      commands/bootstrap_ec2.sh on first boot (swap, Docker, project, containers);
#   4. an Elastic IP attached to the instance.
# At the end it prints the address of the API and the login for /docs.
#
# Usage in CloudShell:
#   curl -fsSL https://raw.githubusercontent.com/KorJ4/py-fastapi-homework-5-ec2-deploy-task/main/commands/launch_ec2.sh | bash

set -euo pipefail

NAME="online-cinema"
INSTANCE_TYPE="${INSTANCE_TYPE:-t3.small}"
REPO_RAW="https://raw.githubusercontent.com/KorJ4/py-fastapi-homework-5-ec2-deploy-task/main"
REGION="${AWS_REGION:-$(aws configure get region)}"
export AWS_DEFAULT_REGION="$REGION"
echo "Region: ${REGION}"

existing="$(aws ec2 describe-instances \
    --filters "Name=tag:Name,Values=${NAME}" "Name=instance-state-name,Values=pending,running,stopping,stopped" \
    --query 'Reservations[].Instances[].InstanceId' --output text)"
if [ -n "$existing" ]; then
    echo "An instance named ${NAME} already exists: ${existing}. Nothing was created."
    exit 1
fi

echo "1/4 Ubuntu 24.04 image"
ami_id="$(aws ssm get-parameter \
    --name /aws/service/canonical/ubuntu/server/24.04/stable/current/amd64/hvm/ebs-gp3/ami-id \
    --query Parameter.Value --output text)"

echo "2/4 Key pair and security group"
key_file="${HOME}/${NAME}-key.pem"
if ! aws ec2 describe-key-pairs --key-names "${NAME}-key" > /dev/null 2>&1; then
    aws ec2 create-key-pair --key-name "${NAME}-key" --key-type rsa --key-format pem \
        --query KeyMaterial --output text > "$key_file"
    chmod 400 "$key_file"
fi

vpc_id="$(aws ec2 describe-vpcs --filters Name=is-default,Values=true --query 'Vpcs[0].VpcId' --output text)"
sg_id="$(aws ec2 describe-security-groups \
    --filters "Name=group-name,Values=${NAME}-sg" "Name=vpc-id,Values=${vpc_id}" \
    --query 'SecurityGroups[0].GroupId' --output text)"
if [ "$sg_id" = "None" ]; then
    sg_id="$(aws ec2 create-security-group --group-name "${NAME}-sg" \
        --description "Online Cinema: HTTP for everyone, SSH from EC2 Instance Connect" \
        --vpc-id "$vpc_id" --query GroupId --output text)"
    aws ec2 authorize-security-group-ingress --group-id "$sg_id" \
        --protocol tcp --port 80 --cidr 0.0.0.0/0 > /dev/null
    connect_list="$(aws ec2 describe-managed-prefix-lists \
        --filters "Name=prefix-list-name,Values=com.amazonaws.${REGION}.ec2-instance-connect" \
        --query 'PrefixLists[0].PrefixListId' --output text)"
    if [ "$connect_list" != "None" ]; then
        aws ec2 authorize-security-group-ingress --group-id "$sg_id" \
            --ip-permissions "IpProtocol=tcp,FromPort=22,ToPort=22,PrefixListIds=[{PrefixListId=${connect_list}}]" \
            > /dev/null
    fi
fi

echo "3/4 Instance ${INSTANCE_TYPE}"
docs_password="$(openssl rand -hex 12)"
user_data="$(mktemp)"
cat > "$user_data" << EOF
#!/bin/bash
export API_USER=mate_user API_PASSWORD=${docs_password}
curl -fsSL ${REPO_RAW}/commands/bootstrap_ec2.sh | bash
EOF

instance_id="$(aws ec2 run-instances \
    --image-id "$ami_id" \
    --instance-type "$INSTANCE_TYPE" \
    --credit-specification CpuCredits=standard \
    --key-name "${NAME}-key" \
    --security-group-ids "$sg_id" \
    --block-device-mappings 'DeviceName=/dev/sda1,Ebs={VolumeSize=30,VolumeType=gp3,DeleteOnTermination=true}' \
    --user-data "file://${user_data}" \
    --tag-specifications "ResourceType=instance,Tags=[{Key=Name,Value=${NAME}}]" \
    --query 'Instances[0].InstanceId' --output text)"
rm -f "$user_data"
aws ec2 wait instance-running --instance-ids "$instance_id"

echo "4/4 Elastic IP"
allocation_id="$(aws ec2 allocate-address --domain vpc \
    --tag-specifications "ResourceType=elastic-ip,Tags=[{Key=Name,Value=${NAME}}]" \
    --query AllocationId --output text)"
aws ec2 associate-address --instance-id "$instance_id" --allocation-id "$allocation_id" > /dev/null
public_ip="$(aws ec2 describe-addresses --allocation-ids "$allocation_id" \
    --query 'Addresses[0].PublicIp' --output text)"

summary="$(cat << EOF
Instance:  ${instance_id} (${INSTANCE_TYPE}, ${REGION})
Address:   http://${public_ip}
Movies:    http://${public_ip}/api/v1/theater/movies/
Docs:      http://${public_ip}/docs
Docs login: mate_user / ${docs_password}
SSH key:   ${key_file}
EOF
)"
echo "$summary" > "${HOME}/${NAME}-info.txt"
chmod 600 "${HOME}/${NAME}-info.txt"

echo
echo "$summary"
echo
echo "The server is installing Docker and building the containers now; this takes about 15 minutes."
echo "These details are also saved in ~/${NAME}-info.txt"
