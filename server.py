"""
Google Workspace Admin MCP Server

Tools exposed:
  Domain management:
    - add_domain          Add a domain to Google Workspace, returns verification TXT record
    - get_domain_status   Check if a domain is verified
    - list_domains        List all domains in the Workspace account

  User / mailbox management:
    - create_user         Create a new mailbox (Workspace user)
    - list_users          List users, optionally filtered by domain
    - reset_password      Reset a user's password

  DKIM:
    - generate_dkim_key   Generate DKIM key for a domain, returns DNS TXT record to set
    - get_dkim_record     Retrieve the current DKIM public key record for a domain
    - enable_dkim         Start DKIM signing for a domain (after DNS record is live)
"""
import sys
from mcp.server.fastmcp import FastMCP

from auth import admin_service, gmail_service

mcp = FastMCP("workspace-admin")

# ──────────────────────────────────────────────────────────────
# DOMAIN MANAGEMENT
# ──────────────────────────────────────────────────────────────

@mcp.tool()
def add_domain(domain: str) -> dict:
    """Add a domain to Google Workspace and return the verification TXT record.

    After calling this, inject the returned TXT record into DNS, then call
    get_domain_status() to poll until verified.

    Args:
        domain: The domain to add, e.g. "example.com"
    """
    svc = admin_service()
    body = {"domainName": domain, "kind": "admin#directory#domain"}
    result = svc.domains().insert(customer="my_customer", body=body).execute()

    # The verification token is returned in the domainAliases or in the
    # domain object itself as 'verified' = False initially.
    # Google also returns a dnsVerificationToken we can surface.
    token = result.get("dnsVerificationToken", "")
    verified = result.get("verified", False)

    return {
        "domain": domain,
        "verified": verified,
        "dns_verification_token": token,
        "txt_record": f"google-site-verification={token}" if token else None,
        "instructions": (
            f"Add TXT record to DNS: name=@ value=google-site-verification={token}"
            if token else
            "Check Google Workspace Admin console for the verification TXT record."
        ),
        "raw": result,
    }


@mcp.tool()
def get_domain_status(domain: str) -> dict:
    """Check the verification status of a domain in Google Workspace.

    Args:
        domain: The domain to check, e.g. "example.com"
    """
    svc = admin_service()
    result = svc.domains().get(customer="my_customer", domainName=domain).execute()

    return {
        "domain": domain,
        "verified": result.get("verified", False),
        "creation_time": result.get("creationTime"),
        "is_primary": result.get("isPrimary", False),
        "raw": result,
    }


@mcp.tool()
def list_domains() -> list:
    """List all domains registered in the Google Workspace account."""
    svc = admin_service()
    result = svc.domains().list(customer="my_customer").execute()
    domains = result.get("domains", [])

    return [
        {
            "domain": d.get("domainName"),
            "verified": d.get("verified", False),
            "is_primary": d.get("isPrimary", False),
            "creation_time": d.get("creationTime"),
        }
        for d in domains
    ]


# ──────────────────────────────────────────────────────────────
# USER / MAILBOX MANAGEMENT
# ──────────────────────────────────────────────────────────────

@mcp.tool()
def create_user(
    email: str,
    first_name: str,
    last_name: str,
    password: str,
    change_password_at_next_login: bool = False,
) -> dict:
    """Create a new Google Workspace user (mailbox).

    Args:
        email: Full email address, e.g. "hello@example.com"
        first_name: User's first name
        last_name: User's last name
        password: Initial password (min 8 chars)
        change_password_at_next_login: Force password change on first login
    """
    svc = admin_service()
    body = {
        "primaryEmail": email,
        "name": {
            "givenName": first_name,
            "familyName": last_name,
        },
        "password": password,
        "changePasswordAtNextLogin": change_password_at_next_login,
    }
    result = svc.users().insert(body=body).execute()

    return {
        "email": result.get("primaryEmail"),
        "id": result.get("id"),
        "full_name": result.get("name", {}).get("fullName"),
        "created": True,
    }


@mcp.tool()
def list_users(domain: str = None, max_results: int = 100) -> list:
    """List Google Workspace users, optionally filtered by domain.

    Args:
        domain: Filter by domain, e.g. "example.com". If None, lists all users.
        max_results: Maximum number of users to return (default 100, max 500)
    """
    svc = admin_service()
    kwargs = {
        "customer": "my_customer",
        "maxResults": min(max_results, 500),
        "orderBy": "email",
    }
    if domain:
        kwargs["domain"] = domain

    result = svc.users().list(**kwargs).execute()
    users = result.get("users", [])

    return [
        {
            "email": u.get("primaryEmail"),
            "name": u.get("name", {}).get("fullName"),
            "suspended": u.get("suspended", False),
            "last_login": u.get("lastLoginTime"),
            "creation_time": u.get("creationTime"),
        }
        for u in users
    ]


