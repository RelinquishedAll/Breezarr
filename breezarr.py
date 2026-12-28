#!/usr/bin/env python3
"""Start Breezarr:  python breezarr.py [--no-browser]
Check for renamed movie files without the page:  python breezarr.py --check [--apply]"""
import sys

if __name__ == "__main__":
    if "--check" in sys.argv:
        from breezarr.cli import check
        sys.exit(check(sys.argv))
    from breezarr.server import main
    main()
