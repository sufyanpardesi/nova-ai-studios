"""NOVA AI Studios - local development server.

Run:  python run.py
"""

from __future__ import annotations

import os

from nova import create_app
from nova.security import RateLimited  # noqa: F401  (ensures handler registration)

app = create_app()

if __name__ == "__main__":
    host = os.environ.get("NOVA_HOST", "127.0.0.1")
    port = int(os.environ.get("NOVA_PORT", "4000"))
    debug = bool(app.config.get("DEBUG"))
    print(f"NOVA AI Studios v{app.config['APP_VERSION']} (Phase {app.config['PHASE']})")
    print(f"Local:   http://{host}:{port}")
    if host == "0.0.0.0":
        print("LAN:     http://<this-device-ip>:%d  (only if you trust your network)" % port)
    print("Stop with Ctrl+C. No external service is contacted on startup.")
    app.run(host=host, port=port, debug=debug, threaded=True, use_reloader=False)
