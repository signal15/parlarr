"""Docker HEALTHCHECK: GET {PARLARR_URL_BASE}/ping on PARLARR_PORT; exit 0 when healthy."""

import sys
import urllib.request

from parlarr.core.config import load_bootstrap


def main() -> int:
    config = load_bootstrap()
    url = f"http://127.0.0.1:{config.port}{config.url_base}/ping"
    try:
        # No proxy: Docker may inject HTTP_PROXY into the container, and a proxy cannot reach
        # this container's loopback interface.
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(url, timeout=4) as response:
            return 0 if response.status == 200 else 1
    except OSError as exc:
        print(f"healthcheck: {url}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
