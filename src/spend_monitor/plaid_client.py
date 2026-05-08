"""Thin wrapper around the Plaid SDK.

Exposes only the calls spend-monitor needs:
  - create_link_token   — for the real browser-side Plaid Link flow (production)
  - sandbox_create_public_token — sandbox shortcut, skips the browser
  - exchange_public_token — public token -> access token + item id
  - list_accounts        — accounts on a linked Item
"""
import plaid
from plaid.api import plaid_api
from plaid.exceptions import ApiException as PlaidApiException
from plaid.model.accounts_get_request import AccountsGetRequest
from plaid.model.country_code import CountryCode
from plaid.model.item_public_token_exchange_request import ItemPublicTokenExchangeRequest
from plaid.model.liabilities_get_request import LiabilitiesGetRequest
from plaid.model.link_token_create_request import LinkTokenCreateRequest
from plaid.model.link_token_create_request_user import LinkTokenCreateRequestUser
from plaid.model.products import Products
from plaid.model.sandbox_public_token_create_request import SandboxPublicTokenCreateRequest
from plaid.model.transactions_sync_request import TransactionsSyncRequest

from .config import settings

__all__ = [
    "PRODUCTS",
    "PlaidApiException",
    "create_link_token",
    "exchange_public_token",
    "liabilities_get",
    "list_accounts",
    "sandbox_create_public_token",
    "transactions_sync",
]

_HOSTS = {
    "sandbox": plaid.Environment.Sandbox,
    "production": plaid.Environment.Production,
}

PRODUCTS = [Products("transactions"), Products("liabilities")]


def _client() -> plaid_api.PlaidApi:
    if not (settings.plaid_client_id and settings.plaid_secret):
        raise RuntimeError("PLAID_CLIENT_ID and PLAID_SECRET must be set in .env")
    config = plaid.Configuration(
        host=_HOSTS[settings.plaid_env],
        api_key={
            "clientId": settings.plaid_client_id,
            "secret": settings.plaid_secret,
        },
    )
    return plaid_api.PlaidApi(plaid.ApiClient(config))


def create_link_token(user_id: str = "spend-monitor-user") -> str:
    req = LinkTokenCreateRequest(
        products=PRODUCTS,
        client_name="spend-monitor",
        country_codes=[CountryCode("US")],
        language="en",
        user=LinkTokenCreateRequestUser(client_user_id=user_id),
    )
    return _client().link_token_create(req).link_token


def sandbox_create_public_token(institution_id: str = "ins_109508") -> str:
    """Sandbox-only shortcut. Default 'ins_109508' = First Platypus Bank,
    which supports both transactions and liabilities in sandbox."""
    req = SandboxPublicTokenCreateRequest(
        institution_id=institution_id,
        initial_products=PRODUCTS,
    )
    return _client().sandbox_public_token_create(req).public_token


def exchange_public_token(public_token: str) -> tuple[str, str]:
    """Returns (access_token, item_id)."""
    req = ItemPublicTokenExchangeRequest(public_token=public_token)
    resp = _client().item_public_token_exchange(req)
    return resp.access_token, resp.item_id


def list_accounts(access_token: str) -> list[dict]:
    req = AccountsGetRequest(access_token=access_token)
    resp = _client().accounts_get(req)
    return [a.to_dict() for a in resp.accounts]


def transactions_sync(access_token: str, cursor: str | None = None) -> dict:
    """One page of /transactions/sync. Caller loops on response['has_more']."""
    kwargs: dict = {"access_token": access_token}
    if cursor:
        kwargs["cursor"] = cursor
    return _client().transactions_sync(TransactionsSyncRequest(**kwargs)).to_dict()


def liabilities_get(access_token: str) -> dict:
    """Returns the full /liabilities/get response as a dict."""
    return _client().liabilities_get(LiabilitiesGetRequest(access_token=access_token)).to_dict()
