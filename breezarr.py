#!/usr/bin/env python3
"""Start Breezarr:  python breezarr.py [--no-browser] [--listen] [--port N]   (--help lists the options)
Check for renamed movie files without the page:  python breezarr.py --check [--apply]
Set or remove the login used for network access:  python breezarr.py --set-password | --clear-password"""
import sys

if __name__ == "__main__":
    if "--check" in sys.argv:
        from breezarr.cli import check
        sys.exit(check(sys.argv))
    if "--set-password" in sys.argv:
        from breezarr.auth import ask
        sys.exit(ask(sys.argv))
    if "--clear-password" in sys.argv:
        from breezarr.auth import clear_credentials
        clear_credentials()
        print("Breezarr: the login was removed. A run on the network now refuses to start until you set a new one.")
        sys.exit(0)
    from breezarr.server import main
    main()
