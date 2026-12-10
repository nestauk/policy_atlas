# Network stack. Deploys a VPC with all related items.
# Does not deploy anything compute related to the application itself.
# Stack manages:
# * A single VPC with public and private subnets across all AZs.
# * An Internet Gateway for public subnet access to the internet.
# * A single FCK-nat instance for cost-effective NAT.
# * A shared internet-facing ALB with wildcard TLS certificate.

# Why fck-nat?
# Billing analysis shows that the a supermajority of the spend in the account
# is the NAT Gateway. fck-nat is equally as effective, but significantly cheaper.
from aws_cdk import (
    Stack,
    Duration,
    aws_ec2 as ec2,
    aws_iam as iam,
    aws_ssm as ssm,
    aws_route53 as route53,
    aws_elasticloadbalancingv2 as elbv2,
    aws_certificatemanager as acm,
    aws_cloudwatch as cloudwatch,
    aws_cloudwatch_actions as cloudwatch_actions,
)

from cdk_fck_nat import FckNatInstanceProvider, FckNatInstanceProps

from .components.alerts import Alerts
from .naming import prefixed
from .components.nesta_ssm_endpoints import SsmConnectivity, SsmVpcEndpoints

# NAT traffic alarm. NetworkOut counts every byte a NAT instance
# sends, so downloaded documents count once on their way back to the private
# subnets. 1 GB in 5 minutes is about 27 Mbit/s, close to a t4g.nano's
# 32 Mbit/s baseline bandwidth; three such periods in a row means the NAT has
# been near its sustained limit for 15 minutes. A first guess: review on
# staging once queued ingest has run (infra/DEPLOYMENT.md).
NAT_NETWORK_OUT_ALARM_BYTES = 1_000_000_000
NAT_NETWORK_OUT_ALARM_PERIODS = 3

