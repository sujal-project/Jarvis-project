"""
Run this ONCE, on a machine with a web browser (your laptop — not the
headless EC2 server), to grant Jarvis permission to read/send your Gmail.

    python oauth_setup.py

It'll open a browser, ask you to log into Google and approve access, then
save a token.json file. Copy that token.json up to your EC2 server
afterwards (it's what gmail.py actually uses at runtime) — the EC2 box
itself never needs a browser.

Before running this, go to Google Cloud Console, create a project, enable
the "Gmail API", create an OAuth Client ID (type "Desktop app"), and
download its JSON as credentials.json into this same folder.
"""
from google_auth_oauthlib.flow import InstalledAppFlow

SCOPES = ["https://www.googleapis.com/auth/gmail.readonly", "https://www.googleapis.com/auth/gmail.send"]


def main():
    flow = InstalledAppFlow.from_client_secrets_file("credentials.json", SCOPES)
    creds = flow.run_local_server(port=0)
    with open("token.json", "w") as f:
        f.write(creds.to_json())
    print("Saved token.json — copy this file to your EC2 server's cloud-server/ folder.")


if __name__ == "__main__":
    main()
