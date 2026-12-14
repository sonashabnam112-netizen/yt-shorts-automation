"""One-time local helper to generate a Google Drive OAuth2 Refresh Token.

Usage:
  pip install google-auth-oauthlib
  python scripts/get_gdrive_token.py
"""

from __future__ import annotations

from google_auth_oauthlib.flow import InstalledAppFlow

SCOPES = ["https://www.googleapis.com/auth/drive"]


def main() -> None:
    print("=== Google Drive OAuth Refresh Token Generator ===")
    client_id = input("Paste your GDRIVE_CLIENT_ID: ").strip()
    client_secret = input("Paste your GDRIVE_CLIENT_SECRET: ").strip()

    client_config = {
        "installed": {
            "client_id": client_id,
            "client_secret": client_secret,
            "auth_uri": "https://accounts.google.com/o/oauth2/auth",
            "token_uri": "https://oauth2.googleapis.com/token",
            "redirect_uris": ["http://localhost"],
        }
    }

    flow = InstalledAppFlow.from_client_config(client_config, SCOPES)
    print(
        "\nCopy the URL printed below and open it in the Chrome profile where your target Google Drive is logged in:\n"
    )
    creds = flow.run_local_server(
        port=0,
        open_browser=False,
        access_type="offline",
        prompt="consent",
    )

    print("\n=== SUCCESS! Save these values in GitHub Secrets & Cloudflare Worker ===")
    print(f"GDRIVE_CLIENT_ID={client_id}")
    print(f"GDRIVE_CLIENT_SECRET={client_secret}")
    print(f"GDRIVE_REFRESH_TOKEN={creds.refresh_token}")


if __name__ == "__main__":
    main()