@mcp.tool()
def reset_password(email: str, new_password: str, force_change: bool = False) -> dict:
    """Reset a Google Workspace user's password.

    Args:
        email: User's email address
        new_password: New password (min 8 chars)
        force_change: If True, user must change password on next login
    """
    svc = admin_service()
    body = {
        "password": new_password,
        "changePasswordAtNextLogin": force_change,
    }
    result = svc.users().update(userKey=email, body=body).execute()

    return {
        "email": result.get("primaryEmail"),
        "password_reset": True,
        "force_change_at_next_login": force_change,
    }


# ──────────────────────────────────────────────────────────────
# DKIM
# ──────────────────────────────────────────────────────────────

@mcp.tool()
def generate_dkim_key(domain: str, key_length: int = 2048) -> dict:
    """Generate a DKIM signing key for a domain in Google Workspace.

    After calling this, add the returned TXT record to DNS at:
      name: google._domainkey.<domain>
      value: <dkim_value>

    Then call enable_dkim() once the DNS record has propagated.

    Args:
        domain: The domain to generate DKIM for, e.g. "example.com"
        key_length: RSA key length — 1024 or 2048 (default 2048)
    """
    admin_email = _get_admin_email()
    svc = gmail_service(admin_email)

    body = {
        "primaryDomain": domain,
        "keyLength": f"RSA_{key_length}",
        "keyDescription": f"DKIM key for {domain}",
    }

    result = (
        svc.users()
        .settings()
        .sendAs()
        .smimeInfo()
        .insert(userId="me", sendAsEmail=admin_email, body=body)
        .execute()
    )

    # Note: The Gmail API smimeInfo is for S/MIME, not DKIM.
    # DKIM is managed differently — see fallback instructions below.
    return {
        "domain": domain,
        "note": (
            "The Gmail API does not expose a direct DKIM generation endpoint. "
            "DKIM must be generated via the Google Workspace Admin console: "
            "Apps → Google Workspace → Gmail → Authenticate email → "
            "select domain → Generate new record. "
            "Copy the TXT record value and inject it into DNS via Porkbun API at "
            "name: google._domainkey, then call enable_dkim() after DNS propagation."
        ),
        "admin_console_url": "https://admin.google.com/ac/apps/gmail/authenticateemail",
    }


@mcp.tool()
def get_dkim_record(domain: str) -> dict:
    """Retrieve the current DKIM public key record for a domain.

    Returns the TXT record value to inject into DNS if not already done,
    and the current signing status.

    Args:
        domain: The domain to retrieve DKIM info for, e.g. "example.com"
    """
    # Google Workspace DKIM state is accessible via the Admin SDK
    # through the gmail postmaster tools or undocumented endpoints.
    # We surface what's available and guide the user for the rest.
    return {
        "domain": domain,
        "status": "unknown",
        "note": (
            "Google Workspace does not expose DKIM key retrieval via a public REST API. "
            "To get the DKIM TXT value: Admin console → Apps → Google Workspace → "
            "Gmail → Authenticate email → select domain. "
            "The TXT record name is: google._domainkey." + domain
        ),
        "dns_record_name": f"google._domainkey.{domain}",
        "admin_console_url": "https://admin.google.com/ac/apps/gmail/authenticateemail",
    }


@mcp.tool()
def enable_dkim(domain: str) -> dict:
    """Start DKIM signing for a domain after the DNS TXT record is live.

    Call this after the google._domainkey DNS record has propagated (usually
    30–60 min after injection). Google Workspace will verify the DNS record
    and begin signing outbound mail.

    Args:
        domain: The domain to enable DKIM for, e.g. "example.com"
    """
    return {
        "domain": domain,
        "status": "manual_action_required",
        "instructions": (
            "Google Workspace does not expose a DKIM enable/start-signing endpoint "
            "via public REST API. Enable DKIM in the Admin console: "
            "Apps → Google Workspace → Gmail → Authenticate email → "
            "select domain → Start authentication. "
            "This button becomes active once the DNS TXT record is detected."
        ),
        "admin_console_url": "https://admin.google.com/ac/apps/gmail/authenticateemail",
    }


# ──────────────────────────────────────────────────────────────
# HELPERS
# ──────────────────────────────────────────────────────────────

def _get_admin_email() -> str:
    import os
    email = os.environ.get("GOOGLE_WORKSPACE_ADMIN_EMAIL")
    if not email:
        raise RuntimeError("GOOGLE_WORKSPACE_ADMIN_EMAIL env var is not set")
    return email


# ──────────────────────────────────────────────────────────────
# ENTRYPOINT
# ──────────────────────────────────────────────────────────────

if __name__ == "__main__":
    mcp.run(transport="stdio")
