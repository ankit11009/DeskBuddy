from starlette.responses import Response

CALLBACK_PATH = "/api/v1/integrations/google/callback"


def oauth_cookie(secure: bool) -> tuple[str, str]:
    if secure:
        return "__Host-nexus-google-oauth", "/"
    return "nexus_google_oauth", CALLBACK_PATH


def clear_oauth_cookie(response: Response, secure: bool) -> None:
    name, path = oauth_cookie(secure)
    response.delete_cookie(name, path=path, secure=secure, httponly=True, samesite="lax")
