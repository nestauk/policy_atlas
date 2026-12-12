"""Security response headers for the CloudFront web distribution.

Content Security Policy (CSP) tells a browser which places a page may load
content from.  The policy below permits this application, its API, Amazon
Cognito sign-in service, and (when enabled) AWS WAF's CAPTCHA puzzle service.
Permissions-Policy turns off browser features that this application does not
use, such as a camera or microphone.
"""

from aws_cdk import Duration, aws_cloudfront as cloudfront
from constructs import Construct

from infra.naming import prefixed

CSP_MODES = ("report-only", "enforce")
CSP_MAX_LENGTH = 1783
PERMISSIONS_POLICY = (
    "accelerometer=(), camera=(), geolocation=(), gyroscope=(), magnetometer=(), "
    "microphone=(), payment=(), usb=()"
)
POLICY_NAME = "policy-atlas-v3-security-headers"
# The privacy notice says analytics data is stored in the European Union, so the
# European PostHog host is the only one accepted. The browser library sends events
# to it and reads its settings from the assets host of the same region.
# ponytail: one fixed host; a reverse proxy through our own address needs neither.
POSTHOG_EU_HOST = "https://eu.i.posthog.com"
POSTHOG_EU_ASSETS_HOST = "https://eu-assets.i.posthog.com"


def content_security_policy(
    *,
    api_origin: str | None,
    cognito_region: str,
    cognito_hosted_domains: list[str],
    waf_captcha: bool,
    frame_ancestors: str = "'self'",
    posthog_host: str | None = None,
) -> str:
    """Build the Content Security Policy for one site in one environment.

    Args:
        api_origin: The HTTPS origin of the application's API, or None for a
            site that serves its own API (the ops pages).
        cognito_region: AWS region containing the Cognito user pool.
        cognito_hosted_domains: The HTTPS Cognito hosted sign-in domains.
        waf_captcha: Whether the site shows AWS WAF CAPTCHA puzzles.
        frame_ancestors: Which pages may show this site in a frame; ``'none'``
            for the ops pages, which nothing embeds.
        posthog_host: The PostHog address the browser sends analytics to, or
            None for a site without PostHog.

    Returns:
        The complete CSP header value. ``media-src`` is present only when the
        CAPTCHA is on.

    Raises:
        ValueError: ``posthog_host`` is not the European PostHog host.
    """
    if posthog_host not in (None, POSTHOG_EU_HOST):
        raise ValueError(f"posthog_host must be {POSTHOG_EU_HOST}, got {posthog_host!r}.")
    posthog_source = f" {POSTHOG_EU_HOST} {POSTHOG_EU_ASSETS_HOST}" if posthog_host else ""
    # The page asks for jsapi.js at the WAF integration URL,
    # <id>.<region>.captcha-sdk.awswaf.com, which redirects (307) to
    # <id>.<id>.<region>.captcha.awswaf.com; a CSP checks both addresses. jsapi.js loads
    # challenge.js from <id>.<id>.<region>.token.awswaf.com and a font stylesheet (and its
    # fonts) from static.captcha.awswaf.com; the audio puzzle plays a data: clip. Its calls
    # (problem, verify, inputs, mp_verify, telemetry, voucher) go to the captcha and token
    # hosts; connect-src also lists captcha-sdk in case jsapi.js fetches from it.
    # Every CAPTCHA host is in the stack's region (passed in as cognito_region).
    waf_source = (
        f" https://*.{cognito_region}.captcha-sdk.awswaf.com"
        f" https://*.{cognito_region}.captcha.awswaf.com"
        f" https://*.{cognito_region}.token.awswaf.com"
        if waf_captcha
        else ""
    )
    waf_static_source = " https://static.captcha.awswaf.com" if waf_captcha else ""
    cognito_issuer = f"https://cognito-idp.{cognito_region}.amazonaws.com"
    hosted_domains = " ".join(cognito_hosted_domains)
    media = ("media-src 'self' data:",) if waf_captcha else ()
    return "; ".join((
        "default-src 'self'",
        f"script-src 'self'{waf_source}",
        f"style-src 'self' 'unsafe-inline'{waf_static_source}",
        "img-src 'self' data: blob:",
        f"font-src 'self'{waf_static_source}",
        *media,
        (
            f"connect-src 'self' {api_origin + ' ' if api_origin else ''}{cognito_issuer} "
            f"{hosted_domains}{waf_source}{posthog_source}"
        ),
        # 'self': the sign-in library's hidden frame ends on our own address.
        f"frame-src 'self' {hosted_domains}",
        f"frame-ancestors {frame_ancestors}",
        "form-action 'self'",
        "object-src 'none'",
        "base-uri 'self'",
    ))


