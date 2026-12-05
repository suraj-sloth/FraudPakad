"""Minimal TwiML server for testing the merge-call idea (stdlib only).

Run:   python3 twiml_test.py
Expose: cloudflared tunnel --url http://localhost:8000
Twilio Console → Phone Numbers → your number → Voice "A call comes in":
       Webhook, https://<tunnel>.trycloudflare.com/voice, HTTP POST
"""
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs

# Records up to 60 s of the call; listen in Console → Monitor → Recordings.
TWIML = """<?xml version="1.0" encoding="UTF-8"?>
<Response>
  <Record maxLength="60" playBeep="false" />
</Response>"""


class Handler(BaseHTTPRequestHandler):
    def _reply(self):
        length = int(self.headers.get("Content-Length", 0))
        params = parse_qs(self.rfile.read(length).decode()) if length else {}
        print(self.path, {k: v[0] for k, v in params.items() if k in ("From", "To", "Direction", "CallStatus")})
        body = TWIML.encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/xml")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    do_POST = _reply
    do_GET = _reply


if __name__ == "__main__":
    print("Listening on http://localhost:8000")
    HTTPServer(("0.0.0.0", 8000), Handler).serve_forever()
