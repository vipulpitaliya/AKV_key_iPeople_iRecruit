import azure.functions as func
import logging

app = func.FunctionApp(http_auth_level=func.AuthLevel.ANONYMOUS)


import json
import os
import requests
from azure.identity import ManagedIdentityCredential
from azure.keyvault.secrets import SecretClient

#KEY_VAULT_URL = "https://icredentials.vault.azure.net/"
# Vault URL (set this as an app setting: KEY_VAULT_URL)
VAULT_URL = os.getenv("KEY_VAULT_URL")

# Secret names used in Key Vault
SECRET_CLIENT_ID = os.getenv("ZOHO_CLIENT_ID_SECRET_NAME", "CLIENT")
SECRET_CLIENT_SECRET = os.getenv("ZOHO_CLIENT_SECRET_SECRET_NAME", "SECRET")
SECRET_REFRESH_TOKEN = os.getenv("ZOHO_REFRESH_TOKEN_SECRET_NAME", "REFRESH")

credential = None
secret_client = None


def get_secret_client():
    global credential, secret_client
    if secret_client is None:
        if not VAULT_URL:
            raise Exception("KEY_VAULT_URL environment variable is not set")
        # Use system-assigned managed identity of the Function App
        credential = ManagedIdentityCredential()
        secret_client = SecretClient(vault_url=VAULT_URL, credential=credential)
    return secret_client


def get_zoho_access_token():
    """Fetch secrets from Key Vault and use refresh_token to get a Zoho access token."""
    client = get_secret_client()

    client_id = client.get_secret(SECRET_CLIENT_ID).value
    client_secret = client.get_secret(SECRET_CLIENT_SECRET).value
    refresh_token = client.get_secret(SECRET_REFRESH_TOKEN).value

    token_url = "https://accounts.zoho.com/oauth/v2/token"

    payload = {
        "refresh_token": refresh_token,
        "client_id": client_id,
        "client_secret": client_secret,
        "grant_type": "refresh_token"
    }

    resp = requests.post(token_url, data=payload, timeout=30)
    resp.raise_for_status()
    data = resp.json()

    # Example response contains: access_token, expires_in, api_domain, etc.
    return data["access_token"]


def call_zoho_api(access_token, path="/crm/v2/Leads", params=None):
    api_domain = "https://www.zohoapis.in"
    url = f"{api_domain}{path}"
    headers = {"Authorization": f"Zoho-oauthtoken {access_token}"}
    resp = requests.get(url, headers=headers, params=params, timeout=30)
    resp.raise_for_status()
    return resp.json()


def main(req: func.HttpRequest) -> func.HttpResponse:
    logging.info("Zoho Proxy function processed a request.")

    try:
        # Optionally support a query param to change the endpoint path
        path = req.params.get('path') if req.params.get('path') else "/crm/v2/Leads"

        # Retrieve Zoho access token (managed inside the function)
        access_token = get_zoho_access_token()

        # Call Zoho
        zoho_response = call_zoho_api(access_token, path=path)

        # Return only the Zoho response JSON
        return func.HttpResponse(json.dumps(zoho_response), status_code=200, mimetype="application/json")

    except requests.HTTPError as he:
        logging.exception("HTTP error when calling Zoho")
        status = he.response.status_code if he.response is not None else 500
        return func.HttpResponse(he.response.text if he.response is not None else str(he), status_code=status)

    except Exception as e:
        logging.exception("Unexpected error")
        return func.HttpResponse(str(e), status_code=500)
    
@app.route(route="token")
def token(req: func.HttpRequest) -> func.HttpResponse:
    try:
        access_token = get_zoho_access_token()
        return func.HttpResponse(
            json.dumps({"access_token": access_token}),
            mimetype="application/json"
        )
    except Exception as e:
        return func.HttpResponse(str(e), status_code=500)


@app.route(route="zohoproxyapp")
def zohoproxyapp(req: func.HttpRequest) -> func.HttpResponse:
    try:
        path = req.params.get("path")
        if not path:
            return func.HttpResponse("Missing 'path' query parameter", status_code=400)

        access_token = get_zoho_access_token()

        zoho_url = f"https://recruit.zoho.com{path}"

        headers = {
            "Authorization": f"Zoho-oauthtoken {access_token}"
        }

        response = requests.get(zoho_url, headers=headers)
        content_type = response.headers.get("Content-Type", "")

        # If PDF or binary → return raw bytes
        if "pdf" in content_type.lower() or "application/octet-stream" in content_type.lower():
            return func.HttpResponse(
                body=response.content,        #  RAW BYTES, not text
                mimetype=content_type,        #  Correct content type from Zoho
                status_code=response.status_code,
                headers={
                    "Content-Disposition": "inline",
                    "x-ms-proxy-no-label": "true",   #  prevent MIP auto labeling
                    "x-ms-information-protection": "false"
                }
            )

        # Otherwise assume JSON or text
        return func.HttpResponse(
            body=response.text,
            mimetype=content_type,
            status_code=response.status_code
        )

    except Exception as e:
        return func.HttpResponse(str(e), status_code=500)

