"""Whether a receiver answers: exit status 0 if it does, 1 if not (docs/upload.md, "In a Linux
container"). The container's health check:

    python3 /usr/share/gth/healthy.py ADDRESS [PORT]

It sends no token, so a receiver that works refuses it with a 401: that shows it accepts
connections, speaks TLS and answers requests, without this script reading any secret. The
standard library only, since it runs every few minutes."""

import http.client
import ssl
import sys


def problem(host: str, port: int) -> str | None:
    """What is wrong with the receiver at ``host``, None if nothing is."""
    # The certificate is self-signed, and nothing secret is sent: no need to check whose it is.
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    connection = http.client.HTTPSConnection(host, port, context=context, timeout=10)
    try:
        connection.request("GET", "/v1/app")
        status = connection.getresponse().status
    except (OSError, http.client.HTTPException) as error:
        return f"no answer: {error!r}"
    finally:
        connection.close()
    return None if status == 401 else f"answered {status} to a request without a token"


if __name__ == "__main__":
    found = problem(sys.argv[1], int(sys.argv[2]) if len(sys.argv) > 2 else 47873)
    if found:
        print(found)
    sys.exit(1 if found else 0)