class NetworkStack(Stack):
    def __init__(self, scope: Stack, id: str,
                 network_config: dict, aws_region: str, env_name: str,
                 name_prefix: str = "", **kwargs,) -> None:
        super().__init__(scope, id, **kwargs)

        fck_nat_config = network_config['fck_nat']

        fck_nat = FckNatInstanceProvider(
            instance_type=ec2.InstanceType(fck_nat_config['instance_type'])
        )

        vpc = ec2.Vpc(self, "PolicyAtlasVPC",
            max_azs=network_config['azs'],
            nat_gateway_provider=fck_nat,
            vpc_name=prefixed(name_prefix, f"policy-atlas-v3-vpc-{env_name}"),
            enable_dns_hostnames=True,
            enable_dns_support=True,
            subnet_configuration=[
                ec2.SubnetConfiguration(
                    name="PublicSubnet",
                    subnet_type=ec2.SubnetType.PUBLIC,
                ),
                ec2.SubnetConfiguration(
                    name="PrivateSubnet",
                    subnet_type=ec2.SubnetType.PRIVATE_WITH_EGRESS,
                )
            ]
        )

        # S3 traffic (image layers, uploads) takes this free gateway route
        # instead of the NAT instances.
        vpc.add_gateway_endpoint("S3Endpoint",
            service=ec2.GatewayVpcEndpointAwsService.S3,
            subnets=[ec2.SubnetSelection(subnet_type=ec2.SubnetType.PRIVATE_WITH_EGRESS)],
        )

        ssm_connectivity_mode = network_config["ssm_connectivity"]
        self.ssm_endpoints: SsmVpcEndpoints | None = None
        if ssm_connectivity_mode == "nat":
            self.ssm_connectivity = SsmConnectivity.via_nat()
        elif ssm_connectivity_mode == "interface_endpoints":
            self.ssm_endpoints = SsmVpcEndpoints(
                self,
                "SsmVpcEndpoints",
                vpc=vpc,
            )
            self.ssm_connectivity = self.ssm_endpoints.connectivity
        else:
            raise ValueError(
                "network_config.ssm_connectivity must be either 'nat' or "
                "'interface_endpoints'."
            )

        fck_nat.security_group.add_ingress_rule(peer=ec2.Peer.ipv4(vpc.vpc_cidr_block), connection=ec2.Port.all_traffic())

        # Keep the NAT instance maintainable through SSM without inbound SSH.
        # It is not trusted by Aurora and is not the database tunnel target.
        fck_nat.role.add_managed_policy(
            iam.ManagedPolicy.from_aws_managed_policy_name("AmazonSSMManagedInstanceCore")
        )

        # The alarm topic lives here because this stack deploys first; the
        # other stacks read its ARN from Parameter Store.
        alerts_config = network_config["alerts"]
        alerts = Alerts(self, "Alerts", alerts_config=alerts_config, name_prefix=name_prefix)

        # One fck-nat auto scaling group per availability zone; alarm when the
        # busiest one sustains near its baseline bandwidth. It emails only
        # where every alarm notifies (production).
        nat_metrics = {
            f"nat{index}": cloudwatch.Metric(
                namespace="AWS/EC2",
                metric_name="NetworkOut",
                dimensions_map={"AutoScalingGroupName": asg.auto_scaling_group_name},
                statistic="Sum",
                period=Duration.minutes(5),
            )
            for index, asg in enumerate(fck_nat.auto_scaling_groups)
        }
        nat_alarm = cloudwatch.Alarm(self, "NatNetworkOutAlarm",
            alarm_name=prefixed(name_prefix, "policy-atlas-v3-nat-network-out"),
            alarm_description=(
                "Act this week: a NAT instance sent over 1 GB per 5 minutes for 15 minutes, "
                "near a t4g.nano's baseline bandwidth. Runbook: docs/runbooks/nat-network-out.md"
            ),
            metric=cloudwatch.MathExpression(
                expression=f"MAX([{', '.join(nat_metrics)}])",
                using_metrics=nat_metrics,
                label="Busiest NAT instance NetworkOut (bytes per 5 min)",
                period=Duration.minutes(5),
            ),
            threshold=NAT_NETWORK_OUT_ALARM_BYTES,
            evaluation_periods=NAT_NETWORK_OUT_ALARM_PERIODS,
            comparison_operator=cloudwatch.ComparisonOperator.GREATER_THAN_THRESHOLD,
            treat_missing_data=cloudwatch.TreatMissingData.NOT_BREACHING,
        )
        if alerts_config["notify_all_alarms"]:
            nat_alarm.add_alarm_action(cloudwatch_actions.SnsAction(alerts.topic))

        # Output the VPC ID into SSM for reference later.
        ssm.StringParameter(self, "VPCIdParameter",
            parameter_name=prefixed(name_prefix, "/policy_atlas_v3/vpc_id"),
            string_value=vpc.vpc_id
        )

        # Retain the fck-nat security group ID for network diagnostics. Database
        # access is granted only to application, migration, and jumpbox SGs.
        ssm.StringParameter(self, "FckNatSGParameter",
            parameter_name=prefixed(name_prefix, "/policy_atlas_v3/network/fck_nat_sg_id"),
            string_value=fck_nat.security_group.security_group_id
        )

        public_domain = network_config['public_domain_name']

        hosted_zone = route53.HostedZone.from_lookup(self, "PublicHostedZone",
            domain_name=public_domain
        )

        shared_alb_sg = ec2.SecurityGroup(self, "SharedALBSecurityGroup",
            vpc=vpc,
            description="Shared ALB for all Policy Atlas public services",
            allow_all_outbound=True,
        )
        shared_alb_sg.add_ingress_rule(ec2.Peer.any_ipv4(), ec2.Port.tcp(443))
        shared_alb_sg.add_ingress_rule(ec2.Peer.any_ipv4(), ec2.Port.tcp(80))

        shared_alb = elbv2.ApplicationLoadBalancer(self, "SharedALB",
            vpc=vpc,
            internet_facing=True,
            security_group=shared_alb_sg,
            load_balancer_name=prefixed(name_prefix, "pa-v3-alb"),
            # Keep connections alive for at least four SSE heartbeat intervals.
            idle_timeout=Duration.seconds(120),
        )

        # Wildcard certificate covers *.{public_domain} + the apex.
        wildcard_cert = acm.Certificate(self, "WildcardCertificate",
            domain_name=f"*.{public_domain}",
            subject_alternative_names=[public_domain],
            validation=acm.CertificateValidation.from_dns(hosted_zone),
        )

        # HTTPS listener — consuming stacks add their own target groups and rules.
        https_listener = shared_alb.add_listener("SharedHTTPS",
            port=443,
            certificates=[wildcard_cert],
            # AWS's recommended TLS (encryption protocol) policy for the load balancer.
            ssl_policy=elbv2.SslPolicy.RECOMMENDED_TLS,
            open=False,
        )
        https_listener.add_action("DefaultAction",
            action=elbv2.ListenerAction.fixed_response(
                status_code=404,
                content_type="text/plain",
                message_body="Not Found",
            )
        )

        # HTTP -> HTTPS redirect.
        shared_alb.add_listener("SharedHTTP", port=80, open=False).add_action(
            "HTTPRedirect",
            action=elbv2.ListenerAction.redirect(protocol="HTTPS", port="443", permanent=True),
        )

        # Export ALB attributes so consuming stacks can import and attach targets.
        ssm.StringParameter(self, "SharedALBArnParameter",
            parameter_name=prefixed(name_prefix, "/policy_atlas_v3/shared_alb/arn"),
            string_value=shared_alb.load_balancer_arn,
        )
        ssm.StringParameter(self, "SharedALBSGParameter",
            parameter_name=prefixed(name_prefix, "/policy_atlas_v3/shared_alb/security_group_id"),
            string_value=shared_alb_sg.security_group_id,
        )
        ssm.StringParameter(self, "SharedALBDnsParameter",
            parameter_name=prefixed(name_prefix, "/policy_atlas_v3/shared_alb/dns_name"),
            string_value=shared_alb.load_balancer_dns_name,
        )
        ssm.StringParameter(self, "SharedALBZoneParameter",
            parameter_name=prefixed(name_prefix, "/policy_atlas_v3/shared_alb/canonical_hosted_zone_id"),
            string_value=shared_alb.load_balancer_canonical_hosted_zone_id,
        )
        ssm.StringParameter(self, "SharedHTTPSListenerArnParameter",
            parameter_name=prefixed(name_prefix, "/policy_atlas_v3/shared_alb/https_listener_arn"),
            string_value=https_listener.listener_arn,
        )
