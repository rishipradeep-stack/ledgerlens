"""Print an access token for a local test user, to paste into Swagger's "Authorize" button at /docs.

    cd api
    python scripts/dev_token.py            # dev@ledgerlens.test
    python scripts/dev_token.py other      # other@ledgerlens.test (to check user isolation)

Local Supabase only: it refuses to run against a cloud project.
Better than a "skip auth" switch: the real auth + row-level security path is what you test,
and there's no bypass flag that could be left on in production.
"""

import os
import sys
from urllib.parse import urlparse

from dotenv import load_dotenv
from supabase import AuthApiError, create_client

load_dotenv()
url = os.environ["SUPABASE_URL"]
if urlparse(url).hostname not in ("127.0.0.1", "localhost"):
    sys.exit(f"Refusing: {url} is not a local Supabase. Sign in through the web app instead.")

name = sys.argv[1] if len(sys.argv) > 1 else "dev"
credentials = {"email": f"{name}@ledgerlens.test", "password": "local-dev-password"}  # local test user only
client = create_client(url, os.environ["SUPABASE_ANON_KEY"])
try:
    session = client.auth.sign_in_with_password(credentials).session
except AuthApiError:  # first run: the user doesn't exist yet
    session = client.auth.sign_up(credentials).session
print(session.access_token)