class SecurityHeaders(Construct):
    """Create the CloudFront policy that sends the application's security headers.

    Args:
        scope: The parent construct, normally the application stack.
        id: The construct id.
        csp_mode: ``"report-only"`` only reports violations in the browser
            console (there is no report collector); ``"enforce"`` blocks them.
        api_origin: The HTTPS origin of the application's API.
        cognito_region: AWS region containing the Cognito user pool.
        cognito_hosted_domains: The HTTPS Cognito hosted sign-in domains.
        waf_captcha: Whether the API firewall enables AWS WAF CAPTCHA.
        posthog_host: The PostHog address the browser sends analytics to, or
            None for an environment without PostHog.
        name_prefix: The environment's name prefix (infra/naming.py).

    Raises:
        ValueError: The CSP mode is missing or unknown, the PostHog host is not
            the European one, or the resulting header is too long.

    Attributes:
        policy: The CloudFront response headers policy.
    """

    def __init__(
        self,
        scope: Construct,
        id: str,
        *,
        csp_mode: str,
        api_origin: str,
        cognito_region: str,
        cognito_hosted_domains: list[str],
        waf_captcha: bool,
        posthog_host: str | None = None,
        name_prefix: str = "",
    ) -> None:
        super().__init__(scope, id)
        if csp_mode not in CSP_MODES:
            raise ValueError(f"csp_mode must be one of {CSP_MODES}, got {csp_mode!r}.")

        csp = content_security_policy(
            api_origin=api_origin,
            cognito_region=cognito_region,
            cognito_hosted_domains=cognito_hosted_domains,
            waf_captcha=waf_captcha,
            posthog_host=posthog_host,
        )
        if len(csp) > CSP_MAX_LENGTH:
            raise ValueError(f"Content Security Policy exceeds {CSP_MAX_LENGTH} characters.")

        custom_headers = [cloudfront.ResponseCustomHeader(
            header="Permissions-Policy",
            value=PERMISSIONS_POLICY,
            override=True,
        )]
        csp_behavior = None
        if csp_mode == "enforce":
            csp_behavior = cloudfront.ResponseHeadersContentSecurityPolicy(
                content_security_policy=csp,
                override=True,
            )
        else:
            custom_headers.append(cloudfront.ResponseCustomHeader(
                header="Content-Security-Policy-Report-Only",
                value=csp,
                override=True,
            ))

        self.policy = cloudfront.ResponseHeadersPolicy(
            self,
            "Policy",
            response_headers_policy_name=prefixed(name_prefix, POLICY_NAME),
            security_headers_behavior=cloudfront.ResponseSecurityHeadersBehavior(
                content_security_policy=csp_behavior,
                content_type_options=cloudfront.ResponseHeadersContentTypeOptions(override=True),
                frame_options=cloudfront.ResponseHeadersFrameOptions(
                    frame_option=cloudfront.HeadersFrameOption.SAMEORIGIN,
                    override=False,
                ),
                referrer_policy=cloudfront.ResponseHeadersReferrerPolicy(
                    referrer_policy=cloudfront.HeadersReferrerPolicy.STRICT_ORIGIN_WHEN_CROSS_ORIGIN,
                    override=False,
                ),
                strict_transport_security=cloudfront.ResponseHeadersStrictTransportSecurity(
                    access_control_max_age=Duration.seconds(31536000),
                    include_subdomains=True,
                    preload=False,
                    override=False,
                ),
                xss_protection=cloudfront.ResponseHeadersXSSProtection(
                    protection=True,
                    mode_block=True,
                    override=False,
                ),
            ),
            custom_headers_behavior=cloudfront.ResponseCustomHeadersBehavior(
                custom_headers=custom_headers,
            ),
        )
